"""Analytic Seam, Rectified Strip UV, and CONCAVE Atlas Packing utilities for Blender 5.x."""

from __future__ import annotations

import math
from collections import deque
from typing import Iterable

import bmesh
import bpy
from mathutils import Vector


def get_or_create_uv_layer(bm: bmesh.types.BMesh):
    return bm.loops.layers.uv.active or bm.loops.layers.uv.new("UVMap")


def assign_grid_strip_uv(
    bm: bmesh.types.BMesh,
    rings: list[list[bmesh.types.BMVert]],
    cyclic_u: bool = False,
    seam_idx: int = 0,
    u_offset: float = 0.0,
    v_offset: float = 0.0,
) -> float:
    """Assign rectilinear arc-length UVs directly to a structured grid/strip of rings.

    Returns the max V coordinate used (useful for stacking multiple strips cleanly).
    """
    if len(rings) < 2 or len(rings[0]) < 2:
        return v_offset

    uv_layer = get_or_create_uv_layer(bm)
    n_rows = len(rings)
    n_cols = len(rings[0])
    n_quads_u = n_cols if cyclic_u else (n_cols - 1)

    # Compute mean arc-length along U for each column span
    u_coords = [u_offset]
    for k in range(n_quads_u):
        c0 = (seam_idx + k) % n_cols if cyclic_u else k
        c1 = (seam_idx + k + 1) % n_cols if cyclic_u else (k + 1)
        seg_lens = [(rings[r][c1].co - rings[r][c0].co).length for r in range(n_rows)]
        mean_du = sum(seg_lens) / max(len(seg_lens), 1)
        u_coords.append(u_coords[-1] + max(mean_du, 1e-6))

    # Compute mean length along V for each row span
    v_coords = [v_offset]
    for r in range(n_rows - 1):
        row_lens = [(rings[r + 1][c].co - rings[r][c].co).length for c in range(n_cols)]
        mean_dv = sum(row_lens) / max(len(row_lens), 1)
        v_coords.append(v_coords[-1] + max(mean_dv, 1e-6))

    # Assign UVs to each quad face
    for r in range(n_rows - 1):
        v0, v1 = v_coords[r], v_coords[r + 1]
        for k in range(n_quads_u):
            c0 = (seam_idx + k) % n_cols if cyclic_u else k
            c1 = (seam_idx + k + 1) % n_cols if cyclic_u else (k + 1)
            u0, u1 = u_coords[k], u_coords[k + 1]

            va = rings[r][c0]
            vb = rings[r][c1]
            vc = rings[r + 1][c1]
            vd = rings[r + 1][c0]

            shared = set(va.link_faces) & set(vb.link_faces) & set(vc.link_faces) & set(vd.link_faces)
            if not shared:
                continue
            face = next(iter(shared))
            uv_map = {va: (u0, v0), vb: (u1, v0), vc: (u1, v1), vd: (u0, v1)}
            for lp in face.loops:
                if lp.vert in uv_map:
                    lp[uv_layer].uv = uv_map[lp.vert]

    # Mark boundary seams around strip & longitudinal cut seam
    if cyclic_u:
        for r in range(n_rows - 1):
            va, vb = rings[r][seam_idx], rings[r + 1][seam_idx]
            for e in va.link_edges:
                if e.other_vert(va) == vb:
                    e.seam = True
                    break
    for r_idx in (0, n_rows - 1):
        for k in range(n_quads_u):
            c0 = (seam_idx + k) % n_cols if cyclic_u else k
            c1 = (seam_idx + k + 1) % n_cols if cyclic_u else (k + 1)
            va, vb = rings[r_idx][c0], rings[r_idx][c1]
            for e in va.link_edges:
                if e.other_vert(va) == vb:
                    e.seam = True
                    break

    return v_coords[-1]


def lock_hard_edges_to_seams(bm: bmesh.types.BMesh) -> int:
    """Guarantee every hard edge (not e.smooth) and boundary edge has a UV seam."""
    locked = 0
    for e in bm.edges:
        if len(e.link_faces) == 2 and not e.smooth and not e.seam:
            e.seam = True
            locked += 1
        elif len(e.link_faces) == 1 and not e.seam:
            e.seam = True
            locked += 1
    return locked


def pixel_margin(tex_res: int = 2048, gap_px: int = 16) -> float:
    """Compute Blender pack_islands fraction margin to achieve target gap_px at tex_res."""
    return max(0.0005, (float(gap_px) * 0.5) / float(max(tex_res, 64)))


def mark_analytic_seams(
    bm: bmesh.types.BMesh,
    sharp_angle_deg: float = 42.0,
    cut_dir: tuple[float, float, float] = (0.0, 1.0, 0.0),
) -> None:
    """Mark sharp edges as seams, lock hard edges to seams, and slice closed smooth cylindrical loops."""
    angle_rad = math.radians(sharp_angle_deg)
    cdir = Vector(cut_dir).normalized()

    for e in bm.edges:
        if len(e.link_faces) == 2:
            if abs(e.calc_face_angle(0.0)) > angle_rad or not e.smooth:
                e.seam = True
        else:
            e.seam = True
    lock_hard_edges_to_seams(bm)

    # Find connected components of faces across non-seam edges and cut closed rings open
    visited: set[bmesh.types.BMFace] = set()
    for start_f in bm.faces:
        if start_f in visited:
            continue
        comp_faces: list[bmesh.types.BMFace] = []
        comp_edges_internal: set[bmesh.types.BMEdge] = set()
        q = deque([start_f])
        visited.add(start_f)
        while q:
            f = q.popleft()
            comp_faces.append(f)
            for e in f.edges:
                if e.seam:
                    continue
                comp_edges_internal.add(e)
                for nf in e.link_faces:
                    if nf not in visited:
                        visited.add(nf)
                        q.append(nf)

        # Check if component has a non-trivial cycle (e.g. closed tube/collar wall)
        comp_verts = {v for f in comp_faces for v in f.verts}
        # Euler check on face-edge dual: if internal_edges >= len(comp_faces), there is a cycle around tube
        if len(comp_edges_internal) >= len(comp_faces) and len(comp_faces) >= 6:
            # Find seam/boundary vertices on this component
            seam_verts = {v for v in comp_verts if any(e.seam for e in v.link_edges)}
            # Pick internal edge chain most aligned with cut_dir by greedy walk from best seam vert
            if seam_verts:
                # Score edges by alignment of midpoint radial projection with cut_dir
                best_e = max(
                    comp_edges_internal,
                    key=lambda e: (0.5 * (e.verts[0].co + e.verts[1].co)).dot(cdir),
                )
                # Cut a shortest edge path from best_e across internal edges up to two seam boundaries
                cut_edges = _cut_band_chain(best_e, comp_edges_internal, seam_verts)
                for ce in cut_edges:
                    ce.seam = True


def _cut_band_chain(
    seed_edge: bmesh.types.BMEdge,
    allowed_edges: set[bmesh.types.BMEdge],
    seam_verts: set[bmesh.types.BMVert],
) -> list[bmesh.types.BMEdge]:
    """Walk from seed_edge in both directions along allowed_edges toward seam_verts."""
    cut: list[bmesh.types.BMEdge] = [seed_edge]
    for start_v, other_v in ((seed_edge.verts[0], seed_edge.verts[1]), (seed_edge.verts[1], seed_edge.verts[0])):
        cur_v = start_v
        prev_v = other_v
        steps = 0
        while cur_v not in seam_verts and steps < 64:
            steps += 1
            step_vec = (cur_v.co - prev_v.co).normalized()
            cands = [e for e in cur_v.link_edges if e in allowed_edges and e not in cut]
            if not cands:
                break
            next_e = max(
                cands,
                key=lambda e: ((e.other_vert(cur_v).co - cur_v.co).normalized()).dot(step_vec),
            )
            cut.append(next_e)
            prev_v = cur_v
            cur_v = next_e.other_vert(cur_v)
    return cut


def unwrap_and_pack_atlas(
    objects: Iterable[bpy.types.Object],
    margin: float = 0.0039,
    unwrap_method: str = "MINIMUM_STRETCH",
    keep_existing_uv_objs: set[str] | None = None,
) -> None:
    """Lock hard edges to seams, unwrap with MINIMUM_STRETCH, equalize TD, and pack with CONCAVE."""
    mesh_objs = [o for o in objects if o.type == "MESH" and len(o.data.polygons) > 0]
    if not mesh_objs:
        return
    keep_names = keep_existing_uv_objs or set()

    for obj in mesh_objs:
        if len(obj.data.uv_layers) == 0:
            obj.data.uv_layers.new(name="UVMap")
        bm = bmesh.new()
        bm.from_mesh(obj.data)
        lock_hard_edges_to_seams(bm)
        bm.to_mesh(obj.data)
        bm.free()

    # Pass 1: Unwrap only objects that rely on seam-based unwrap (not already rectilinearly unwrapped)
    bpy.context.scene.tool_settings.use_uv_select_sync = True
    unwrap_objs = [o for o in mesh_objs if o.name not in keep_names]
    if unwrap_objs:
        bpy.ops.object.select_all(action="DESELECT")
        for o in unwrap_objs:
            o.select_set(True)
        bpy.context.view_layer.objects.active = unwrap_objs[0]
        bpy.ops.object.mode_set(mode="EDIT")
        bpy.ops.mesh.select_all(action="SELECT")
        try:
            bpy.ops.uv.unwrap(method=unwrap_method, margin=margin)
        except TypeError:
            bpy.ops.uv.unwrap(method="ANGLE_BASED", margin=margin)
        bpy.ops.object.mode_set(mode="OBJECT")

    # Pass 2: Equalize Texel Density & Pack ALL objects together into 1 Atlas with CONCAVE packer
    bpy.ops.object.select_all(action="DESELECT")
    for o in mesh_objs:
        o.select_set(True)
    bpy.context.view_layer.objects.active = mesh_objs[0]
    bpy.context.scene.tool_settings.use_uv_select_sync = True
    bpy.ops.object.mode_set(mode="EDIT")
    bpy.ops.mesh.select_all(action="SELECT")
    bpy.ops.uv.select_all(action="SELECT")
    bpy.ops.uv.average_islands_scale()
    try:
        bpy.ops.uv.pack_islands(
            margin=margin,
            margin_method="FRACTION",
            rotate=True,
            rotate_method="ANY",
            scale=True,
            shape_method="CONCAVE",
        )
    except TypeError:
        bpy.ops.uv.pack_islands(
            margin=margin,
            margin_method="FRACTION",
            rotate=True,
            scale=True,
            shape_method="CONCAVE",
        )
    bpy.ops.object.mode_set(mode="OBJECT")
