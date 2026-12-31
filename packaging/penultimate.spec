# PyInstaller spec for the Windows and Linux builds: `pyinstaller packaging/penultimate.spec`
# from the repo root, with the app's dependencies installed.
#
# One folder rather than one file: a single .exe unpacks all of Qt, numpy,
# matplotlib and sympy into a temp folder on every launch, which costs seconds
# before a window appears.
import sys
from pathlib import Path

from PyInstaller.utils.hooks import collect_data_files, copy_metadata

root = Path(SPECPATH).parent

a = Analysis(
    [str(root / "packaging" / "launcher.py")],
    pathex=[str(root)],
    # pyproject.toml lands beside src/, where updater.installed_version() looks.
    datas=[
        (str(root / "src" / "assets"), "src/assets"),
        (str(root / "pyproject.toml"), "."),
        # The speech recogniser loads its preprocessing graphs by path and
        # reads its own version from its metadata when imported.
        *collect_data_files("onnx_asr"),
        *copy_metadata("onnx-asr"),
        # The spell-check dictionaries, which it also opens by path.
        *collect_data_files("spellchecker"),
    ],
    excludes=["tkinter"],
)
# Linux: the system's own audio stack, never a copy (AppImage's excludelist
# says the same). A bundled libasound looks for its plugins where the build
# machine keeps them, and misses PipeWire on another distro; without these the
# microphone goes through whatever the system has, or asks for PortAudio.
if sys.platform.startswith("linux"):
    system_audio = ("libportaudio", "libasound", "libjack", "libpipewire")
    a.binaries = [b for b in a.binaries if not Path(b[0]).name.startswith(system_audio)]

pyz = PYZ(a.pure)
exe = EXE(
    pyz,
    a.scripts,
    exclude_binaries=True,
    name="Penultimate",
    icon=str(root / "src" / "assets" / "app_icon.png"),
    console=False,
)
coll = COLLECT(exe, a.binaries, a.datas, name="Penultimate")
