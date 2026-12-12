"""Gate 3: Headless Cycles OPTIX 6-View Beauty + 4-Diagnostic Proof Renderer."""

from __future__ import annotations

import argparse
import json
import math
import sys
import time
from pathlib import Path

import bpy
from mathutils import Vector


DEFAULT_RIG = Path(__file__).resolve().parent.parent / "assets" / "studio_qc_rig.blend"


def parse_args() -> argparse.Namespace:
    argv = sys.argv[sys.argv.index("--") + 1 :] if "--" in sys.argv else []
    parser = argparse.ArgumentParser(description="Render 6-view + 4-diagnostic QC proof images")
    parser.add_argument("--blend", required=True, help="Input .blend file")
    parser.add_argument("--out-dir", required=True, help="Output directory for QC renders")
    parser.add_argument("--rig", default=str(DEFAULT_RIG), help="Path to studio_qc_rig.blend")
    parser.add_argument("--collection", default="Asset", help="Collection containing asset meshes")
    parser.add_argument("--samples", type=int, default=32, help="Cycles samples for 6 beauty views")
    parser.add_argument("--diag-samples", type=int, default=16, help="Cycles samples for 4 diagnostic views")
    parser.add_argument("--res", type=int, default=768, help="Square resolution per view")
    return parser.parse_args(argv)


def configure_cycles_optix(res: int) -> str:
    scene = bpy.context.scene
    scene.render.engine = "CYCLES"
    scene.render.resolution_x = res
    scene.render.resolution_y = res
    scene.render.resolution_percentage = 100
    scene.render.image_settings.file_format = "PNG"
    scene.render.image_settings.color_mode = "RGBA"
    scene.cycles.use_denoising = True
    for denoiser_name in ("OPTIX", "OPENIMAGEDENOISE"):
        try:
            scene.cycles.denoiser = denoiser_name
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


def set_view_transform(scene: bpy.types.Scene, preferred: str) -> None:
    try:
        scene.view_settings.view_transform = preferred
    except TypeError:
        try:
            scene.view_settings.view_transform = "Standard"
        except TypeError:
            pass


def setup_world(color: tuple[float, float, float], strength: float) -> None:
    scene = bpy.context.scene
    if scene.world is None:
        scene.world = bpy.data.worlds.new("QC_World")
    w = scene.world
    if w.node_tree is None:
        w.use_nodes = True
    nt = w.node_tree
    nt.nodes.clear()
    out = nt.nodes.new("ShaderNodeOutputWorld")
    bg = nt.nodes.new("ShaderNodeBackground")
    bg.inputs["Color"].default_value = (*color, 1.0)
    bg.inputs["Strength"].default_value = strength
    nt.links.new(bg.outputs["Background"], out.inputs["Surface"])


def compute_collection_bbox(col: bpy.types.Collection) -> tuple[Vector, Vector]:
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
            m = eval_obj.matrix_world
            for v in mesh.vertices:
                wp = m @ v.co
                min_v.x = min(min_v.x, wp.x)
                min_v.y = min(min_v.y, wp.y)
                min_v.z = min(min_v.z, wp.z)
                max_v.x = max(max_v.x, wp.x)
                max_v.y = max(max_v.y, wp.y)
                max_v.z = max(max_v.z, wp.z)
        eval_obj.to_mesh_clear()
    if not found:
        raise RuntimeError(f"No renderable meshes in collection '{col.name}'")
    return min_v, max_v


def append_rig(rig_path: Path) -> tuple[bpy.types.Object, bpy.types.Object | None, dict[str, bpy.types.Material]]:
    needed_mats = ["QC_Mat_Clay", "QC_Mat_Wireframe", "QC_Mat_FaceOrientation", "QC_Mat_UVChecker"]
    with bpy.data.libraries.load(str(rig_path), link=False) as (data_from, data_to):
        data_to.collections = [c for c in data_from.collections if c == "QC_Studio_Rig"]
        data_to.materials = [m for m in data_from.materials if m in needed_mats]

    rig_col = None
    for c in data_to.collections:
        if c is not None:
            bpy.context.scene.collection.children.link(c)
            rig_col = c
    if rig_col is None:
        raise RuntimeError(f"QC_Studio_Rig collection missing in {rig_path}")

    root = bpy.data.objects.get("QC_Rig_Root")
    backdrop = bpy.data.objects.get("QC_Backdrop")
    mats = {m.name: m for m in data_to.materials if m is not None}
    return root, backdrop, mats


def point_camera(cam_obj: bpy.types.Object, loc: Vector, target: Vector) -> None:
    cam_obj.location = loc
    direction = target - loc
    cam_obj.rotation_euler = direction.to_track_quat("-Z", "Y").to_euler()


def main() -> int:
    t0 = time.perf_counter()
    args = parse_args()
    blend_path = Path(args.blend).resolve()
    out_dir = Path(args.out_dir).resolve()
    rig_path = Path(args.rig).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)

    bpy.ops.wm.open_mainfile(filepath=str(blend_path))
    scene = bpy.context.scene

    # Hide helper collections from render
    for cname in ("Cutters", "HighPoly_Source"):
        c = bpy.data.collections.get(cname)
        if c is not None:
            for o in c.objects:
                o.hide_render = True

    asset_col = bpy.data.collections.get(args.collection)
    if asset_col is None:
        raise KeyError(f"Collection '{args.collection}' not found")

    min_v, max_v = compute_collection_bbox(asset_col)
    dims = max_v - min_v
    center = 0.5 * (min_v + max_v)
    radius = max(0.5 * dims.length, 0.05)

    rig_root, backdrop, diag_mats = append_rig(rig_path)
    rig_scale = max(radius, 0.08) * 1.45
    rig_root.location = Vector((center.x, center.y, min_v.z - 0.0005))
    rig_root.scale = Vector((rig_scale, rig_scale, rig_scale))
    for obj in rig_root.children_recursive:
        if obj.type == "LIGHT":
            obj.data.energy *= rig_scale * rig_scale

    backend = configure_cycles_optix(args.res)
    set_view_transform(scene, "AgX")
    scene.view_settings.look = "None"
    scene.view_settings.exposure = 0.15
    setup_world((0.06, 0.07, 0.085), 0.75)

    cam_data = bpy.data.cameras.new("QC_Cam")
    cam_data.lens = 50.0
    cam_data.clip_start = max(radius * 0.01, 0.002)
    cam_data.clip_end = max(radius * 80.0, 100.0)
    cam_obj = bpy.data.objects.new("QC_Cam", cam_data)
    scene.collection.objects.link(cam_obj)
    scene.camera = cam_obj

    # Compute perspective distance for hero 3/4 view so sphere fits comfortably
    fov = 2.0 * math.atan(cam_data.sensor_width / (2.0 * cam_data.lens))
    persp_dist = (radius * 1.24) / math.sin(fov * 0.5)
    az = math.radians(-38.0)
    el = math.radians(22.0)
    hero_dir = Vector(
        (
            math.cos(el) * math.sin(az),
            -math.cos(el) * math.cos(az),
            math.sin(el),
        )
    )
    hero_loc = center + hero_dir * persp_dist

    ortho_dist = radius * 3.5
    views = [
        ("view_hero_34", "PERSP", hero_loc, center, 1.0),
        ("view_front", "ORTHO", center + Vector((0.0, -ortho_dist, 0.0)), center, max(dims.x, dims.z) * 1.24),
        ("view_back", "ORTHO", center + Vector((0.0, ortho_dist, 0.0)), center, max(dims.x, dims.z) * 1.24),
        ("view_right", "ORTHO", center + Vector((ortho_dist, 0.0, 0.0)), center, max(dims.y, dims.z) * 1.24),
        ("view_left", "ORTHO", center + Vector((-ortho_dist, 0.0, 0.0)), center, max(dims.y, dims.z) * 1.24),
        ("view_top", "ORTHO", center + Vector((0.0, 0.0, ortho_dist)), center, max(dims.x, dims.y) * 1.24),
    ]

    rendered_paths: dict[str, str] = {}
    scene.cycles.samples = args.samples
    scene.view_layers[0].material_override = None
    if backdrop is not None:
        backdrop.hide_render = False

    for vname, ctype, loc, tgt, oscale in views:
        if backdrop is not None:
            backdrop.hide_render = vname in ("view_back", "view_left", "view_right")
        cam_data.type = ctype
        if ctype == "ORTHO":
            cam_data.ortho_scale = max(oscale, 0.05)
        point_camera(cam_obj, loc, tgt)
        out_png = out_dir / f"{vname}.png"
        scene.render.filepath = str(out_png)
        bpy.ops.render.render(write_still=True)
        rendered_paths[vname] = str(out_png)

    # 4 Diagnostic views from hero_34 angle, hiding backdrop so material_override stays pure
    cam_data.type = "PERSP"
    point_camera(cam_obj, hero_loc, center)
    if backdrop is not None:
        backdrop.hide_render = True
    setup_world((0.0706, 0.0824, 0.1098), 0.85)  # ~#12151C sRGB
    scene.cycles.samples = args.diag_samples

    diag_specs = [
        ("diag_clay", "QC_Mat_Clay", True, "AgX"),
        ("diag_wireframe", "QC_Mat_Wireframe", True, "AgX"),
        ("diag_face_orientation", "QC_Mat_FaceOrientation", False, "Standard"),
        ("diag_uv_checker", "QC_Mat_UVChecker", True, "Standard"),
    ]
    for dname, mat_key, use_denoise, vtrans in diag_specs:
        scene.view_layers[0].material_override = diag_mats[mat_key]
        scene.cycles.use_denoising = use_denoise
        set_view_transform(scene, vtrans)
        out_png = out_dir / f"{dname}.png"
        scene.render.filepath = str(out_png)
        bpy.ops.render.render(write_still=True)
        rendered_paths[dname] = str(out_png)

    elapsed = time.perf_counter() - t0
    meta = {
        "blend": str(blend_path),
        "backend": backend,
        "res": args.res,
        "samples": args.samples,
        "diag_samples": args.diag_samples,
        "elapsed_sec": round(elapsed, 2),
        "bbox_min_m": [round(v, 4) for v in min_v],
        "bbox_max_m": [round(v, 4) for v in max_v],
        "renders": rendered_paths,
    }
    (out_dir / "render_meta.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
    print(f"[gate3_render_qc] Rendered 10 views via {backend} in {elapsed:.2f}s -> {out_dir}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
