#!/usr/bin/env python3
"""Create a side-by-side Concept Reference vs 3D Hero Render comparison sheet."""

from __future__ import annotations

import argparse
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont, ImageOps


def get_font(size: int) -> ImageFont.ImageFont:
    for cand in (
        r"C:\Windows\Fonts\segoeui.ttf",
        r"C:\Windows\Fonts\consola.ttf",
        r"C:\Windows\Fonts\arial.ttf",
    ):
        if Path(cand).is_file():
            try:
                return ImageFont.truetype(cand, size=size)
            except OSError:
                pass
    return ImageFont.load_default()


def fit_square(img_path: Path, size: int) -> Image.Image:
    im = Image.open(img_path).convert("RGB")
    return ImageOps.pad(im, (size, size), method=Image.Resampling.LANCZOS, color=(18, 21, 28))


def main() -> int:
    parser = argparse.ArgumentParser(description="Side-by-side Concept vs 3D Render comparison")
    parser.add_argument("--ref", required=True, help="Concept reference image path")
    parser.add_argument("--render", required=True, help="3D Hero 3/4 render PNG path")
    parser.add_argument("--out", required=True, help="Output PNG path")
    parser.add_argument("--title", default="Concept Reference vs 3D Asset", help="Sheet title")
    parser.add_argument("--tile-size", type=int, default=640, help="Square panel size")
    args = parser.parse_args()

    s = args.tile_size
    pad = 16
    hud_h = 64
    lbl_h = 34
    w = 2 * s + 3 * pad
    h = hud_h + s + lbl_h + 2 * pad

    canvas = Image.new("RGB", (w, h), (15, 18, 24))
    draw = ImageDraw.Draw(canvas)
    f_title = get_font(22)
    f_lbl = get_font(17)

    draw.rectangle([0, 0, w, hud_h], fill=(23, 27, 36))
    draw.line([(0, hud_h - 1), (w, hud_h - 1)], fill=(48, 56, 72), width=2)
    draw.text((20, 18), args.title, fill=(242, 245, 250), font=f_title)

    panels = [
        ("CONCEPT REFERENCE", Path(args.ref).resolve()),
        ("3D HERO 3/4 RENDER (CYCLES OPTIX)", Path(args.render).resolve()),
    ]
    for idx, (label, p) in enumerate(panels):
        x0 = pad + idx * (s + pad)
        y0 = hud_h + pad
        tile = fit_square(p, s)
        canvas.paste(tile, (x0, y0))
        draw.rectangle([x0, y0 + s, x0 + s, y0 + s + lbl_h], fill=(26, 31, 41))
        draw.rectangle([x0, y0, x0 + s - 1, y0 + s + lbl_h - 1], outline=(52, 60, 76), width=1)
        draw.text((x0 + 12, y0 + s + 6), label, fill=(224, 232, 244), font=f_lbl)

    out_path = Path(args.out).resolve()
    out_path.parent.mkdir(parents=True, exist_ok=True)
    canvas.save(out_path, optimize=True)
    print(f"[compose_ref_compare] Saved {out_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
