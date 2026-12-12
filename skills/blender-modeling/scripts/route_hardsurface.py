"""Route A: Parametric Hard-Surface & CAD Import Builder (Blender 5.x headless)."""

from __future__ import annotations

import argparse
import json
import math
import sys
from pathlib import Path

import bmesh
import bpy
from mathutils import Euler, Matrix, Vector

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))
import aaa_tools  # noqa: E402
import uv_tools  # noqa: E402


def parse_args() -> argparse.Namespace:
    argv = sys.argv[sys.argv.index("--") + 1 :] if "--" in sys.argv else []
    parser = argparse.ArgumentParser(description="Build non-destructive hard-surface .blend from recipe.json")
    parser.add_argument("--recipe", required=True, help="Path to recipe.json")
    parser.add_argument("--out-blend", required=True, help="Output .blend path")
    return parser.parse_args(argv)


def ensure_collection(name: str, parent: bpy.types.Collection) -> bpy.types.Collection:
    col = bpy.data.collections.get(name)
    if col is None:
        col = bpy.data.collections.new(name)
        parent.children.link(col)
    return col


def set_bsdf_input(bsdf: bpy.types.Node, names: tuple[str, ...], value) -> None:
    for n in names:
        if n in bsdf.inputs:
            bsdf.inputs[n].default_value = value
            return


def build_materials(mat_specs: dict) -> dict[str, bpy.types.Material]:
    created: dict[str, bpy.types.Material] = {}
    for name, spec in mat_specs.items():
        mat = bpy.data.materials.new(name=name)
        if mat.node_tree is None:
            mat.use_nodes = True
        nt = mat.node_tree
        bsdf = nt.nodes.get("Principled BSDF")
        if bsdf is None:
            nt.nodes.clear()
            out = nt.nodes.new("ShaderNodeOutputMaterial")
            bsdf = nt.nodes.new("ShaderNodeBsdfPrincipled")
            nt.links.new(bsdf.outputs["BSDF"], out.inputs["Surface"])

        base_col = spec.get("base_color", [0.6, 0.6, 0.6, 1.0])
        if len(base_col) == 3:
            base_col = [*base_col, 1.0]
        set_bsdf_input(bsdf, ("Base Color",), tuple(float(c) for c in base_col))
        set_bsdf_input(bsdf, ("Metallic",), float(spec.get("metallic", 0.0)))
        set_bsdf_input(bsdf, ("Roughness",), float(spec.get("roughness", 0.4)))
        set_bsdf_input(bsdf, ("IOR",), float(spec.get("ior", 1.45)))
        set_bsdf_input(bsdf, ("Alpha",), float(spec.get("alpha", 1.0)))
        if "coat_weight" in spec:
            set_bsdf_input(bsdf, ("Coat Weight",), float(spec["coat_weight"]))
        if "transmission_weight" in spec:
            set_bsdf_input(bsdf, ("Transmission Weight", "Transmission"), float(spec["transmission_weight"]))
        if "emission_color" in spec:
            ec = spec["emission_color"]
            if len(ec) == 3:
                ec = [*ec, 1.0]
            set_bsdf_input(bsdf, ("Emission Color", "Emission"), tuple(float(c) for c in ec))
        if "emission_strength" in spec:
            set_bsdf_input(bsdf, ("Emission Strength",), float(spec["emission_strength"]))
        created[name] = mat
    return created


def finalize_bmesh(
    bm: bmesh.types.BMesh,
    smooth_angle_deg: float,
    triangulate_ngons: bool = True,
) -> bpy.types.Mesh:
    bmesh.ops.remove_doubles(bm, verts=bm.verts, dist=1e-5)
    if triangulate_ngons:
        ngons = [f for f in bm.faces if len(f.verts) > 4]
        if ngons:
            bmesh.ops.triangulate(bm, faces=ngons)
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    angle_rad = math.radians(smooth_angle_deg)
    for f in bm.faces:
        f.smooth = True
    for e in bm.edges:
        if len(e.link_faces) == 2:
            ang = abs(e.calc_face_angle(0.0))
            e.smooth = ang <= angle_rad
        else:
            e.smooth = False
    mesh = bpy.data.meshes.new("PartMesh")
    bm.to_mesh(mesh)
    bm.free()
    return mesh


def build_lathe_bmesh(part: dict) -> bmesh.types.BMesh:
    points = part["points"]
    segments = int(part.get("segments", 48))
    close_caps = bool(part.get("close_caps", True))
    bm = bmesh.new()

    prof_verts = [bm.verts.new((float(r), 0.0, float(z))) for r, z in points]
    for i in range(len(prof_verts) - 1):
        bm.edges.new((prof_verts[i], prof_verts[i + 1]))

    bmesh.ops.spin(
        bm,
        geom=list(bm.verts) + list(bm.edges),
        cent=(0.0, 0.0, 0.0),
        axis=(0.0, 0.0, 1.0),
        angle=math.tau,
        steps=segments,
        use_merge=True,
    )
    bmesh.ops.remove_doubles(bm, verts=bm.verts, dist=1e-5)

    if close_caps:
        # Close circular boundary loops at top/bottom when radial endpoint > 0
        boundary_edges = [e for e in bm.edges if e.is_boundary]
        if boundary_edges:
            bmesh.ops.holes_fill(bm, edges=boundary_edges, sides=0)
    return bm


def build_extrude_profile_bmesh(part: dict) -> bmesh.types.BMesh:
    pts = part["points"]
    depth = float(part["depth"])
    center_z = bool(part.get("center_z", True))
    z0 = -depth * 0.5 if center_z else 0.0
    z1 = depth * 0.5 if center_z else depth

    bm = bmesh.new()
    bot = [bm.verts.new((float(x), float(y), z0)) for x, y in pts]
    top = [bm.verts.new((float(x), float(y), z1)) for x, y in pts]
    bm.faces.new(list(reversed(bot)))
    bm.faces.new(top)
    n = len(pts)
    for i in range(n):
        j = (i + 1) % n
        bm.faces.new((bot[i], bot[j], top[j], top[i]))
    return bm


def build_box_bmesh(part: dict) -> bmesh.types.BMesh:
    sx, sy, sz = [float(v) for v in part["size"]]
    bm = bmesh.new()
    mat = Matrix.Diagonal((sx, sy, sz, 1.0))
    bmesh.ops.create_cube(bm, size=1.0, matrix=mat)
    return bm


def build_cylinder_bmesh(part: dict) -> bmesh.types.BMesh:
    r1 = float(part["radius"])
    r2 = float(part.get("radius_top", r1))
    depth = float(part["depth"])
    segs = int(part.get("segments", 32))
    cap = bool(part.get("cap_ends", True))
    bm = bmesh.new()
    bmesh.ops.create_cone(
        bm,
        cap_ends=cap,
        cap_tris=False,
        segments=segs,
        radius1=r1,
        radius2=r2,
        depth=depth,
    )
    return bm


def build_torus_bmesh(part: dict) -> bmesh.types.BMesh:
    R = float(part["major_radius"])
    r = float(part["minor_radius"])
    maj_seg = int(part.get("major_segments", 48))
    min_seg = int(part.get("minor_segments", 20))
    bm = bmesh.new()

    rings: list[list[bmesh.types.BMVert]] = []
    for i in range(maj_seg):
        u = math.tau * (i / maj_seg)
        cu, su = math.cos(u), math.sin(u)
        ring = []
        for j in range(min_seg):
            v = math.tau * (j / min_seg)
            cv, sv = math.cos(v), math.sin(v)
            x = (R + r * cv) * cu
            y = (R + r * cv) * su
            z = r * sv
            ring.append(bm.verts.new((x, y, z)))
        rings.append(ring)

    for i in range(maj_seg):
        ni = (i + 1) % maj_seg
        for j in range(min_seg):
            nj = (j + 1) % min_seg
            bm.faces.new((rings[i][j], rings[ni][j], rings[ni][nj], rings[i][nj]))
    return bm


def build_tube_sweep_object(part: dict, smooth_angle_deg: float) -> bpy.types.Object:
    pts = part["points"]
    radius = float(part["radius"])
    resolution = int(part.get("resolution", 8))
    bevel_res = int(part.get("bevel_resolution", 6))
    spline_type = str(part.get("spline_type", "NURBS")).upper()

    cdata = bpy.data.curves.new(part["name"] + "_Curve", type="CURVE")
    cdata.dimensions = "3D"
    cdata.resolution_u = resolution
    cdata.bevel_depth = radius
    cdata.bevel_resolution = bevel_res
    cdata.use_fill_caps = bool(part.get("fill_caps", True))

    spline = cdata.splines.new(spline_type)
    spline.points.add(len(pts) - 1)
    for idx, p in enumerate(pts):
        spline.points[idx].co = (float(p[0]), float(p[1]), float(p[2]), 1.0)
    if spline_type == "NURBS":
        spline.use_endpoint_u = True
        spline.order_u = min(4, len(pts))
    if bool(part.get("cyclic", False)):
        spline.use_cyclic_u = True

    cobj = bpy.data.objects.new(part["name"], cdata)
    bpy.context.scene.collection.objects.link(cobj)

    if bool(part.get("convert_to_mesh", True)):
        depsgraph = bpy.context.evaluated_depsgraph_get()
        eval_obj = cobj.evaluated_get(depsgraph)
        bm = bmesh.new()
        bm.from_mesh(eval_obj.to_mesh())
        eval_obj.to_mesh_clear()
        mesh = finalize_bmesh(bm, smooth_angle_deg)
        mesh.name = part["name"] + "_Mesh"
        bpy.data.objects.remove(cobj, do_unlink=True)
        bpy.data.curves.remove(cdata)
        return bpy.data.objects.new(part["name"], mesh)

    return cobj


def import_cad_object(part: dict, smooth_angle_deg: float) -> bpy.types.Object:
    fp = Path(part["filepath"])
    if not fp.is_file():
        raise FileNotFoundError(f"CAD/mesh import not found: {fp}")
    ext = fp.suffix.lower()
    before = set(bpy.data.objects)
    if ext in (".glb", ".gltf"):
        bpy.ops.import_scene.gltf(filepath=str(fp))
    elif ext == ".obj":
        bpy.ops.wm.obj_import(filepath=str(fp))
    elif ext == ".stl":
        bpy.ops.wm.stl_import(filepath=str(fp))
    elif ext == ".fbx":
        bpy.ops.import_scene.fbx(filepath=str(fp))
    else:
        raise ValueError(f"Unsupported CAD/mesh format: {ext}")

    new_objs = [o for o in bpy.data.objects if o not in before and o.type == "MESH"]
    if not new_objs:
        raise RuntimeError(f"No mesh objects imported from {fp}")

    bm = bmesh.new()
    scale_f = float(part.get("scale_factor", 1.0))
    scale_mat = Matrix.Scale(scale_f, 4)
    for o in new_objs:
        tmp = o.data.copy()
        tmp.transform(scale_mat @ o.matrix_world)
        bm.from_mesh(tmp)
        bpy.data.meshes.remove(tmp)
        bpy.data.objects.remove(o, do_unlink=True)

    mesh = finalize_bmesh(bm, smooth_angle_deg)
    mesh.name = part["name"] + "_Mesh"
    return bpy.data.objects.new(part["name"], mesh)


def create_part_object(part: dict, default_smooth_deg: float) -> bpy.types.Object:
    ptype = part["type"]
    smooth_deg = float(part.get("smooth_angle_deg", default_smooth_deg))

    if ptype == "tube_sweep":
        obj = build_tube_sweep_object(part, smooth_deg)
    elif ptype == "cad_import":
        obj = import_cad_object(part, smooth_deg)
    else:
        builders = {
            "lathe": build_lathe_bmesh,
            "extrude_profile": build_extrude_profile_bmesh,
            "box": build_box_bmesh,
            "cylinder": build_cylinder_bmesh,
            "torus": build_torus_bmesh,
        }
        if ptype not in builders:
            raise ValueError(f"Unknown part type: {ptype}")
        bm = builders[ptype](part)
        if "bake_scale" in part:
            sx, sy, sz = [float(v) for v in part["bake_scale"]]
            bmesh.ops.scale(bm, vec=(sx, sy, sz), verts=bm.verts)
        mesh = finalize_bmesh(bm, smooth_deg)
        mesh.name = part["name"] + "_Mesh"
        obj = bpy.data.objects.new(part["name"], mesh)

    loc = part.get("location", [0.0, 0.0, 0.0])
    rot = part.get("rotation_deg", [0.0, 0.0, 0.0])
    obj.location = Vector([float(v) for v in loc])
    obj.rotation_euler = Euler([math.radians(float(a)) for a in rot], "XYZ")
    obj.scale = (1.0, 1.0, 1.0)
    return obj


def apply_modifier_stack(
    obj: bpy.types.Object,
    mods: list[dict],
    all_parts: dict[str, bpy.types.Object],
    cutters_col: bpy.types.Collection,
) -> None:
    for idx, mspec in enumerate(mods):
        mtype = mspec["type"].lower()
        mname = mspec.get("name", f"{mtype}_{idx}")

        if mtype == "mirror":
            mod = obj.modifiers.new(mname, "MIRROR")
            axis = str(mspec.get("axis", "X")).upper()
            mod.use_axis = ("X" in axis, "Y" in axis, "Z" in axis)
            mod.use_clip = bool(mspec.get("use_clip", True))
            mod.use_bisect_axis = (
                bool(mspec.get("use_bisect", False)) and "X" in axis,
                bool(mspec.get("use_bisect", False)) and "Y" in axis,
                bool(mspec.get("use_bisect", False)) and "Z" in axis,
            )
            mod.merge_threshold = float(mspec.get("merge_threshold", 1e-4))

        elif mtype == "solidify":
            mod = obj.modifiers.new(mname, "SOLIDIFY")
            mod.thickness = float(mspec["thickness"])
            mod.offset = float(mspec.get("offset", -1.0))
            mod.use_even_offset = bool(mspec.get("use_even_offset", True))

        elif mtype == "boolean":
            cutter_name = mspec["cutter"]
            cutter_obj = all_parts.get(cutter_name)
            if cutter_obj is None:
                raise KeyError(f"Boolean cutter object '{cutter_name}' not found")
            mod = obj.modifiers.new(mname, "BOOLEAN")
            mod.operation = str(mspec.get("operation", "DIFFERENCE")).upper()
            mod.object = cutter_obj
            solver = str(mspec.get("solver", "MANIFOLD")).upper()
            try:
                mod.solver = solver
            except TypeError:
                mod.solver = "EXACT"

        elif mtype == "bevel":
            mod = obj.modifiers.new(mname, "BEVEL")
            mod.width = float(mspec.get("width", 0.002))
            mod.segments = int(mspec.get("segments", 2))
            mod.limit_method = str(mspec.get("limit_method", "ANGLE")).upper()
            mod.angle_limit = math.radians(float(mspec.get("angle_limit_deg", 30.0)))
            mod.miter_outer = str(mspec.get("miter_outer", "MITER_ARC")).upper()
            mod.use_clamp_overlap = bool(mspec.get("use_clamp_overlap", True))
            mod.harden_normals = bool(mspec.get("harden_normals", False))

        elif mtype == "array":
            mod = obj.modifiers.new(mname, "ARRAY")
            if "radial_count" in mspec:
                rcount = int(mspec["radial_count"])
                raxis = str(mspec.get("radial_axis", "Z")).upper()
                rcenter = Vector([float(v) for v in mspec.get("radial_center", [0.0, 0.0, 0.0])])
                empty = bpy.data.objects.new(f"ARR_{obj.name}_{idx}", None)
                empty.empty_display_type = "PLAIN_AXES"
                empty.empty_display_size = 0.05
                bpy.context.view_layer.update()
                rot_mat = Matrix.Rotation(math.tau / rcount, 4, raxis)
                world_rot = Matrix.Translation(rcenter) @ rot_mat @ Matrix.Translation(-rcenter)
                empty.matrix_world = world_rot @ obj.matrix_world
                cutters_col.objects.link(empty)
                mod.count = rcount
                mod.use_relative_offset = False
                mod.use_constant_offset = False
                mod.use_object_offset = True
                mod.offset_object = empty
            else:
                mod.count = int(mspec.get("count", 2))
                if "constant_offset" in mspec:
                    mod.use_relative_offset = False
                    mod.use_constant_offset = True
                    mod.constant_offset_displace = tuple(float(v) for v in mspec["constant_offset"])
                else:
                    mod.use_relative_offset = True
                    mod.relative_offset_displace = tuple(
                        float(v) for v in mspec.get("relative_offset", [1.0, 0.0, 0.0])
                    )

        elif mtype == "subsurf":
            mod = obj.modifiers.new(mname, "SUBSURF")
            mod.levels = int(mspec.get("levels", 1))
            mod.render_levels = int(mspec.get("render_levels", 2))

        elif mtype == "weighted_normal":
            mod = obj.modifiers.new(mname, "WEIGHTED_NORMAL")
            mod.keep_sharp = bool(mspec.get("keep_sharp", True))

        elif mtype == "triangulate":
            mod = obj.modifiers.new(mname, "TRIANGULATE")
            mod.min_vertices = int(mspec.get("min_vertices", 5))
            mod.ngon_method = str(mspec.get("ngon_method", "BEAUTY")).upper()
            mod.quad_method = str(mspec.get("quad_method", "SHORTEST_DIAGONAL")).upper()
            mod.keep_custom_normals = bool(mspec.get("keep_custom_normals", True))

        else:
            raise ValueError(f"Unsupported modifier type: {mtype}")


def ensure_uvs(objects: list[bpy.types.Object]) -> None:
    mesh_objs = [o for o in objects if o.type == "MESH" and len(o.data.polygons) > 0]
    if not mesh_objs:
        return
    for obj in mesh_objs:
        bm = bmesh.new()
        bm.from_mesh(obj.data)
        uv_tools.mark_analytic_seams(bm, sharp_angle_deg=42.0, cut_dir=(0.0, 1.0, 0.0))
        bm.to_mesh(obj.data)
        bm.free()
    uv_tools.unwrap_and_pack_atlas(mesh_objs, margin=0.005, unwrap_method="MINIMUM_STRETCH")


def compute_collection_world_bbox(col: bpy.types.Collection) -> tuple[Vector, Vector]:
    depsgraph = bpy.context.evaluated_depsgraph_get()
    min_v = Vector((float("inf"), float("inf"), float("inf")))
    max_v = Vector((float("-inf"), float("-inf"), float("-inf")))
    found = False
    for obj in col.objects:
        if obj.type != "MESH" or obj.hide_render:
            continue
        eval_obj = obj.evaluated_get(depsgraph)
        mesh = eval_obj.to_mesh()
        if len(mesh.vertices) > 0:
            found = True
            mat = eval_obj.matrix_world
            for v in mesh.vertices:
                wp = mat @ v.co
                min_v.x = min(min_v.x, wp.x)
                min_v.y = min(min_v.y, wp.y)
                min_v.z = min(min_v.z, wp.z)
                max_v.x = max(max_v.x, wp.x)
                max_v.y = max(max_v.y, wp.y)
                max_v.z = max(max_v.z, wp.z)
        eval_obj.to_mesh_clear()
    if not found:
        return Vector((0.0, 0.0, 0.0)), Vector((0.0, 0.0, 0.0))
    return min_v, max_v


def main() -> int:
    args = parse_args()
    recipe_path = Path(args.recipe).resolve()
    out_blend = Path(args.out_blend).resolve()
    out_blend.parent.mkdir(parents=True, exist_ok=True)

    recipe = json.loads(recipe_path.read_text(encoding="utf-8"))

    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    scene.unit_settings.system = "METRIC"
    scene.unit_settings.scale_length = 1.0

    asset_col_name = recipe.get("collection", "Asset")
    asset_col = ensure_collection(asset_col_name, scene.collection)
    cutters_col = ensure_collection("Cutters", scene.collection)
    aaa_mode = bool(recipe.get("aaa_mode", False))
    hp_col = ensure_collection("HighPoly_Source", scene.collection) if aaa_mode else None
    cage_col = ensure_collection("Bake_Cage", scene.collection) if aaa_mode else None

    materials = build_materials(recipe.get("materials", {}))
    aaa_mat = aaa_tools.build_color_id_preview_material(recipe.get("single_atlas_material", "M_HeroProp_AAA")) if aaa_mode else None
    default_smooth = float(recipe.get("smooth_angle_deg", 35.0))

    all_parts: dict[str, bpy.types.Object] = {}
    asset_objs: list[bpy.types.Object] = []

    # Pass 1: Create all objects & place into Asset or Cutters
    for pspec in recipe.get("parts", []):
        obj = create_part_object(pspec, default_smooth)
        role = str(pspec.get("role", "asset")).lower()
        if role == "cutter":
            cutters_col.objects.link(obj)
            obj.display_type = "WIRE"
            obj.hide_render = True
            obj.hide_viewport = True
        else:
            if aaa_mode and not obj.name.endswith("_low"):
                obj.name = f"{aaa_tools.strip_aaa_suffix(obj.name)}_low"
            asset_col.objects.link(obj)
            asset_objs.append(obj)
            if "color_id" in pspec:
                rgba = aaa_tools.resolve_color_id(pspec["color_id"])
                aaa_tools.assign_vertex_color_id(obj.data, rgba)
                obj["aaa_color_id"] = list(rgba)
            if aaa_mat is not None and recipe.get("single_atlas_material"):
                obj.data.materials.append(aaa_mat)
            else:
                mat_name = pspec.get("material")
                if mat_name:
                    if mat_name not in materials:
                        raise KeyError(f"Material '{mat_name}' missing from recipe.materials")
                    obj.data.materials.append(materials[mat_name])
        all_parts[pspec["name"]] = obj

    # Pass 2: Attach live modifier stacks (after all cutters exist)
    for pspec in recipe.get("parts", []):
        mods = pspec.get("modifiers", [])
        if mods:
            apply_modifier_stack(all_parts[pspec["name"]], mods, all_parts, cutters_col)

    # Pass 2b: Optional AAA High-Poly sculpt + Bake Cage companions
    if aaa_mode and hp_col is not None and cage_col is not None:
        for pspec in recipe.get("parts", []):
            if str(pspec.get("role", "asset")).lower() == "cutter":
                continue
            low_obj = all_parts[pspec["name"]]
            sculpt_profile = pspec.get("highpoly_sculpt")
            if sculpt_profile:
                rgba = tuple(low_obj["aaa_color_id"]) if "aaa_color_id" in low_obj else None
                aaa_tools.create_highpoly_companion(
                    low_obj,
                    hp_col,
                    sculpt_profile=str(sculpt_profile),
                    voxel_size=float(pspec.get("highpoly_voxel_size", 0.0008)),
                    color_id_rgba=rgba,
                )
            if pspec.get("create_cage", True):
                aaa_tools.create_bake_cage_companion(
                    low_obj,
                    cage_col,
                    push_dist=float(pspec.get("cage_push_m", 0.0032)),
                )

    # Pass 3: Generate clean baseline UVs for all Asset meshes
    ensure_uvs(asset_objs)

    # Pass 4: Auto-center XY & ground Z_min = 0.0 across Asset + Cutters + HighPoly + Cage together
    bpy.context.view_layer.update()
    if recipe.get("auto_ground", True) or recipe.get("center_xy", True):
        min_v, max_v = compute_collection_world_bbox(asset_col)
        dx = -0.5 * (min_v.x + max_v.x) if recipe.get("center_xy", True) else 0.0
        dy = -0.5 * (min_v.y + max_v.y) if recipe.get("center_xy", True) else 0.0
        dz = -min_v.z if recipe.get("auto_ground", True) else 0.0
        shift = Vector((dx, dy, dz))
        sync_objs = list(asset_col.objects) + list(cutters_col.objects)
        if hp_col is not None:
            sync_objs += list(hp_col.objects)
        if cage_col is not None:
            sync_objs += list(cage_col.objects)
        for obj in sync_objs:
            obj.location += shift
        bpy.context.view_layer.update()

    min_v, max_v = compute_collection_world_bbox(asset_col)
    dims = max_v - min_v
    bpy.ops.wm.save_as_mainfile(filepath=str(out_blend))
    print(
        f"[route_hardsurface] Built {len(asset_objs)} parts -> {out_blend} | "
        f"dims=({dims.x:.3f}, {dims.y:.3f}, {dims.z:.3f})m | z_min={min_v.z:.4f}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
