"""Score the phone's pages against the desktop's and write <out>/report.html,
the most different first. Each page is drawn the same size by both, then
softened a little so antialiasing and sub-pixel shifts don't count; a pixel
"differs" when a channel is more than DIFF apart after that.

    python android/tools/compare/compare.py out/
"""
from __future__ import annotations

import html
import json
import sys
from pathlib import Path

import numpy as np
from PIL import Image, ImageFilter

DIFF = 40
THUMB_W = 360
BACKDROPS = {"l": (236, 233, 224), "d": (38, 38, 36)}


def load(path: Path, theme: str) -> Image.Image:
    image = Image.open(path).convert("RGBA")
    backdrop = Image.new("RGBA", image.size, BACKDROPS[theme] + (255,))
    return Image.alpha_composite(backdrop, image).convert("RGB")


def score(desk: Image.Image, phone: Image.Image) -> tuple[float, Image.Image]:
    w, h = min(desk.width, phone.width), min(desk.height, phone.height)
    a = np.asarray(desk.crop((0, 0, w, h)).filter(ImageFilter.BoxBlur(1)), np.int16)
    b = np.asarray(phone.crop((0, 0, w, h)).filter(ImageFilter.BoxBlur(1)), np.int16)
    differs = np.abs(a - b).max(axis=2) > DIFF
    mask = Image.fromarray((differs * 255).astype(np.uint8))
    return float(differs.mean()), mask


def thumb(image: Image.Image) -> Image.Image:
    return image.resize((THUMB_W, max(1, round(image.height * THUMB_W / image.width))))


def main() -> None:
    out = Path(sys.argv[1])
    spec = json.loads((out / "pages.json").read_text())["pages"]
    shots = out / "report"
    shots.mkdir(exist_ok=True)
    rows = []
    for uid, entry in spec.items():
        for theme in ("l", "d"):
            desk_path, phone_path = out / "desktop" / f"{uid}-{theme}.png", out / "phone" / f"{uid}-{theme}.png"
            if not phone_path.is_file():
                rows.append((1.0, uid, theme, entry, "missing on the phone"))
                continue
            desk, phone = load(desk_path, theme), load(phone_path, theme)
            value, mask = score(desk, phone)
            note = "" if desk.size == phone.size else f"sizes {desk.size} vs {phone.size}"
            red = Image.new("RGB", mask.size, (230, 40, 40))
            overlay = Image.composite(red, desk.crop((0, 0) + mask.size).convert("L").convert("RGB"), mask)
            for name, image in (("desk", desk), ("phone", phone), ("diff", overlay)):
                thumb(image).save(shots / f"{uid}-{theme}-{name}.png")
            rows.append((value, uid, theme, entry, note))
    rows.sort(key=lambda r: -r[0])

    parts = ["<!doctype html><meta charset=utf-8><title>Phone vs desktop</title><style>",
             "body{font:14px system-ui;background:#1d1d1b;color:#e8e5dc;margin:24px}",
             "table{border-collapse:collapse}td{vertical-align:top;padding:6px}",
             "img{width:360px;display:block}h2{font-size:15px;margin:18px 0 4px}</style>",
             f"<h1>Phone vs desktop: {len(rows)} renders</h1>",
             "<p>Share of pixels that differ after softening, worst first. Columns: desktop, phone, differences in red.</p>"]
    for value, uid, theme, entry, note in rows:
        label = f"{entry['section']} › {entry['title']} ({'dark' if theme == 'd' else 'light'})"
        parts.append(f"<h2>{value * 100:.2f}% · {html.escape(label)} · {uid} {html.escape(note)}</h2><table><tr>")
        for name in ("desk", "phone", "diff"):
            parts.append(f"<td><img loading=lazy src='report/{uid}-{theme}-{name}.png'></td>")
        parts.append("</tr></table>")
    (out / "report.html").write_text("".join(parts))
    worst = ", ".join(f"{e['title']} ({t}) {v * 100:.1f}%" for v, _, t, e, _ in rows[:5])
    print(f"{len(rows)} renders; worst: {worst}")
    print(out / "report.html")


if __name__ == "__main__":
    main()
