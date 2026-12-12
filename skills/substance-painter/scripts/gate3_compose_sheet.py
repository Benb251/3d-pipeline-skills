"""Compose a 3x2 labeled 6-view textured lookdev contact sheet from rendered PNGs."""

from __future__ import annotations

import argparse
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont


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


def main() -> int:
    parser = argparse.ArgumentParser(description="Stitch 6 lookdev PNGs into a labeled 3x2 sheet.")
    parser.add_argument("--views-dir", required=True, help="Directory containing view_*.png")
    parser.add_argument("--out", required=True, help="Output contact sheet PNG")
    parser.add_argument("--title", default="Substance Painter PBR Lookdev (6-View Cycles OPTIX)")
    parser.add_argument("--tile-size", type=int, default=512)
    args = parser.parse_args()

    views_dir = Path(args.views_dir)
    panels = [
        ("HERO 3/4", views_dir / "view_hero_34.png"),
        ("FRONT", views_dir / "view_front.png"),
        ("BACK", views_dir / "view_back.png"),
        ("RIGHT", views_dir / "view_right.png"),
        ("LEFT", views_dir / "view_left.png"),
        ("TOP", views_dir / "view_top.png"),
    ]

    s = args.tile_size
    pad = 14
    hud_h = 56
    lbl_h = 28
    cols, rows = 3, 2
    w = cols * s + (cols + 1) * pad
    h = hud_h + rows * (s + lbl_h) + (rows + 1) * pad

    canvas = Image.new("RGB", (w, h), (16, 19, 25))
    draw = ImageDraw.Draw(canvas)
    f_title = get_font(22)
    f_lbl = get_font(16)

    draw.rectangle([0, 0, w, hud_h], fill=(24, 28, 37))
    draw.line([(0, hud_h - 1), (w, hud_h - 1)], fill=(52, 60, 76), width=2)
    draw.text((18, 15), args.title, fill=(242, 245, 250), font=f_title)

    for idx, (label, path) in enumerate(panels):
        c = idx % cols
        r = idx // cols
        x = pad + c * (s + pad)
        y = hud_h + pad + r * (s + lbl_h + pad)
        if path.exists():
            im = Image.open(path).convert("RGB").resize((s, s), Image.Resampling.LANCZOS)
            canvas.paste(im, (x, y))
        else:
            draw.rectangle([x, y, x + s, y + s], outline=(220, 60, 60), width=3)
            draw.text((x + 16, y + 16), f"MISSING {label}", fill=(240, 80, 80), font=f_lbl)
        draw.rectangle([x, y + s, x + s, y + s + lbl_h], fill=(24, 28, 37))
        draw.text((x + 10, y + s + 4), label, fill=(225, 230, 238), font=f_lbl)

    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    canvas.save(out_path)
    print(f"[gate3_compose_sheet] Saved {out_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
