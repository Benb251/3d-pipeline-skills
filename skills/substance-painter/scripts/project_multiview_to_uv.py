"""
Concept-Driven Multi-View Back-Projection to 2K UV Atlas.

Takes calibrated Blender camera/depth/geometry maps (`render_proj_views.py`) +
hand-painted 2x2 side grid and 2x1 top grid plates, auto-registers silhouettes,
back-projects visibility-tested colors onto the 2K UV atlas, performs
ColorID-isolated inpainting for hidden crevices, and applies infinite UV padding.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any, Dict, List, Tuple

import cv2
import numpy as np
from PIL import Image, ImageDraw


COLOR_ID_CLASSES: List[Tuple[str, Tuple[float, float, float], Tuple[float, float, float]]] = [
    ("wood", (0.98, 0.63, 0.25), (0.71, 0.33, 0.09)),
    ("leather", (0.92, 0.31, 0.75), (0.43, 0.23, 0.11)),
    ("cord", (0.99, 0.95, 0.31), (0.72, 0.57, 0.28)),
    ("iron", (0.31, 0.70, 0.99), (0.41, 0.45, 0.51)),
    ("horn", (0.38, 0.95, 0.53), (0.78, 0.68, 0.53)),
]


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Back-project multi-view painted plates onto 2K UV atlas.")
    parser.add_argument("--proj-dir", required=True, help="Directory with proj_cameras.json and uv_*.png")
    parser.add_argument("--painted-grid", required=True, help="2x2 painted side plate")
    parser.add_argument("--painted-top", required=True, help="2x1 painted top plate")
    parser.add_argument("--id-map", required=True, help="Baked 2K Painter ColorID PNG")
    parser.add_argument("--out-albedo", required=True, help="Output 2K projected albedo PNG")
    parser.add_argument("--out-conf", required=True, help="Output 2K projection confidence PNG")
    parser.add_argument("--out-qc", required=True, help="Output silhouette alignment QC grid PNG")
    parser.add_argument("--out-report", required=True, help="Output JSON metrics report")
    parser.add_argument("--color-classes-json", default=None, help="Optional JSON list of {name, id_srgb, hint_srgb}")
    return parser.parse_args()


def _split_grid(path: Path, cols: int, rows: int, target_res: int) -> List[np.ndarray]:
    img = cv2.imread(str(path), cv2.IMREAD_COLOR)
    if img is None:
        raise FileNotFoundError(f"Could not read painted plate: {path}")
    img = cv2.cvtColor(img, cv2.COLOR_BGR2RGB)
    h, w = img.shape[:2]
    tw = w // cols
    th = h // rows
    tiles: List[np.ndarray] = []
    for r in range(rows):
        for c in range(cols):
            crop = img[r * th : (r + 1) * th, c * tw : (c + 1) * tw]
            ch, cw = crop.shape[:2]
            if ch != cw:
                side = max(ch, cw)
                bg = np.median(crop[:8, :8].reshape(-1, 3), axis=0).astype(np.uint8)
                sq = np.tile(bg[None, None, :], (side, side, 1))
                y0 = (side - ch) // 2
                x0 = (side - cw) // 2
                sq[y0 : y0 + ch, x0 : x0 + cw] = crop
                crop = sq
            if crop.shape[0] != target_res or crop.shape[1] != target_res:
                crop = cv2.resize(crop, (target_res, target_res), interpolation=cv2.INTER_AREA)
            tiles.append(crop)
    return tiles


def _bbox_of_mask(mask_bool: np.ndarray) -> Tuple[int, int, int, int]:
    ys, xs = np.where(mask_bool)
    if len(xs) == 0:
        return (0, 0, 1, 1)
    x0, x1 = int(xs.min()), int(xs.max()) + 1
    y0, y1 = int(ys.min()), int(ys.max()) + 1
    return (x0, y0, x1 - x0, y1 - y0)


def _extract_painted_fg_mask(rgb: np.ndarray) -> Tuple[np.ndarray, np.ndarray]:
    h, w = rgb.shape[:2]
    pad = max(8, min(h, w) // 48)
    corners = np.concatenate([
        rgb[:pad, :pad].reshape(-1, 3),
        rgb[:pad, -pad:].reshape(-1, 3),
        rgb[-pad:, :pad].reshape(-1, 3),
        rgb[-pad:, -pad:].reshape(-1, 3),
    ], axis=0)
    bg_rgb = np.median(corners, axis=0).astype(np.float32)
    dist = np.linalg.norm(rgb.astype(np.float32) - bg_rgb[None, None, :], axis=-1)
    raw = (dist > 18.0).astype(np.uint8) * 255
    k7 = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (7, 7))
    k5 = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (5, 5))
    closed = cv2.morphologyEx(raw, cv2.MORPH_CLOSE, k7)
    contours, _ = cv2.findContours(closed, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    filled = np.zeros_like(closed)
    if contours:
        areas = [cv2.contourArea(c) for c in contours]
        max_a = max(areas)
        keep = [c for c, a in zip(contours, areas) if a >= max_a * 0.15]
        cv2.drawContours(filled, keep, -1, 255, thickness=cv2.FILLED)
    opened = cv2.morphologyEx(filled, cv2.MORPH_OPEN, k5)
    return (opened > 127), bg_rgb.astype(np.uint8)


def _align_view(painted_rgb: np.ndarray, ref_mask: np.ndarray) -> Tuple[np.ndarray, Dict[str, Any]]:
    fg_mask, bg_rgb = _extract_painted_fg_mask(painted_rgb)
    inter_b = int(np.logical_and(fg_mask, ref_mask).sum())
    union_b = int(np.logical_or(fg_mask, ref_mask).sum())
    iou_before = inter_b / max(1, union_b)

    rx, ry, rw, rh = _bbox_of_mask(ref_mask)
    fx, fy, fw, fh = _bbox_of_mask(fg_mask)
    rcx, rcy = rx + rw * 0.5, ry + rh * 0.5
    fcx, fcy = fx + fw * 0.5, fy + fh * 0.5
    scale = 0.5 * (rw / max(1.0, float(fw)) + rh / max(1.0, float(fh)))
    dx, dy = rcx - fcx, rcy - fcy

    aligned = painted_rgb
    iou_after = iou_before
    applied = False
    if 0.72 <= scale <= 1.38 and (abs(scale - 1.0) > 0.005 or abs(dx) > 1.0 or abs(dy) > 1.0):
        tx = rcx - scale * fcx
        ty = rcy - scale * fcy
        m_aff = np.array([[scale, 0.0, tx], [0.0, scale, ty]], dtype=np.float32)
        h, w = painted_rgb.shape[:2]
        cand_rgb = cv2.warpAffine(
            painted_rgb,
            m_aff,
            (w, h),
            flags=cv2.INTER_LINEAR,
            borderMode=cv2.BORDER_CONSTANT,
            borderValue=tuple(int(x) for x in bg_rgb),
        )
        cand_mask = cv2.warpAffine(
            fg_mask.astype(np.uint8) * 255,
            m_aff,
            (w, h),
            flags=cv2.INTER_NEAREST,
            borderMode=cv2.BORDER_CONSTANT,
            borderValue=0,
        ) > 127
        inter_a = int(np.logical_and(cand_mask, ref_mask).sum())
        union_a = int(np.logical_or(cand_mask, ref_mask).sum())
        cand_iou = inter_a / max(1, union_a)
        if cand_iou >= iou_before:
            aligned = cand_rgb
            iou_after = cand_iou
            applied = True

    return aligned, {
        "iou_before": round(iou_before, 4),
        "iou_after": round(iou_after, 4),
        "scale": round(float(scale), 4),
        "dx": round(float(dx), 2),
        "dy": round(float(dy), 2),
        "warp_applied": applied,
    }


def _harmonic_diffuse_class(
    albedo_uv: np.ndarray,
    c_valid: np.ndarray,
    c_known: np.ndarray,
    fallback_rgb: np.ndarray,
) -> np.ndarray:
    """Fill occluded holes of one ColorID class via nearest-known init + multi-scale harmonic diffusion."""
    if not c_known.any():
        out = albedo_uv.copy()
        out[c_valid & (~c_known)] = np.array(fallback_rgb, dtype=np.float32)
        return out
    work = _dilate_outside_mask(albedo_uv.astype(np.float32), c_known)
    for sigma, iters in ((24.0, 3), (12.0, 4), (5.0, 4)):
        for _ in range(iters):
            blurred = cv2.GaussianBlur(work, (0, 0), sigmaX=sigma, borderType=cv2.BORDER_REPLICATE)
            work = np.where(c_known[..., None], albedo_uv, blurred)
    return work


def _dilate_outside_mask(img_u8: np.ndarray, valid_mask: np.ndarray) -> np.ndarray:
    if valid_mask.all():
        return img_u8
    inv = (~valid_mask).astype(np.uint8)
    _, labels = cv2.distanceTransformWithLabels(inv, cv2.DIST_L2, 5, labelType=cv2.DIST_LABEL_PIXEL)
    vy, vx = np.where(valid_mask)
    # OpenCV labels are 1-based indices into zero pixels in raster scan order
    # Nearest valid pixel lookup via flat index mapping from labels==0 positions
    coords = np.argwhere(valid_mask)
    h, w = valid_mask.shape
    label_to_yx = np.zeros((int(labels.max()) + 1, 2), dtype=np.int32)
    valid_labels = labels[vy, vx]
    label_to_yx[valid_labels, 0] = vy
    label_to_yx[valid_labels, 1] = vx
    nearest_yx = label_to_yx[labels]
    return img_u8[nearest_yx[..., 0], nearest_yx[..., 1]]


def main() -> int:
    args = parse_args()
    proj_dir = Path(args.proj_dir).resolve()
    meta = json.loads((proj_dir / "proj_cameras.json").read_text(encoding="utf-8"))
    res = int(meta["res"])
    uv_res = int(meta["uv_res"])
    bbox_min = np.array(meta["bbox_min"], dtype=np.float32)
    bbox_span = np.array(meta["bbox_max"], dtype=np.float32) - bbox_min
    d_near = float(meta["d_near"])
    d_far = float(meta["d_far"])

    side_tiles = _split_grid(Path(args.painted_grid), 2, 2, res)
    top_tiles = _split_grid(Path(args.painted_top), 2, 1, res)
    painted_tiles = side_tiles + top_tiles
    if len(painted_tiles) != len(meta["views"]):
        raise RuntimeError(f"Expected {len(meta['views'])} tiles, got {len(painted_tiles)}")

    # Load 2K UV geometry maps
    valid_raw = cv2.imread(str(proj_dir / "uv_valid_mask.png"), cv2.IMREAD_GRAYSCALE)
    pos_raw = cv2.imread(str(proj_dir / "uv_world_pos.png"), cv2.IMREAD_UNCHANGED)
    nrm_raw = cv2.imread(str(proj_dir / "uv_world_nrm.png"), cv2.IMREAD_UNCHANGED)
    id_raw = cv2.imread(str(args.id_map), cv2.IMREAD_COLOR)
    if valid_raw is None or pos_raw is None or nrm_raw is None or id_raw is None:
        raise RuntimeError("Missing UV geometry or ColorID map files")

    valid_uv = valid_raw > 127
    pos_u = cv2.cvtColor(pos_raw, cv2.COLOR_BGR2RGB).astype(np.float32) / 65535.0
    nrm_u = cv2.cvtColor(nrm_raw, cv2.COLOR_BGR2RGB).astype(np.float32) / 65535.0
    id_rgb = cv2.cvtColor(id_raw, cv2.COLOR_BGR2RGB).astype(np.float32) / 255.0

    vy, vx = np.where(valid_uv)
    p_v = bbox_min[None, :] + pos_u[vy, vx] * bbox_span[None, :]
    n_v = nrm_u[vy, vx] * 2.0 - 1.0
    n_norm = np.linalg.norm(n_v, axis=1, keepdims=True)
    n_v = n_v / np.maximum(n_norm, 1e-6)
    p4 = np.concatenate([p_v.astype(np.float64), np.ones((len(p_v), 1), dtype=np.float64)], axis=1)

    num_rgb = np.zeros((len(p_v), 3), dtype=np.float32)
    den_w = np.zeros((len(p_v),), dtype=np.float32)

    color_classes = COLOR_ID_CLASSES
    custom_classes = bool(args.color_classes_json)
    if args.color_classes_json:
        raw_cc = json.loads(Path(args.color_classes_json).read_text(encoding="utf-8"))
        color_classes = [(c["name"], tuple(c["id_srgb"]), tuple(c["hint_srgb"])) for c in raw_cc]

    pal = np.array([c[1] for c in color_classes], dtype=np.float32)
    diff_id = id_rgb[..., None, :] - pal[None, None, :, :]
    cls_map = np.argmin(np.sum(diff_id * diff_id, axis=-1), axis=-1)
    cls_v = cls_map[vy, vx]
    zone_pal = np.array([c[2] for c in color_classes], dtype=np.float32)

    view_reports: List[Dict[str, Any]] = []
    qc_tiles: List[Image.Image] = []
    k_erode = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (7, 7))
    k3_grad = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (3, 3))

    for idx, vinfo in enumerate(meta["views"]):
        vname = vinfo["name"]
        ref_mask_u8 = cv2.imread(vinfo["mask_file"], cv2.IMREAD_GRAYSCALE)
        depth_u16 = cv2.imread(vinfo["depth_file"], cv2.IMREAD_UNCHANGED)
        guide_bgr = cv2.imread(vinfo["guide_file"], cv2.IMREAD_COLOR)
        if ref_mask_u8 is None or depth_u16 is None or guide_bgr is None:
            raise RuntimeError(f"Missing depth, guide, or mask for view {vname}")
        ref_mask = ref_mask_u8 > 127
        guide_rgb = cv2.cvtColor(guide_bgr, cv2.COLOR_BGR2RGB).astype(np.float32) / 255.0

        aligned_rgb, align_stats = _align_view(painted_tiles[idx], ref_mask)

        # Draw green Blender reference silhouette contour onto aligned painted tile for QC
        qc_arr = aligned_rgb.copy()
        contours, _ = cv2.findContours(ref_mask_u8, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        cv2.drawContours(qc_arr, contours, -1, (40, 245, 90), 2)
        qc_im = Image.fromarray(qc_arr)
        d_qc = ImageDraw.Draw(qc_im)
        d_qc.rectangle([0, 0, res, 24], fill=(16, 20, 26))
        d_qc.text((8, 5), f"{vname} | IoU {align_stats['iou_before']:.2f}->{align_stats['iou_after']:.2f} s={align_stats['scale']:.2f}", fill=(230, 238, 245))
        qc_tiles.append(qc_im)

        # Project valid UV world positions into this camera
        w2c = np.array(vinfo["world_to_cam"], dtype=np.float64)
        c2ndc = np.array(vinfo["cam_to_ndc"], dtype=np.float64)
        m_proj = c2ndc @ w2c
        clip = p4 @ m_proj.T
        w_clip = clip[:, 3]
        ok_w = w_clip > 1e-6
        ndc_x = np.zeros(len(p_v), dtype=np.float32)
        ndc_y = np.zeros(len(p_v), dtype=np.float32)
        ndc_x[ok_w] = (clip[ok_w, 0] / w_clip[ok_w]).astype(np.float32)
        ndc_y[ok_w] = (clip[ok_w, 1] / w_clip[ok_w]).astype(np.float32)

        map_x = ((ndc_x * 0.5 + 0.5) * res - 0.5).astype(np.float32)
        map_y = ((0.5 - ndc_y * 0.5) * res - 0.5).astype(np.float32)
        in_bounds = ok_w & (map_x >= 1.0) & (map_x <= res - 2.0) & (map_y >= 1.0) & (map_y <= res - 2.0)

        map_x_2d = np.full((uv_res, uv_res), -10.0, dtype=np.float32)
        map_y_2d = np.full((uv_res, uv_res), -10.0, dtype=np.float32)
        map_x_2d[vy, vx] = map_x
        map_y_2d[vy, vx] = map_y

        eroded_mask = cv2.erode((ref_mask_u8 > 127).astype(np.uint8) * 255, k_erode, iterations=1).astype(np.float32) / 255.0
        sampled_mask = cv2.remap(eroded_mask, map_x_2d, map_y_2d, cv2.INTER_LINEAR, borderMode=cv2.BORDER_CONSTANT, borderValue=0.0)[vy, vx]

        depth_world = (d_near + (depth_u16.astype(np.float32) / 65535.0) * (d_far - d_near)).astype(np.float32)
        depth_grad = cv2.morphologyEx(depth_world, cv2.MORPH_GRADIENT, k3_grad)
        occ_edge = (depth_grad > 0.008) | (~ref_mask)
        dist_occ = cv2.distanceTransform((~occ_edge).astype(np.uint8), cv2.DIST_L2, 5)

        sampled_depth = cv2.remap(depth_world, map_x_2d, map_y_2d, cv2.INTER_LINEAR, borderMode=cv2.BORDER_CONSTANT, borderValue=d_far)[vy, vx]
        sampled_dist_occ = cv2.remap(dist_occ, map_x_2d, map_y_2d, cv2.INTER_LINEAR, borderMode=cv2.BORDER_CONSTANT, borderValue=0.0)[vy, vx]

        cpos = np.array(vinfo["cam_pos"], dtype=np.float32)
        vec_to_cam = cpos[None, :] - p_v
        dist_tex = np.linalg.norm(vec_to_cam, axis=1)
        dir_to_cam = vec_to_cam / np.maximum(dist_tex[:, None], 1e-6)
        cos_theta = np.sum(n_v * dir_to_cam, axis=1)

        if custom_classes:
            # Depth + occ_feather handle self-occlusion cleanly across arbitrary multi-metal palettes
            same_material = np.ones(len(p_v), dtype=bool)
        else:
            sampled_guide = cv2.remap(guide_rgb, map_x_2d, map_y_2d, cv2.INTER_NEAREST, borderMode=cv2.BORDER_CONSTANT, borderValue=(0.0, 0.0, 0.0))[vy, vx]
            # Clean metal vs warm-dielectric guard (immune to warm wood/leather hue overlap in shadow)
            is_iron_guide = (sampled_guide[:, 2] >= sampled_guide[:, 0] - 0.02) & (sampled_guide[:, 2] > 0.14)
            same_material = (is_iron_guide == (cls_v == 3))

        visible = in_bounds & (sampled_mask > 0.85) & (dist_tex <= sampled_depth + 0.0028) & (cos_theta > 0.15) & same_material
        occ_feather = np.clip((sampled_dist_occ - 2.0) / 10.0, 0.0, 1.0) ** 2
        angle_feather = np.clip((cos_theta - 0.15) / 0.22, 0.0, 1.0)
        weight = np.zeros(len(p_v), dtype=np.float32)
        weight[visible] = np.power(cos_theta[visible], 4.0) * occ_feather[visible] * angle_feather[visible]
        if vname == "q0_front_34":
            weight *= 1.35
        elif vname.startswith("v"):
            # Top views mainly project upward rims/interior/cap, avoid overriding side grazing walls
            weight *= np.where(n_v[:, 2] > 0.35, 1.15, 0.45).astype(np.float32)

        sampled_rgb = cv2.remap(
            aligned_rgb.astype(np.float32) / 255.0,
            map_x_2d,
            map_y_2d,
            cv2.INTER_LINEAR,
            borderMode=cv2.BORDER_REPLICATE,
        )[vy, vx]

        num_rgb += sampled_rgb * weight[:, None]
        den_w += weight

        view_reports.append({
            "name": vname,
            **align_stats,
            "projected_texels": int(visible.sum()),
        })

    albedo_uv = np.zeros((uv_res, uv_res, 3), dtype=np.float32)
    has_color_v = den_w > 1e-4
    albedo_uv[vy[has_color_v], vx[has_color_v]] = np.clip(
        num_rgb[has_color_v] / den_w[has_color_v, None], 0.0, 1.0
    )

    has_color_uv = np.zeros((uv_res, uv_res), dtype=bool)
    has_color_uv[vy[has_color_v], vx[has_color_v]] = True

    # Material-aware ColorID-isolated harmonic diffusion inpainting for unprojected crevices/undersides
    inpainted_texels = 0
    for c_idx, (_cname, _, fallback_rgb) in enumerate(color_classes):
        c_valid = valid_uv & (cls_map == c_idx)
        c_known = c_valid & has_color_uv
        c_holes = c_valid & (~has_color_uv)
        n_holes = int(c_holes.sum())
        if n_holes == 0:
            continue
        diffused = _harmonic_diffuse_class(albedo_uv, c_valid, c_known, np.array(fallback_rgb, dtype=np.float32))
        albedo_uv[c_holes] = diffused[c_holes]
        inpainted_texels += n_holes

    albedo_valid_u8 = (np.clip(albedo_uv, 0.0, 1.0) * 255.0 + 0.5).astype(np.uint8)
    padded_u8 = _dilate_outside_mask(albedo_valid_u8, valid_uv)

    den_w_uv = np.zeros((uv_res, uv_res), dtype=np.float32)
    den_w_uv[vy, vx] = den_w
    thresh = float(np.percentile(den_w[has_color_v], 15) * 0.25) if has_color_v.any() else 1e-4
    core_known = valid_uv & (den_w_uv > thresh)
    k5_conf = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (5, 5))
    core_eroded = cv2.erode(core_known.astype(np.uint8) * 255, k5_conf, iterations=1).astype(np.float32) / 255.0
    valid_f = valid_uv.astype(np.float32)
    conf_num = cv2.GaussianBlur(core_eroded * valid_f, (0, 0), sigmaX=14.0, borderType=cv2.BORDER_REPLICATE)
    conf_den = cv2.GaussianBlur(valid_f, (0, 0), sigmaX=14.0, borderType=cv2.BORDER_REPLICATE)
    conf_uv = np.where(valid_uv, np.clip(conf_num / np.maximum(conf_den, 1e-5), 0.0, 1.0), 0.0)
    conf_u8 = (conf_uv * 255.0 + 0.5).astype(np.uint8)

    for p in (Path(args.out_albedo), Path(args.out_conf), Path(args.out_qc), Path(args.out_report)):
        p.parent.mkdir(parents=True, exist_ok=True)

    Image.fromarray(padded_u8, mode="RGB").save(args.out_albedo)
    Image.fromarray(conf_u8, mode="L").save(args.out_conf)

    # Save 3x2 QC grid of aligned painted tiles + green Blender silhouette contours
    qc_sheet = Image.new("RGB", (3 * res, 2 * res), (16, 20, 26))
    for i, tile_im in enumerate(qc_tiles):
        r, c = divmod(i, 3)
        qc_sheet.paste(tile_im, (c * res, r * res))
    qc_sheet.save(args.out_qc)

    total_valid = int(valid_uv.sum())
    covered = int(has_color_v.sum())
    cov_pct = round(100.0 * covered / max(1, total_valid), 2)
    report = {
        "valid_uv_texels": total_valid,
        "projected_uv_texels": covered,
        "projected_coverage_pct": cov_pct,
        "inpainted_uv_texels": inpainted_texels,
        "views": view_reports,
    }
    Path(args.out_report).write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(f"[project_multiview_to_uv] Projected {cov_pct}% of {total_valid} valid UV texels (inpainted={inpainted_texels})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
