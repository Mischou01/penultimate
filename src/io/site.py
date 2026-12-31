"""Site — a notebook rendered as a small static website.

A published page is two stacked layers: the ink and media as one ``<svg>``, and
the text boxes as positioned ``<div>``s over it. That split is what makes a
published note selectable, searchable and linkable rather than a picture of
itself. Rendering those layers needs Qt, so it happens in the window; this
module takes the finished fragments and builds the site around them — contents,
navigation, stylesheet, assets.

Kept free of Qt and of the app's model classes for the usual reason: the
interesting parts (slugs colliding, an asset referenced from two pages, what a
one-page site should look like) are all decidable from plain data, and a test
for them should not need a display.

``text_mode`` is carried through to the manifest but changes nothing here — in
``"svg"`` mode the window simply hands over fragments with no text layer in
them. Everything below is identical either way, which is what makes falling
back a preference rather than a rebuild.
"""

from __future__ import annotations

import html
import json
import re
import shutil
import time
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path

from ..model import page_links

SITE_VERSION = 1
MANIFEST_NAME = "site.json"
STYLESHEET_NAME = "style.css"
ASSET_DIR = "assets"
EQUATION_DIR = "eqn"

# A fragment is rendered before anything knows how deep in the site it will sit
# — that depends on how many pages come along, which the builder decides. So a
# fragment writes site-root-relative links through this token and the builder
# resolves it. A real root-relative "/eqn/..." would break the moment the site
# is served from a project path rather than a domain root, which is exactly
# what GitHub Pages does.
ROOT_TOKEN = "{{root}}"

TEXT_MODE_HTML = "html"
TEXT_MODE_SVG = "svg"

# Anything a Qt document should never have produced in the first place. We strip
# it anyway: this HTML is about to be served to other people from a domain that
# also serves the rest of the notebook.
_SCRIPTISH = re.compile(
    r"<\s*(script|style|iframe|object|embed|link|meta)\b.*?(?:/>|>.*?<\s*/\s*\1\s*>)",
    re.IGNORECASE | re.DOTALL,
)
_EVENT_ATTR = re.compile(r"\son[a-z]+\s*=\s*(\"[^\"]*\"|'[^']*'|[^\s>]+)", re.IGNORECASE)
_BAD_URL_ATTR = re.compile(
    r"\s(href|src)\s*=\s*([\"']?)\s*(?:javascript|vbscript|data)\s*:[^\"'>]*\2",
    re.IGNORECASE,
)


@dataclass
class RenderedPage:
    """One page's finished HTML fragment, plus whatever files it points at."""

    uid: str
    title: str
    body: str
    width: float
    height: float
    # Site-relative path -> bytes to write, or a source file to copy. Collected
    # across the whole site, so two pages sharing a PDF cost one copy.
    files: dict[str, bytes | Path] = field(default_factory=dict)


@dataclass
class RenderedSection:
    uid: str
    title: str
    pages: list[RenderedPage] = field(default_factory=list)


# Letters NFKD cannot decompose, and so would otherwise be dropped in silence.
_FOLD = str.maketrans(
    {"ø": "o", "æ": "ae", "œ": "oe", "đ": "d", "ð": "d", "ł": "l", "þ": "th"}
)


def slugify(text: str, fallback: str) -> str:
    """A URL- and filesystem-safe stem for *text*.

    Letters are folded down to ASCII rather than dropped. That distinction is
    the whole reason this is not a one-liner: NFKD decomposes accents, but a
    handful of letters have no decomposition at all and vanish outright, which
    turns ``Größe`` into ``groe`` and ``Søren`` into ``sren``. ``casefold``
    handles ``ß`` — the one whose expansion the stdlib already knows — and
    ``_FOLD`` covers the rest.

    The result never starts with a dot or a dash: a leading dot is hidden on
    disk, and a leading dash reads as a flag to command-line tools.
    """
    folded = text.casefold().translate(_FOLD)
    ascii_only = unicodedata.normalize("NFKD", folded).encode("ascii", "ignore")
    cleaned = re.sub(r"[^a-z0-9]+", "-", ascii_only.decode("ascii")).strip("-.")
    return cleaned[:60] or fallback


def _unique(slug: str, taken: set[str], uid: str) -> str:
    """*slug*, or a uid-suffixed variant when it is already spoken for.

    Two pages called "Notes" is entirely normal, so the collision path has to be
    ordinary rather than exceptional. The uid is what disambiguates because it
    is stable — numbering them would renumber every link when one is deleted.
    """
    if slug not in taken:
        taken.add(slug)
        return slug
    suffixed = f"{slug}-{uid[:6]}"
    while suffixed in taken:
        suffixed += "x"
    taken.add(suffixed)
    return suffixed


def sanitize_fragment(fragment: str) -> str:
    """Strip anything executable out of a text box's stored HTML."""
    cleaned = _SCRIPTISH.sub("", fragment)
    cleaned = _EVENT_ATTR.sub("", cleaned)
    return _BAD_URL_ATTR.sub("", cleaned)


def _esc(text: str) -> str:
    return html.escape(text, quote=True)


# ── the page shell ────────────────────────────────────────────────────── #


def _document(title: str, site_title: str, root: str, body: str) -> str:
    """One complete HTML file. *root* is the relative path back to the index."""
    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{_esc(title)}</title>
<link rel="stylesheet" href="{root}{STYLESHEET_NAME}">
</head>
<body>
{body}
</body>
</html>
"""


def _page_document(
    page: RenderedPage,
    *,
    site_title: str,
    section_title: str,
    root: str,
    nav: str,
) -> str:
    heading = (
        f'<header class="head">'
        f'<a class="home" href="{root}index.html">{_esc(site_title)}</a>'
        f'<span class="crumb">{_esc(section_title)}</span>'
        f"</header>"
    )
    stage = (
        f'<div class="stage" style="width:{page.width:.0f}px;'
        f'height:{page.height:.0f}px">{page.body}</div>'
    )
    return _document(
        page.title,
        site_title,
        root,
        f'{heading}<main><h1>{_esc(page.title)}</h1>{stage}{nav}</main>',
    )


def _nav(prev: tuple[str, str] | None, nxt: tuple[str, str] | None) -> str:
    if prev is None and nxt is None:
        return ""
    parts = ['<nav class="pager">']
    if prev is not None:
        parts.append(f'<a class="prev" href="{prev[0]}">← {_esc(prev[1])}</a>')
    if nxt is not None:
        parts.append(f'<a class="next" href="{nxt[0]}">{_esc(nxt[1])} →</a>')
    parts.append("</nav>")
    return "".join(parts)


def _index_document(site_title: str, sections: list[tuple[str, list[tuple[str, str]]]]) -> str:
    blocks = []
    for section_title, entries in sections:
        links = "".join(
            f'<li><a href="{href}">{_esc(title)}</a></li>' for href, title in entries
        )
        blocks.append(
            f'<section class="toc"><h2>{_esc(section_title)}</h2><ul>{links}</ul></section>'
        )
    return _document(
        site_title,
        site_title,
        "",
        f'<main><h1>{_esc(site_title)}</h1>{"".join(blocks)}</main>',
    )


# ── stylesheet ────────────────────────────────────────────────────────── #

# Warm rather than blue-grey, and neither end of the ramp is pure — a published
# note should read like the app it came out of. The page stage is deliberately
# not responsive: it is a canvas at fixed scene coordinates, so it scrolls
# inside its own box on a narrow screen rather than reflowing away from the ink.
_STYLESHEET = """:root {
  --bg: #faf9f7;
  --card: #ffffff;
  --ink: #2b2724;
  --muted: #7a716a;
  --line: #e4ded6;
  --accent: #b3603f;
}
@media (prefers-color-scheme: dark) {
  :root {
    --bg: #1c1a18;
    --card: #262320;
    --ink: #ece6df;
    --muted: #9c9188;
    --line: #38332e;
    --accent: #d68a68;
  }
}
* { box-sizing: border-box; }
body {
  margin: 0;
  background: var(--bg);
  color: var(--ink);
  font: 16px/1.6 ui-sans-serif, system-ui, -apple-system, "Segoe UI", sans-serif;
}
main { max-width: 1100px; margin: 0 auto; padding: 24px 20px 64px; }
h1 { font-size: 1.5rem; font-weight: 600; margin: 0 0 20px; letter-spacing: -0.01em; }
h2 { font-size: 1rem; font-weight: 600; margin: 28px 0 10px; color: var(--muted); }
a { color: var(--accent); text-decoration: none; }
a:hover { text-decoration: underline; }
.head {
  display: flex; align-items: baseline; gap: 10px;
  max-width: 1100px; margin: 0 auto; padding: 18px 20px 0;
}
.home { font-weight: 600; color: var(--ink); }
.crumb { color: var(--muted); font-size: 0.9rem; }
.crumb::before { content: "/"; margin-right: 10px; color: var(--line); }

/* The canvas itself. overflow-x keeps a wide page from bleeding the body. */
.stage {
  position: relative;
  background: var(--card);
  border: 1px solid var(--line);
  border-radius: 10px;
  overflow: hidden;
  max-width: 100%;
}
.stage .ink { position: absolute; inset: 0; width: 100%; height: 100%; }
.stage .tb {
  position: absolute;
  transform-origin: 0 0;
  white-space: pre-wrap;
  overflow-wrap: break-word;
}
.stage .mi {
  position: absolute;
  transform-origin: 0 0;
  object-fit: fill;
}
.stage .tb p { margin: 0; }
.stage .tb img.eqn { vertical-align: baseline; }
.wrap { overflow-x: auto; }

.toc ul { list-style: none; margin: 0; padding: 0; }
.toc li { border-bottom: 1px solid var(--line); }
.toc li:last-child { border-bottom: 0; }
.toc a { display: block; padding: 10px 2px; color: var(--ink); }
.toc a:hover { color: var(--accent); text-decoration: none; }

.pager {
  display: flex; justify-content: space-between; gap: 16px;
  margin-top: 24px; padding-top: 16px; border-top: 1px solid var(--line);
  font-size: 0.92rem;
}
.pager .next { margin-left: auto; text-align: right; }
"""


# ── building ──────────────────────────────────────────────────────────── #


def build_site(  # noqa: C901
    dest: Path | str,
    *,
    title: str,
    sections: list[RenderedSection],
    text_mode: str = TEXT_MODE_HTML,
    generated_at: float | None = None,
) -> dict:
    """Write the whole site into *dest*, returning its manifest.

    *dest* is emptied of a previous build first: a publish replaces a site
    rather than merging into it, so a page deleted here has to disappear there
    too. Only files this build names are written, so an asset that no published
    page references any more is simply not carried over.
    """
    root = Path(dest)
    if root.exists():
        for child in root.iterdir():
            if child.name == ".git":
                continue
            shutil.rmtree(child) if child.is_dir() else child.unlink()
    root.mkdir(parents=True, exist_ok=True)

    pages = [(section, page) for section in sections for page in section.pages]
    if not pages:
        raise ValueError("a site needs at least one page")

    # One page is a link you send someone, not a website to browse: it becomes
    # the index itself, with no contents page in front of it and nothing to page
    # through.
    single = len(pages) == 1

    section_slugs: set[str] = set()
    hrefs: dict[str, str] = {}
    placed: list[tuple[RenderedSection, RenderedPage, str]] = []
    for section in sections:
        if not section.pages:
            continue
        sec_slug = _unique(slugify(section.title, "section"), section_slugs, section.uid)
        page_slugs: set[str] = set()
        for page in section.pages:
            stem = _unique(slugify(page.title, "page"), page_slugs, page.uid)
            href = "index.html" if single else f"{sec_slug}/{stem}.html"
            hrefs[page.uid] = href
            placed.append((section, page, href))

    # Files are merged across pages before anything is written, so a PDF two
    # pages share is copied once and a second page naming it differently is a
    # bug we would rather hit here than half way through a push.
    files: dict[str, bytes | Path] = {}
    for _, page, _ in placed:
        files.update(page.files)
    for rel, source in files.items():
        target = root / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(source, (bytes, bytearray)):
            target.write_bytes(bytes(source))
        else:
            shutil.copy2(source, target)

    for index, (section, page, href) in enumerate(placed):
        depth = href.count("/")
        back = "../" * depth
        prev_nav = nxt_nav = None
        if not single:
            if index > 0:
                p_sec, p_page, p_href = placed[index - 1]
                prev_nav = (_relative(href, p_href), p_page.title)
            if index < len(placed) - 1:
                n_sec, n_page, n_href = placed[index + 1]
                nxt_nav = (_relative(href, n_href), n_page.title)
        document = _page_document(
            page,
            site_title=title,
            section_title=section.title,
            root=back,
            nav=_nav(prev_nav, nxt_nav),
        ).replace(ROOT_TOKEN, back)
        document = page_links.for_reading(
            document, lambda uid: _relative(href, hrefs[uid]) if uid in hrefs else ""
        )
        target = root / href
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(document, encoding="utf-8")

    if not single:
        toc = [
            (
                section.title,
                [(hrefs[page.uid], page.title) for page in section.pages],
            )
            for section in sections
            if section.pages
        ]
        (root / "index.html").write_text(
            _index_document(title, toc), encoding="utf-8"
        )

    (root / STYLESHEET_NAME).write_text(_STYLESHEET, encoding="utf-8")
    # GitHub Pages runs Jekyll unless told not to, which drops any file whose
    # name starts with an underscore and adds a build step we get nothing from.
    (root / ".nojekyll").write_text("", encoding="utf-8")

    manifest = {
        "version": SITE_VERSION,
        "generated_at": generated_at if generated_at is not None else time.time(),
        "title": title,
        "text_mode": text_mode,
        "pages": [
            {"uid": page.uid, "title": page.title, "href": href, "section": section.title}
            for section, page, href in placed
        ],
        "files": sorted(files),
    }
    (root / MANIFEST_NAME).write_text(
        json.dumps(manifest, indent=2), encoding="utf-8"
    )
    return manifest


def _relative(from_href: str, to_href: str) -> str:
    """A link from one page of the site to another."""
    back = "../" * from_href.count("/")
    return f"{back}{to_href}"
