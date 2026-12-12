#!/usr/bin/env python3
"""Gate 3 Composer: Pixel-audit face orientation + stitch 6-view, 4-diagnostic, and UV atlas layout sheets."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import numpy as np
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


def analyze_face_orientation(face_png: Path) -> dict[str, float | int]:
    arr = np.array(Image.open(face_png).convert("RGB"))
    r = arr[:, :, 0].astype(np.int32)
    g = arr[:, :, 1].astype(np.int32)
    b = arr[:, :, 2].astype(np.int32)

    fg_mask = (np.maximum(np.maximum(r, g), b) > 90) | ((b - r) > 30) | ((r - b) > 30)
    fg_count = int(np.count_nonzero(fg_mask))
    red_mask = fg_mask & (r > 155) & (g < 95) & (b < 95)
    red_count = int(np.count_nonzero(red_mask))
    pct = round(100.0 * red_count / max(fg_count, 1), 3)
    return {
        "foreground_pixels": fg_count,
        "flipped_red_pixels": red_count,
        "flipped_face_pixel_pct": pct,
    }


def draw_hud(
    canvas: Image.Image,
    hud_title: str,
    hud_sub: str,
    status_badge: str,
    hud_h: int = 84,
) -> None:
    w, _ = canvas.size
    draw = ImageDraw.Draw(canvas)
    f_title = get_font(23)
    f_sub = get_font(15)
    f_lbl = get_font(17)

    draw.rectangle([0, 0, w, hud_h], fill=(23, 27, 36))
    draw.line([(0, hud_h - 1), (w, hud_h - 1)], fill=(48, 56, 72), width=2)
    draw.text((20, 14), hud_title, fill=(242, 245, 250), font=f_title)
    draw.text((20, 48), hud_sub, fill=(176, 188, 206), font=f_sub)

    badge_colors = {
        "PASS": (34, 168, 92),
        "WARN": (214, 152, 32),
        "FAIL": (212, 52, 58),
    }
    bcol = badge_colors.get(status_badge, (90, 100, 120))
    bw, bh = 112, 42
    bx0, by0 = w - bw - 20, (hud_h - bh) // 2
    draw.rounded_rectangle([bx0, by0, bx0 + bw, by0 + bh], radius=8, fill=bcol)
    draw.text((bx0 + 30, by0 + 10), status_badge, fill=(255, 255, 255), font=f_lbl)


def make_grid(
    panels: list[tuple[str, Path]],
    cols: int,
    rows: int,
    tile_size: int,
    hud_title: str,
    hud_sub: str,
    status_badge: str,
    out_path: Path,
) -> None:
    hud_h = 84
    pad = 14
    label_h = 30
    w = cols * tile_size + (cols + 1) * pad
    h = hud_h + rows * (tile_size + label_h) + (rows + 1) * pad

    canvas = Image.new("RGB", (w, h), (15, 18, 24))
    draw_hud(canvas, hud_title, hud_sub, status_badge, hud_h=hud_h)
    draw = ImageDraw.Draw(canvas)
    f_lbl = get_font(17)

    for idx, (label, img_path) in enumerate(panels):
        r_idx = idx // cols
        c_idx = idx % cols
        x0 = pad + c_idx * (tile_size + pad)
        y0 = hud_h + pad + r_idx * (tile_size + label_h + pad)

        tile = Image.open(img_path).convert("RGB").resize((tile_size, tile_size), Image.Resampling.LANCZOS)
        canvas.paste(tile, (x0, y0))
        draw.rectangle([x0, y0 + tile_size, x0 + tile_size, y0 + tile_size + label_h], fill=(26, 31, 41))
        draw.rectangle([x0, y0, x0 + tile_size - 1, y0 + tile_size + label_h - 1], outline=(52, 60, 76), width=1)
        draw.text((x0 + 10, y0 + tile_size + 5), label, fill=(224, 232, 244), font=f_lbl)

    out_path.parent.mkdir(parents=True, exist_ok=True)
    canvas.save(out_path, optimize=True)


def compose_uv_layout_sheet(
    raw_uv_png: Path,
    legend_json: Path,
    audit: dict,
    asset_name: str,
    status_badge: str,
    out_path: Path,
) -> None:
    hud_h = 84
    legend_h = 64
    pad = 16
    size = 960
    w = size + 2 * pad
    h = hud_h + size + legend_h + 2 * pad

    summary = audit["summary"]
    canvas = Image.new("RGB", (w, h), (15, 18, 24))
    hud_sub = (
        f"Atlas Cov: {summary.get('total_atlas_uv_coverage_pct', summary['uv_coverage_pct'])}%  |  "
        f"Islands: {summary.get('uv_islands', '?')}  |  "
        f"Overlap: {summary.get('unified_atlas_uv_overlap_pct', 0.0)}%  |  "
        f"TD: {summary['texel_density_median_px_per_m']} px/m (CV {summary['texel_density_cv']})"
    )
    draw_hud(
        canvas,
        f"{asset_name} — Unified UV Atlas Layout (Magenta = Overlap)",
        hud_sub,
        status_badge,
        hud_h=hud_h,
    )

    uv_img = Image.open(raw_uv_png).convert("RGB").resize((size, size), Image.Resampling.NEAREST)
    canvas.paste(uv_img, (pad, hud_h + pad))
    draw = ImageDraw.Draw(canvas)
    draw.rectangle([pad, hud_h + pad, pad + size - 1, hud_h + pad + size - 1], outline=(58, 66, 82), width=2)

    legend = json.loads(legend_json.read_text(encoding="utf-8")) if legend_json.is_file() else []
    legend.append({"material": "OVERLAP (ERROR)", "rgb": [255, 0, 255]})
    f_leg = get_font(15)
    lx = pad
    ly = hud_h + pad + size + 18
    for item in legend:
        rgb = tuple(item["rgb"])
        draw.rectangle([lx, ly + 2, lx + 18, ly + 20], fill=rgb, outline=(220, 226, 236), width=1)
        txt = item["material"]
        draw.text((lx + 24, ly), txt, fill=(224, 232, 244), font=f_leg)
        lx += 36 + len(txt) * 9

    out_path.parent.mkdir(parents=True, exist_ok=True)
    canvas.save(out_path, optimize=True)


def main() -> int:
    parser = argparse.ArgumentParser(description="Compose 6-view, 4-diagnostic, and UV layout QC sheets")
    parser.add_argument("--qc-dir", required=True, help="Directory with Gate 3 PNGs")
    parser.add_argument("--audit-json", required=True, help="Gate 1 audit JSON path")
    parser.add_argument("--asset-name", required=True, help="Asset name for filenames and HUD")
    parser.add_argument("--tile-size", type=int, default=560, help="Tile size in final contact sheet")
    args = parser.parse_args()

    qc_dir = Path(args.qc_dir).resolve()
    audit = json.loads(Path(args.audit_json).resolve().read_text(encoding="utf-8"))
    summary = audit["summary"]

    face_metrics = analyze_face_orientation(qc_dir / "diag_face_orientation.png")
    overall_status = audit["status"]
    if face_metrics["flipped_face_pixel_pct"] > 0.25 and overall_status == "PASS":
        overall_status = "WARN"
    if face_metrics["flipped_face_pixel_pct"] > 2.0:
        overall_status = "FAIL"

    dims = summary["dimensions_m"]
    atlas_cov = summary.get("total_atlas_uv_coverage_pct", summary["uv_coverage_pct"])
    hud_sub = (
        f"Dims: {dims[0]:.3f} x {dims[1]:.3f} x {dims[2]:.3f} m  |  "
        f"Tris: {summary['tris']:,}  Quads: {summary['quad_pct']}%  Ngons: {summary['ngons']}  |  "
        f"Non-Manifold: {summary['non_manifold_edges']}  |  "
        f"Atlas Cov: {atlas_cov}%  TD: {summary['texel_density_median_px_per_m']} px/m"
    )

    beauty_panels = [
        ("HERO 3/4", qc_dir / "view_hero_34.png"),
        ("FRONT (-Y)", qc_dir / "view_front.png"),
        ("BACK (+Y)", qc_dir / "view_back.png"),
        ("LEFT (-X)", qc_dir / "view_left.png"),
        ("RIGHT (+X)", qc_dir / "view_right.png"),
        ("TOP (+Z)", qc_dir / "view_top.png"),
    ]
    sheet_path = qc_dir / f"qc_sheet_{args.asset_name}.png"
    make_grid(
        panels=beauty_panels,
        cols=3,
        rows=2,
        tile_size=args.tile_size,
        hud_title=f"{args.asset_name} — 6-View Studio Proof ({audit['profile']})",
        hud_sub=hud_sub,
        status_badge=overall_status,
        out_path=sheet_path,
    )

    atlas_ov = summary.get("unified_atlas_uv_overlap_pct", 0.0)
    diag_sub = (
        f"Flipped Red: {face_metrics['flipped_face_pixel_pct']}%  |  "
        f"UV Overlap: {atlas_ov}%  OOB: {summary['uv_oob_pct']}%  TD CV: {summary['texel_density_cv']}  |  "
        f"Ground Z: {summary['ground_z_offset_m']} m  |  Issues: {len(audit['issues'])}  Warns: {len(audit['warnings'])}"
    )
    diag_panels = [
        ("CLAY + AO CAVITY", qc_dir / "diag_clay.png"),
        ("WIREFRAME TOPOLOGY", qc_dir / "diag_wireframe.png"),
        ("FACE ORIENTATION (BLUE=OK / RED=FLIPPED)", qc_dir / "diag_face_orientation.png"),
        ("UV CHECKER GRID", qc_dir / "diag_uv_checker.png"),
    ]
    diag_path = qc_dir / f"qc_diagnostics_{args.asset_name}.png"
    make_grid(
        panels=diag_panels,
        cols=2,
        rows=2,
        tile_size=args.tile_size,
        hud_title=f"{args.asset_name} — Topology, Normal & UV Diagnostics",
        hud_sub=diag_sub,
        status_badge=overall_status,
        out_path=diag_path,
    )

    uv_layout_out = None
    raw_uv_png = qc_dir / "uv_atlas_raw.png"
    if raw_uv_png.is_file():
        uv_layout_out = qc_dir / f"qc_uv_layout_{args.asset_name}.png"
        compose_uv_layout_sheet(
            raw_uv_png=raw_uv_png,
            legend_json=qc_dir / "uv_atlas_legend.json",
            audit=audit,
            asset_name=args.asset_name,
            status_badge=overall_status,
            out_path=uv_layout_out,
        )

    metrics = {
        "asset_name": args.asset_name,
        "overall_status": overall_status,
        "audit_status": audit["status"],
        "face_orientation": face_metrics,
        "qc_sheet": str(sheet_path),
        "qc_diagnostics": str(diag_path),
        "qc_uv_layout": str(uv_layout_out) if uv_layout_out else None,
    }
    (qc_dir / "visual_qc_metrics.json").write_text(json.dumps(metrics, indent=2), encoding="utf-8")
    print(
        f"[compose_qc_sheet] status={overall_status} flipped_red={face_metrics['flipped_face_pixel_pct']}% "
        f"-> {sheet_path}, {diag_path}" + (f", {uv_layout_out}" if uv_layout_out else "")
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
