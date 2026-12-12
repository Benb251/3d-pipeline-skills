"""
ColorID-Isolated Albedo Delighter for Stylized Hand-Painted Assets.

Reduces baked directional shadows and high-contrast illumination from 2D painted
projections without erasing painterly brushstrokes or edge trim accents:
1. Compensates baked ambient occlusion inside crevices (divides softly by AO curve).
2. Lifts crushed dark tails and compresses hot highlights toward each ColorID
   material's natural midtone range while keeping chroma/hue ratio intact.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import cv2
import numpy as np
from PIL import Image


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Delight baked shadows/highlights in projected 2K albedo.")
    parser.add_argument("--albedo", required=True, help="Input projected_albedo_2k.png")
    parser.add_argument("--id-map", required=True, help="Baked ColorID PNG")
    parser.add_argument("--ao-map", default=None, help="Optional baked AO PNG for crevice delighting")
    parser.add_argument("--color-classes-json", required=True, help="JSON list of {name, id_srgb, hint_srgb}")
    parser.add_argument("--out-albedo", required=True, help="Output delighted_albedo_2k.png")
    parser.add_argument("--shadow-lift", type=float, default=0.45, help="Shadow lift strength (0..1)")
    parser.add_argument("--ao-unbake", type=float, default=0.35, help="Fraction of baked AO to neutralize (0..0.7)")
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    alb_bgr = cv2.imread(str(Path(args.albedo).resolve()), cv2.IMREAD_COLOR)
    id_bgr = cv2.imread(str(Path(args.id_map).resolve()), cv2.IMREAD_COLOR)
    if alb_bgr is None or id_bgr is None:
        raise FileNotFoundError("Missing albedo or id_map.")

    alb = cv2.cvtColor(alb_bgr, cv2.COLOR_BGR2RGB).astype(np.float32) / 255.0
    id_rgb = cv2.cvtColor(id_bgr, cv2.COLOR_BGR2RGB).astype(np.float32) / 255.0
    h, w = alb.shape[:2]

    raw_cc = json.loads(Path(args.color_classes_json).read_text(encoding="utf-8"))
    pal = np.array([c["id_srgb"] for c in raw_cc], dtype=np.float32)
    diff = id_rgb[..., None, :] - pal[None, None, :, :]
    cls_map = np.argmin(np.sum(diff * diff, axis=-1), axis=-1)
    fg = np.linalg.norm(id_rgb, axis=-1) > 0.08

    luma = 0.2126 * alb[..., 0] + 0.7152 * alb[..., 1] + 0.0722 * alb[..., 2]
    target_luma = luma.copy()

    # 1. Remove part of baked AO from crevices before Painter/Cycles add real AO
    if args.ao_map and Path(args.ao_map).is_file():
        ao_u8 = cv2.imread(str(Path(args.ao_map).resolve()), cv2.IMREAD_GRAYSCALE)
        ao = cv2.resize(ao_u8, (w, h), interpolation=cv2.INTER_LINEAR).astype(np.float32) / 255.0
        ao_denom = np.clip((1.0 - args.ao_unbake) + args.ao_unbake * ao, 0.55, 1.0)
        target_luma = np.where(fg, target_luma / ao_denom, target_luma)

    # 2. ColorID-isolated tone flattening: lift dark shadows toward class median & cap bright extremes
    for c_idx, c_entry in enumerate(raw_cc):
        cmask = fg & (cls_map == c_idx)
        if not cmask.any():
            continue
        vals = target_luma[cmask]
        med = float(np.median(vals))
        # Blend low-frequency illumination variation mildly toward class median while keeping high-frequency brush detail
        cf = cmask.astype(np.float32)
        den = np.maximum(cv2.GaussianBlur(cf, (0, 0), sigmaX=48.0), 1e-4)
        broad = cv2.GaussianBlur(target_luma * cf, (0, 0), sigmaX=48.0) / den
        detail = target_luma - broad

        # Flatten broad illumination swing across front/back/underside by 42% toward class median
        leveled_broad = broad + float(args.shadow_lift) * (med - broad)
        # Additional soft toe lift for remaining deep shadows below 0.75 * med
        toe = np.clip(0.75 * med - leveled_broad, 0.0, 0.35) * 0.55
        cand = np.clip(leveled_broad + toe + detail, 0.04, 0.92)
        target_luma[cmask] = cand[cmask]

    scale = np.clip(target_luma / np.maximum(luma, 1e-4), 0.65, 2.2)
    delighted = np.clip(alb * scale[..., None], 0.0, 1.0)

    out_p = Path(args.out_albedo).resolve()
    out_p.parent.mkdir(parents=True, exist_ok=True)
    out_u8 = (delighted * 255.0 + 0.5).astype(np.uint8)
    Image.fromarray(out_u8, mode="RGB").save(out_p)
    print(f"[delight_projected_albedo] Saved delighted 2K albedo -> {out_p} (mean {float(luma[fg].mean()):.3f} -> {float(target_luma[fg].mean()):.3f})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
