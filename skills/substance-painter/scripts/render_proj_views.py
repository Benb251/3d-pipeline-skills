"""
Multi-View Projection Guide & UV Geometry Baker for Blender 5.2 LTS (Cycles OPTIX).

Loads a low-poly FBX + baked HP mesh maps (Normal, AO, ID), bakes 2K UV world
position/normal/valid masks, renders 6 calibrated guide/depth/silhouette views,
verifies projection matrices against mesh vertices, and stitches 2x2 + 2x1 guide
grids for concept-driven hand-painted texture generation.
"""

from __future__ import annotations

import argparse
import json
import math
import sys
from pathlib import Path
from typing import Any, Dict, List, Tuple

import bpy
import numpy as np
from mathutils import Vector


VIEW_SPECS: List[Dict[str, Any]] = [
    {"name": "q0_front_34", "azimuth_deg": -36.0, "elevation_deg": 20.0},
    {"name": "q1_right_34", "azimuth_deg": 54.0, "elevation_deg": 18.0},
    {"name": "q2_back_34", "azimuth_deg": 144.0, "elevation_deg": 20.0},
    {"name": "q3_left_34", "azimuth_deg": -126.0, "elevation_deg": 18.0},
    {"name": "v4_top_front", "azimuth_deg": -36.0, "elevation_deg": 65.0},
    {"name": "v5_top_back", "azimuth_deg": 144.0, "elevation_deg": 65.0},
]

# sRGB ColorID colors baked by Painter Vertex Color ID -> neutral sRGB zone hints
ID_ZONE_COLORS: List[Tuple[Tuple[float, float, float], Tuple[float, float, float]]] = [
    ((0.98, 0.63, 0.25), (0.71, 0.33, 0.09)),  # wood -> #B55418
    ((0.92, 0.31, 0.75), (0.43, 0.23, 0.11)),  # leather -> #6E3A1C
    ((0.99, 0.95, 0.31), (0.72, 0.57, 0.28)),  # cord -> #B89248
    ((0.31, 0.70, 0.99), (0.41, 0.45, 0.51)),  # iron -> #687482
    ((0.38, 0.95, 0.53), (0.78, 0.68, 0.53)),  # horn -> #C8AE86
]


def _srgb_to_linear(c: float) -> float:
    return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4


def parse_args() -> argparse.Namespace:
    argv = sys.argv[sys.argv.index("--") + 1 :] if "--" in sys.argv else []
    parser = argparse.ArgumentParser(description="Bake UV geometry maps and render 6 calibrated projection guides.")
    parser.add_argument("--fbx", required=True, help="Input low-poly FBX mesh")
    parser.add_argument("--normal-map", required=True, help="Baked tangent-space normal map PNG")
    parser.add_argument("--ao-map", required=True, help="Baked ambient occlusion map PNG")
    parser.add_argument("--id-map", required=True, help="Baked ColorID map PNG")
    parser.add_argument("--out-dir", required=True, help="Output projection directory")
    parser.add_argument("--res", type=int, default=768, help="Per-view square render resolution")
    parser.add_argument("--uv-res", type=int, default=2048, help="UV geometry map resolution")
    parser.add_argument("--color-classes-json", default=None, help="Optional JSON list of {name, id_srgb, hint_srgb}")
    return parser.parse_args(argv)


def _configure_cycles_optix(res: int) -> str:
    scene = bpy.context.scene
    scene.render.engine = "CYCLES"
    scene.render.resolution_x = res
    scene.render.resolution_y = res
    scene.render.resolution_percentage = 100
    scene.render.image_settings.file_format = "PNG"
    scene.cycles.use_adaptive_sampling = False

    for d_name in ("OPTIX", "OPENIMAGEDENOISE"):
        try:
            scene.cycles.denoiser = d_name
            break
        except TypeError:
            continue

    prefs = bpy.context.preferences.addons["cycles"].preferences
    backend_used = "CPU"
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
                backend_used = backend
                break
        except Exception:
            continue
    if backend_used == "CPU":
        scene.cycles.device = "CPU"
    return backend_used


def _asset_meshes() -> List[bpy.types.Object]:
    return [o for o in bpy.context.scene.objects if o.type == "MESH" and not o.hide_render]


def _compute_bbox_and_radius(objs: List[bpy.types.Object]) -> Tuple[Vector, Vector, Vector, float, List[Vector]]:
    depsgraph = bpy.context.evaluated_depsgraph_get()
    min_v = Vector((float("inf"), float("inf"), float("inf")))
    max_v = Vector((float("-inf"), float("-inf"), float("-inf")))
    sample_verts: List[Vector] = []
    for obj in objs:
        ev = obj.evaluated_get(depsgraph)
        mesh = ev.to_mesh()
        m = ev.matrix_world
        step = max(1, len(mesh.vertices) // 30)
        for idx, v in enumerate(mesh.vertices):
            wp = m @ v.co
            min_v.x = min(min_v.x, wp.x)
            min_v.y = min(min_v.y, wp.y)
            min_v.z = min(min_v.z, wp.z)
            max_v.x = max(max_v.x, wp.x)
            max_v.y = max(max_v.y, wp.y)
            max_v.z = max(max_v.z, wp.z)
            if idx % step == 0:
                sample_verts.append(wp.copy())
        ev.to_mesh_clear()
    center = 0.5 * (min_v + max_v)
    radius = max(0.01, 0.5 * (max_v - min_v).length)
    return min_v, max_v, center, radius, sample_verts


def _ensure_single_mat(objs: List[bpy.types.Object], mat: bpy.types.Material) -> None:
    for obj in objs:
        obj.data.materials.clear()
        obj.data.materials.append(mat)


def _set_raw_color_management(depth_bits: str = "16", color_mode: str = "RGB") -> None:
    scene = bpy.context.scene
    scene.view_settings.view_transform = "Raw"
    scene.view_settings.look = "None"
    scene.view_settings.exposure = 0.0
    scene.render.image_settings.file_format = "PNG"
    scene.render.image_settings.color_mode = color_mode
    scene.render.image_settings.color_depth = depth_bits


def _bake_emit_map(
    objs: List[bpy.types.Object],
    mat: bpy.types.Material,
    img_name: str,
    uv_res: int,
    out_path: Path,
    float_buf: bool,
    color_mode: str,
    color_depth: str,
    margin: int,
) -> None:
    scene = bpy.context.scene
    scene.cycles.samples = 1
    scene.cycles.use_denoising = False
    scene.render.bake.margin = margin
    scene.render.bake.margin_type = "ADJACENT_FACES"
    scene.render.bake.use_clear = True

    img = bpy.data.images.new(
        img_name,
        width=uv_res,
        height=uv_res,
        alpha=False,
        float_buffer=float_buf,
    )
    img.colorspace_settings.name = "Non-Color"

    nt = mat.node_tree
    tex_node = nt.nodes.new("ShaderNodeTexImage")
    tex_node.image = img
    tex_node.location = (420, -240)
    nt.nodes.active = tex_node

    bpy.ops.object.select_all(action="DESELECT")
    for o in objs:
        o.select_set(True)
    bpy.context.view_layer.objects.active = objs[0]

    bpy.ops.object.bake(type="EMIT", use_clear=True, margin=margin)

    _set_raw_color_management(depth_bits=color_depth, color_mode=color_mode)
    img.save_render(filepath=str(out_path), scene=scene)
    bpy.data.images.remove(img)


def _build_world_pos_shader(mat: bpy.types.Material, bbox_min: Vector, bbox_span: Vector) -> None:
    nt = mat.node_tree
    nt.nodes.clear()
    out = nt.nodes.new("ShaderNodeOutputMaterial")
    emit = nt.nodes.new("ShaderNodeEmission")
    geom = nt.nodes.new("ShaderNodeNewGeometry")
    sub = nt.nodes.new("ShaderNodeVectorMath")
    sub.operation = "SUBTRACT"
    sub.inputs[1].default_value = (bbox_min.x, bbox_min.y, bbox_min.z)
    div = nt.nodes.new("ShaderNodeVectorMath")
    div.operation = "DIVIDE"
    div.inputs[1].default_value = (
        max(1e-5, bbox_span.x),
        max(1e-5, bbox_span.y),
        max(1e-5, bbox_span.z),
    )
    nt.links.new(geom.outputs["Position"], sub.inputs[0])
    nt.links.new(sub.outputs["Vector"], div.inputs[0])
    nt.links.new(div.outputs["Vector"], emit.inputs["Color"])
    nt.links.new(emit.outputs["Emission"], out.inputs["Surface"])


def _build_world_nrm_shader(mat: bpy.types.Material) -> None:
    nt = mat.node_tree
    nt.nodes.clear()
    out = nt.nodes.new("ShaderNodeOutputMaterial")
    emit = nt.nodes.new("ShaderNodeEmission")
    geom = nt.nodes.new("ShaderNodeNewGeometry")
    scale = nt.nodes.new("ShaderNodeVectorMath")
    scale.operation = "SCALE"
    scale.inputs["Scale"].default_value = 0.5
    add = nt.nodes.new("ShaderNodeVectorMath")
    add.operation = "ADD"
    add.inputs[1].default_value = (0.5, 0.5, 0.5)
    nt.links.new(geom.outputs["Normal"], scale.inputs[0])
    nt.links.new(scale.outputs["Vector"], add.inputs[0])
    nt.links.new(add.outputs["Vector"], emit.inputs["Color"])
    nt.links.new(emit.outputs["Emission"], out.inputs["Surface"])


def _build_flat_white_shader(mat: bpy.types.Material) -> None:
    nt = mat.node_tree
    nt.nodes.clear()
    out = nt.nodes.new("ShaderNodeOutputMaterial")
    emit = nt.nodes.new("ShaderNodeEmission")
    emit.inputs["Color"].default_value = (1.0, 1.0, 1.0, 1.0)
    nt.links.new(emit.outputs["Emission"], out.inputs["Surface"])


def _build_depth_shader(mat: bpy.types.Material, cam_pos: Vector, d_near: float, d_far: float) -> None:
    nt = mat.node_tree
    nt.nodes.clear()
    out = nt.nodes.new("ShaderNodeOutputMaterial")
    emit = nt.nodes.new("ShaderNodeEmission")
    geom = nt.nodes.new("ShaderNodeNewGeometry")
    dist = nt.nodes.new("ShaderNodeVectorMath")
    dist.operation = "DISTANCE"
    dist.inputs[1].default_value = (cam_pos.x, cam_pos.y, cam_pos.z)
    mr = nt.nodes.new("ShaderNodeMapRange")
    mr.clamp = True
    mr.inputs["From Min"].default_value = d_near
    mr.inputs["From Max"].default_value = d_far
    mr.inputs["To Min"].default_value = 0.0
    mr.inputs["To Max"].default_value = 1.0
    nt.links.new(geom.outputs["Position"], dist.inputs[0])
    nt.links.new(dist.outputs["Value"], mr.inputs["Value"])
    nt.links.new(mr.outputs["Result"], emit.inputs["Color"])
    nt.links.new(emit.outputs["Emission"], out.inputs["Surface"])


def _load_rgba_topdown(path: Path) -> np.ndarray:
    img = bpy.data.images.load(str(path), check_existing=False)
    try:
        w, h = int(img.size[0]), int(img.size[1])
        buf = np.empty(w * h * 4, dtype=np.float32)
        img.pixels.foreach_get(buf)
        return buf.reshape((h, w, 4))[::-1].copy()
    finally:
        bpy.data.images.remove(img)


def _save_rgba_png(arr_topdown: np.ndarray, out_path: Path, srgb: bool = True, color_mode: str = "RGB") -> None:
    scene = bpy.context.scene
    h, w = arr_topdown.shape[:2]
    if arr_topdown.shape[2] == 3:
        rgba = np.ones((h, w, 4), dtype=np.float32)
        rgba[..., :3] = arr_topdown
    else:
        rgba = arr_topdown.astype(np.float32)
    img = bpy.data.images.new("tmp_io", width=w, height=h, alpha=False, float_buffer=False)
    img.colorspace_settings.name = "sRGB" if srgb else "Non-Color"
    prev_vt = scene.view_settings.view_transform
    prev_look = scene.view_settings.look
    prev_exp = scene.view_settings.exposure
    prev_mode = scene.render.image_settings.color_mode
    prev_depth = scene.render.image_settings.color_depth
    try:
        img.pixels.foreach_set(np.clip(rgba[::-1], 0.0, 1.0).ravel())
        scene.view_settings.view_transform = "Standard" if srgb else "Raw"
        scene.view_settings.look = "None"
        scene.view_settings.exposure = 0.0
        scene.render.image_settings.file_format = "PNG"
        scene.render.image_settings.color_mode = color_mode
        scene.render.image_settings.color_depth = "8"
        img.save_render(filepath=str(out_path), scene=scene)
    finally:
        scene.view_settings.view_transform = prev_vt
        scene.view_settings.look = prev_look
        scene.view_settings.exposure = prev_exp
        scene.render.image_settings.color_mode = prev_mode
        scene.render.image_settings.color_depth = prev_depth
        bpy.data.images.remove(img)


def _build_guide_zone_albedo_uv(
    id_map_path: Path,
    ao_map_path: Path,
    out_path: Path,
    zone_colors: List[Tuple[Tuple[float, float, float], Tuple[float, float, float]]] | None = None,
) -> None:
    """Create a crisp 2K zone-hint texture from Painter ColorID + soft AO for guide renders."""
    id_arr = _load_rgba_topdown(id_map_path)[..., :3]
    ao_arr = _load_rgba_topdown(ao_map_path)[..., 0]

    palette = zone_colors if zone_colors else ID_ZONE_COLORS
    src_cols = np.array([c[0] for c in palette], dtype=np.float32)
    dst_cols = np.array([c[1] for c in palette], dtype=np.float32)

    diff = id_arr[..., None, :] - src_cols[None, None, :, :]
    d2 = np.sum(diff * diff, axis=-1)
    idx = np.argmin(d2, axis=-1)
    zone_rgb = dst_cols[idx]

    ao_factor = (0.65 + 0.35 * ao_arr)[..., None]
    out_rgb = np.clip(zone_rgb * ao_factor, 0.0, 1.0)
    _save_rgba_png(out_rgb, out_path, srgb=True, color_mode="RGB")


def _build_guide_shader(mat: bpy.types.Material, zone_albedo_path: Path, normal_map_path: Path) -> None:
    nt = mat.node_tree
    nt.nodes.clear()
    out = nt.nodes.new("ShaderNodeOutputMaterial")
    bsdf = nt.nodes.new("ShaderNodeBsdfPrincipled")
    bsdf.inputs["Roughness"].default_value = 0.78
    bsdf.inputs["Metallic"].default_value = 0.0

    tex_c = nt.nodes.new("ShaderNodeTexImage")
    img_c = bpy.data.images.load(str(zone_albedo_path), check_existing=True)
    img_c.colorspace_settings.name = "sRGB"
    tex_c.image = img_c

    tex_n = nt.nodes.new("ShaderNodeTexImage")
    img_n = bpy.data.images.load(str(normal_map_path), check_existing=True)
    img_n.colorspace_settings.name = "Non-Color"
    tex_n.image = img_n

    nrm = nt.nodes.new("ShaderNodeNormalMap")
    nrm.space = "TANGENT"
    nrm.inputs["Strength"].default_value = 0.90

    nt.links.new(tex_c.outputs["Color"], bsdf.inputs["Base Color"])
    nt.links.new(tex_n.outputs["Color"], nrm.inputs["Color"])
    nt.links.new(nrm.outputs["Normal"], bsdf.inputs["Normal"])
    nt.links.new(bsdf.outputs["BSDF"], out.inputs["Surface"])


def _setup_guide_world_and_lights(center: Vector, radius: float) -> List[bpy.types.Object]:
    scene = bpy.context.scene
    if scene.world is None:
        scene.world = bpy.data.worlds.new("Proj_World")
    w = scene.world
    w.use_nodes = True
    nt = w.node_tree
    nt.nodes.clear()
    out = nt.nodes.new("ShaderNodeOutputWorld")
    mix = nt.nodes.new("ShaderNodeMixShader")
    lp = nt.nodes.new("ShaderNodeLightPath")
    bg_env = nt.nodes.new("ShaderNodeBackground")
    bg_env.inputs["Color"].default_value = (0.45, 0.50, 0.48, 1.0)
    bg_env.inputs["Strength"].default_value = 1.15
    bg_cam = nt.nodes.new("ShaderNodeBackground")
    # Solid #162420 sRGB -> linear
    bg_cam.inputs["Color"].default_value = (
        _srgb_to_linear(0x16 / 255.0),
        _srgb_to_linear(0x24 / 255.0),
        _srgb_to_linear(0x20 / 255.0),
        1.0,
    )
    bg_cam.inputs["Strength"].default_value = 1.0
    nt.links.new(lp.outputs["Is Camera Ray"], mix.inputs["Fac"])
    nt.links.new(bg_env.outputs["Background"], mix.inputs[1])
    nt.links.new(bg_cam.outputs["Background"], mix.inputs[2])
    nt.links.new(mix.outputs["Shader"], out.inputs["Surface"])

    created: List[bpy.types.Object] = []
    light_defs = [
        ("Proj_Key", -40.0, 42.0, 3.0, (1.0, 0.97, 0.93)),
        ("Proj_Fill_R", 55.0, 22.0, 2.5, (0.90, 0.95, 1.0)),
        ("Proj_Fill_L", -130.0, 22.0, 2.3, (0.90, 0.96, 0.95)),
        ("Proj_Back", 145.0, 32.0, 2.5, (0.92, 0.98, 0.95)),
        ("Proj_Top", 0.0, 84.0, 2.2, (1.0, 1.0, 1.0)),
    ]
    dist = max(1.0, radius * 6.0)
    for lname, az_d, el_d, energy, col in light_defs:
        ld = bpy.data.lights.new(lname, type="AREA")
        ld.energy = energy * (dist * dist * 1.15)
        ld.size = max(0.8, radius * 6.0)
        ld.color = col
        if hasattr(ld, "use_shadow"):
            ld.use_shadow = False
        lo = bpy.data.objects.new(lname, ld)
        scene.collection.objects.link(lo)
        az = math.radians(az_d)
        el = math.radians(el_d)
        lo.location = center + Vector((
            dist * math.cos(el) * math.sin(az),
            -dist * math.cos(el) * math.cos(az),
            dist * math.sin(el),
        ))
        lo.rotation_euler = (center - lo.location).to_track_quat("-Z", "Y").to_euler()
        created.append(lo)
    return created


def _setup_depth_world() -> None:
    w = bpy.context.scene.world
    nt = w.node_tree
    nt.nodes.clear()
    out = nt.nodes.new("ShaderNodeOutputWorld")
    bg = nt.nodes.new("ShaderNodeBackground")
    bg.inputs["Color"].default_value = (1.0, 1.0, 1.0, 1.0)
    bg.inputs["Strength"].default_value = 1.0
    nt.links.new(bg.outputs["Background"], out.inputs["Surface"])


def _mat4_to_list(m: Any) -> List[List[float]]:
    return [[float(m[r][c]) for c in range(4)] for r in range(4)]


def _stitch_grid(paths: List[Path], cols: int, rows: int, out_path: Path) -> None:
    imgs = [_load_rgba_topdown(p) for p in paths]
    h, w, _ = imgs[0].shape
    canvas = np.zeros((rows * h, cols * w, 4), dtype=np.float32)
    for i, im in enumerate(imgs):
        r, c = divmod(i, cols)
        canvas[r * h : (r + 1) * h, c * w : (c + 1) * w, :] = im
    _save_rgba_png(canvas, out_path, srgb=True, color_mode="RGB")


def main() -> int:
    args = parse_args()
    out_dir = Path(args.out_dir).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)

    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.ops.import_scene.fbx(filepath=str(Path(args.fbx).resolve()))

    objs = _asset_meshes()
    if not objs:
        raise RuntimeError("No MESH objects loaded from FBX")

    backend = _configure_cycles_optix(args.res)
    bbox_min, bbox_max, center, radius, sample_verts = _compute_bbox_and_radius(objs)
    bbox_span = bbox_max - bbox_min

    bake_mat = bpy.data.materials.new("Proj_Bake_Temp")
    bake_mat.use_nodes = True
    _ensure_single_mat(objs, bake_mat)

    # 1. Bake 2K UV geometry maps
    _build_world_pos_shader(bake_mat, bbox_min, bbox_span)
    _bake_emit_map(objs, bake_mat, "uv_world_pos", args.uv_res, out_dir / "uv_world_pos.png", True, "RGB", "16", margin=4)

    _build_world_nrm_shader(bake_mat)
    _bake_emit_map(objs, bake_mat, "uv_world_nrm", args.uv_res, out_dir / "uv_world_nrm.png", True, "RGB", "16", margin=4)

    _build_flat_white_shader(bake_mat)
    _bake_emit_map(objs, bake_mat, "uv_valid_mask", args.uv_res, out_dir / "uv_valid_mask.png", False, "BW", "8", margin=0)

    # 2. Prepare zone albedo + camera rig
    zone_colors = None
    if args.color_classes_json:
        raw_cc = json.loads(Path(args.color_classes_json).read_text(encoding="utf-8"))
        zone_colors = [(tuple(c["id_srgb"]), tuple(c["hint_srgb"])) for c in raw_cc]
    zone_uv_path = out_dir / "zone_hint_uv.png"
    _build_guide_zone_albedo_uv(Path(args.id_map).resolve(), Path(args.ao_map).resolve(), zone_uv_path, zone_colors=zone_colors)

    cam_data = bpy.data.cameras.new("Proj_Cam")
    cam_data.lens = 55.0
    cam_data.sensor_width = 36.0
    cam_data.clip_start = 0.01
    cam_data.clip_end = 100.0
    cam_obj = bpy.data.objects.new("Proj_Cam", cam_data)
    bpy.context.scene.collection.objects.link(cam_obj)
    bpy.context.scene.camera = cam_obj

    dist = max(radius * 2.55, 0.25)
    d_near = max(0.01, dist - radius * 1.30)
    d_far = dist + radius * 1.30

    lights = _setup_guide_world_and_lights(center, radius)

    # 3. Render guide views first (AgX, soft fill lights)
    _build_guide_shader(bake_mat, zone_uv_path, Path(args.normal_map).resolve())
    scene = bpy.context.scene
    scene.cycles.samples = 32
    scene.cycles.use_denoising = True
    scene.cycles.filter_width = 1.2
    scene.view_settings.view_transform = "AgX"
    scene.view_settings.look = "AgX - Medium High Contrast"
    scene.view_settings.exposure = 0.15
    scene.render.image_settings.color_mode = "RGB"
    scene.render.image_settings.color_depth = "8"

    cameras_meta: Dict[str, Any] = {
        "res": args.res,
        "uv_res": args.uv_res,
        "bbox_min": [float(bbox_min.x), float(bbox_min.y), float(bbox_min.z)],
        "bbox_max": [float(bbox_max.x), float(bbox_max.y), float(bbox_max.z)],
        "center": [float(center.x), float(center.y), float(center.z)],
        "radius": float(radius),
        "d_near": float(d_near),
        "d_far": float(d_far),
        "views": [],
    }

    for v in VIEW_SPECS:
        az = math.radians(v["azimuth_deg"])
        el = math.radians(v["elevation_deg"])
        cam_pos = center + Vector((
            dist * math.cos(el) * math.sin(az),
            -dist * math.cos(el) * math.cos(az),
            dist * math.sin(el),
        ))
        cam_obj.location = cam_pos
        cam_obj.rotation_euler = (center - cam_pos).to_track_quat("-Z", "Y").to_euler()
        bpy.context.view_layer.update()

        depsgraph = bpy.context.evaluated_depsgraph_get()
        w2c = cam_obj.matrix_world.inverted()
        c2ndc = cam_obj.calc_matrix_camera(depsgraph, x=args.res, y=args.res, scale_x=1.0, scale_y=1.0)

        guide_path = out_dir / f"guide_{v['name']}.png"
        scene.render.filepath = str(guide_path)
        bpy.ops.render.render(write_still=True)

        cameras_meta["views"].append({
            "name": v["name"],
            "azimuth_deg": v["azimuth_deg"],
            "elevation_deg": v["elevation_deg"],
            "cam_pos": [float(cam_pos.x), float(cam_pos.y), float(cam_pos.z)],
            "world_to_cam": _mat4_to_list(w2c),
            "cam_to_ndc": _mat4_to_list(c2ndc),
            "guide_file": str(guide_path),
            "depth_file": str(out_dir / f"depth_{v['name']}.png"),
            "mask_file": str(out_dir / f"mask_{v['name']}.png"),
        })

    # 4. Render 16-bit depth + binary mask passes (disable lights & denoising)
    for lo in lights:
        lo.hide_render = True
    _setup_depth_world()
    scene.cycles.samples = 1
    scene.cycles.use_denoising = False
    scene.cycles.filter_width = 0.01
    _set_raw_color_management(depth_bits="16", color_mode="BW")

    for vinfo in cameras_meta["views"]:
        cpos = Vector(vinfo["cam_pos"])
        cam_obj.location = cpos
        cam_obj.rotation_euler = (center - cpos).to_track_quat("-Z", "Y").to_euler()
        bpy.context.view_layer.update()
        _build_depth_shader(bake_mat, cpos, d_near, d_far)
        scene.render.filepath = vinfo["depth_file"]
        bpy.ops.render.render(write_still=True)

        d_arr = _load_rgba_topdown(Path(vinfo["depth_file"]))[..., 0]
        mask_f = (d_arr < 0.992).astype(np.float32)
        mask_rgb = np.repeat(mask_f[..., None], 3, axis=-1)
        _save_rgba_png(mask_rgb, Path(vinfo["mask_file"]), srgb=False, color_mode="BW")

    # 5. Built-in projection matrix self-test on q0_front_34
    q0 = cameras_meta["views"][0]
    w2c0 = np.array(q0["world_to_cam"], dtype=np.float64)
    c2ndc0 = np.array(q0["cam_to_ndc"], dtype=np.float64)
    m0 = c2ndc0 @ w2c0
    mask0 = _load_rgba_topdown(Path(q0["mask_file"]))[..., 0]
    inside_exact = 0
    inside_1px = 0
    for wp in sample_verts:
        p4 = np.array([wp.x, wp.y, wp.z, 1.0], dtype=np.float64)
        clip = m0 @ p4
        ndc = clip[:3] / clip[3]
        px = int(round((ndc[0] * 0.5 + 0.5) * args.res - 0.5))
        py = int(round((0.5 - ndc[1] * 0.5) * args.res - 0.5))
        if 0 <= px < args.res and 0 <= py < args.res:
            if mask0[py, px] > 0.5:
                inside_exact += 1
            y0, y1 = max(0, py - 1), min(args.res, py + 2)
            x0, x1 = max(0, px - 1), min(args.res, px + 2)
            if float(mask0[y0:y1, x0:x1].max()) > 0.5:
                inside_1px += 1
    ratio_exact = inside_exact / max(1, len(sample_verts))
    ratio = inside_1px / max(1, len(sample_verts))
    cameras_meta["selftest_q0_vertex_mask_ratio_exact"] = round(ratio_exact, 4)
    cameras_meta["selftest_q0_vertex_mask_ratio"] = round(ratio, 4)
    if ratio < 0.95:
        raise RuntimeError(f"Camera projection self-test failed: {inside_1px}/{len(sample_verts)} ({ratio:.3f}) vertices within 1px of mask_q0")

    (out_dir / "proj_cameras.json").write_text(json.dumps(cameras_meta, indent=2), encoding="utf-8")

    # 6. Stitch 2x2 side grid + 2x1 top grid
    _stitch_grid([Path(cameras_meta["views"][i]["guide_file"]) for i in range(4)], 2, 2, out_dir / "guide_grid_2x2.png")
    _stitch_grid([Path(cameras_meta["views"][i]["guide_file"]) for i in (4, 5)], 2, 1, out_dir / "guide_top_2x1.png")

    print(f"[render_proj_views] Done via {backend}: 6 views + 2K UV pos/nrm/mask; selftest_ratio={ratio:.4f}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
