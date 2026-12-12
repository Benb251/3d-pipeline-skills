"""Route B: High-Poly / 3D-Gen Mesh Cleanup, Retopo, UV Unwrap, and Cycles GPU OPTIX Baking."""

from __future__ import annotations

import argparse
import json
import math
import sys
from pathlib import Path

import bmesh
import bpy
from mathutils import Vector


def parse_args() -> argparse.Namespace:
    argv = sys.argv[sys.argv.index("--") + 1 :] if "--" in sys.argv else []
    parser = argparse.ArgumentParser(description="Clean, retopo, unwrap, and bake high-poly input mesh")
    parser.add_argument("--input", required=True, help="Input mesh (.glb/.gltf/.obj/.fbx/.stl/.blend)")
    parser.add_argument("--config", required=True, help="Path to cleanup_config.json")
    parser.add_argument("--out-blend", required=True, help="Output .blend path")
    parser.add_argument("--bake-dir", default=None, help="Directory to write baked texture PNGs")
    return parser.parse_args(argv)


def configure_cycles_gpu(samples: int) -> str:
    scene = bpy.context.scene
    scene.render.engine = "CYCLES"
    scene.cycles.samples = samples
    prefs = bpy.context.preferences.addons["cycles"].preferences
    for backend in ("OPTIX", "CUDA"):
        try:
            prefs.compute_device_type = backend
            devs = prefs.get_devices_for_type(backend)
            used = False
            for d in devs:
                is_gpu = d.type == backend
                d.use = is_gpu
                used = used or is_gpu
            if used:
                scene.cycles.device = "GPU"
                return backend
        except Exception:
            continue
    scene.cycles.device = "CPU"
    return "CPU"


def import_source_meshes(input_path: Path) -> list[bpy.types.Object]:
    ext = input_path.suffix.lower()
    before = set(bpy.data.objects)
    if ext in (".glb", ".gltf"):
        bpy.ops.import_scene.gltf(filepath=str(input_path))
    elif ext == ".obj":
        bpy.ops.wm.obj_import(filepath=str(input_path))
    elif ext == ".fbx":
        bpy.ops.import_scene.fbx(filepath=str(input_path))
    elif ext == ".stl":
        bpy.ops.wm.stl_import(filepath=str(input_path))
    elif ext == ".blend":
        with bpy.data.libraries.load(str(input_path), link=False) as (data_from, data_to):
            data_to.objects = list(data_from.objects)
        for obj in data_to.objects:
            if obj is not None:
                bpy.context.scene.collection.objects.link(obj)
    else:
        raise ValueError(f"Unsupported input format: {ext}")

    return [o for o in bpy.data.objects if o not in before and o.type == "MESH"]


def world_bbox(obj: bpy.types.Object) -> tuple[Vector, Vector]:
    mat = obj.matrix_world
    min_v = Vector((float("inf"), float("inf"), float("inf")))
    max_v = Vector((float("-inf"), float("-inf"), float("-inf")))
    for v in obj.data.vertices:
        wp = mat @ v.co
        min_v.x = min(min_v.x, wp.x)
        min_v.y = min(min_v.y, wp.y)
        min_v.z = min(min_v.z, wp.z)
        max_v.x = max(max_v.x, wp.x)
        max_v.y = max(max_v.y, wp.y)
        max_v.z = max(max_v.z, wp.z)
    return min_v, max_v


def clean_mesh_geometry(obj: bpy.types.Object, merge_dist: float, fill_holes_sides: int) -> None:
    bm = bmesh.new()
    bm.from_mesh(obj.data)
    bmesh.ops.remove_doubles(bm, verts=bm.verts, dist=merge_dist)
    loose_verts = [v for v in bm.verts if not v.link_edges]
    if loose_verts:
        bmesh.ops.delete(bm, geom=loose_verts, context="VERTS")
    if fill_holes_sides > 0:
        b_edges = [e for e in bm.edges if e.is_boundary]
        if b_edges:
            bmesh.ops.holes_fill(bm, edges=b_edges, sides=fill_holes_sides)
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    for f in bm.faces:
        f.smooth = True
    bm.to_mesh(obj.data)
    bm.free()
    obj.data.update()


def set_smooth_shading(obj: bpy.types.Object) -> None:
    for p in obj.data.polygons:
        p.use_smooth = True


def apply_voxel_decimate(obj: bpy.types.Object, target_faces: int) -> None:
    min_v, max_v = world_bbox(obj)
    diag = (max_v - min_v).length
    vox = obj.modifiers.new("VoxCleanup", "REMESH")
    vox.mode = "VOXEL"
    vox.voxel_size = max(diag / 160.0, 1e-4)
    vox.use_smooth_shade = True

    bpy.ops.object.select_all(action="DESELECT")
    obj.select_set(True)
    bpy.context.view_layer.objects.active = obj
    bpy.ops.object.modifier_apply(modifier=vox.name)

    cur_faces = max(len(obj.data.polygons), 1)
    if cur_faces > target_faces:
        dec = obj.modifiers.new("DecimateTarget", "DECIMATE")
        dec.decimate_type = "COLLAPSE"
        dec.ratio = max(0.01, min(1.0, float(target_faces) / float(cur_faces)))
        bpy.ops.object.modifier_apply(modifier=dec.name)
    set_smooth_shading(obj)


def retopologize(obj: bpy.types.Object, mode: str, target_faces: int) -> str:
    bpy.ops.object.select_all(action="DESELECT")
    obj.select_set(True)
    bpy.context.view_layer.objects.active = obj

    if mode == "quadriflow":
        try:
            res = bpy.ops.object.quadriflow_remesh(
                use_mesh_symmetry=False,
                use_preserve_sharp=True,
                use_preserve_boundary=True,
                preserve_attributes=False,
                smooth_normals=True,
                mode="FACES",
                target_faces=target_faces,
            )
            if "FINISHED" in res and len(obj.data.polygons) > 16:
                set_smooth_shading(obj)
                return "quadriflow"
        except Exception as exc:
            print(f"[route_mesh_cleanup] Direct quadriflow failed ({exc}); pre-conditioning with voxel remesh...")

        # Pre-condition non-manifold/intersecting shells into watertight volume then retry Quadriflow
        min_v, max_v = world_bbox(obj)
        diag = (max_v - min_v).length
        vox = obj.modifiers.new("PreVox", "REMESH")
        vox.mode = "VOXEL"
        vox.voxel_size = max(diag / 160.0, 1e-4)
        bpy.ops.object.modifier_apply(modifier=vox.name)
        try:
            res = bpy.ops.object.quadriflow_remesh(
                use_mesh_symmetry=False,
                use_preserve_sharp=False,
                use_preserve_boundary=False,
                preserve_attributes=False,
                smooth_normals=True,
                mode="FACES",
                target_faces=target_faces,
            )
            if "FINISHED" in res and len(obj.data.polygons) > 16:
                set_smooth_shading(obj)
                return "voxel_then_quadriflow"
        except Exception as exc:
            print(f"[route_mesh_cleanup] Quadriflow fallback to voxel_decimate ({exc})")

        apply_voxel_decimate(obj, target_faces)
        return "voxel_decimate_fallback"

    if mode == "voxel_decimate":
        apply_voxel_decimate(obj, target_faces)
        return "voxel_decimate"

    if mode == "decimate_preserve":
        cur_faces = max(len(obj.data.polygons), 1)
        if cur_faces > target_faces:
            dec = obj.modifiers.new("DecimateTarget", "DECIMATE")
            dec.decimate_type = "COLLAPSE"
            dec.ratio = max(0.01, min(1.0, float(target_faces) / float(cur_faces)))
            bpy.ops.object.modifier_apply(modifier=dec.name)
        set_smooth_shading(obj)
        return "decimate_preserve"

    raise ValueError(f"Unsupported retopo_mode: {mode}")


def unwrap_lowpoly(obj: bpy.types.Object) -> None:
    while len(obj.data.uv_layers) > 0:
        obj.data.uv_layers.remove(obj.data.uv_layers[0])
    obj.data.uv_layers.new(name="UVMap")
    bpy.ops.object.select_all(action="DESELECT")
    obj.select_set(True)
    bpy.context.view_layer.objects.active = obj
    bpy.ops.object.mode_set(mode="EDIT")
    bpy.ops.mesh.select_all(action="SELECT")
    bpy.ops.uv.smart_project(angle_limit=math.radians(66.0), island_margin=0.012, scale_to_bounds=False)
    bpy.ops.uv.pack_islands(margin=0.005, margin_method="FRACTION", rotate=True, scale=True, shape_method="CONCAVE")
    bpy.ops.object.mode_set(mode="OBJECT")


def ensure_bsdf_mat(name: str) -> tuple[bpy.types.Material, bpy.types.NodeTree, bpy.types.Node]:
    mat = bpy.data.materials.new(name)
    if mat.node_tree is None:
        mat.use_nodes = True
    nt = mat.node_tree
    bsdf = nt.nodes.get("Principled BSDF")
    if bsdf is None:
        nt.nodes.clear()
        out = nt.nodes.new("ShaderNodeOutputMaterial")
        bsdf = nt.nodes.new("ShaderNodeBsdfPrincipled")
        nt.links.new(bsdf.outputs["BSDF"], out.inputs["Surface"])
    return mat, nt, bsdf


def bake_maps(
    high_obj: bpy.types.Object,
    low_obj: bpy.types.Object,
    asset_name: str,
    bake_dir: Path,
    maps_to_bake: list[str],
    res: int,
    cage_extrusion: float,
    samples: int,
) -> dict[str, str]:
    bake_dir.mkdir(parents=True, exist_ok=True)
    backend = configure_cycles_gpu(samples)
    scene = bpy.context.scene
    scene.render.bake.use_selected_to_active = True
    scene.render.bake.cage_extrusion = cage_extrusion
    scene.render.bake.max_ray_distance = cage_extrusion * 2.5
    scene.render.bake.margin = 12
    scene.render.bake.use_clear = True

    mat, nt, bsdf = ensure_bsdf_mat(f"{asset_name}_BakedPBR")
    low_obj.data.materials.clear()
    low_obj.data.materials.append(mat)

    # Ensure high_obj has at least a neutral material if none for DIFFUSE bake
    if len(high_obj.data.materials) == 0:
        h_mat, _, h_bsdf = ensure_bsdf_mat(f"{asset_name}_HighFallback")
        h_bsdf.inputs["Base Color"].default_value = (0.72, 0.70, 0.66, 1.0)
        high_obj.data.materials.append(h_mat)

    baked_paths: dict[str, str] = {}
    baked_images: dict[str, bpy.types.Image] = {}

    for mtype in maps_to_bake:
        mkey = mtype.lower()
        is_color = mkey == "base_color"
        img = bpy.data.images.new(f"{asset_name}_{mkey}", width=res, height=res, alpha=False)
        img.colorspace_settings.name = "sRGB" if is_color else "Non-Color"

        bake_node = nt.nodes.new("ShaderNodeTexImage")
        bake_node.image = img
        bake_node.location = (-600, 0)
        for n in nt.nodes:
            n.select = False
        bake_node.select = True
        nt.nodes.active = bake_node

        high_obj.hide_set(False)
        high_obj.hide_render = False
        low_obj.hide_set(False)
        low_obj.hide_render = False
        bpy.ops.object.select_all(action="DESELECT")
        high_obj.select_set(True)
        low_obj.select_set(True)
        bpy.context.view_layer.objects.active = low_obj

        if mkey == "normal":
            scene.render.bake.normal_space = "TANGENT"
            bpy.ops.object.bake(type="NORMAL")
        elif mkey == "ao":
            bpy.ops.object.bake(type="AO")
        elif mkey == "base_color":
            scene.render.bake.use_pass_direct = False
            scene.render.bake.use_pass_indirect = False
            scene.render.bake.use_pass_color = True
            bpy.ops.object.bake(type="DIFFUSE")
        else:
            raise ValueError(f"Unsupported bake map: {mtype}")

        out_png = bake_dir / f"{asset_name}_{mkey}.png"
        img.filepath_raw = str(out_png)
        img.file_format = "PNG"
        img.save()
        img.pack()
        baked_paths[mkey] = str(out_png)
        baked_images[mkey] = img
        nt.nodes.remove(bake_node)

    # Wire final clean PBR material from baked images
    if "base_color" in baked_images and "ao" in baked_images:
        n_col = nt.nodes.new("ShaderNodeTexImage")
        n_col.image = baked_images["base_color"]
        n_col.location = (-560, 260)
        n_ao = nt.nodes.new("ShaderNodeTexImage")
        n_ao.image = baked_images["ao"]
        n_ao.location = (-560, 0)
        mix = nt.nodes.new("ShaderNodeMix")
        mix.data_type = "RGBA"
        mix.blend_type = "MULTIPLY"
        mix.inputs["Factor"].default_value = 0.65
        mix.location = (-260, 200)
        nt.links.new(n_col.outputs["Color"], mix.inputs[6])
        nt.links.new(n_ao.outputs["Color"], mix.inputs[7])
        nt.links.new(mix.outputs[2], bsdf.inputs["Base Color"])
    elif "base_color" in baked_images:
        n_col = nt.nodes.new("ShaderNodeTexImage")
        n_col.image = baked_images["base_color"]
        n_col.location = (-400, 220)
        nt.links.new(n_col.outputs["Color"], bsdf.inputs["Base Color"])
    elif "ao" in baked_images:
        n_ao = nt.nodes.new("ShaderNodeTexImage")
        n_ao.image = baked_images["ao"]
        n_ao.location = (-400, 220)
        nt.links.new(n_ao.outputs["Color"], bsdf.inputs["Base Color"])

    if "normal" in baked_images:
        n_norm = nt.nodes.new("ShaderNodeTexImage")
        n_norm.image = baked_images["normal"]
        n_norm.location = (-560, -280)
        norm_map = nt.nodes.new("ShaderNodeNormalMap")
        norm_map.space = "TANGENT"
        norm_map.location = (-260, -280)
        nt.links.new(n_norm.outputs["Color"], norm_map.inputs["Color"])
        nt.links.new(norm_map.outputs["Normal"], bsdf.inputs["Normal"])

    if "Roughness" in bsdf.inputs:
        bsdf.inputs["Roughness"].default_value = 0.36
    if "Coat Weight" in bsdf.inputs:
        bsdf.inputs["Coat Weight"].default_value = 0.2

    print(f"[route_mesh_cleanup] Baked {list(baked_paths.keys())} at {res}px using Cycles {backend}")
    return baked_paths


def main() -> int:
    args = parse_args()
    input_path = Path(args.input).resolve()
    cfg = json.loads(Path(args.config).resolve().read_text(encoding="utf-8"))
    out_blend = Path(args.out_blend).resolve()
    out_blend.parent.mkdir(parents=True, exist_ok=True)
    bake_dir = Path(args.bake_dir).resolve() if args.bake_dir else out_blend.parent / "textures"

    asset_name = cfg.get("asset_name", input_path.stem)
    target_height = float(cfg.get("target_height_m", 0.4))
    retopo_mode = str(cfg.get("retopo_mode", "quadriflow")).lower()
    target_faces = int(cfg.get("target_faces", 3500))
    merge_dist = float(cfg.get("merge_distance", 1e-5))
    fill_holes = int(cfg.get("fill_holes_sides", 0))
    bake_list = list(cfg.get("bake_maps", ["normal", "ao", "base_color"]))
    bake_res = int(cfg.get("bake_resolution", 2048))
    bake_samples = int(cfg.get("bake_samples", 32))
    cage_extrusion = float(cfg.get("cage_extrusion", 0.03))

    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    scene.unit_settings.system = "METRIC"
    scene.unit_settings.scale_length = 1.0

    imported = import_source_meshes(input_path)
    if not imported:
        raise RuntimeError(f"No mesh objects imported from {input_path}")

    # Apply transforms and join into single source mesh
    bpy.ops.object.select_all(action="DESELECT")
    for o in imported:
        o.select_set(True)
    bpy.context.view_layer.objects.active = imported[0]
    bpy.ops.object.transform_apply(location=True, rotation=True, scale=True)
    if len(imported) > 1 and cfg.get("join_meshes", True):
        bpy.ops.object.join()
    high_obj = bpy.context.view_layer.objects.active
    high_obj.name = f"{asset_name}_HighPoly"
    high_faces_raw = len(high_obj.data.polygons)

    clean_mesh_geometry(high_obj, merge_dist=merge_dist, fill_holes_sides=fill_holes)

    # Normalize scale to target_height_m, center XY, ground Z=0
    min_v, max_v = world_bbox(high_obj)
    cur_h = max(max_v.z - min_v.z, 1e-6)
    s_fac = target_height / cur_h
    high_obj.scale = (s_fac, s_fac, s_fac)
    bpy.ops.object.select_all(action="DESELECT")
    high_obj.select_set(True)
    bpy.context.view_layer.objects.active = high_obj
    bpy.ops.object.transform_apply(location=False, rotation=False, scale=True)

    min_v, max_v = world_bbox(high_obj)
    shift = Vector((-0.5 * (min_v.x + max_v.x), -0.5 * (min_v.y + max_v.y), -min_v.z))
    high_obj.location += shift
    bpy.ops.object.transform_apply(location=True, rotation=False, scale=False)

    # Organize collections
    hp_col = bpy.data.collections.new("HighPoly_Source")
    asset_col = bpy.data.collections.new("Asset")
    scene.collection.children.link(hp_col)
    scene.collection.children.link(asset_col)

    for c in list(high_obj.users_collection):
        c.objects.unlink(high_obj)
    hp_col.objects.link(high_obj)

    low_mesh = high_obj.data.copy()
    low_mesh.name = f"{asset_name}_Mesh"
    low_obj = bpy.data.objects.new(asset_name, low_mesh)
    asset_col.objects.link(low_obj)

    used_retopo = retopologize(low_obj, mode=retopo_mode, target_faces=target_faces)

    # Seal any tiny pinholes introduced by remeshing and ensure outward normals
    if bool(cfg.get("seal_retopo_holes", True)):
        bm = bmesh.new()
        bm.from_mesh(low_obj.data)
        b_edges = [e for e in bm.edges if e.is_boundary]
        if b_edges:
            fill_res = bmesh.ops.holes_fill(bm, edges=b_edges, sides=int(cfg.get("seal_hole_max_sides", 24)))
            filled_faces = [f for f in fill_res.get("faces", []) if len(f.verts) > 4]
            if filled_faces:
                bmesh.ops.triangulate(bm, faces=filled_faces)
        bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
        for f in bm.faces:
            f.smooth = True
        bm.to_mesh(low_obj.data)
        bm.free()
        low_obj.data.update()

    # Re-align both low_obj & high_obj to Z=0 after retopo so ground_z_offset_m == 0.0
    l_min, _ = world_bbox(low_obj)
    if abs(l_min.z) > 1e-5:
        dz = -l_min.z
        low_obj.location.z += dz
        high_obj.location.z += dz
        bpy.ops.object.select_all(action="DESELECT")
        low_obj.select_set(True)
        high_obj.select_set(True)
        bpy.context.view_layer.objects.active = low_obj
        bpy.ops.object.transform_apply(location=True, rotation=False, scale=False)

    unwrap_lowpoly(low_obj)

    baked_files = {}
    if bake_list:
        baked_files = bake_maps(
            high_obj=high_obj,
            low_obj=low_obj,
            asset_name=asset_name,
            bake_dir=bake_dir,
            maps_to_bake=bake_list,
            res=bake_res,
            cage_extrusion=cage_extrusion,
            samples=bake_samples,
        )

    high_obj.hide_render = True
    high_obj.hide_viewport = True

    bpy.ops.wm.save_as_mainfile(filepath=str(out_blend))

    meta = {
        "asset_name": asset_name,
        "input": str(input_path),
        "highpoly_raw_faces": high_faces_raw,
        "lowpoly_faces": len(low_obj.data.polygons),
        "retopo_requested": retopo_mode,
        "retopo_actual": used_retopo,
        "target_height_m": target_height,
        "baked_maps": baked_files,
        "out_blend": str(out_blend),
    }
    meta_path = out_blend.with_name(f"{out_blend.stem}_cleanup_meta.json")
    meta_path.write_text(json.dumps(meta, indent=2), encoding="utf-8")
    print(
        f"[route_mesh_cleanup] {high_faces_raw} -> {len(low_obj.data.polygons)} faces ({used_retopo}) -> {out_blend}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
