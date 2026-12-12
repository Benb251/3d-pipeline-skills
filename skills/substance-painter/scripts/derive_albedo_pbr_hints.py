"""
Derive Albedo-Driven PBR Hints (Patina Matte Mask, Brush Sheen Mask, Micro-Height)
from a ColorID-projected 2K Albedo texture (`projected_albedo_2k.png`) + Painter ID map.

Ensures hand-painted brushstrokes, painted rim highlights, and oxidized patina
patches drive matching Roughness, Metallic, and micro-Height breakup cleanly
isolated per ColorID material zone.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import List, Tuple

import cv2
import numpy as np
from PIL import Image


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Derive Albedo-driven PBR hint maps per ColorID zone.")
    parser.add_argument("--albedo", required=True, help="2K projected albedo PNG")
    parser.add_argument("--id-map", required=True, help="Baked 2K Painter ColorID PNG")
    parser.add_argument("--color-classes-json", required=True, help="JSON list of {name, id_srgb, hint_srgb}")
    parser.add_argument("--out-patina", required=True, help="Output 2K patina/grime matte mask PNG (L)")
    parser.add_argument("--out-sheen", required=True, help="Output 2K brushstroke highlight sheen mask PNG (L)")
    parser.add_argument("--out-height", required=True, help="Output 2K band-passed micro-height PNG (L)")
    parser.add_argument("--out-report", required=True, help="Output JSON summary")
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    alb_bgr = cv2.imread(str(Path(args.albedo).resolve()), cv2.IMREAD_COLOR)
    id_bgr = cv2.imread(str(Path(args.id_map).resolve()), cv2.IMREAD_COLOR)
    if alb_bgr is None or id_bgr is None:
        raise FileNotFoundError("Could not read albedo or id-map PNG.")

    alb = cv2.cvtColor(alb_bgr, cv2.COLOR_BGR2RGB).astype(np.float32) / 255.0
    id_rgb = cv2.cvtColor(id_bgr, cv2.COLOR_BGR2RGB).astype(np.float32) / 255.0
    h, w = alb.shape[:2]

    raw_cc = json.loads(Path(args.color_classes_json).read_text(encoding="utf-8"))
    pal = np.array([c["id_srgb"] for c in raw_cc], dtype=np.float32)
    diff_id = id_rgb[..., None, :] - pal[None, None, :, :]
    cls_map = np.argmin(np.sum(diff_id * diff_id, axis=-1), axis=-1)

    luma = 0.2126 * alb[..., 0] + 0.7152 * alb[..., 1] + 0.0722 * alb[..., 2]
    # Per-class isolation: mask out UV background where ID map is near pure black
    id_mag = np.linalg.norm(id_rgb, axis=-1)
    fg = id_mag > 0.08

    # Local high-pass & low-pass luma per-class (prevents cross-island border ringing)
    patina_mask = np.zeros((h, w), dtype=np.float32)
    sheen_mask = np.zeros((h, w), dtype=np.float32)
    micro_h = np.full((h, w), 0.5, dtype=np.float32)

    class_stats = {}
    for c_idx, c_entry in enumerate(raw_cc):
        cname = c_entry["name"]
        cmask = fg & (cls_map == c_idx)
        if not cmask.any():
            continue

        # Masked Gaussian mean within this ColorID class
        cf = cmask.astype(np.float32)
        den_broad = np.maximum(cv2.GaussianBlur(cf, (0, 0), sigmaX=22.0), 1e-4)
        mean_broad = cv2.GaussianBlur(luma * cf, (0, 0), sigmaX=22.0) / den_broad

        den_fine = np.maximum(cv2.GaussianBlur(cf, (0, 0), sigmaX=2.2), 1e-4)
        mean_fine = cv2.GaussianBlur(luma * cf, (0, 0), sigmaX=2.2) / den_fine

        local_delta = luma - mean_broad
        # 1. Brush-stroke highlight sheen: warm painted bright strokes relative to neighborhood
        sheen_raw = np.clip((local_delta - 0.025) / 0.14, 0.0, 1.0)
        sheen_mask[cmask] = sheen_raw[cmask]

        # 2. Patina / oxidation / painted grime matte mask:
        #    either dark painted grime strokes OR greenish/verdigris hue shift (G > R*0.95) on metals
        dark_grime = np.clip((-local_delta - 0.030) / 0.14, 0.0, 1.0)
        if cname in ("copper", "brass", "iron"):
            green_ox = np.clip(((alb[..., 1] - alb[..., 0] * 0.88) - 0.01) / 0.12, 0.0, 1.0)
            pat_val = np.maximum(dark_grime, green_ox)
        else:
            pat_val = dark_grime * 0.75
        patina_mask[cmask] = pat_val[cmask]

        # 3. ColorID-isolated micro-height around 0.5 mid-level (fine brush/gouge relief)
        band = np.clip(0.5 + (mean_fine - mean_broad) * 1.45, 0.12, 0.88)
        micro_h[cmask] = band[cmask]

        class_stats[cname] = {
            "texels": int(cmask.sum()),
            "patina_mean": round(float(patina_mask[cmask].mean()), 4),
            "sheen_mean": round(float(sheen_mask[cmask].mean()), 4),
        }

    # Soften masks gently across borders so Painter channels blend smoothly without pixel aliasing
    patina_u8 = (np.clip(cv2.GaussianBlur(patina_mask, (0, 0), sigmaX=1.2), 0.0, 1.0) * 255.0 + 0.5).astype(np.uint8)
    sheen_u8 = (np.clip(cv2.GaussianBlur(sheen_mask, (0, 0), sigmaX=1.2), 0.0, 1.0) * 255.0 + 0.5).astype(np.uint8)
    height_u8 = (np.clip(micro_h, 0.0, 1.0) * 255.0 + 0.5).astype(np.uint8)

    for out_p in (Path(args.out_patina), Path(args.out_sheen), Path(args.out_height), Path(args.out_report)):
        out_p.parent.mkdir(parents=True, exist_ok=True)

    Image.fromarray(patina_u8, mode="L").save(args.out_patina)
    Image.fromarray(sheen_u8, mode="L").save(args.out_sheen)
    Image.fromarray(height_u8, mode="L").save(args.out_height)
    Path(args.out_report).write_text(json.dumps({"classes": class_stats}, indent=2), encoding="utf-8")
    print(f"[derive_albedo_pbr_hints] Saved patina/sheen/height maps for {len(class_stats)} ColorID classes")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
