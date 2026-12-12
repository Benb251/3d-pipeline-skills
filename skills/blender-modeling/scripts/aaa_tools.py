"""AAA Game-Prop Modeling Utilities for Blender 5.x (ColorID, Hard-Edge Seam Lock, High-Poly Sculpt & Bake Cage)."""

from __future__ import annotations

import math
from typing import Any

import bmesh
import bpy


COLOR_ID_PALETTE: dict[str, tuple[float, float, float, float]] = {
    "wood": (0.95, 0.35, 0.05, 1.0),
    "iron": (0.08, 0.45, 0.98, 1.0),
    "leather": (0.82, 0.08, 0.52, 1.0),
    "cord": (0.98, 0.90, 0.08, 1.0),
    "horn": (0.12, 0.90, 0.24, 1.0),
    "brass": (0.95, 0.68, 0.12, 1.0),
    "gold": (0.96, 0.92, 0.08, 1.0),
    "copper": (0.78, 0.10, 0.88, 1.0),
    "crystal": (0.12, 0.92, 0.36, 1.0),
    "cloth": (0.45, 0.20, 0.90, 1.0),
}


def resolve_color_id(spec_or_key: str | list[float] | tuple[float, ...]) -> tuple[float, float, float, float]:
    if isinstance(spec_or_key, str):
        key = spec_or_key.lower().strip()
        if key in COLOR_ID_PALETTE:
            return COLOR_ID_PALETTE[key]
        raise KeyError(f"Unknown ColorID key '{spec_or_key}'. Known: {sorted(COLOR_ID_PALETTE.keys())}")
    vals = [float(x) for x in spec_or_key]
    if len(vals) == 3:
        vals.append(1.0)
    if len(vals) != 4:
        raise ValueError(f"ColorID RGBA must have 3 or 4 floats, got {vals}")
    return (vals[0], vals[1], vals[2], vals[3])


def assign_vertex_color_id(
    mesh: bpy.types.Mesh,
    rgba: tuple[float, float, float, float],
    attr_name: str = "ColorID",
) -> None:
    """Stamp uniform CORNER BYTE_COLOR vertex color ID onto mesh and mark active/render."""
    ca = mesh.color_attributes.get(attr_name)
    if ca is None or ca.domain != "CORNER" or ca.data_type != "BYTE_COLOR":
        if ca is not None:
            mesh.color_attributes.remove(ca)
        ca = mesh.color_attributes.new(attr_name, "BYTE_COLOR", "CORNER")
    n_loops = len(mesh.loops)
    if n_loops > 0:
        ca.data.foreach_set("color", list(rgba) * n_loops)
    mesh.color_attributes.active_color = ca
    idx = mesh.color_attributes.find(attr_name)
    if idx >= 0:
        mesh.color_attributes.render_color_index = idx


def lock_hard_edges_to_seams(bm: bmesh.types.BMesh, sharp_angle_deg: float | None = None) -> int:
    """Force every hard edge (not e.smooth) and boundary edge to carry a UV seam."""
    angle_rad = math.radians(sharp_angle_deg) if sharp_angle_deg is not None else None
    locked = 0
    for e in bm.edges:
        if len(e.link_faces) == 2:
            if angle_rad is not None and abs(e.calc_face_angle(0.0)) > angle_rad:
                e.smooth = False
            if not e.smooth and not e.seam:
                e.seam = True
                locked += 1
        elif len(e.link_faces) == 1 and not e.seam:
            e.seam = True
            locked += 1
    return locked


def count_hard_edges_without_uv_seam(bm: bmesh.types.BMesh) -> int:
    """Count manifold sharp edges (not e.smooth) that are missing e.seam."""
    return sum(1 for e in bm.edges if len(e.link_faces) == 2 and (not e.smooth) and (not e.seam))


def build_color_id_preview_material(mat_name: str = "M_HeroProp_AAA") -> bpy.types.Material:
    """Create 1 single material slot driven by ColorID vertex attribute for preview & single-atlas export."""
    existing = bpy.data.materials.get(mat_name)
    if existing is not None:
        return existing
    mat = bpy.data.materials.new(name=mat_name)
    if mat.node_tree is None:
        mat.use_nodes = True
    nt = mat.node_tree
    nt.nodes.clear()
    out = nt.nodes.new("ShaderNodeOutputMaterial")
    out.location = (380, 0)
    bsdf = nt.nodes.new("ShaderNodeBsdfPrincipled")
    bsdf.location = (100, 0)
    bsdf.inputs["Roughness"].default_value = 0.48
    attr = nt.nodes.new("ShaderNodeAttribute")
    attr.attribute_name = "ColorID"
    attr.location = (-180, 80)
    nt.links.new(attr.outputs["Color"], bsdf.inputs["Base Color"])
    nt.links.new(bsdf.outputs["BSDF"], out.inputs["Surface"])
    return mat


def _get_or_create_sculpt_texture(profile: str) -> bpy.types.Texture:
    tex_name = f"AAA_Tex_{profile}"
    tex = bpy.data.textures.get(tex_name)
    if tex is not None:
        return tex

    type_map = {
        "stylized_wood": "WOOD",
        "forged_iron": "VORONOI",
        "pebbled_leather": "CLOUDS",
        "twisted_cord": "MARBLE",
        "carved_horn": "WOOD",
    }
    tex = bpy.data.textures.new(tex_name, type=type_map.get(profile, "CLOUDS"))
    if profile == "stylized_wood":
        tex.wood_type = "BANDNOISE"
        tex.noise_scale = 0.028
        tex.turbulence = 2.6
    elif profile == "forged_iron":
        # Broad forged hammer planes, never micro-pitted noise
        tex.distance_metric = "DISTANCE"
        tex.noise_scale = 0.036
        tex.noise_intensity = 0.72
    elif profile == "pebbled_leather":
        tex.noise_scale = 0.040
        tex.noise_depth = 1
    elif profile == "twisted_cord":
        tex.marble_type = "SOFT"
        tex.noise_scale = 0.015
        tex.turbulence = 1.0
    elif profile == "carved_horn":
        tex.wood_type = "RINGNOISE"
        tex.noise_scale = 0.032
        tex.turbulence = 1.6
    else:
        tex.noise_scale = 0.025
        tex.noise_depth = 1
    return tex


_SCULPT_PRESETS: dict[str, dict[str, float]] = {
    "stylized_wood": {"strength": -0.00026, "mid_level": 0.48, "smooth_factor": 0.42},
    "forged_iron": {"strength": -0.00022, "mid_level": 0.50, "smooth_factor": 0.46},
    # Keep leather hide smooth & clean on HP; pebble cells belong in texture + stitch dimples in sculpt
    "pebbled_leather": {"strength": 0.0, "mid_level": 0.50, "smooth_factor": 0.45},
    # True 3-strand rope geometry carries its own crisp relief on HP
    "twisted_cord": {"strength": 0.0, "mid_level": 0.50, "smooth_factor": 0.32},
    "carved_horn": {"strength": 0.00018, "mid_level": 0.50, "smooth_factor": 0.50},
}


def apply_chisel_notches(
    hp_obj: bpy.types.Object,
    notch_specs: list[dict[str, Any]],
) -> None:
    """Carve crisp TrimDynamic/chisel-style edge chips into hp_obj.data prior to Voxel Remesh."""
    if not notch_specs:
        return
    from mathutils import Euler, Matrix, Vector

    temp_col = bpy.context.scene.collection
    for idx, ns in enumerate(notch_specs):
        bm = bmesh.new()
        sx, sy, sz = (float(v) for v in ns.get("scale", (0.004, 0.008, 0.006)))
        # Triangular V-wedge prism along local Y axis (sharp blade downward at -Z / +X edge)
        p0 = bm.verts.new((-sx, -sy * 0.5, sz * 0.5))
        p1 = bm.verts.new((sx, -sy * 0.5, sz * 0.5))
        p2 = bm.verts.new((0.0, -sy * 0.5, -sz * 0.6))
        q0 = bm.verts.new((-sx, sy * 0.5, sz * 0.5))
        q1 = bm.verts.new((sx, sy * 0.5, sz * 0.5))
        q2 = bm.verts.new((0.0, sy * 0.5, -sz * 0.6))
        bm.faces.new((p0, p2, p1))
        bm.faces.new((q0, q1, q2))
        bm.faces.new((p0, p1, q1, q0))
        bm.faces.new((p1, p2, q2, q1))
        bm.faces.new((p2, p0, q0, q2))
        bmesh.ops.recalc_face_normals(bm, faces=bm.faces)

        cmesh = bpy.data.meshes.new(f"_TMP_Notch_{idx}")
        bm.to_mesh(cmesh)
        bm.free()

        cobj = bpy.data.objects.new(f"_TMP_Notch_{idx}", cmesh)
        temp_col.objects.link(cobj)
        cobj.location = Vector(ns["location"])
        cobj.rotation_euler = Euler(ns.get("rotation_euler", (0.0, 0.0, 0.0)), "XYZ")

        bmod = hp_obj.modifiers.new(f"Notch_{idx}", "BOOLEAN")
        bmod.operation = "DIFFERENCE"
        bmod.solver = "MANIFOLD"
        bmod.object = cobj

        bpy.ops.object.select_all(action="DESELECT")
        hp_obj.select_set(True)
        bpy.context.view_layer.objects.active = hp_obj
        was_hr, was_hv = hp_obj.hide_render, hp_obj.hide_viewport
        hp_obj.hide_render = False
        hp_obj.hide_viewport = False
        try:
            bpy.ops.object.modifier_apply(modifier=bmod.name)
        except Exception:
            hp_obj.modifiers.remove(bmod)
        hp_obj.hide_render = was_hr
        hp_obj.hide_viewport = was_hv

        bpy.data.objects.remove(cobj, do_unlink=True)
        bpy.data.meshes.remove(cmesh)


def sculpt_surface_dimples(
    bm: bmesh.types.BMesh,
    anchor_points: list[Any],
    radius: float = 0.0068,
    depth: float = 0.0032,
    rim_lift: float = 0.0007,
) -> None:
    """Push vertices inward at stitch entry/exit anchors with subtle puckered rim lift."""
    from mathutils import Vector

    bm.normal_update()
    anchors = [Vector(p) for p in anchor_points]
    r2 = radius * radius
    for v in bm.verts:
        best_d2 = r2
        for ap in anchors:
            d2 = (v.co - ap).length_squared
            if d2 < best_d2:
                best_d2 = d2
        if best_d2 < r2:
            t = math.sqrt(best_d2) / radius  # 0 at hole center, 1 at rim edge
            # Cosine depression in center (0..0.68), subtle rim pucker (0.68..1.0)
            if t < 0.68:
                u = t / 0.68
                disp = -depth * 0.5 * (1.0 + math.cos(math.pi * u))
            else:
                u = (t - 0.68) / 0.32
                disp = rim_lift * math.sin(math.pi * u)
            v.co += v.normal * disp


def build_twisted_rope_strand_bmesh(
    bm: bmesh.types.BMesh,
    pts: list[Any],
    radii: list[float],
    strands: int = 3,
    twists: float = 3.2,
    segs_per_strand: int = 8,
) -> None:
    """Sweep multi-strand braided rope geometry along a 3D centerline for High-Poly baking."""
    from mathutils import Vector

    pvec = [Vector(p) for p in pts]
    n_pts = len(pvec)
    if n_pts < 2:
        return

    frames: list[tuple[Vector, Vector, Vector]] = []
    for i, p in enumerate(pvec):
        if i == 0:
            tan = (pvec[1] - pvec[0]).normalized()
        elif i == n_pts - 1:
            tan = (pvec[-1] - pvec[-2]).normalized()
        else:
            tan = (pvec[i + 1] - pvec[i - 1]).normalized()
        up = Vector((0.0, 0.0, 1.0))
        n1 = tan.cross(up)
        if n1.length < 1e-5:
            n1 = Vector((1.0, 0.0, 0.0))
        n1.normalize()
        n2 = tan.cross(n1).normalized()
        frames.append((tan, n1, n2))

    strand_r_ratio = 0.54
    orbit_r_ratio = 0.56
    for s_idx in range(strands):
        phase0 = math.tau * (s_idx / strands)
        rings: list[list[bmesh.types.BMVert]] = []
        for i, p in enumerate(pvec):
            u = i / max(n_pts - 1, 1)
            _, n1, n2 = frames[i]
            ang = phase0 + math.tau * twists * u
            center_off = (n1 * math.cos(ang) + n2 * math.sin(ang)) * (radii[i] * orbit_r_ratio)
            sr = radii[i] * strand_r_ratio
            row = []
            for j in range(segs_per_strand):
                th = math.tau * (j / segs_per_strand)
                off = (n1 * math.cos(th) + n2 * math.sin(th)) * sr
                row.append(bm.verts.new(p + center_off + off))
            rings.append(row)

        for i in range(len(rings) - 1):
            for j in range(segs_per_strand):
                nj = (j + 1) % segs_per_strand
                bm.faces.new((rings[i][j], rings[i][nj], rings[i + 1][nj], rings[i + 1][j]))
        bm.faces.new(list(reversed(rings[0])))
        bm.faces.new(rings[-1])


def strip_aaa_suffix(name: str) -> str:
    for suf in ("_low", "_Low", "_LOW", "_high", "_High", "_HIGH", "_cage", "_Cage"):
        if name.endswith(suf):
            return name[: -len(suf)]
    return name


def create_highpoly_companion(
    low_obj: bpy.types.Object,
    hp_col: bpy.types.Collection,
    sculpt_profile: str = "forged_iron",
    voxel_size: float = 0.0008,
    color_id_rgba: tuple[float, float, float, float] | None = None,
    notch_specs: list[dict[str, Any]] | None = None,
) -> bpy.types.Object:
    """Create a watertight Voxel-Remeshed + Sculpt-Displaced _high companion aligned 1:1 to low_obj."""
    base_name = strip_aaa_suffix(low_obj.name)
    hp_mesh = low_obj.data.copy()
    hp_mesh.name = f"{base_name}_high_Mesh"
    hp_obj = bpy.data.objects.new(f"{base_name}_high", hp_mesh)
    hp_col.objects.link(hp_obj)
    hp_obj.matrix_world = low_obj.matrix_world.copy()

    # Apply intentional chisel/chip notches first onto un-remeshed base geometry
    if notch_specs:
        apply_chisel_notches(hp_obj, notch_specs)

    # Copy relevant shape modifiers (strip low-poly normal/triangulate helpers)
    has_bevel = False
    for m in low_obj.modifiers:
        if m.type in ("TRIANGULATE", "WEIGHTED_NORMAL"):
            continue
        if m.type == "BEVEL":
            has_bevel = True
            nm = hp_obj.modifiers.new(m.name, "BEVEL")
            nm.width = m.width * 1.15
            nm.segments = max(m.segments, 4)
            nm.limit_method = m.limit_method
            nm.angle_limit = m.angle_limit
            nm.miter_outer = "MITER_ARC"
            nm.use_clamp_overlap = True

    if not has_bevel and sculpt_profile in ("forged_iron", "stylized_wood"):
        bev = hp_obj.modifiers.new("HP_Bevel", "BEVEL")
        bev.width = 0.0012
        bev.segments = 3
        bev.limit_method = "ANGLE"
        bev.angle_limit = math.radians(28.0)
        bev.miter_outer = "MITER_ARC"
        bev.use_clamp_overlap = True

    rm = hp_obj.modifiers.new("HP_VoxelRemesh", "REMESH")
    rm.mode = "VOXEL"
    rm.voxel_size = float(voxel_size)
    rm.use_smooth_shade = True

    cfg = _SCULPT_PRESETS.get(sculpt_profile, {"strength": 0.0, "mid_level": 0.5, "smooth_factor": 0.4})
    if abs(cfg["strength"]) > 1e-7:
        disp = hp_obj.modifiers.new("HP_SculptDisplace", "DISPLACE")
        disp.direction = "NORMAL"
        disp.texture_coords = "OBJECT"
        disp.mid_level = cfg["mid_level"]
        disp.strength = cfg["strength"]
        disp.texture = _get_or_create_sculpt_texture(sculpt_profile)

    cs = hp_obj.modifiers.new("HP_CorrectiveSmooth", "CORRECTIVE_SMOOTH")
    cs.factor = cfg["smooth_factor"]
    cs.iterations = 4
    cs.smooth_type = "LENGTH_WEIGHTED"

    if color_id_rgba is not None:
        hp_obj["aaa_color_id"] = [float(x) for x in color_id_rgba]
        assign_vertex_color_id(hp_obj.data, color_id_rgba)

    hp_obj.hide_render = True
    hp_obj.hide_viewport = True
    return hp_obj


def create_bake_cage_companion(
    low_obj: bpy.types.Object,
    cage_col: bpy.types.Collection,
    push_dist: float = 0.0032,
) -> bpy.types.Object:
    """Create a smooth normal-inflated _cage mesh matching <Part>_low for artifact-free baking."""
    base_name = strip_aaa_suffix(low_obj.name)
    cage_mesh = low_obj.data.copy()
    cage_mesh.name = f"{base_name}_cage_Mesh"
    for p in cage_mesh.polygons:
        p.use_smooth = True
    cage_obj = bpy.data.objects.new(f"{base_name}_cage", cage_mesh)
    cage_col.objects.link(cage_obj)
    cage_obj.matrix_world = low_obj.matrix_world.copy()

    # Preserve non-normal shape modifiers before push
    for m in low_obj.modifiers:
        if m.type == "BEVEL":
            nm = cage_obj.modifiers.new(m.name, "BEVEL")
            nm.width = m.width
            nm.segments = m.segments
            nm.limit_method = m.limit_method
            nm.angle_limit = m.angle_limit
            nm.use_clamp_overlap = True

    disp = cage_obj.modifiers.new("Cage_Push", "DISPLACE")
    disp.direction = "NORMAL"
    disp.mid_level = 0.0
    disp.strength = float(push_dist)

    cage_obj.display_type = "WIRE"
    cage_obj.hide_render = True
    cage_obj.hide_viewport = True
    return cage_obj
