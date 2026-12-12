"""
Gate 3 Lookdev Verification inside Blender 5.2 LTS (Cycles OPTIX).

Loads an FBX mesh, wires exported Substance 3D Painter OpenGL PBR textures
(BaseColor, Roughness, Metallic, Normal) into Principled BSDF materials,
saves `<out_blend>` and `<out_glb>`, appends `studio_qc_rig.blend`, and renders
6 lookdev views (`view_hero_34`, `view_front`, `view_back`, `view_right`,
`view_left`, `view_top`).
"""

from __future__ import annotations

import argparse
import json
import math
import sys
import time
from pathlib import Path
from typing import Dict

import bpy
from mathutils import Vector


DEFAULT_RIG = (
    Path(__file__).resolve().parent.parent.parent
    / "blender-modeling"
    / "assets"
    / "studio_qc_rig.blend"
)


def parse_args() -> argparse.Namespace:
    argv = sys.argv[sys.argv.index("--") + 1 :] if "--" in sys.argv else []
    parser = argparse.ArgumentParser(description="Wire Substance PBR maps and render 6 lookdev QC views.")
    parser.add_argument("--fbx", required=True, help="Input FBX mesh path")
    parser.add_argument("--export-dir", required=True, help="Directory containing Painter PNG exports")
    parser.add_argument("--out-blend", required=True, help="Output textured .blend path")
    parser.add_argument("--out-glb", required=True, help="Output textured .glb path")
    parser.add_argument("--out-dir", required=True, help="Output directory for 6 rendered views")
    parser.add_argument("--rig", default=str(DEFAULT_RIG), help="Path to studio_qc_rig.blend")
    parser.add_argument("--samples", type=int, default=48, help="Cycles samples per view")
    parser.add_argument("--res", type=int, default=768, help="Square render resolution")
    parser.add_argument("--emissive-strength", type=float, default=1.15, help="Principled Emission Strength when *_Emissive.png exists")
    return parser.parse_args(argv)


def _find_tex_for_mat(export_dir: Path, mat_name: str) -> Dict[str, Path]:
    found: Dict[str, Path] = {}
    for p in sorted(export_dir.glob("*.png")):
        stem = p.stem
        if mat_name not in stem:
            continue
        for ch in ("BaseColor", "Roughness", "Metallic", "Normal", "Emissive"):
            if stem.endswith(f"_{ch}") or f"_{ch}_" in stem or stem.endswith(ch):
                found[ch] = p
    return found


def _wire_pbr_material(mat: bpy.types.Material, maps: Dict[str, Path], emissive_strength: float = 1.15) -> None:
    if mat.node_tree is None:
        mat.use_nodes = True
    nt = mat.node_tree
    nt.nodes.clear()

    out = nt.nodes.new("ShaderNodeOutputMaterial")
    out.location = (500, 0)

    bsdf = nt.nodes.new("ShaderNodeBsdfPrincipled")
    bsdf.location = (180, 0)
    nt.links.new(bsdf.outputs["BSDF"], out.inputs["Surface"])

    def _load_img(path: Path, colorspace: str, y: int) -> bpy.types.ShaderNodeTexImage:
        img = bpy.data.images.load(str(path), check_existing=True)
        img.colorspace_settings.name = colorspace
        tex = nt.nodes.new("ShaderNodeTexImage")
        tex.image = img
        tex.location = (-360, y)
        return tex

    if "BaseColor" in maps:
        tex_bc = _load_img(maps["BaseColor"], "sRGB", 320)
        nt.links.new(tex_bc.outputs["Color"], bsdf.inputs["Base Color"])

    if "Metallic" in maps:
        tex_m = _load_img(maps["Metallic"], "Non-Color", 60)
        nt.links.new(tex_m.outputs["Color"], bsdf.inputs["Metallic"])

    if "Roughness" in maps:
        tex_r = _load_img(maps["Roughness"], "Non-Color", -200)
        nt.links.new(tex_r.outputs["Color"], bsdf.inputs["Roughness"])

    if "Normal" in maps:
        tex_n = _load_img(maps["Normal"], "Non-Color", -460)
        nrm = nt.nodes.new("ShaderNodeNormalMap")
        nrm.space = "TANGENT"
        nrm.location = (-60, -460)
        nt.links.new(tex_n.outputs["Color"], nrm.inputs["Color"])
        nt.links.new(nrm.outputs["Normal"], bsdf.inputs["Normal"])

    if "Emissive" in maps:
        tex_e = _load_img(maps["Emissive"], "sRGB", -720)
        nt.links.new(tex_e.outputs["Color"], bsdf.inputs["Emission Color"])
        bsdf.inputs["Emission Strength"].default_value = float(emissive_strength)


def _configure_cycles_optix(res: int) -> str:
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


def _compute_meshes_bbox() -> tuple[Vector, Vector]:
    depsgraph = bpy.context.evaluated_depsgraph_get()
    min_v = Vector((float("inf"), float("inf"), float("inf")))
    max_v = Vector((float("-inf"), float("-inf"), float("-inf")))
    found = False
    for obj in bpy.context.scene.objects:
        if obj.type != "MESH" or obj.hide_render or obj.name.startswith("QC_"):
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
        raise RuntimeError("No renderable asset meshes found in scene.")
    return min_v, max_v


def _point_camera(cam_obj: bpy.types.Object, loc: Vector, target: Vector) -> None:
    cam_obj.location = loc
    cam_obj.rotation_euler = (target - loc).to_track_quat("-Z", "Y").to_euler()


def _setup_world(color: tuple[float, float, float], strength: float) -> None:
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


def main() -> int:
    t0 = time.perf_counter()
    args = parse_args()

    fbx_path = Path(args.fbx).resolve()
    export_dir = Path(args.export_dir).resolve()
    out_blend = Path(args.out_blend).resolve()
    out_glb = Path(args.out_glb).resolve()
    out_dir = Path(args.out_dir).resolve()
    rig_path = Path(args.rig).resolve()

    out_blend.parent.mkdir(parents=True, exist_ok=True)
    out_glb.parent.mkdir(parents=True, exist_ok=True)
    out_dir.mkdir(parents=True, exist_ok=True)

    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.ops.import_scene.fbx(filepath=str(fbx_path))

    wired_materials: Dict[str, list[str]] = {}
    for mat in bpy.data.materials:
        maps = _find_tex_for_mat(export_dir, mat.name)
        if maps:
            _wire_pbr_material(mat, maps, emissive_strength=args.emissive_strength)
            wired_materials[mat.name] = sorted(maps.keys())

    if not wired_materials:
        raise RuntimeError(f"No PBR texture maps in {export_dir} matched FBX materials {[m.name for m in bpy.data.materials]}")

    # Save clean .blend with relative/packed textures BEFORE appending studio rig
    bpy.ops.file.pack_all()
    bpy.ops.wm.save_as_mainfile(filepath=str(out_blend))

    # Export textured GLB (only asset objects, no studio rig)
    bpy.ops.export_scene.gltf(
        filepath=str(out_glb),
        export_format="GLB",
        use_selection=False,
        export_apply=True,
        export_materials="EXPORT",
    )

    min_v, max_v = _compute_meshes_bbox()
    dims = max_v - min_v
    center = 0.5 * (min_v + max_v)
    radius = max(0.5 * dims.length, 0.05)

    with bpy.data.libraries.load(str(rig_path), link=False) as (data_from, data_to):
        data_to.collections = [c for c in data_from.collections if c == "QC_Studio_Rig"]

    for c in data_to.collections:
        if c is not None:
            bpy.context.scene.collection.children.link(c)

    rig_root = bpy.data.objects.get("QC_Rig_Root")
    backdrop = bpy.data.objects.get("QC_Backdrop")
    if rig_root is not None:
        rig_scale = max(radius, 0.08) * 1.45
        rig_root.location = Vector((center.x, center.y, min_v.z - 0.0005))
        rig_root.scale = Vector((rig_scale, rig_scale, rig_scale))
        for obj in rig_root.children_recursive:
            if obj.type == "LIGHT":
                obj.data.energy *= rig_scale * rig_scale

    backend = _configure_cycles_optix(args.res)
    scene = bpy.context.scene
    try:
        scene.view_settings.view_transform = "AgX"
    except TypeError:
        pass
    scene.view_settings.look = "None"
    scene.view_settings.exposure = 0.2
    _setup_world((0.06, 0.075, 0.085), 0.78)

    cam_data = bpy.data.cameras.new("QC_Cam")
    cam_data.lens = 50.0
    cam_data.clip_start = max(radius * 0.01, 0.002)
    cam_data.clip_end = max(radius * 80.0, 100.0)
    cam_obj = bpy.data.objects.new("QC_Cam", cam_data)
    scene.collection.objects.link(cam_obj)
    scene.camera = cam_obj

    fov = 2.0 * math.atan(cam_data.sensor_width / (2.0 * cam_data.lens))
    persp_dist = (radius * 0.94) / math.sin(fov * 0.5)
    az = math.radians(-38.0)
    el = math.radians(22.0)
    hero_dir = Vector((math.cos(el) * math.sin(az), -math.cos(el) * math.cos(az), math.sin(el)))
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

    scene.cycles.samples = args.samples
    rendered = {}
    for vname, ctype, loc, tgt, oscale in views:
        if backdrop is not None:
            backdrop.hide_render = vname in ("view_back", "view_left", "view_right")
        cam_data.type = ctype
        if ctype == "ORTHO":
            cam_data.ortho_scale = max(oscale, 0.05)
        _point_camera(cam_obj, loc, tgt)
        out_png = out_dir / f"{vname}.png"
        scene.render.filepath = str(out_png)
        bpy.ops.render.render(write_still=True)
        rendered[vname] = str(out_png)

    summary = {
        "gate": "gate3_lookdev_verify",
        "backend": backend,
        "elapsed_sec": round(time.perf_counter() - t0, 2),
        "wired_materials": wired_materials,
        "out_blend": str(out_blend),
        "out_glb": str(out_glb),
        "renders": rendered,
    }
    (out_dir / "lookdev_summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print(f"[gate3_lookdev_verify] Done in {summary['elapsed_sec']}s via {backend}. Materials={list(wired_materials.keys())}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
