"""Compose an AAA ArtStation-style portfolio presentation sheet from render_manifest.json."""

from __future__ import annotations

import argparse
import json
import shutil
from pathlib import Path
from typing import Optional

from PIL import Image, ImageDraw, ImageFont, ImageOps


def get_font(size: int, bold: bool = False) -> ImageFont.ImageFont:
    cands = (
        (r"C:\Windows\Fonts\segoeuib.ttf", r"C:\Windows\Fonts\arialbd.ttf", r"C:\Windows\Fonts\consolab.ttf")
        if bold
        else (r"C:\Windows\Fonts\segoeui.ttf", r"C:\Windows\Fonts\consola.ttf", r"C:\Windows\Fonts\arial.ttf")
    )
    for cand in cands:
        if Path(cand).is_file():
            try:
                return ImageFont.truetype(cand, size=size)
            except OSError:
                pass
    return ImageFont.load_default()


def fit_tile(path: Path, w: int, h: int) -> Image.Image:
    im = Image.open(path).convert("RGB")
    return ImageOps.fit(im, (w, h), method=Image.Resampling.LANCZOS)


def _find_texture(tex_dir: Path, suffix_tokens: tuple[str, ...]) -> Optional[Path]:
    if not tex_dir.is_dir():
        return None
    for tok in suffix_tokens:
        matches = sorted(tex_dir.glob(f"*{tok}*.png"))
        if matches:
            return matches[0]
    return None


def _draw_panel(
    canvas: Image.Image,
    draw: ImageDraw.ImageDraw,
    path: Optional[Path],
    label: str,
    x: int,
    y: int,
    w: int,
    h: int,
    lbl_h: int,
    font: ImageFont.ImageFont,
    accent: tuple[int, int, int] = (46, 78, 74),
) -> None:
    if path is not None and path.is_file():
        canvas.paste(fit_tile(path, w, h), (x, y))
    else:
        draw.rectangle([x, y, x + w, y + h], fill=(18, 20, 24), outline=(200, 60, 60), width=2)
        draw.text((x + 14, y + 14), f"MISSING {label}", fill=(240, 80, 80), font=font)
    draw.rectangle([x, y + h, x + w, y + h + lbl_h], fill=(17, 23, 29))
    draw.rectangle([x, y, x + w, y + h + lbl_h], outline=accent, width=1)
    draw.text((x + 12, y + max(4, (lbl_h - 18) // 2)), label, fill=(224, 234, 238), font=font)


def _draw_pills(
    draw: ImageDraw.ImageDraw,
    right_x: int,
    center_y: int,
    pills: list[str],
    font: ImageFont.ImageFont,
) -> None:
    cur_x = right_x
    for text in reversed(pills):
        bbox = draw.textbbox((0, 0), text, font=font)
        tw = bbox[2] - bbox[0]
        th = bbox[3] - bbox[1]
        pw = tw + 24
        ph = th + 14
        x0 = cur_x - pw
        y0 = center_y - ph // 2
        draw.rounded_rectangle([x0, y0, cur_x, y0 + ph], radius=5, fill=(24, 34, 42), outline=(58, 108, 96), width=1)
        draw.text((x0 + 12, y0 + 5), text, fill=(162, 224, 204), font=font)
        cur_x = x0 - 10


def main() -> int:
    parser = argparse.ArgumentParser(description="Build AAA ArtStation-style portfolio presentation sheet.")
    parser.add_argument("--manifest", required=True, help="Path to render_manifest.json")
    parser.add_argument("--out", required=True, help="Output presentation PNG path")
    parser.add_argument("--title", default=None, help="Header title override")
    parser.add_argument("--subtitle", default=None, help="Header subtitle override")
    parser.add_argument("--textures-dir", default=None, help="Directory with BaseColor/Roughness/Metallic/Normal PNG maps")
    parser.add_argument("--spec-badge", default=None, help="Optional spec pill text (e.g. '2K PBR | TD 2,431 px/m')")
    args = parser.parse_args()

    manifest = json.loads(Path(args.manifest).read_text(encoding="utf-8"))
    cams = manifest.get("cameras", {})
    bds = manifest.get("breakdown", {})

    hero_p = Path(cams.get("hero_main", {}).get("path", ""))
    back_p = Path(cams.get("hero_back", {}).get("path", ""))
    detail_p = Path(cams.get("detail_closeup", {}).get("path", ""))
    rim_p = Path(cams.get("interior_rim_closeup", {}).get("path", ""))
    clay_p = Path(bds.get("clay", ""))
    wire_p = Path(bds.get("wire", ""))

    tex_dir_str = args.textures_dir or manifest.get("textures_dir")
    tex_dir = Path(tex_dir_str).resolve() if tex_dir_str else None
    pbr_tiles: list[tuple[str, Optional[Path]]] = []
    if tex_dir and tex_dir.is_dir():
        bc = _find_texture(tex_dir, ("BaseColor", "Albedo"))
        rg = _find_texture(tex_dir, ("Roughness",))
        mt = _find_texture(tex_dir, ("Metallic",))
        nm = _find_texture(tex_dir, ("Normal",))
        pbr_tiles = [
            ("PBR — BASE COLOR", bc),
            ("PBR — ROUGHNESS", rg),
            ("PBR — METALLIC", mt),
            ("PBR — NORMAL MAP", nm),
        ]
        if rim_p.is_file():
            pbr_tiles.append(("INTERIOR / RIM QC", rim_p))
        else:
            ht = _find_texture(tex_dir, ("Height",))
            if ht:
                pbr_tiles.append(("PBR — HEIGHT", ht))

    has_strip = len(pbr_tiles) > 0
    canvas_w = 2880 if has_strip else 2560
    hud_h = 90
    foot_h = 46
    pad = 18
    lbl_h = 30

    if has_strip:
        canvas_h = 1780
        strip_tile_h = 264
        main_h = canvas_h - hud_h - foot_h - (strip_tile_h + lbl_h + pad) - 2 * pad - lbl_h
    else:
        canvas_h = 1500
        strip_tile_h = 0
        main_h = canvas_h - hud_h - foot_h - 2 * pad - lbl_h

    hero_size = main_h
    right_x = pad + hero_size + pad
    right_w = canvas_w - right_x - pad
    sub_w = (right_w - pad) // 2
    sub_h = (hero_size - lbl_h - pad) // 2

    canvas = Image.new("RGB", (canvas_w, canvas_h), (11, 15, 19))
    draw = ImageDraw.Draw(canvas)
    f_title = get_font(30, bold=True)
    f_sub = get_font(17)
    f_lbl = get_font(16, bold=True)
    f_pill = get_font(15, bold=True)

    # Top HUD bar
    draw.rectangle([0, 0, canvas_w, hud_h], fill=(17, 23, 29))
    draw.line([(0, hud_h - 1), (canvas_w, hud_h - 1)], fill=(52, 92, 84), width=2)
    title = args.title or f"{manifest.get('asset_name', '3D Asset').replace('_', ' ').upper()} — STUDIO PORTFOLIO"
    preset = manifest.get("lighting_preset", "studio")
    tris = manifest.get("tri_count", "?")
    quad_pct = manifest.get("quad_pct")
    backend = manifest.get("backend", "OPTIX")
    subtitle = args.subtitle or f"Cycles GPU {backend} (AgX) | {tris:,} Tris | Preset: {preset}"
    draw.text((24, 15), title, fill=(242, 247, 250), font=f_title)
    draw.text((24, 53), subtitle, fill=(142, 198, 184), font=f_sub)

    pills = []
    if isinstance(tris, int):
        pills.append(f"{tris:,} TRIS")
    if isinstance(quad_pct, (int, float)) and quad_pct > 0:
        pills.append(f"{quad_pct}% QUADS")
    pills.append(f"CYCLES {backend} AgX")
    if args.spec_badge:
        pills.append(args.spec_badge)
    _draw_pills(draw, canvas_w - 24, hud_h // 2, pills, f_pill)

    # Main hero + 2x2 grid
    hy = hud_h + pad
    _draw_panel(canvas, draw, hero_p if hero_p.is_file() else None, "HERO BEAUTY RENDER", pad, hy, hero_size, hero_size, lbl_h, f_lbl)

    sub_panels = [
        ("BACK / 3-QUARTER VIEW", back_p, right_x, hy),
        ("MACRO DETAIL CLOSE-UP", detail_p, right_x + sub_w + pad, hy),
        ("CLAY & CAVITY AO", clay_p, right_x, hy + sub_h + lbl_h + pad),
        ("QUAD WIREFRAME TOPOLOGY", wire_p, right_x + sub_w + pad, hy + sub_h + lbl_h + pad),
    ]
    for label, p, px, py in sub_panels:
        _draw_panel(canvas, draw, p if p.is_file() else None, label, px, py, sub_w, sub_h, lbl_h, f_lbl)

    # Bottom PBR & QC Strip
    if has_strip:
        sy = hy + hero_size + lbl_h + pad
        n_tiles = len(pbr_tiles)
        tile_w = (canvas_w - (n_tiles + 1) * pad) // n_tiles
        for idx, (label, tp) in enumerate(pbr_tiles):
            tx = pad + idx * (tile_w + pad)
            _draw_panel(canvas, draw, tp, label, tx, sy, tile_w, strip_tile_h, lbl_h, f_lbl)

    # Bottom footer
    fy = canvas_h - foot_h
    draw.rectangle([0, fy, canvas_w, canvas_h], fill=(16, 21, 27))
    draw.line([(0, fy), (canvas_w, fy)], fill=(45, 72, 68), width=1)
    hdri_name = Path(manifest.get("hdri_used", "studio.exr")).name
    draw.text(
        (24, fy + 13),
        f"Blender 5.2 LTS Cycles {backend} (AgX) + Substance 3D Painter PBR | HDRI: {hdri_name}",
        fill=(160, 174, 182),
        font=f_sub,
    )

    out_path = Path(args.out).resolve()
    out_path.parent.mkdir(parents=True, exist_ok=True)
    canvas.save(out_path)

    # Mirror beauty & breakdown PNGs into export_dir
    export_dir = out_path.parent
    for cname, info in cams.items():
        src = Path(info.get("path", ""))
        if src.exists():
            shutil.copy2(src, export_dir / f"{manifest.get('asset_name', 'asset')}_{cname}.png")
    for bname, src_s in bds.items():
        src = Path(src_s)
        if src.exists():
            shutil.copy2(src, export_dir / f"{manifest.get('asset_name', 'asset')}_{bname}.png")

    print(f"[compose_presentation] Saved ({canvas_w}x{canvas_h}): {out_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
