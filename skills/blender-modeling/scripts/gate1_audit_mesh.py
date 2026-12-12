"""Gate 1 & Gate 2: Geometry, Transform, Manifold, UV Overlap, and Texel Density Audit."""

from __future__ import annotations

import argparse
import json
import math
import statistics
import sys
from pathlib import Path

import bmesh
import bpy
import numpy as np
from mathutils import Vector


PROFILES = {
    "hard_surface": {
        "max_ngons": 999999,
        "allow_open_boundary": True,
        "max_hard_edges_without_uv_seam": 999999,
        "min_uv_cov": 0.10,
        "hard_min_uv_cov": False,
        "max_oob_pct": 0.5,
        "max_same_mat_overlap_pct": 100.0,
        "max_atlas_overlap_pct": 100.0,
        "max_td_cv": 999.0,
        "require_color_id": False,
        "max_material_slots": 999,
    },
    "game_prop": {
        "max_ngons": 0,
        "allow_open_boundary": False,
        "max_hard_edges_without_uv_seam": 999999,
        "min_uv_cov": 0.25,
        "hard_min_uv_cov": False,
        "max_oob_pct": 0.1,
        "max_same_mat_overlap_pct": 1.0,
        "max_atlas_overlap_pct": 1.0,
        "max_td_cv": 0.35,
        "require_color_id": False,
        "max_material_slots": 999,
    },
    "hero_lookdev": {
        "max_ngons": 999999,
        "allow_open_boundary": True,
        "max_hard_edges_without_uv_seam": 999999,
        "min_uv_cov": 0.15,
        "hard_min_uv_cov": False,
        "max_oob_pct": 0.5,
        "max_same_mat_overlap_pct": 1.0,
        "max_atlas_overlap_pct": 100.0,
        "max_td_cv": 0.50,
        "require_color_id": False,
        "max_material_slots": 999,
    },
    "aaa_game_prop": {
        "max_ngons": 0,
        "allow_open_boundary": False,
        "max_hard_edges_without_uv_seam": 0,
        "min_uv_cov": 0.65,
        "hard_min_uv_cov": True,
        "max_oob_pct": 0.1,
        "max_same_mat_overlap_pct": 1.0,
        "max_atlas_overlap_pct": 1.0,
        "max_td_cv": 0.25,
        "hard_max_td_cv": True,
        "require_color_id": True,
        "require_highpoly_pair": True,
        "max_material_slots": 2,
    },
}

PALETTE_RGB = [
    (230, 118, 52),   # warm wood orange
    (95, 168, 226),   # forged steel blue
    (168, 108, 66),   # leather brown
    (232, 200, 128),  # horn cream
    (220, 224, 102),  # stitch cord gold
    (96, 206, 152),   # extra mat teal
    (178, 132, 232),  # extra mat violet
]


def parse_args() -> argparse.Namespace:
    argv = sys.argv[sys.argv.index("--") + 1 :] if "--" in sys.argv else []
    parser = argparse.ArgumentParser(description="Audit .blend asset geometry and UVs")
    parser.add_argument("--blend", required=True, help="Path to .blend file")
    parser.add_argument("--out-json", required=True, help="Output JSON report path")
    parser.add_argument("--collection", default="Asset", help="Collection containing asset meshes")
    parser.add_argument("--tex-res", type=int, default=2048, help="Reference texture size for texel density")
    parser.add_argument(
        "--profile",
        default="hard_surface",
        choices=list(PROFILES.keys()),
        help="Audit threshold profile",
    )
    parser.add_argument("--uv-layout-png", default=None, help="Optional output path for raw 1024px UV atlas map")
    return parser.parse_args(argv)


def poly_area_2d(pts: list[tuple[float, float]]) -> float:
    n = len(pts)
    if n < 3:
        return 0.0
    area = 0.0
    for i in range(n):
        x1, y1 = pts[i]
        x2, y2 = pts[(i + 1) % n]
        area += x1 * y2 - x2 * y1
    return abs(area) * 0.5


def count_uv_islands(bm: bmesh.types.BMesh, uv_layer) -> int:
    if uv_layer is None or len(bm.faces) == 0:
        return 0
    face_uvs: dict[int, dict[int, tuple[int, int]]] = {}
    for f in bm.faces:
        face_uvs[f.index] = {
            lp.vert.index: (round(lp[uv_layer].uv.x * 10000), round(lp[uv_layer].uv.y * 10000))
            for lp in f.loops
        }
    visited = [False] * len(bm.faces)
    islands = 0
    for f in bm.faces:
        if visited[f.index]:
            continue
        islands += 1
        stack = [f]
        visited[f.index] = True
        while stack:
            cur = stack.pop()
            cur_map = face_uvs[cur.index]
            for e in cur.edges:
                v0, v1 = e.verts[0].index, e.verts[1].index
                for nf in e.link_faces:
                    if visited[nf.index]:
                        continue
                    nf_map = face_uvs[nf.index]
                    if cur_map.get(v0) == nf_map.get(v0) and cur_map.get(v1) == nf_map.get(v1):
                        visited[nf.index] = True
                        stack.append(nf)
    return islands


def rasterize_uv_triangles(
    tris: list[tuple[float, float, float, float, float, float]],
    grid_size: int = 512,
) -> np.ndarray:
    occ = np.zeros((grid_size, grid_size), dtype=bool)
    if not tris:
        return occ

    s = float(grid_size - 1)
    for u0, v0, u1, v1, u2, v2 in tris:
        x0, y0 = u0 * s, v0 * s
        x1, y1 = u1 * s, v1 * s
        x2, y2 = u2 * s, v2 * s

        area2 = (x1 - x0) * (y2 - y0) - (y1 - y0) * (x2 - x0)
        if abs(area2) < 1e-6:
            continue
        if area2 < 0:
            x1, y1, x2, y2 = x2, y2, x1, y1

        xmin = max(0, int(math.floor(min(x0, x1, x2))))
        xmax = min(grid_size - 1, int(math.ceil(max(x0, x1, x2))))
        ymin = max(0, int(math.floor(min(y0, y1, y2))))
        ymax = min(grid_size - 1, int(math.ceil(max(y0, y1, y2))))
        if xmax < xmin or ymax < ymin:
            continue

        xs = np.arange(xmin, xmax + 1, dtype=np.float32)[None, :] + 0.5
        ys = np.arange(ymin, ymax + 1, dtype=np.float32)[:, None] + 0.5

        e0 = (x1 - x0) * (ys - y0) - (y1 - y0) * (xs - x0)
        e1 = (x2 - x1) * (ys - y1) - (y2 - y1) * (xs - x1)
        e2 = (x0 - x2) * (ys - y2) - (y0 - y2) * (xs - x2)
        mask = (e0 >= -1e-4) & (e1 >= -1e-4) & (e2 >= -1e-4)
        occ[ymin : ymax + 1, xmin : xmax + 1] |= mask
    return occ


def save_uv_layout_png(
    out_png: Path,
    mat_tris: dict[str, list[tuple[float, float, float, float, float, float]]],
    occ_all_count: np.ndarray,
) -> None:
    grid_n = occ_all_count.shape[0]
    res = 1024
    scale = res // grid_n

    # Base dark slate #12151C
    img_rgb = np.zeros((grid_n, grid_n, 3), dtype=np.float32)
    img_rgb[:, :, 0] = 18.0 / 255.0
    img_rgb[:, :, 1] = 21.0 / 255.0
    img_rgb[:, :, 2] = 28.0 / 255.0

    # Faint grid lines every 1/8 tile
    step = max(grid_n // 8, 1)
    img_rgb[::step, :, :] = 40.0 / 255.0
    img_rgb[:, ::step, :] = 40.0 / 255.0

    legend: list[dict] = []
    for idx, mname in enumerate(sorted(mat_tris.keys())):
        col = PALETTE_RGB[idx % len(PALETTE_RGB)]
        occ_m = rasterize_uv_triangles(mat_tris[mname], grid_size=grid_n)
        img_rgb[occ_m] = [col[0] / 255.0, col[1] / 255.0, col[2] / 255.0]
        legend.append({"material": mname, "rgb": list(col)})

    # Highlight cross-object UV overlaps in bright Neon Magenta (#FF00FF)
    overlap_mask = occ_all_count >= 2
    img_rgb[overlap_mask] = [1.0, 0.0, 1.0]

    # Upscale cleanly (nearest-neighbor preserves crisp pixel audit)
    up = np.repeat(np.repeat(img_rgb, scale, axis=0), scale, axis=1)
    rgba = np.ones((res, res, 4), dtype=np.float32)
    rgba[:, :, :3] = up

    bimg = bpy.data.images.new("QC_UVLayoutRaw", width=res, height=res, alpha=True)
    bimg.pixels.foreach_set(rgba.ravel())
    out_png.parent.mkdir(parents=True, exist_ok=True)
    bimg.filepath_raw = str(out_png)
    bimg.file_format = "PNG"
    bimg.save()
    bpy.data.images.remove(bimg)

    legend_path = out_png.with_name("uv_atlas_legend.json")
    legend_path.write_text(json.dumps(legend, indent=2), encoding="utf-8")


def main() -> int:
    args = parse_args()
    blend_path = Path(args.blend).resolve()
    out_json = Path(args.out_json).resolve()
    out_json.parent.mkdir(parents=True, exist_ok=True)

    bpy.ops.wm.open_mainfile(filepath=str(blend_path))
    col = bpy.data.collections.get(args.collection)
    if col is None:
        raise KeyError(f"Collection '{args.collection}' not found in {blend_path}")

    depsgraph = bpy.context.evaluated_depsgraph_get()
    profile = PROFILES[args.profile]

    objects_report = []
    totals = {
        "object_count": 0,
        "verts": 0,
        "edges": 0,
        "faces": 0,
        "tris": 0,
        "quads": 0,
        "ngons": 0,
        "non_manifold_edges": 0,
        "boundary_edges": 0,
        "hard_edges_without_uv_seam": 0,
        "loose_verts": 0,
        "zero_area_faces": 0,
        "sliver_faces": 0,
        "uv_islands": 0,
    }
    unique_materials: set[str] = set()
    color_id_missing_objs: list[str] = []

    global_min = Vector((float("inf"), float("inf"), float("inf")))
    global_max = Vector((float("-inf"), float("-inf"), float("-inf")))
    all_td: list[float] = []
    total_uv_loops = 0
    oob_uv_loops = 0
    issues: list[str] = []
    warnings: list[str] = []

    grid_n = 512
    occ_all_count = np.zeros((grid_n, grid_n), dtype=np.int32)
    occ_by_mat_count: dict[str, np.ndarray] = {}
    mat_tris_for_render: dict[str, list[tuple[float, float, float, float, float, float]]] = {}

    for obj in sorted(col.objects, key=lambda o: o.name):
        if obj.type != "MESH" or obj.hide_render:
            continue

        eval_obj = obj.evaluated_get(depsgraph)
        eval_mesh = eval_obj.to_mesh()

        bm = bmesh.new()
        bm.from_mesh(eval_mesh)
        bm.verts.ensure_lookup_table()
        bm.edges.ensure_lookup_table()
        bm.faces.ensure_lookup_table()

        mat_w = eval_obj.matrix_world
        for v in bm.verts:
            wp = mat_w @ v.co
            global_min.x = min(global_min.x, wp.x)
            global_min.y = min(global_min.y, wp.y)
            global_min.z = min(global_min.z, wp.z)
            global_max.x = max(global_max.x, wp.x)
            global_max.y = max(global_max.y, wp.y)
            global_max.z = max(global_max.z, wp.z)

        quads_f = sum(1 for f in bm.faces if len(f.verts) == 4)
        ngons_f = sum(1 for f in bm.faces if len(f.verts) > 4)
        triangulated_tris = sum(max(len(f.verts) - 2, 1) for f in bm.faces)

        non_manifold_edges = sum(1 for e in bm.edges if len(e.link_faces) > 2 or len(e.link_faces) == 0)
        boundary_edges = sum(1 for e in bm.edges if len(e.link_faces) == 1)
        hard_no_seam = sum(1 for e in bm.edges if len(e.link_faces) == 2 and (not e.smooth) and (not e.seam))
        loose_verts = sum(1 for v in bm.verts if len(v.link_edges) == 0)
        zero_area = sum(1 for f in bm.faces if f.calc_area() < 1e-10)
        sliver_faces = sum(1 for f in bm.faces if f.calc_area() < 1e-8)
        has_color_id = "ColorID" in eval_mesh.color_attributes
        if not has_color_id:
            color_id_missing_objs.append(obj.name)
        for m in obj.data.materials:
            if m is not None:
                unique_materials.add(m.name)

        is_closed = boundary_edges == 0 and non_manifold_edges == 0 and len(bm.faces) > 0
        signed_vol = bm.calc_volume(signed=True) if is_closed else 0.0
        inverted_closed = is_closed and signed_vol < -1e-9

        sx, sy, sz = obj.scale
        unapplied_scale = max(abs(sx - 1.0), abs(sy - 1.0), abs(sz - 1.0)) > 1e-4
        negative_scale = min(sx, sy, sz) < 0.0

        uv_layer = bm.loops.layers.uv.active
        obj_uv_islands = count_uv_islands(bm, uv_layer)
        obj_uv_oob = 0
        obj_uv_loops = 0
        obj_tds: list[float] = []
        obj_tris_uv: list[tuple[float, float, float, float, float, float]] = []
        obj_mat_tris: dict[str, list[tuple[float, float, float, float, float, float]]] = {}
        obj_mats = [m.name if m else "Default" for m in obj.data.materials] or ["Default"]

        if uv_layer is not None:
            for f in bm.faces:
                uvs = [(lp[uv_layer].uv.x, lp[uv_layer].uv.y) for lp in f.loops]
                for u, v in uvs:
                    obj_uv_loops += 1
                    if u < -0.002 or u > 1.002 or v < -0.002 or v > 1.002:
                        obj_uv_oob += 1
                uv_a = poly_area_2d(uvs)
                w_a = f.calc_area()
                if w_a > 1e-9 and uv_a > 1e-11:
                    obj_tds.append(args.tex_res * math.sqrt(uv_a / w_a))

                mname = obj_mats[min(f.material_index, len(obj_mats) - 1)]
                for k in range(1, len(uvs) - 1):
                    t = (uvs[0][0], uvs[0][1], uvs[k][0], uvs[k][1], uvs[k + 1][0], uvs[k + 1][1])
                    obj_tris_uv.append(t)
                    obj_mat_tris.setdefault(mname, []).append(t)
                    mat_tris_for_render.setdefault(mname, []).append(t)

        # Cross-object UV occupancy (1 boolean grid per object -> shared edges inside 1 mesh never self-overlap)
        occ_obj = rasterize_uv_triangles(obj_tris_uv, grid_size=grid_n)
        occ_all_count += occ_obj.astype(np.int32)
        for mname, mtris in obj_mat_tris.items():
            occ_m = rasterize_uv_triangles(mtris, grid_size=grid_n)
            if mname not in occ_by_mat_count:
                occ_by_mat_count[mname] = np.zeros((grid_n, grid_n), dtype=np.int32)
            occ_by_mat_count[mname] += occ_m.astype(np.int32)

        total_uv_loops += obj_uv_loops
        oob_uv_loops += obj_uv_oob
        all_td.extend(obj_tds)

        if len(bm.faces) == 0:
            issues.append(f"{obj.name}: evaluated mesh has 0 faces")
        if non_manifold_edges > 0:
            issues.append(f"{obj.name}: {non_manifold_edges} non-manifold edges")
        if inverted_closed:
            issues.append(f"{obj.name}: closed mesh has negative signed volume ({signed_vol:.6f}) -> inverted normals")
        if unapplied_scale:
            warnings.append(f"{obj.name}: unapplied scale {[round(x, 4) for x in obj.scale]}")
        if negative_scale:
            issues.append(f"{obj.name}: negative scale {[round(x, 4) for x in obj.scale]}")
        if loose_verts > 0:
            warnings.append(f"{obj.name}: {loose_verts} loose vertices")
        if len(obj.data.uv_layers) == 0:
            issues.append(f"{obj.name}: missing UV layer")

        objects_report.append(
            {
                "name": obj.name,
                "verts": len(bm.verts),
                "edges": len(bm.edges),
                "faces": len(bm.faces),
                "tris_triangulated": triangulated_tris,
                "quads": quads_f,
                "ngons": ngons_f,
                "non_manifold_edges": non_manifold_edges,
                "boundary_edges": boundary_edges,
                "hard_edges_without_uv_seam": hard_no_seam,
                "loose_verts": loose_verts,
                "zero_area_faces": zero_area,
                "sliver_faces": sliver_faces,
                "has_color_id": has_color_id,
                "is_closed": is_closed,
                "signed_volume_m3": round(signed_vol, 6),
                "inverted_normals_closed": inverted_closed,
                "unapplied_scale": unapplied_scale,
                "uv_layers": [u.name for u in obj.data.uv_layers],
                "uv_islands": obj_uv_islands,
                "uv_oob_pct": round(100.0 * obj_uv_oob / max(obj_uv_loops, 1), 3),
                "texel_density_median_px_per_m": round(statistics.median(obj_tds), 1) if obj_tds else 0.0,
                "materials": [m.name for m in obj.data.materials if m is not None],
                "live_modifiers": [m.type for m in obj.modifiers],
            }
        )

        totals["object_count"] += 1
        totals["verts"] += len(bm.verts)
        totals["edges"] += len(bm.edges)
        totals["faces"] += len(bm.faces)
        totals["tris"] += triangulated_tris
        totals["quads"] += quads_f
        totals["ngons"] += ngons_f
        totals["non_manifold_edges"] += non_manifold_edges
        totals["boundary_edges"] += boundary_edges
        totals["hard_edges_without_uv_seam"] += hard_no_seam
        totals["loose_verts"] += loose_verts
        totals["zero_area_faces"] += zero_area
        totals["sliver_faces"] += sliver_faces
        totals["uv_islands"] += obj_uv_islands

        bm.free()
        eval_obj.to_mesh_clear()

    if totals["object_count"] == 0:
        issues.append(f"No renderable meshes in collection '{args.collection}'")
        dims = [0.0, 0.0, 0.0]
        g_min = [0.0, 0.0, 0.0]
        g_max = [0.0, 0.0, 0.0]
        ground_z = 0.0
        xy_off = 0.0
    else:
        dims = [round(global_max[i] - global_min[i], 4) for i in range(3)]
        g_min = [round(global_min[i], 4) for i in range(3)]
        g_max = [round(global_max[i], 4) for i in range(3)]
        ground_z = round(global_min.z, 4)
        cx = 0.5 * (global_min.x + global_max.x)
        cy = 0.5 * (global_min.y + global_max.y)
        xy_off = round(math.hypot(cx, cy), 4)
        if abs(ground_z) > 0.005:
            warnings.append(f"Asset not grounded on Z=0 (z_min={ground_z}m)")
        if xy_off > 0.01:
            warnings.append(f"Asset XY center offset from origin by {xy_off}m")

    # Unified Atlas UV & Cross-Object Overlap Metrics
    total_px = float(grid_n * grid_n)
    cov_px = int(np.count_nonzero(occ_all_count >= 1))
    ov_all_px = int(np.count_nonzero(occ_all_count >= 2))
    atlas_uv_cov = cov_px / total_px
    atlas_uv_cov_pct = round(100.0 * atlas_uv_cov, 2)
    unified_atlas_overlap_pct = round(100.0 * ov_all_px / max(cov_px, 1), 2)

    same_mat_overlaps: dict[str, float] = {}
    worst_same_mat_ov = 0.0
    for mname, occ_mc in occ_by_mat_count.items():
        mcov = int(np.count_nonzero(occ_mc >= 1))
        mov = int(np.count_nonzero(occ_mc >= 2))
        pct = round(100.0 * mov / max(mcov, 1), 2)
        same_mat_overlaps[mname] = pct
        worst_same_mat_ov = max(worst_same_mat_ov, pct)

    quad_pct = round(100.0 * totals["quads"] / max(totals["faces"], 1), 2)
    uv_oob_pct = round(100.0 * oob_uv_loops / max(total_uv_loops, 1), 3)
    td_med = round(statistics.median(all_td), 1) if all_td else 0.0
    td_cv = round(statistics.pstdev(all_td) / max(statistics.mean(all_td), 1e-6), 3) if len(all_td) > 1 else 0.0

    if totals["ngons"] > profile["max_ngons"]:
        issues.append(f"Ngons ({totals['ngons']}) exceed profile '{args.profile}' limit ({profile['max_ngons']})")
    if not profile["allow_open_boundary"] and totals["boundary_edges"] > 0:
        issues.append(f"Open boundary edges ({totals['boundary_edges']}) disallowed in '{args.profile}'")
    if totals["hard_edges_without_uv_seam"] > profile["max_hard_edges_without_uv_seam"]:
        issues.append(
            f"Hard edges without UV seam ({totals['hard_edges_without_uv_seam']}) > {profile['max_hard_edges_without_uv_seam']}"
        )
    if uv_oob_pct > profile["max_oob_pct"]:
        warnings.append(f"UV out-of-bounds loops {uv_oob_pct}% > {profile['max_oob_pct']}%")
    if atlas_uv_cov < profile["min_uv_cov"]:
        msg = f"Low unified UV coverage {atlas_uv_cov_pct}% (< {profile['min_uv_cov']*100:.0f}%)"
        if profile["hard_min_uv_cov"]:
            issues.append(msg)
        else:
            warnings.append(msg)
    if profile["require_color_id"] and color_id_missing_objs:
        issues.append(f"Missing 'ColorID' vertex color attribute on {color_id_missing_objs}")
    if len(unique_materials) > profile["max_material_slots"]:
        issues.append(
            f"Material count ({len(unique_materials)}: {sorted(unique_materials)}) exceeds '{args.profile}' max ({profile['max_material_slots']})"
        )
    if worst_same_mat_ov > profile["max_same_mat_overlap_pct"]:
        issues.append(
            f"Same-material cross-object UV overlap {worst_same_mat_ov}% > {profile['max_same_mat_overlap_pct']}%"
        )
    if unified_atlas_overlap_pct > profile["max_atlas_overlap_pct"]:
        issues.append(
            f"Unified atlas UV overlap {unified_atlas_overlap_pct}% > {profile['max_atlas_overlap_pct']}%"
        )
    if td_cv > profile["max_td_cv"]:
        msg = f"High texel density variance CV={td_cv} (> {profile['max_td_cv']})"
        if profile.get("hard_max_td_cv", False):
            issues.append(msg)
        else:
            warnings.append(msg)

    # Check HighPoly_Source / Bake_Cage pairing if present
    def _base_prefix(n: str) -> str:
        for sfx in ("_low", "_Low", "_LOW", "_high", "_High", "_HIGH", "_cage", "_Cage"):
            if n.endswith(sfx):
                return n[: -len(sfx)]
        return n

    low_bases = {_base_prefix(o.name) for o in col.objects if o.type == "MESH" and not o.hide_render}
    hp_col = bpy.data.collections.get("HighPoly_Source")
    hp_bases = {_base_prefix(o.name) for o in hp_col.objects if o.type == "MESH"} if hp_col else set()
    cage_col = bpy.data.collections.get("Bake_Cage")
    cage_bases = {_base_prefix(o.name) for o in cage_col.objects if o.type == "MESH"} if cage_col else set()
    highpoly_pair_status = {
        "has_highpoly_collection": hp_col is not None,
        "low_count": len(low_bases),
        "high_count": len(hp_bases),
        "cage_count": len(cage_bases),
        "matched_pairs": len(low_bases & hp_bases),
        "unmatched_low": sorted(low_bases - hp_bases),
        "unmatched_high": sorted(hp_bases - low_bases),
    }
    if profile.get("require_highpoly_pair", False):
        if hp_col is None or highpoly_pair_status["matched_pairs"] == 0:
            issues.append("Missing 'HighPoly_Source' paired meshes for AAA baking (require _low/_high pairs)")
        elif highpoly_pair_status["unmatched_low"]:
            issues.append(f"Low-poly meshes missing HighPoly_Source counterpart: {highpoly_pair_status['unmatched_low']}")

    if args.uv_layout_png:
        save_uv_layout_png(Path(args.uv_layout_png).resolve(), mat_tris_for_render, occ_all_count)

    status = "FAIL" if issues else ("WARN" if warnings else "PASS")

    report = {
        "blend": str(blend_path),
        "collection": args.collection,
        "profile": args.profile,
        "status": status,
        "issues": issues,
        "warnings": warnings,
        "summary": {
            **totals,
            "quad_pct": quad_pct,
            "dimensions_m": dims,
            "bbox_min_m": g_min,
            "bbox_max_m": g_max,
            "ground_z_offset_m": ground_z,
            "xy_center_offset_m": xy_off,
            "uv_coverage_pct": atlas_uv_cov_pct,
            "total_atlas_uv_coverage_pct": atlas_uv_cov_pct,
            "unified_atlas_uv_overlap_pct": unified_atlas_overlap_pct,
            "same_material_uv_overlap_pct": worst_same_mat_ov,
            "same_material_uv_overlaps": same_mat_overlaps,
            "uv_oob_pct": uv_oob_pct,
            "texel_density_median_px_per_m": td_med,
            "texel_density_cv": td_cv,
            "unique_material_count": len(unique_materials),
            "unique_materials": sorted(unique_materials),
            "all_have_color_id": len(color_id_missing_objs) == 0,
            "highpoly_pair_status": highpoly_pair_status,
        },
        "objects": objects_report,
    }
    out_json.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(
        f"[gate1_audit_mesh] status={status} tris={totals['tris']} ngons={totals['ngons']} "
        f"quad_pct={quad_pct}% uv_cov={atlas_uv_cov_pct}% uv_ov={unified_atlas_overlap_pct}% "
        f"td_cv={td_cv} -> {out_json}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
