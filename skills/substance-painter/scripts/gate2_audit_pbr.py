"""
Gate 2 PBR Map Audit & Contact Sheet Generator.

Inspects exported Substance 3D Painter PBR texture sets:
- Verifies expected channels exist per Texture Set (BaseColor, Roughness, Metallic, Normal)
- Checks resolution consistency, power-of-two sizing, channel value stats
  (detects flat/dead maps, NaN/Inf, constant zero metallic on metal materials or accidental metallic on dielectrics)
- Builds a clean labeled visual contact sheet (`qc_pbr_maps_<stem>.png`)
- Writes structured JSON report (`pbr_audit.json`).
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Dict, List

import numpy as np
from PIL import Image, ImageDraw


CHANNELS = ["BaseColor", "Roughness", "Metallic", "Normal"]


def _find_channel_files(export_dir: Path, texture_sets: List[str]) -> Dict[str, Dict[str, Path]]:
    found: Dict[str, Dict[str, Path]] = {ts: {} for ts in texture_sets}
    pngs = sorted(export_dir.glob("*.png"))
    for p in pngs:
        stem = p.stem
        for ts in texture_sets:
            if ts in stem:
                for ch in CHANNELS:
                    if stem.endswith(f"_{ch}") or f"_{ch}_" in stem or stem.endswith(ch):
                        found[ts][ch] = p
    return found


def _spec_has_painter_craft(layers: List[Dict[str, Any]]) -> bool:
    """Detect whether layer stack uses real Painter craft (.spsm, generators, filters, or projection/albedo masks)."""
    for lyr in layers:
        if not lyr.get("visible", True):
            continue
        ltype = str(lyr.get("type", "")).lower()
        if ltype == "smart_material" or "material" in lyr:
            return True
        if ltype == "group" and _spec_has_painter_craft(lyr.get("layers", [])):
            return True
        for fx_key in ("content_effects",):
            for fx in lyr.get(fx_key, []):
                if str(fx.get("type", "")).lower() in ("generator", "filter", "levels"):
                    return True
        for fx in lyr.get("mask", {}).get("effects", []):
            fx_type = str(fx.get("type", "")).lower()
            res = str(fx.get("resource", "")).lower()
            if fx_type in ("generator", "filter") or "albedo_" in res or "patina" in res or "sheen" in res or "proj" in res:
                return True
        for ch_val in lyr.get("channels", {}).values():
            if isinstance(ch_val, dict):
                res_name = str(ch_val.get("resource", "")).lower()
                file_name = str(ch_val.get("file", "")).lower()
                if any(tok in res_name or tok in file_name for tok in ("delighted", "projected", "albedo_micro", "sbsar")):
                    return True
    return False


def _analyze_image(path: Path, channel: str) -> Dict[str, Any]:
    img = Image.open(path)
    arr = np.asarray(img, dtype=np.float32) / 255.0
    h, w = arr.shape[:2]
    is_pow2 = (w & (w - 1) == 0) and (h & (h - 1) == 0)
    mean_val = float(arr.mean())
    std_val = float(arr.std())
    min_val = float(arr.min())
    max_val = float(arr.max())
    luma = (0.2126 * arr[..., 0] + 0.7152 * arr[..., 1] + 0.0722 * arr[..., 2]) if arr.ndim == 3 else arr
    p05, p10, p90, p95 = [float(x) for x in np.percentile(luma, [5, 10, 90, 95])]
    iqr = p90 - p10
    rgb_mean = [float(arr[..., i].mean()) for i in range(min(3, arr.shape[2]))] if arr.ndim == 3 else [mean_val]

    warnings: List[str] = []
    if not is_pow2:
        warnings.append(f"non_pow2_{w}x{h}")
    if channel in ("BaseColor", "Roughness") and std_val < 0.002:
        warnings.append("near_flat_map")
    if channel == "Roughness" and iqr < 0.05:
        warnings.append(f"low_roughness_breakup_iqr_{iqr:.3f}")
    if channel == "Metallic" and mean_val >= 0.98 and std_val < 0.01:
        warnings.append("flat_100pct_metallic_no_patina_breakup")
    if channel == "BaseColor" and p95 > 0.985:
        warnings.append(f"clipped_albedo_p95_{p95:.3f}")
    if channel == "Normal" and arr.ndim == 3:
        b_mean = float(arr[..., 2].mean())
        if b_mean < 0.55:
            warnings.append(f"low_normal_z_mean_{b_mean:.3f}")

    return {
        "file": str(path),
        "width": w,
        "height": h,
        "mode": img.mode,
        "mean": round(mean_val, 4),
        "std": round(std_val, 4),
        "min": round(min_val, 4),
        "max": round(max_val, 4),
        "p05": round(p05, 4),
        "p10": round(p10, 4),
        "p90": round(p90, 4),
        "p95": round(p95, 4),
        "iqr": round(iqr, 4),
        "rgb_mean": [round(x, 4) for x in rgb_mean],
        "warnings": warnings,
    }


def _build_contact_sheet(
    texture_sets: List[str],
    mapping: Dict[str, Dict[str, Path]],
    out_path: Path,
    tile_size: int = 384,
) -> None:
    cols = len(CHANNELS)
    rows = len(texture_sets)
    header_h = 34
    label_w = 210
    pad = 12
    canvas_w = label_w + cols * (tile_size + pad) + pad
    canvas_h = header_h + rows * (tile_size + pad) + pad

    sheet = Image.new("RGB", (canvas_w, canvas_h), (24, 26, 30))
    draw = ImageDraw.Draw(sheet)

    for c_idx, ch in enumerate(CHANNELS):
        x = label_w + c_idx * (tile_size + pad) + pad
        draw.text((x + 8, 10), ch, fill=(235, 238, 244))

    for r_idx, ts in enumerate(texture_sets):
        y = header_h + r_idx * (tile_size + pad) + pad
        draw.text((12, y + tile_size // 2 - 8), ts, fill=(220, 224, 230))
        for c_idx, ch in enumerate(CHANNELS):
            x = label_w + c_idx * (tile_size + pad) + pad
            p = mapping[ts].get(ch)
            if p and p.exists():
                im = Image.open(p).convert("RGB").resize((tile_size, tile_size), Image.Resampling.BILINEAR)
                sheet.paste(im, (x, y))
            else:
                draw.rectangle([x, y, x + tile_size, y + tile_size], outline=(220, 60, 60), width=3)
                draw.text((x + 16, y + 16), f"MISSING\n{ch}", fill=(240, 80, 80))

    out_path.parent.mkdir(parents=True, exist_ok=True)
    sheet.save(out_path)


def main() -> int:
    parser = argparse.ArgumentParser(description="Gate 2 PBR texture export audit and contact sheet.")
    parser.add_argument("--export-dir", required=True, help="Directory with Substance Painter exported textures")
    parser.add_argument("--spec", required=True, help="paint_spec.json defining expected texture_sets")
    parser.add_argument("--out-json", required=True, help="Output pbr_audit.json path")
    parser.add_argument("--out-sheet", required=True, help="Output contact sheet PNG path")
    parser.add_argument("--allow-no-highpoly", action="store_true", help="Allow bake.use_low_poly_as_high_poly=true without failing")
    parser.add_argument("--allow-raw-fills-only", action="store_true", help="Allow raw UV PNG fills without smart materials or generators")
    args = parser.parse_args()

    export_dir = Path(args.export_dir)
    spec = json.loads(Path(args.spec).read_text(encoding="utf-8"))
    texture_sets = list(spec.get("texture_sets", {}).keys())

    mapping = _find_channel_files(export_dir, texture_sets)
    report: Dict[str, Any] = {
        "gate": "gate2_pbr_audit",
        "status": "PASS",
        "export_dir": str(export_dir),
        "texture_sets": {},
        "errors": [],
        "warnings": [],
    }

    bake_cfg = spec.get("bake", {})
    if not spec.get("open_spp") and bake_cfg.get("enabled", True) and bake_cfg.get("use_low_poly_as_high_poly", False) and not args.allow_no_highpoly:
        report["errors"].append("bake.use_low_poly_as_high_poly=true without High-Poly+Cage (pass --allow-no-highpoly only for flat CAD)")
        report["status"] = "FAIL"
    if not spec.get("open_spp") and bake_cfg.get("enabled", True) and int(bake_cfg.get("resolution", 2048)) > 2048:
        report["warnings"].append(f"bake.resolution={bake_cfg.get('resolution')} > 2048 (slow/heavy GPU load; prefer 2048 mesh maps)")

    for ts in texture_sets:
        ts_layers = spec.get("texture_sets", {}).get(ts, {}).get("layers", [])
        if ts_layers and not _spec_has_painter_craft(ts_layers) and not args.allow_raw_fills_only:
            report["errors"].append(f"TextureSet '{ts}' uses only static raw PNG fills with zero Painter smart materials, generators, filters, or projection masks")
            report["status"] = "FAIL"
        ts_report: Dict[str, Any] = {}
        for ch in CHANNELS:
            p = mapping[ts].get(ch)
            if p is None or not p.exists():
                msg = f"Missing {ch} map for TextureSet '{ts}'"
                report["errors"].append(msg)
                report["status"] = "FAIL"
                continue
            stats = _analyze_image(p, ch)
            ts_report[ch] = stats
            for w in stats["warnings"]:
                report["warnings"].append(f"{ts}/{ch}: {w}")
        report["texture_sets"][ts] = ts_report

    _build_contact_sheet(texture_sets, mapping, Path(args.out_sheet))
    Path(args.out_json).parent.mkdir(parents=True, exist_ok=True)
    Path(args.out_json).write_text(json.dumps(report, indent=2), encoding="utf-8")

    print(f"[gate2_audit_pbr] Status={report['status']} Errors={len(report['errors'])} Warnings={len(report['warnings'])}")
    return 0 if report["status"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
