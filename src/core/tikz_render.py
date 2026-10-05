"""TikZ to SVG, by the TeX installation already on the machine.

pdflatex compiles a standalone picture and ``pdftocairo -svg`` turns the PDF
into an SVG QtSvg can draw. Not dvisvgm: a build without Ghostscript drops
``\\shade`` without saying so, and Fedora's is one.

The source is somebody else's — an assistant's, and through it whatever text
it was shown — so it is treated as untrusted. TeX can read any file the user
can (``openin_any=p`` still lets ``\\input{/etc/hostname}`` through) and print
it into a page that syncs. Two fences, then:

* **bubblewrap**, where it exists: the compiler sees the TeX trees, /usr and
  /etc, and an empty work folder — no home directory, no network. Nothing a
  diagram can name is worth reading.
* **a token check**, everywhere: the primitives that open, read or write a
  file, or build a control sequence out of characters, are refused before
  TeX runs. It is all the protection there is without bubblewrap (Windows,
  macOS), and gives a plain error rather than a TeX one with it.

Kept free of Qt: the MCP server runs this without importing PySide6.
"""

from __future__ import annotations

import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from functools import cache
from pathlib import Path

_TIMEOUT_S = 30.0
_MAX_SOURCE_CHARS = 50_000
_MAX_SVG_BYTES = 5_000_000

# Control sequences that reach the file system, or assemble another control
# sequence the check below would never get to see (\csname, ^^ escapes).
_FORBIDDEN = (
    "input", "include", "InputIfFileExists", "IfFileExists", "openin", "read",
    "readline", "openout", "write", "immediate", "catcode", "csname",
    "scantokens", "everyeof", "directlua", "latelua", "luaexec", "special",
    "includegraphics", "pgfimage", "pgfplotstableread", "documentclass",
    "endinput", "newread", "newwrite", "mdfivesum", "RequirePackage",
    "LoadClass", "font", "pgfdeclareimage", "usepgflibrary", "usepgfmodule",
)
_FORBIDDEN_RE = re.compile(
    r"\\@{0,2}(" + "|".join(_FORBIDDEN) + r"|pdf[A-Za-z]*|file[A-Za-z]*)(?![A-Za-z@])"
)
# pgfplots and TikZ read data from files by name: `table {data.csv}` and
# `plot file {…}`. An inline table has its rows inside the braces, so a brace
# holding one word with no line break is a file name.
_DATA_FILE_RE = re.compile(r"\btable\s*(\[[^\]]*\])?\s*\{\s*[^\s{}]+\s*\}|\bplot\s+file\b")

PACKAGES = frozenset({
    "amsmath", "amssymb", "amsfonts", "mathtools", "bm", "xcolor", "pgfplots",
    "tikz-cd", "circuitikz", "tikz-3dplot", "chemfig", "siunitx",
})
_PREAMBLE_RE = re.compile(
    r"^[ \t]*\\(usepackage|usetikzlibrary|usepgfplotslibrary)"
    r"[ \t]*(\[[^\]\n]*\])?[ \t]*\{([^}\n]*)\}[ \t]*$",
    re.MULTILINE,
)
_LIBRARY_NAME = re.compile(r"^[A-Za-z0-9.\-]+$")

_SVG_SIZE_RE = re.compile(rb'<svg[^>]*?width="([\d.]+)pt"[^>]*?height="([\d.]+)pt"')
_BLACK_RE = re.compile(
    rb'((?:fill|stroke|stop-color)=")(?:rgb\(0%,\s*0%,\s*0%\)|#000000|#000|black)(")'
)


class TikzError(ValueError):
    """The picture could not be drawn; the message says why, for a person."""


@dataclass
class Rendered:
    svg: bytes
    width_pt: float
    height_pt: float


def unavailable() -> str | None:
    """Why TikZ cannot be drawn on this machine, or None when it can."""
    missing = [tool for tool in ("pdflatex", "pdftocairo") if shutil.which(tool) is None]
    if not missing:
        return None
    hints = {
        "pdflatex": "a TeX distribution (TeX Live or MiKTeX)",
        "pdftocairo": "poppler-utils",
    }
    return "Drawing TikZ needs " + " and ".join(
        f"{tool} (from {hints[tool]})" for tool in missing
    ) + ", and this machine has not got it."


def check_source(source: str) -> None:
    """Refuse a picture that reaches outside itself. Raises TikzError."""
    if len(source) > _MAX_SOURCE_CHARS:
        raise TikzError(f"That picture is over {_MAX_SOURCE_CHARS} characters long.")
    if "^^" in source:
        raise TikzError("^^ character escapes are not allowed in a picture.")
    found = _FORBIDDEN_RE.search(source)
    if found:
        raise TikzError(
            f"\\{found.group(1)} is not allowed: a picture here may not open, "
            "read or write files, or build commands out of characters."
        )
    if _DATA_FILE_RE.search(source):
        raise TikzError(
            "A picture cannot read data from a file. Write the table's rows "
            "inline, or use a coordinates {…} list."
        )
    if re.search(r"\\(begin|end)\s*\{\s*document\s*\}", source):
        raise TikzError(
            "Send only the picture — no \\documentclass or document environment."
        )


def _split_preamble(source: str) -> tuple[list[str], str]:
    """The \\usepackage / \\usetikzlibrary lines, and the body without them.

    Taken-out lines are left blank rather than removed, so a line number in
    TeX's error still points at the caller's own line.
    """
    preamble: list[str] = []

    def take(match: re.Match) -> str:
        command, options, names = match.group(1), match.group(2) or "", match.group(3)
        listed = [n.strip() for n in names.split(",") if n.strip()]
        for name in listed:
            if command == "usepackage" and name not in PACKAGES:
                raise TikzError(
                    f"The package {name!r} is not offered. These are: "
                    + ", ".join(sorted(PACKAGES)) + "."
                )
            if not _LIBRARY_NAME.match(name):
                raise TikzError(f"{name!r} is not a library name.")
        preamble.append(f"\\{command}{options}{{{','.join(listed)}}}")
        return ""

    body = _PREAMBLE_RE.sub(take, source)
    if re.search(r"\\(usepackage|usetikzlibrary|usepgfplotslibrary)\b", body):
        raise TikzError(
            "Put each \\usepackage or \\usetikzlibrary on a line of its own."
        )
    return preamble, body


def _document(source: str) -> tuple[str, int]:
    """The .tex file for *source*, and how many lines precede the caller's."""
    preamble, body = _split_preamble(source)
    head = [
        r"\documentclass[tikz,border=2pt]{standalone}",
        r"\usepackage{amsmath,amssymb}",
        *preamble,
    ]
    if any("pgfplots" in line for line in preamble):
        head.append(r"\pgfplotsset{compat=newest}")
    wrap = not re.search(r"\\begin\s*\{", body)
    head.append(r"\begin{document}" + (r"\begin{tikzpicture}" if wrap else ""))
    tail = (r"\end{tikzpicture}" if wrap else "") + r"\end{document}"
    return "\n".join([*head, body, tail]) + "\n", len(head)


@cache
def _tex_dirs() -> tuple[str, ...]:
    """Every TeX tree the compiler reads, to show it inside the sandbox."""
    names = (
        "SELFAUTOPARENT TEXMFROOT TEXMFDIST TEXMFLOCAL TEXMFSYSVAR "
        "TEXMFSYSCONFIG TEXMFVAR TEXMFCONFIG TEXMFHOME"
    ).split()
    dirs: list[str] = []
    # One variable per call: kpsewhich answers only the last -var-value given.
    for name in names:
        for raw in re.split(r"[:;]", _kpse_var(name) or ""):
            path = raw.strip().strip("{}!").rstrip("/")
            if path and os.path.isdir(path) and path not in dirs:
                dirs.append(path)
    return tuple(dirs)


def _sandboxed(argv: list[str], work: Path) -> tuple[list[str], dict | None]:
    """*argv* wrapped in bubblewrap when it is installed, and its environment."""
    env = {
        **os.environ,
        "openin_any": "p",
        "openout_any": "p",
        "shell_escape": "f",
    }
    bwrap = shutil.which("bwrap") if sys.platform.startswith("linux") else None
    if bwrap is None:
        return argv, env
    wrapped = [bwrap, "--ro-bind", "/usr", "/usr", "--ro-bind", "/etc", "/etc"]
    for name in ("bin", "lib", "lib64", "sbin"):
        link = Path("/") / name
        if link.is_symlink():
            wrapped += ["--symlink", os.readlink(link), str(link)]
        elif link.is_dir():
            wrapped += ["--ro-bind", str(link), str(link)]
    for path in _tex_dirs():
        wrapped += ["--ro-bind-try", path, path]
    wrapped += [
        "--proc", "/proc", "--dev", "/dev", "--tmpfs", "/tmp",
        "--bind", str(work), str(work), "--chdir", str(work),
        "--unshare-all", "--die-with-parent", "--new-session", "--clearenv",
    ]
    keep = {
        "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
        "HOME": str(work),
        "LANG": "C.UTF-8",
        "openin_any": "p",
        "openout_any": "p",
        "shell_escape": "f",
    }
    # Formats a user rebuilt live under TEXMFVAR; without these the sandbox's
    # HOME would send kpathsea looking in the empty work folder instead.
    for name in ("TEXMFVAR", "TEXMFCONFIG"):
        value = os.environ.get(name) or _kpse_var(name)
        if value:
            keep[name] = value
    for key, value in keep.items():
        wrapped += ["--setenv", key, value]
    return [*wrapped, *argv], None


@cache
def _kpse_var(name: str) -> str | None:
    try:
        out = subprocess.run(
            ["kpsewhich", f"-var-value={name}"], capture_output=True, text=True, timeout=10
        ).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return None
    return out or None


def _run(argv: list[str], work: Path) -> subprocess.CompletedProcess:
    command, env = _sandboxed(argv, work)
    proc = subprocess.Popen(
        command,
        cwd=work,
        env=env,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        start_new_session=os.name == "posix",
    )
    try:
        out, _ = proc.communicate(timeout=_TIMEOUT_S)
    except subprocess.TimeoutExpired:
        # A \loop that never ends is one bad line away; take the whole group.
        if os.name == "posix":
            os.killpg(proc.pid, signal.SIGKILL)
        else:
            proc.kill()
        proc.communicate()
        raise TikzError(f"The picture took longer than {_TIMEOUT_S:.0f} s to draw.") from None
    return subprocess.CompletedProcess(command, proc.returncode, out, None)


def _tex_error(log: str, offset: int) -> str:
    """TeX's first complaint, with its line number counted in the caller's source."""
    lines = log.splitlines()
    for index, line in enumerate(lines):
        if not line.startswith("! "):
            continue
        message = line[2:].strip()
        missing = re.match(r"LaTeX Error: File `([^']+)' not found", message)
        if missing:
            return f"{missing.group(1)} is not installed in this TeX installation."
        for follow in lines[index + 1 : index + 12]:
            at = re.match(r"l\.(\d+)\s?(.*)", follow)
            if at:
                line_no = int(at.group(1)) - offset
                if line_no >= 1:
                    return f"Line {line_no}: {message} (near {at.group(2).strip()!r})"
                break
        return message
    return "TeX could not draw the picture."


def render(source: str) -> Rendered:
    """Compile *source* — a tikzpicture, or the commands inside one — to SVG.

    ``\\usepackage`` (from :data:`PACKAGES`) and ``\\usetikzlibrary`` lines
    may come first. Raises :class:`TikzError` with a message for a person.
    """
    reason = unavailable()
    if reason:
        raise TikzError(reason)
    if not source.strip():
        raise TikzError("The picture is empty.")
    check_source(source)
    document, offset = _document(source)
    with tempfile.TemporaryDirectory(prefix="penultimate-tikz-") as tmp:
        work = Path(tmp)
        (work / "picture.tex").write_text(document, encoding="utf-8")
        result = _run(
            [
                "pdflatex", "-no-shell-escape", "-halt-on-error",
                "-interaction=nonstopmode", "picture.tex",
            ],
            work,
        )
        pdf = work / "picture.pdf"
        if result.returncode != 0 or not pdf.is_file():
            try:
                log = (work / "picture.log").read_text(encoding="utf-8", errors="replace")
            except OSError:
                log = result.stdout.decode("utf-8", "replace")
            raise TikzError(_tex_error(log, offset))
        converted = _run(["pdftocairo", "-svg", "picture.pdf", "picture.svg"], work)
        svg_path = work / "picture.svg"
        if converted.returncode != 0 or not svg_path.is_file():
            raise TikzError("pdftocairo could not convert the picture to SVG.")
        svg = svg_path.read_bytes()
    if len(svg) > _MAX_SVG_BYTES:
        raise TikzError("That picture is too large to put on a page.")
    size = svg_size(svg)
    if size is None:
        raise TikzError("The picture came out empty.")
    return Rendered(svg, *size)


def svg_size(svg: bytes) -> tuple[float, float] | None:
    """The width and height pdftocairo wrote on *svg*, in points."""
    found = _SVG_SIZE_RE.search(svg[:2000])
    if found is None:
        return None
    width, height = float(found.group(1)), float(found.group(2))
    return (width, height) if width > 0 and height > 0 else None


def recolor_black(svg: bytes, ink: str) -> bytes:
    """*svg* with its pure black drawn in *ink*, a ``#rrggbb`` colour.

    TikZ's default colour is black, which is the default pen colour too; on a
    dark page both should follow the theme rather than vanish into it.
    """
    replacement = ink.encode("ascii")
    return _BLACK_RE.sub(lambda m: m.group(1) + replacement + m.group(2), svg)
