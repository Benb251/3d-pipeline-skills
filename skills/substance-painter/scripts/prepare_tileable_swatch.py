"""Prepare AI-generated texture swatches for seamless tileable Substance Painter input.

Steps:
1. Center-crop square and resize (LANCZOS) to `--size` (default 1024).
2. Illumination leveling via circular low-pass luminance normalization (removes vignette / directional gradient).
3. Seamless de-seaming via half-period wrap + 2D cosine cross-fade over `--seam-width` band.
4. Grayscale Height / Cavity relief extraction (`<stem>_height.png`).
5. Outputs `<stem>_albedo.png`, `<stem>_height.png`, `<stem>_tile2x2_qc.png`, and JSON seam/luma metrics.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Dict

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont


def _circular_blur_luma(luma: np.ndarray, radius: int) -> np.ndarray:
    """Apply circular/toroidal Gaussian blur so illumination estimation wraps cleanly."""
    h, w = luma.shape
    pad = max(16, min(radius * 2, h // 2))
    padded = np.pad(luma, ((pad, pad), (pad, pad)), mode="wrap")
    im = Image.fromarray(np.clip(padded * 255.0, 0, 255).astype(np.uint8), mode="L")
    blurred = im.filter(ImageFilter.GaussianBlur(radius=float(radius)))
    arr = np.asarray(blurred, dtype=np.float32) / 255.0
    return arr[pad : pad + h, pad : pad + w]


def _measure_seam_rms(arr: np.ndarray) -> float:
    left_right = float(np.sqrt(np.mean((arr[:, 0, :] - arr[:, -1, :]) ** 2)))
    top_bot = float(np.sqrt(np.mean((arr[0, :, :] - arr[-1, :, :]) ** 2)))
    return 0.5 * (left_right + top_bot)


def _mincut_seam_vertical(left_strip: np.ndarray, right_strip: np.ndarray) -> np.ndarray:
    """Find minimum-error seam path through vertical overlap strip (H, B, C) via DP."""
    err = np.sum((left_strip - right_strip) ** 2, axis=2)
    h, b = err.shape
    dp = err.copy()
    back = np.zeros((h, b), dtype=np.int32)
    for y in range(1, h):
        prev = dp[y - 1]
        for x in range(b):
            x0 = max(0, x - 1)
            x1 = min(b, x + 2)
            rel = int(np.argmin(prev[x0:x1]))
            best_x = x0 + rel
            dp[y, x] += prev[best_x]
            back[y, x] = best_x
    path = np.zeros(h, dtype=np.int32)
    path[-1] = int(np.argmin(dp[-1]))
    for y in range(h - 2, -1, -1):
        path[y] = back[y + 1, path[y + 1]]
    return path


def _tile_cut_1d(arr: np.ndarray, overlap_frac: float, feather_px: float = 4.0) -> np.ndarray:
    """Make array seamlessly periodic along axis=1 using DP min-error boundary cut."""
    h, w, _ = arr.shape
    b = max(16, int(w * overlap_frac))
    out_w = w - b
    left = arr[:, :b, :]
    right = arr[:, -b:, :]
    path = _mincut_seam_vertical(right, left)  # transition from right tail back to left head

    xx = np.arange(b, dtype=np.float32)[None, :]
    mask_l = np.clip((xx - path[:, None] + feather_px * 0.5) / max(1.0, feather_px), 0.0, 1.0)[..., None]
    seam_strip = right * (1.0 - mask_l) + left * mask_l

    tiled = np.concatenate([seam_strip, arr[:, b : w - b, :]], axis=1)
    # Resize smoothly back to exact original W so aspect ratio stays 1:1
    im_tmp = Image.fromarray(np.clip(tiled * 255.0, 0, 255).astype(np.uint8), mode="RGB")
    im_out = im_tmp.resize((w, h), Image.Resampling.LANCZOS)
    return np.asarray(im_out, dtype=np.float32) / 255.0


def _deseam_cosine(arr: np.ndarray, seam_width_frac: float) -> np.ndarray:
    """Eliminate edge wrap discontinuities using 2D DP min-error boundary cuts (zero ghosting)."""
    if seam_width_frac <= 0.0:
        return arr
    ov = max(0.05, min(0.22, float(seam_width_frac)))
    pass_x = _tile_cut_1d(arr, ov, feather_px=5.0)
    pass_xy = np.transpose(_tile_cut_1d(np.transpose(pass_x, (1, 0, 2)), ov, feather_px=5.0), (1, 0, 2))
    return pass_xy


def process_swatch(
    in_path: Path,
    out_dir: Path,
    stem: str,
    size: int = 1024,
    level_strength: float = 0.75,
    seam_width: float = 0.04,
    height_blur: float = 1.5,
    height_contrast: float = 1.35,
    invert_height: bool = False,
) -> Dict[str, object]:
    im = Image.open(in_path).convert("RGB")
    w0, h0 = im.size
    side = min(w0, h0)
    left = (w0 - side) // 2
    top = (h0 - side) // 2
    im_sq = im.crop((left, top, left + side, top + side)).resize((size, size), Image.Resampling.LANCZOS)

    arr = np.asarray(im_sq, dtype=np.float32) / 255.0
    luma_orig = 0.2126 * arr[..., 0] + 0.7152 * arr[..., 1] + 0.0722 * arr[..., 2]
    mean_luma = max(float(luma_orig.mean()), 1e-4)

    # 1. Illumination leveling
    low_freq = np.clip(_circular_blur_luma(luma_orig, max(16, size // 8)), 0.08, 1.0)
    scale_map = (mean_luma / low_freq) ** float(level_strength)
    scale_map = np.clip(scale_map, 0.65, 1.45)[..., None]
    leveled = np.clip(arr * scale_map, 0.0, 1.0)

    seam_before = _measure_seam_rms(leveled)

    # 2. Seamless wrap cross-fade
    tiled_arr = np.clip(_deseam_cosine(leveled, seam_width), 0.0, 1.0)
    seam_after = _measure_seam_rms(tiled_arr)

    # 3. Extract tileable grayscale Height map
    luma_tile = 0.2126 * tiled_arr[..., 0] + 0.7152 * tiled_arr[..., 1] + 0.0722 * tiled_arr[..., 2]
    luma_img = Image.fromarray(np.clip(luma_tile * 255.0, 0, 255).astype(np.uint8), mode="L")
    if height_blur > 0.0:
        pad = max(8, int(height_blur * 4))
        padded = np.pad(luma_tile, ((pad, pad), (pad, pad)), mode="wrap")
        p_img = Image.fromarray(np.clip(padded * 255.0, 0, 255).astype(np.uint8), mode="L")
        p_blur = p_img.filter(ImageFilter.GaussianBlur(radius=float(height_blur)))
        h_arr = (np.asarray(p_blur, dtype=np.float32) / 255.0)[pad : pad + size, pad : pad + size]
    else:
        h_arr = np.asarray(luma_img, dtype=np.float32) / 255.0

    # Combine broad relief with micro-relief around 0.5 midpoint
    h_base = _circular_blur_luma(h_arr, max(12, size // 16))
    h_detail = h_arr - h_base
    h_comb = 0.5 + (h_arr - float(h_arr.mean())) * 0.55 * float(height_contrast) + h_detail * 0.85 * float(height_contrast)
    if invert_height:
        h_comb = 1.0 - h_comb
    h_comb = np.clip(h_comb, 0.05, 0.95)

    out_dir.mkdir(parents=True, exist_ok=True)
    albedo_path = out_dir / f"{stem}_albedo.png"
    height_path = out_dir / f"{stem}_height.png"
    qc_path = out_dir / f"{stem}_tile2x2_qc.png"

    albedo_im = Image.fromarray(np.clip(tiled_arr * 255.0, 0, 255).astype(np.uint8), mode="RGB")
    height_im = Image.fromarray(np.clip(h_comb * 255.0, 0, 255).astype(np.uint8), mode="L")
    albedo_im.save(albedo_path)
    height_im.save(height_path)

    # 2x2 visual tile QC sheet
    half = size // 2
    tile_half = albedo_im.resize((half, half), Image.Resampling.LANCZOS)
    qc = Image.new("RGB", (size, size + 36), (18, 22, 28))
    qc.paste(tile_half, (0, 36))
    qc.paste(tile_half, (half, 36))
    qc.paste(tile_half, (0, 36 + half))
    qc.paste(tile_half, (half, 36 + half))
    draw = ImageDraw.Draw(qc)
    font = ImageFont.load_default()
    draw.text(
        (10, 10),
        f"{stem} 2x2 QC | seam_rms: {seam_before:.4f} -> {seam_after:.4f} | luma_std: {float(luma_tile.std()):.4f}",
        fill=(235, 240, 248),
        font=font,
    )
    qc.save(qc_path)

    return {
        "stem": stem,
        "albedo": str(albedo_path).replace("\\", "/"),
        "height": str(height_path).replace("\\", "/"),
        "qc": str(qc_path).replace("\\", "/"),
        "size": size,
        "seam_rms_before": round(seam_before, 5),
        "seam_rms_after": round(seam_after, 5),
        "mean_rgb": [round(float(tiled_arr[..., i].mean()), 4) for i in range(3)],
        "luma_std": round(float(luma_tile.std()), 4),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Make AI texture swatch seamlessly tileable and extract Height.")
    parser.add_argument("--in", dest="in_path", required=True, help="Raw swatch image path")
    parser.add_argument("--out-dir", required=True, help="Output directory")
    parser.add_argument("--stem", required=True, help="Output stem name")
    parser.add_argument("--size", type=int, default=1024)
    parser.add_argument("--level-strength", type=float, default=0.75)
    parser.add_argument("--seam-width", type=float, default=0.04)
    parser.add_argument("--height-blur", type=float, default=1.5)
    parser.add_argument("--height-contrast", type=float, default=1.35)
    parser.add_argument("--invert-height", action="store_true")
    args = parser.parse_args()

    stats = process_swatch(
        in_path=Path(args.in_path),
        out_dir=Path(args.out_dir),
        stem=args.stem,
        size=args.size,
        level_strength=args.level_strength,
        seam_width=args.seam_width,
        height_blur=args.height_blur,
        height_contrast=args.height_contrast,
        invert_height=args.invert_height,
    )
    print(json.dumps(stats, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
