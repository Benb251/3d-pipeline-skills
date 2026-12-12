"""
Studio Presentation Renderer for Blender 5.2 LTS (Cycles GPU OPTIX + AgX).

AAA studio presentation pipeline:
- Verified 2:1 studio HDRI reflections decoupled from procedural cyclorama backdrop
- Gridded rectangular/disk studio softboxes with Light.spread honeycomb falloff
- Seamless radial infinity floor with grounded contact shadows
- Optional non-destructive lookdev overrides (normal_strength, ao_cavity_strength)
- Blender 5.2 CompositorNodeTree (Fog Glow Bloom, Color Balance, Vignette)
- Clay + Raytraced AO + Clean QUAD Geometry-Nodes Wireframe breakdown passes
- Persistent-data GPU OPTIX 360-degree turntable frame rendering
"""

from __future__ import annotations

import argparse
import json
import math
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import bpy
import bmesh
import numpy as np
from mathutils import Vector


SHELF_ENV_DIR = Path(r"D:\Sheft\substance\Sheft\environments\Photo Studio vol 2.0")

PRESETS: Dict[str, Dict[str, Any]] = {
    "stylized_emerald_rim": {
        "hdri_candidates": [
            str(SHELF_ENV_DIR / "sftbx_rflctr_wrm.hdr"),
            str(SHELF_ENV_DIR / "sftbx_rflctr_cld.hdr"),
            "studio.exr",
        ],
        "hdri_strength": 0.52,
        "hdri_glossy_mult": 1.22,
        "hdri_rot_z_deg": 28.0,
        "bg_top_color": (0.003, 0.022, 0.017),
        "bg_bottom_color": (0.014, 0.092, 0.068),
        "bg_vignette": 0.22,
        "floor_color": (0.010, 0.068, 0.050),
        "floor_roughness": 0.74,
        "floor_specular": 0.20,
        "lights": [
            {
                "name": "Render_Key",
                "shape": "RECTANGLE",
                "color": (1.0, 0.92, 0.80),
                "az": -46.0,
                "el": 36.0,
                "dist": 3.3,
                "energy": 5.6,
                "size": 1.8,
                "size_y": 1.3,
                "spread_deg": 85.0,
            },
            {
                "name": "Render_Fill",
                "shape": "RECTANGLE",
                "color": (0.45, 0.75, 0.84),
                "az": 62.0,
                "el": 18.0,
                "dist": 3.9,
                "energy": 1.35,
                "size": 3.2,
                "size_y": 2.2,
                "spread_deg": 120.0,
            },
            {
                "name": "Render_Rim_Emerald",
                "shape": "RECTANGLE",
                "color": (0.36, 0.96, 0.80),
                "az": 112.0,
                "el": 18.0,
                "dist": 2.9,
                "energy": 4.4,
                "size": 0.85,
                "size_y": 2.4,
                "spread_deg": 68.0,
            },
            {
                "name": "Render_Rim_BackLeft",
                "shape": "RECTANGLE",
                "color": (0.94, 0.96, 1.0),
                "az": -145.0,
                "el": 30.0,
                "dist": 3.2,
                "energy": 4.2,
                "size": 0.9,
                "size_y": 1.8,
                "spread_deg": 78.0,
            },
            {
                "name": "Render_Top_Kick",
                "shape": "DISK",
                "color": (0.96, 0.98, 1.0),
                "az": 5.0,
                "el": 76.0,
                "dist": 3.6,
                "energy": 1.5,
                "size": 1.9,
                "spread_deg": 90.0,
            },
            {
                "name": "Render_Ground_Bounce",
                "shape": "RECTANGLE",
                "color": (0.28, 0.86, 0.66),
                "az": 25.0,
                "el": -8.0,
                "dist": 2.6,
                "energy": 0.95,
                "size": 2.4,
                "size_y": 1.5,
                "spread_deg": 95.0,
                "cast_shadow": False,
            },
        ],
    },
    "neutral_studio_grey": {
        "hdri_candidates": [
            str(SHELF_ENV_DIR / "sftbx_rflctr_cld.hdr"),
            "studio.exr",
        ],
        "hdri_strength": 0.68,
        "hdri_glossy_mult": 1.15,
        "hdri_rot_z_deg": 0.0,
        "bg_top_color": (0.042, 0.048, 0.062),
        "bg_bottom_color": (0.088, 0.098, 0.120),
        "bg_vignette": 0.22,
        "floor_color": (0.082, 0.092, 0.114),
        "floor_roughness": 0.64,
        "floor_specular": 0.30,
        "lights": [
            {"name": "Render_Key", "shape": "RECTANGLE", "color": (1.0, 0.96, 0.91), "az": -45.0, "el": 36.0, "dist": 3.4, "energy": 5.0, "size": 2.1, "size_y": 1.6, "spread_deg": 82.0},
            {"name": "Render_Fill", "shape": "RECTANGLE", "color": (0.76, 0.84, 0.98), "az": 62.0, "el": 20.0, "dist": 3.8, "energy": 1.85, "size": 3.2, "size_y": 2.4, "spread_deg": 115.0},
            {"name": "Render_Rim", "shape": "RECTANGLE", "color": (0.95, 0.97, 1.0), "az": 138.0, "el": 26.0, "dist": 3.1, "energy": 4.0, "size": 1.0, "size_y": 2.2, "spread_deg": 62.0},
            {"name": "Render_Top", "shape": "DISK", "color": (1.0, 1.0, 1.0), "az": 0.0, "el": 80.0, "dist": 3.6, "energy": 1.7, "size": 2.2, "spread_deg": 86.0},
        ],
    },
    "warm_dramatic_hero": {
        "hdri_candidates": [
            str(SHELF_ENV_DIR / "sftbx_rflctr_wrm.hdr"),
            "courtyard.exr",
        ],
        "hdri_strength": 0.48,
        "hdri_glossy_mult": 1.30,
        "hdri_rot_z_deg": 40.0,
        "bg_top_color": (0.025, 0.022, 0.032),
        "bg_bottom_color": (0.068, 0.056, 0.068),
        "bg_vignette": 0.30,
        "floor_color": (0.055, 0.048, 0.062),
        "floor_roughness": 0.56,
        "floor_specular": 0.38,
        "lights": [
            {"name": "Render_Key", "shape": "RECTANGLE", "color": (1.0, 0.80, 0.56), "az": -48.0, "el": 34.0, "dist": 3.3, "energy": 5.8, "size": 1.8, "size_y": 1.4, "spread_deg": 74.0},
            {"name": "Render_Fill", "shape": "RECTANGLE", "color": (0.45, 0.66, 1.0), "az": 65.0, "el": 16.0, "dist": 3.9, "energy": 1.4, "size": 3.0, "size_y": 2.2, "spread_deg": 110.0},
            {"name": "Render_Rim", "shape": "RECTANGLE", "color": (0.76, 0.87, 1.0), "az": 142.0, "el": 24.0, "dist": 3.0, "energy": 4.8, "size": 0.9, "size_y": 2.2, "spread_deg": 56.0},
        ],
    },
    "artstation_dark_moody": {
        "hdri_candidates": [
            str(SHELF_ENV_DIR / "sftbx_rflctr_cld.hdr"),
            "studio.exr",
        ],
        "hdri_strength": 0.44,
        "hdri_glossy_mult": 1.35,
        "hdri_rot_z_deg": 18.0,
        "bg_top_color": (0.015, 0.018, 0.024),
        "bg_bottom_color": (0.048, 0.058, 0.072),
        "bg_vignette": 0.34,
        "floor_color": (0.036, 0.042, 0.052),
        "floor_roughness": 0.48,
        "floor_specular": 0.42,
        "lights": [
            {"name": "Render_Key", "shape": "RECTANGLE", "color": (1.0, 0.90, 0.78), "az": -44.0, "el": 34.0, "dist": 3.2, "energy": 5.6, "size": 1.6, "size_y": 1.2, "spread_deg": 70.0},
            {"name": "Render_Fill", "shape": "RECTANGLE", "color": (0.42, 0.64, 0.88), "az": 68.0, "el": 16.0, "dist": 4.0, "energy": 1.1, "size": 3.0, "size_y": 2.0, "spread_deg": 115.0},
            {"name": "Render_Rim_Warm", "shape": "RECTANGLE", "color": (1.0, 0.72, 0.38), "az": 135.0, "el": 22.0, "dist": 2.9, "energy": 4.5, "size": 0.8, "size_y": 2.2, "spread_deg": 54.0},
            {"name": "Render_Rim_Cool", "shape": "RECTANGLE", "color": (0.48, 0.82, 1.0), "az": -136.0, "el": 26.0, "dist": 3.0, "energy": 4.2, "size": 0.85, "size_y": 2.0, "spread_deg": 56.0},
        ],
    },
    "bright_product_white": {
        "hdri_candidates": [
            str(SHELF_ENV_DIR / "sftbx_rflctr_cld.hdr"),
            "studio.exr",
        ],
        "hdri_strength": 0.88,
        "hdri_glossy_mult": 1.05,
        "hdri_rot_z_deg": 0.0,
        "bg_top_color": (0.72, 0.75, 0.80),
        "bg_bottom_color": (0.80, 0.83, 0.88),
        "bg_vignette": 0.08,
        "floor_color": (0.72, 0.75, 0.81),
        "floor_roughness": 0.64,
        "floor_specular": 0.25,
        "lights": [
            {"name": "Render_Key", "shape": "RECTANGLE", "color": (1.0, 0.98, 0.96), "az": -42.0, "el": 38.0, "dist": 3.5, "energy": 4.6, "size": 2.6, "size_y": 2.0, "spread_deg": 92.0},
            {"name": "Render_Fill", "shape": "RECTANGLE", "color": (0.90, 0.94, 1.0), "az": 60.0, "el": 24.0, "dist": 3.8, "energy": 2.8, "size": 3.4, "size_y": 2.6, "spread_deg": 120.0},
            {"name": "Render_Rim", "shape": "DISK", "color": (1.0, 1.0, 1.0), "az": 142.0, "el": 24.0, "dist": 3.4, "energy": 2.2, "size": 2.0, "spread_deg": 80.0},
        ],
    },
}


def parse_args() -> argparse.Namespace:
    argv = sys.argv[sys.argv.index("--") + 1 :] if "--" in sys.argv else []
    parser = argparse.ArgumentParser(description="Render AAA studio presentation shots, breakdowns, and turntable.")
    parser.add_argument("--spec", required=True, help="Path to render_spec.json")
    parser.add_argument(
        "--mode",
        choices=("all", "stills", "breakdowns", "turntable"),
        default="stills",
        help="Which stages to render (default: stills; use turntable or all only when 360 video is requested)",
    )
    parser.add_argument("--resume", action="store_true", help="Skip existing non-empty turntable frames when resuming")
    parser.add_argument("--cooldown-sec", type=float, default=0.0, help="Pause between turntable frames to limit thermal/PSU soak")
    return parser.parse_args(argv)


def _ensure_node_tree(id_block: Any) -> bpy.types.NodeTree:
    if id_block.node_tree is None:
        id_block.use_nodes = True
    return id_block.node_tree


def _find_input(node: bpy.types.Node, name: str, stype: Optional[str] = None) -> bpy.types.NodeSocket:
    for inp in node.inputs:
        if inp.name == name and (stype is None or inp.type == stype):
            return inp
    for inp in node.inputs:
        if inp.name == name:
            return inp
    raise KeyError(f"Input '{name}' ({stype}) not found on node {node.name}")


def _find_output(node: bpy.types.Node, name: str, stype: Optional[str] = None) -> bpy.types.NodeSocket:
    for out in node.outputs:
        if out.name == name and (stype is None or out.type == stype):
            return out
    for out in node.outputs:
        if out.name == name:
            return out
    raise KeyError(f"Output '{name}' ({stype}) not found on node {node.name}")


def _cleanup_qc_rig() -> None:
    for cname in ("QC_Studio_Rig", "Render_Stage", "Render_Wire_Overlay"):
        col = bpy.data.collections.get(cname)
        if col is not None:
            for obj in list(col.objects):
                bpy.data.objects.remove(obj, do_unlink=True)
            bpy.data.collections.remove(col)
    for obj in list(bpy.data.objects):
        if obj.name.startswith(("QC_", "Render_")):
            bpy.data.objects.remove(obj, do_unlink=True)


def _asset_mesh_objects() -> List[bpy.types.Object]:
    objs: List[bpy.types.Object] = []
    for obj in bpy.context.scene.objects:
        if obj.type != "MESH" or obj.hide_render:
            continue
        if obj.name.startswith(("QC_", "Render_")):
            continue
        objs.append(obj)
    return objs


def _compute_bbox(objs: List[bpy.types.Object]) -> Tuple[Vector, Vector, int, int, float]:
    depsgraph = bpy.context.evaluated_depsgraph_get()
    min_v = Vector((float("inf"), float("inf"), float("inf")))
    max_v = Vector((float("-inf"), float("-inf"), float("-inf")))
    tri_count = 0
    quad_polys = 0
    total_polys = 0
    for obj in objs:
        eval_obj = obj.evaluated_get(depsgraph)
        mesh = eval_obj.to_mesh()
        if len(mesh.vertices) > 0:
            mesh.calc_loop_triangles()
            tri_count += len(mesh.loop_triangles)
            for p in mesh.polygons:
                total_polys += 1
                if len(p.vertices) == 4:
                    quad_polys += 1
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
    if tri_count == 0:
        raise RuntimeError("No renderable asset triangles found.")
    quad_pct = round(100.0 * quad_polys / max(total_polys, 1), 2)
    return min_v, max_v, tri_count, total_polys, quad_pct


def _dir_from_az_el(az_deg: float, el_deg: float) -> Vector:
    az = math.radians(az_deg)
    el = math.radians(el_deg)
    return Vector((math.cos(el) * math.sin(az), -math.cos(el) * math.cos(az), math.sin(el))).normalized()


def _point_at(obj: bpy.types.Object, loc: Vector, target: Vector) -> None:
    obj.location = loc
    obj.rotation_euler = (target - loc).to_track_quat("-Z", "Y").to_euler()


def _configure_cycles_optix(scene: bpy.types.Scene, look: str, exposure: float) -> str:
    scene.render.engine = "CYCLES"
    scene.render.resolution_percentage = 100
    scene.render.image_settings.file_format = "PNG"
    scene.render.image_settings.color_mode = "RGBA"
    scene.cycles.use_denoising = True
    scene.cycles.use_adaptive_sampling = True
    scene.cycles.adaptive_threshold = 0.012
    scene.cycles.max_bounces = 8
    scene.cycles.diffuse_bounces = 3
    scene.cycles.glossy_bounces = 4
    scene.cycles.transparent_max_bounces = 8

    for d_name in ("OPTIX", "OPENIMAGEDENOISE"):
        try:
            scene.cycles.denoiser = d_name
            break
        except TypeError:
            continue

    # NEVER call prefs.refresh_devices() on Blender 5.2 LTS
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

    try:
        scene.view_settings.view_transform = "AgX"
    except TypeError:
        pass
    try:
        scene.view_settings.look = look
    except TypeError:
        scene.view_settings.look = "None"
    scene.view_settings.exposure = exposure
    return backend_used


def _resolve_hdri_path(candidates: List[str]) -> Optional[Path]:
    builtin_dir = Path(bpy.utils.resource_path("LOCAL")) / "datafiles" / "studiolights" / "world"
    for cand in candidates:
        p = Path(cand)
        if p.is_absolute() and p.is_file():
            return p
        b_cand = builtin_dir / cand
        if b_cand.is_file():
            return b_cand
    return None


def _setup_world_hdri(
    scene: bpy.types.Scene,
    hdri_candidates: List[str],
    strength: float,
    glossy_mult: float,
    rot_z_deg: float,
    bg_top_color: Tuple[float, float, float],
    bg_bottom_color: Tuple[float, float, float],
    bg_vignette: float,
) -> Dict[str, Any]:
    if scene.world is None:
        scene.world = bpy.data.worlds.new("Render_World")
    nt = _ensure_node_tree(scene.world)
    nt.nodes.clear()

    out = nt.nodes.new("ShaderNodeOutputWorld")
    out.location = (860, 0)

    mix_cam = nt.nodes.new("ShaderNodeMixShader")
    mix_cam.location = (640, 0)
    nt.links.new(mix_cam.outputs["Shader"], out.inputs["Surface"])

    lp = nt.nodes.new("ShaderNodeLightPath")
    lp.location = (360, 260)
    nt.links.new(lp.outputs["Is Camera Ray"], mix_cam.inputs["Fac"])

    # Camera background: Procedural vertical + radial cyclorama gradient (Window space)
    tc_win = nt.nodes.new("ShaderNodeTexCoord")
    tc_win.location = (-560, -280)
    sep_win = nt.nodes.new("ShaderNodeSeparateXYZ")
    sep_win.location = (-360, -220)
    nt.links.new(tc_win.outputs["Window"], sep_win.inputs["Vector"])

    ramp_y = nt.nodes.new("ShaderNodeMapRange")
    ramp_y.location = (-160, -180)
    ramp_y.interpolation_type = "SMOOTHERSTEP"
    ramp_y.clamp = True
    ramp_y.inputs["From Min"].default_value = 0.14
    ramp_y.inputs["From Max"].default_value = 0.90
    nt.links.new(sep_win.outputs["Y"], ramp_y.inputs["Value"])

    grad_mix = nt.nodes.new("ShaderNodeMix")
    grad_mix.data_type = "RGBA"
    grad_mix.location = (40, -180)
    _find_input(grad_mix, "A", "RGBA").default_value = (*bg_bottom_color, 1.0)
    _find_input(grad_mix, "B", "RGBA").default_value = (*bg_top_color, 1.0)
    nt.links.new(ramp_y.outputs["Result"], _find_input(grad_mix, "Factor", "VALUE"))

    # Radial vignette in Window coords centered at (0.5, 0.46)
    dist_node = nt.nodes.new("ShaderNodeVectorMath")
    dist_node.operation = "DISTANCE"
    dist_node.location = (-360, -400)
    dist_node.inputs[1].default_value = (0.5, 0.46, 0.0)
    nt.links.new(tc_win.outputs["Window"], dist_node.inputs[0])

    vig_range = nt.nodes.new("ShaderNodeMapRange")
    vig_range.location = (-160, -400)
    vig_range.interpolation_type = "SMOOTHERSTEP"
    vig_range.clamp = True
    vig_range.inputs["From Min"].default_value = 0.22
    vig_range.inputs["From Max"].default_value = 0.72
    vig_range.inputs["To Min"].default_value = 1.0
    vig_range.inputs["To Max"].default_value = max(0.25, 1.0 - bg_vignette)
    nt.links.new(dist_node.outputs["Value"], vig_range.inputs["Value"])

    vig_mul = nt.nodes.new("ShaderNodeMix")
    vig_mul.data_type = "RGBA"
    vig_mul.blend_type = "MULTIPLY"
    vig_mul.location = (240, -240)
    _find_input(vig_mul, "Factor", "VALUE").default_value = 1.0
    nt.links.new(_find_output(grad_mix, "Result", "RGBA"), _find_input(vig_mul, "A", "RGBA"))
    comb_vig = nt.nodes.new("ShaderNodeCombineColor")
    comb_vig.location = (40, -400)
    nt.links.new(vig_range.outputs["Result"], comb_vig.inputs["Red"])
    nt.links.new(vig_range.outputs["Result"], comb_vig.inputs["Green"])
    nt.links.new(vig_range.outputs["Result"], comb_vig.inputs["Blue"])
    nt.links.new(comb_vig.outputs["Color"], _find_input(vig_mul, "B", "RGBA"))

    bg_cam = nt.nodes.new("ShaderNodeBackground")
    bg_cam.location = (440, -220)
    bg_cam.inputs["Strength"].default_value = 1.0
    nt.links.new(_find_output(vig_mul, "Result", "RGBA"), bg_cam.inputs["Color"])
    nt.links.new(bg_cam.outputs["Background"], mix_cam.inputs[2])

    # Non-camera illumination rays: HDRI with glossy ray multiplier
    bg_diff = nt.nodes.new("ShaderNodeBackground")
    bg_diff.location = (180, 140)
    bg_diff.inputs["Strength"].default_value = strength

    bg_gloss = nt.nodes.new("ShaderNodeBackground")
    bg_gloss.location = (180, 20)
    bg_gloss.inputs["Strength"].default_value = strength * glossy_mult

    mix_gloss = nt.nodes.new("ShaderNodeMixShader")
    mix_gloss.location = (400, 80)
    nt.links.new(lp.outputs["Is Glossy Ray"], mix_gloss.inputs["Fac"])
    nt.links.new(bg_diff.outputs["Background"], mix_gloss.inputs[1])
    nt.links.new(bg_gloss.outputs["Background"], mix_gloss.inputs[2])
    nt.links.new(mix_gloss.outputs["Shader"], mix_cam.inputs[1])

    hdri_path = _resolve_hdri_path(hdri_candidates)
    hdri_mean_luma = 0.55
    hdri_norm_scale = 1.0
    if hdri_path is not None:
        tc = nt.nodes.new("ShaderNodeTexCoord")
        tc.location = (-560, 80)
        mp = nt.nodes.new("ShaderNodeMapping")
        mp.location = (-360, 80)
        mp.inputs["Rotation"].default_value = (0.0, 0.0, math.radians(rot_z_deg))
        env = nt.nodes.new("ShaderNodeTexEnvironment")
        env.location = (-120, 80)
        env.image = bpy.data.images.load(str(hdri_path), check_existing=True)
        px = np.asarray(env.image.pixels[:], dtype=np.float32).reshape(-1, 4)[::16, :3]
        luma_vals = 0.2126 * px[:, 0] + 0.7152 * px[:, 1] + 0.0722 * px[:, 2]
        hdri_mean_luma = max(float(luma_vals.mean()), 0.05)
        hdri_norm_scale = max(0.01, min(10.0, 0.55 / hdri_mean_luma))
        bg_diff.inputs["Strength"].default_value = strength * hdri_norm_scale
        bg_gloss.inputs["Strength"].default_value = strength * glossy_mult * hdri_norm_scale
        nt.links.new(tc.outputs["Generated"], mp.inputs["Vector"])
        nt.links.new(mp.outputs["Vector"], env.inputs["Vector"])
        nt.links.new(env.outputs["Color"], bg_diff.inputs["Color"])
        nt.links.new(env.outputs["Color"], bg_gloss.inputs["Color"])
        hdri_used = str(hdri_path)
    else:
        bg_diff.inputs["Color"].default_value = (*bg_bottom_color, 1.0)
        bg_gloss.inputs["Color"].default_value = (*bg_bottom_color, 1.0)
        hdri_used = "fallback_solid"

    return {
        "hdri_used": hdri_used,
        "hdri_mean_luma": round(hdri_mean_luma, 4),
        "hdri_norm_scale": round(hdri_norm_scale, 4),
        "bg_cam_nodes": (grad_mix, vig_range),
    }


def _create_infinity_floor(
    stage_col: bpy.types.Collection,
    center: Vector,
    min_z: float,
    radius: float,
    floor_color: Tuple[float, float, float],
    roughness: float,
    specular: float,
) -> Tuple[bpy.types.Object, bpy.types.Node, bpy.types.Material]:
    floor_radius = radius * 8.0
    bpy.ops.mesh.primitive_circle_add(
        vertices=128,
        radius=floor_radius,
        fill_type="NGON",
        location=(center.x, center.y, min_z - 0.0003),
    )
    floor_obj = bpy.context.active_object
    floor_obj.name = "Render_Floor"
    for col in list(floor_obj.users_collection):
        col.objects.unlink(floor_obj)
    stage_col.objects.link(floor_obj)

    mat = bpy.data.materials.new("Render_Mat_Floor")
    nt = _ensure_node_tree(mat)
    nt.nodes.clear()

    out = nt.nodes.new("ShaderNodeOutputMaterial")
    out.location = (640, 0)
    mix = nt.nodes.new("ShaderNodeMixShader")
    mix.location = (420, 0)
    nt.links.new(mix.outputs["Shader"], out.inputs["Surface"])

    trans = nt.nodes.new("ShaderNodeBsdfTransparent")
    trans.location = (160, 120)
    bsdf = nt.nodes.new("ShaderNodeBsdfPrincipled")
    bsdf.location = (160, -80)
    bsdf.inputs["Base Color"].default_value = (*floor_color, 1.0)
    bsdf.inputs["Roughness"].default_value = roughness
    if "Specular IOR Level" in bsdf.inputs:
        bsdf.inputs["Specular IOR Level"].default_value = specular
    nt.links.new(trans.outputs["BSDF"], mix.inputs[1])
    nt.links.new(bsdf.outputs["BSDF"], mix.inputs[2])

    tc = nt.nodes.new("ShaderNodeTexCoord")
    tc.location = (-480, 220)
    vlen = nt.nodes.new("ShaderNodeVectorMath")
    vlen.operation = "LENGTH"
    vlen.location = (-280, 220)
    mrange = nt.nodes.new("ShaderNodeMapRange")
    mrange.location = (-80, 220)
    mrange.interpolation_type = "SMOOTHERSTEP"
    mrange.clamp = True
    mrange.inputs["From Min"].default_value = radius * 1.1
    mrange.inputs["From Max"].default_value = radius * 3.4
    mrange.inputs["To Min"].default_value = 1.0
    mrange.inputs["To Max"].default_value = 0.0
    nt.links.new(tc.outputs["Object"], vlen.inputs[0])
    nt.links.new(vlen.outputs["Value"], mrange.inputs["Value"])
    nt.links.new(mrange.outputs["Result"], mix.inputs["Fac"])

    floor_obj.data.materials.append(mat)
    return floor_obj, bsdf, mat


def _create_lights(stage_col: bpy.types.Collection, center: Vector, radius: float, lights_cfg: List[Dict[str, Any]]) -> None:
    for cfg in lights_cfg:
        ldata = bpy.data.lights.new(cfg["name"], type="AREA")
        ldata.color = cfg["color"]
        dist = radius * float(cfg["dist"])
        ldata.energy = float(cfg["energy"]) * (radius ** 2) * (float(cfg["dist"]) ** 2)
        shape = cfg.get("shape", "DISK")
        ldata.shape = shape
        ldata.size = radius * float(cfg["size"])
        if shape == "RECTANGLE":
            ldata.size_y = radius * float(cfg.get("size_y", cfg["size"]))
        if "spread_deg" in cfg:
            spread_rad = math.radians(float(cfg["spread_deg"]))
            ldata.spread = spread_rad
            ldata.energy *= math.sin(spread_rad * 0.5) ** 2
        ldata.use_shadow = bool(cfg.get("cast_shadow", True))

        lobj = bpy.data.objects.new(cfg["name"], ldata)
        lobj.visible_camera = False
        stage_col.objects.link(lobj)
        loc = center + _dir_from_az_el(float(cfg["az"]), float(cfg["el"])) * dist
        _point_at(lobj, loc, center)


def _apply_lookdev_overrides(asset_objs: List[bpy.types.Object], radius: float, lookdev: Dict[str, Any]) -> None:
    if not lookdev:
        return
    normal_strength = lookdev.get("normal_strength")
    ao_strength = float(lookdev.get("ao_cavity_strength", 0.0))

    seen_mats = set()
    for obj in asset_objs:
        for slot in obj.material_slots:
            mat = slot.material
            if mat is None or mat.name in seen_mats or not mat.node_tree:
                continue
            seen_mats.add(mat.name)
            nt = mat.node_tree
            if normal_strength is not None:
                for n in nt.nodes:
                    if n.type == "NORMAL_MAP" and "Strength" in n.inputs:
                        n.inputs["Strength"].default_value = float(normal_strength)

            if ao_strength > 0.0:
                bsdf = next((n for n in nt.nodes if n.type == "BSDF_PRINCIPLED"), None)
                if bsdf is not None and bsdf.inputs["Base Color"].is_linked:
                    src_socket = bsdf.inputs["Base Color"].links[0].from_socket
                    for ln in list(bsdf.inputs["Base Color"].links):
                        nt.links.remove(ln)
                    ao = nt.nodes.new("ShaderNodeAmbientOcclusion")
                    ao.samples = 16
                    ao.inputs["Distance"].default_value = radius * 0.32
                    ao.location = (bsdf.location.x - 420, bsdf.location.y + 180)
                    nt.links.new(src_socket, ao.inputs["Color"])

                    mix_ao = nt.nodes.new("ShaderNodeMix")
                    mix_ao.data_type = "RGBA"
                    mix_ao.blend_type = "MULTIPLY"
                    mix_ao.location = (bsdf.location.x - 200, bsdf.location.y + 120)
                    _find_input(mix_ao, "Factor", "VALUE").default_value = ao_strength
                    nt.links.new(src_socket, _find_input(mix_ao, "A", "RGBA"))
                    nt.links.new(ao.outputs["Color"], _find_input(mix_ao, "B", "RGBA"))
                    nt.links.new(_find_output(mix_ao, "Result", "RGBA"), bsdf.inputs["Base Color"])


def _setup_compositor(scene: bpy.types.Scene, comp_cfg: Dict[str, Any]) -> None:
    bloom_cfg = comp_cfg.get("bloom", {})
    cb_cfg = comp_cfg.get("color_balance", {})
    vig_cfg = comp_cfg.get("vignette", {})
    lens_cfg = comp_cfg.get("lens_dispersion", {})

    if not any(c.get("enabled", False) for c in (bloom_cfg, cb_cfg, vig_cfg, lens_cfg)) and not comp_cfg.get("enabled", True):
        scene.compositing_node_group = None
        return

    ng = bpy.data.node_groups.new("Render_Compositor", "CompositorNodeTree")
    ng.interface.new_socket(name="Image", in_out="OUTPUT", socket_type="NodeSocketColor")
    scene.compositing_node_group = ng

    rl = ng.nodes.new("CompositorNodeRLayers")
    rl.location = (-400, 0)
    cur_socket = rl.outputs["Image"]
    x_pos = -120

    if bloom_cfg.get("enabled", True):
        gl = ng.nodes.new("CompositorNodeGlare")
        gl.location = (x_pos, 0)
        for t_cand in ("Bloom", "Fog Glow"):
            try:
                gl.inputs["Type"].default_value = t_cand
                break
            except Exception:
                pass
        try:
            gl.inputs["Quality"].default_value = "High"
        except Exception:
            pass
        gl.inputs["Threshold"].default_value = float(bloom_cfg.get("threshold", 1.20))
        gl.inputs["Strength"].default_value = float(bloom_cfg.get("strength", 0.10))
        gl.inputs["Size"].default_value = float(bloom_cfg.get("size", 0.65))
        ng.links.new(cur_socket, gl.inputs["Image"])
        cur_socket = gl.outputs["Image"]
        x_pos += 260

    if cb_cfg.get("enabled", False):
        cb = ng.nodes.new("CompositorNodeColorBalance")
        cb.location = (x_pos, 0)
        cb.inputs["Factor"].default_value = float(cb_cfg.get("factor", 0.20))
        if "lift" in cb_cfg:
            _find_input(cb, "Lift", "RGBA").default_value = tuple(cb_cfg["lift"])
        if "gamma" in cb_cfg:
            _find_input(cb, "Gamma", "RGBA").default_value = tuple(cb_cfg["gamma"])
        if "gain" in cb_cfg:
            _find_input(cb, "Gain", "RGBA").default_value = tuple(cb_cfg["gain"])
        ng.links.new(cur_socket, cb.inputs["Image"])
        cur_socket = cb.outputs["Image"]
        x_pos += 260

    if lens_cfg.get("enabled", False):
        ld = ng.nodes.new("CompositorNodeLensdist")
        ld.location = (x_pos, 0)
        ld.inputs["Distortion"].default_value = float(lens_cfg.get("distortion", -0.004))
        ld.inputs["Dispersion"].default_value = float(lens_cfg.get("dispersion", 0.005))
        ld.inputs["Fit"].default_value = True
        ng.links.new(cur_socket, ld.inputs["Image"])
        cur_socket = ld.outputs["Image"]
        x_pos += 260

    if vig_cfg.get("enabled", False):
        ell = ng.nodes.new("CompositorNodeEllipseMask")
        ell.location = (x_pos - 60, -240)
        pos_sock = ell.inputs["Position"]
        size_sock = ell.inputs["Size"]
        if len(pos_sock.default_value) == 2:
            pos_sock.default_value = (0.5, 0.5)
        else:
            pos_sock.default_value = (0.5, 0.5, 0.0)
        vsz = vig_cfg.get("size", [0.88, 0.88])
        if len(size_sock.default_value) == 2:
            size_sock.default_value = (float(vsz[0]), float(vsz[1]))
        else:
            size_sock.default_value = (float(vsz[0]), float(vsz[1]), 0.0)

        blr = ng.nodes.new("CompositorNodeBlur")
        blr.location = (x_pos + 160, -240)
        bpx = float(vig_cfg.get("blur_px", 220.0))
        blr.inputs["Size"].default_value = (bpx, bpx)
        ng.links.new(ell.outputs["Mask"], blr.inputs["Image"])

        dark_val = max(0.35, 1.0 - float(vig_cfg.get("strength", 0.22)))
        vig_mix = ng.nodes.new("ShaderNodeMix")
        vig_mix.data_type = "RGBA"
        vig_mix.blend_type = "MULTIPLY"
        vig_mix.location = (x_pos + 380, -40)
        _find_input(vig_mix, "Factor", "VALUE").default_value = 1.0
        ng.links.new(cur_socket, _find_input(vig_mix, "A", "RGBA"))

        bright_mix = ng.nodes.new("ShaderNodeMix")
        bright_mix.data_type = "RGBA"
        bright_mix.location = (x_pos + 220, -400)
        _find_input(bright_mix, "A", "RGBA").default_value = (dark_val, dark_val, dark_val, 1.0)
        _find_input(bright_mix, "B", "RGBA").default_value = (1.0, 1.0, 1.0, 1.0)
        ng.links.new(blr.outputs["Image"], _find_input(bright_mix, "Factor", "VALUE"))
        ng.links.new(_find_output(bright_mix, "Result", "RGBA"), _find_input(vig_mix, "B", "RGBA"))

        cur_socket = _find_output(vig_mix, "Result", "RGBA")
        x_pos += 580

    out = ng.nodes.new("NodeGroupOutput")
    out.location = (x_pos + 80, 0)
    ng.links.new(cur_socket, out.inputs["Image"])


def _make_clay_material(radius: float) -> bpy.types.Material:
    mat = bpy.data.materials.new("Render_Mat_Clay")
    nt = _ensure_node_tree(mat)
    nt.nodes.clear()
    out = nt.nodes.new("ShaderNodeOutputMaterial")
    out.location = (440, 0)
    bsdf = nt.nodes.new("ShaderNodeBsdfPrincipled")
    bsdf.location = (180, 0)
    bsdf.inputs["Roughness"].default_value = 0.48
    if "Specular IOR Level" in bsdf.inputs:
        bsdf.inputs["Specular IOR Level"].default_value = 0.42
    ao = nt.nodes.new("ShaderNodeAmbientOcclusion")
    ao.samples = 16
    ao.inputs["Distance"].default_value = radius * 0.35
    ao.location = (-260, 120)
    ao.inputs["Color"].default_value = (0.62, 0.60, 0.57, 1.0)
    mix = nt.nodes.new("ShaderNodeMix")
    mix.data_type = "RGBA"
    mix.blend_type = "MULTIPLY"
    mix.location = (-40, 120)
    _find_input(mix, "Factor", "VALUE").default_value = 0.58
    _find_input(mix, "A", "RGBA").default_value = (0.62, 0.60, 0.57, 1.0)
    nt.links.new(ao.outputs["Color"], _find_input(mix, "B", "RGBA"))
    nt.links.new(_find_output(mix, "Result", "RGBA"), bsdf.inputs["Base Color"])
    nt.links.new(bsdf.outputs["BSDF"], out.inputs["Surface"])
    return mat


def _make_wire_material() -> bpy.types.Material:
    mat = bpy.data.materials.new("Render_Mat_Wire")
    nt = _ensure_node_tree(mat)
    nt.nodes.clear()
    out = nt.nodes.new("ShaderNodeOutputMaterial")
    out.location = (460, 0)
    bsdf = nt.nodes.new("ShaderNodeBsdfPrincipled")
    bsdf.location = (180, 0)
    bsdf.inputs["Roughness"].default_value = 0.52
    wf = nt.nodes.new("ShaderNodeWireframe")
    wf.use_pixel_size = True
    wf.inputs["Size"].default_value = 1.15
    wf.location = (-260, 120)
    mix = nt.nodes.new("ShaderNodeMix")
    mix.data_type = "RGBA"
    mix.location = (-40, 120)
    _find_input(mix, "A", "RGBA").default_value = (0.64, 0.65, 0.66, 1.0)
    _find_input(mix, "B", "RGBA").default_value = (0.04, 0.06, 0.08, 1.0)
    nt.links.new(wf.outputs["Fac"], _find_input(mix, "Factor", "VALUE"))
    nt.links.new(_find_output(mix, "Result", "RGBA"), bsdf.inputs["Base Color"])
    nt.links.new(bsdf.outputs["BSDF"], out.inputs["Surface"])
    return mat


def _make_wire_tube_material() -> bpy.types.Material:
    mat = bpy.data.materials.new("Render_Mat_QuadWireLine")
    nt = _ensure_node_tree(mat)
    nt.nodes.clear()
    out = nt.nodes.new("ShaderNodeOutputMaterial")
    out.location = (380, 0)
    bsdf = nt.nodes.new("ShaderNodeBsdfPrincipled")
    bsdf.location = (120, 0)
    bsdf.inputs["Base Color"].default_value = (0.035, 0.055, 0.068, 1.0)
    bsdf.inputs["Roughness"].default_value = 0.40
    if "Emission Color" in bsdf.inputs:
        bsdf.inputs["Emission Color"].default_value = (0.02, 0.04, 0.045, 1.0)
    if "Emission Strength" in bsdf.inputs:
        bsdf.inputs["Emission Strength"].default_value = 0.05
    nt.links.new(bsdf.outputs["BSDF"], out.inputs["Surface"])
    return mat


def _build_quad_wire_gn(wire_mat: bpy.types.Material, wire_radius: float) -> bpy.types.NodeTree:
    gng = bpy.data.node_groups.new("Render_QuadWire_GN", "GeometryNodeTree")
    gng.interface.new_socket(name="Geometry", in_out="INPUT", socket_type="NodeSocketGeometry")
    gng.interface.new_socket(name="Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")
    gi = gng.nodes.new("NodeGroupInput")
    gi.location = (-400, 0)
    go = gng.nodes.new("NodeGroupOutput")
    go.location = (420, 0)

    m2c = gng.nodes.new("GeometryNodeMeshToCurve")
    m2c.location = (-180, 60)
    circ = gng.nodes.new("GeometryNodeCurvePrimitiveCircle")
    circ.location = (-180, -140)
    circ.inputs["Resolution"].default_value = 4
    circ.inputs["Radius"].default_value = wire_radius
    c2m = gng.nodes.new("GeometryNodeCurveToMesh")
    c2m.location = (40, 20)
    sm = gng.nodes.new("GeometryNodeSetMaterial")
    sm.location = (220, 20)
    sm.inputs["Material"].default_value = wire_mat

    gng.links.new(gi.outputs["Geometry"], m2c.inputs["Mesh"])
    gng.links.new(m2c.outputs["Curve"], c2m.inputs["Curve"])
    gng.links.new(circ.outputs["Curve"], c2m.inputs["Profile Curve"])
    gng.links.new(c2m.outputs["Mesh"], sm.inputs["Geometry"])
    gng.links.new(sm.outputs["Geometry"], go.inputs["Geometry"])
    return gng


def _render_breakdown_passes(
    scene: bpy.types.Scene,
    asset_objs: List[bpy.types.Object],
    bd_cfg: Dict[str, Any],
    primary_cam_cfg: Dict[str, Any],
    cam_obj: bpy.types.Object,
    cam_data: bpy.types.Camera,
    center: Vector,
    radius: float,
    floor_obj: bpy.types.Object,
    floor_bsdf: bpy.types.Node,
    world_info: Dict[str, Any],
    preset: Dict[str, Any],
    still_dir: Path,
) -> Dict[str, str]:
    lens = float(primary_cam_cfg.get("lens", 55.0))
    cam_data.lens = lens
    cam_data.dof.use_dof = False
    fov = 2.0 * math.atan(cam_data.sensor_width / (2.0 * lens))
    dist = (radius * float(primary_cam_cfg.get("distance_mult", 0.90))) / math.sin(fov * 0.5)
    tgt = center + Vector(primary_cam_cfg.get("target_offset", (0.0, 0.0, 0.0)))
    loc = tgt + _dir_from_az_el(float(primary_cam_cfg["azimuth_deg"]), float(primary_cam_cfg["elevation_deg"])) * dist
    _point_at(cam_obj, loc, tgt)

    scene.render.resolution_x = int(bd_cfg.get("res_x", 1440))
    scene.render.resolution_y = int(bd_cfg.get("res_y", 1440))
    scene.cycles.samples = int(bd_cfg.get("samples", 64))

    # Neutral slate studio cyclorama & floor for clean clay / wireframe inspection
    grad_mix, _ = world_info["bg_cam_nodes"]
    orig_top = tuple(_find_input(grad_mix, "B", "RGBA").default_value)
    orig_bot = tuple(_find_input(grad_mix, "A", "RGBA").default_value)
    orig_floor_col = tuple(floor_bsdf.inputs["Base Color"].default_value)
    orig_floor_rough = float(floor_bsdf.inputs["Roughness"].default_value)
    orig_floor_spec = float(floor_bsdf.inputs["Specular IOR Level"].default_value) if "Specular IOR Level" in floor_bsdf.inputs else 0.20

    saved_light_colors: List[Tuple[bpy.types.Light, Tuple[float, float, float]]] = []
    stage_col = bpy.data.collections.get("Render_Stage")
    if stage_col is not None:
        for lo in stage_col.objects:
            if lo.type == "LIGHT":
                saved_light_colors.append((lo.data, tuple(lo.data.color)))
                # Neutralize saturated colored rims for clean neutral clay/wire breakdown
                r, g, b = lo.data.color
                if max(r, g, b) - min(r, g, b) > 0.25:
                    lo.data.color = (0.86, 0.92, 1.0)

    _find_input(grad_mix, "A", "RGBA").default_value = (0.072, 0.082, 0.100, 1.0)
    _find_input(grad_mix, "B", "RGBA").default_value = (0.030, 0.036, 0.046, 1.0)
    floor_bsdf.inputs["Base Color"].default_value = (0.064, 0.074, 0.090, 1.0)
    floor_bsdf.inputs["Roughness"].default_value = 0.82
    if "Specular IOR Level" in floor_bsdf.inputs:
        floor_bsdf.inputs["Specular IOR Level"].default_value = 0.04

    clay_mat = _make_clay_material(radius)
    saved_slots: List[Tuple[bpy.types.Object, List[Optional[bpy.types.Material]]]] = []
    for obj in asset_objs:
        saved_slots.append((obj, [s.material for s in obj.material_slots]))
        if len(obj.material_slots) == 0:
            obj.data.materials.append(clay_mat)
        else:
            for s in obj.material_slots:
                s.material = clay_mat

    out_paths: Dict[str, str] = {}
    clay_png = still_dir / "breakdown_clay.png"
    scene.render.filepath = str(clay_png)
    bpy.ops.render.render(write_still=True)
    out_paths["clay"] = str(clay_png)

    wire_mode = bd_cfg.get("wire_mode", "quad_gn")
    wire_png = still_dir / "breakdown_wire.png"
    if wire_mode == "quad_gn":
        wire_col = bpy.data.collections.new("Render_Wire_Overlay")
        scene.collection.children.link(wire_col)
        wire_line_mat = _make_wire_tube_material()
        wire_radius = radius * float(bd_cfg.get("wire_radius_mult", 0.0022))
        gn_tree = _build_quad_wire_gn(wire_line_mat, wire_radius)

        for obj in asset_objs:
            wmesh = obj.data.copy()
            bm = bmesh.new()
            bm.from_mesh(wmesh)
            bmesh.ops.join_triangles(
                bm,
                faces=bm.faces[:],
                angle_face_threshold=math.radians(35.0),
                angle_shape_threshold=math.radians(35.0),
                cmp_seam=True,
                cmp_sharp=True,
                cmp_uvs=True,
                cmp_vcols=False,
                cmp_materials=True,
            )
            bm.to_mesh(wmesh)
            bm.free()
            wobj = bpy.data.objects.new(f"Render_Wire_{obj.name}", wmesh)
            wobj.matrix_world = obj.matrix_world.copy()
            wobj.visible_shadow = False
            wobj.visible_diffuse = False
            wobj.visible_glossy = False
            wobj.visible_transmission = False
            wobj.visible_volume_scatter = False
            mod = wobj.modifiers.new("Render_QuadWire", "NODES")
            mod.node_group = gn_tree
            wire_col.objects.link(wobj)

        scene.render.filepath = str(wire_png)
        bpy.ops.render.render(write_still=True)
        out_paths["wire"] = str(wire_png)

        for wobj in list(wire_col.objects):
            wdata = wobj.data
            bpy.data.objects.remove(wobj, do_unlink=True)
            if wdata and wdata.users == 0:
                bpy.data.meshes.remove(wdata)
        bpy.data.collections.remove(wire_col)
        bpy.data.node_groups.remove(gn_tree)
        bpy.data.materials.remove(wire_line_mat)
    else:
        wire_mat = _make_wire_material()
        for obj in asset_objs:
            for s in obj.material_slots:
                s.material = wire_mat
        scene.render.filepath = str(wire_png)
        bpy.ops.render.render(write_still=True)
        out_paths["wire"] = str(wire_png)
        bpy.data.materials.remove(wire_mat)

    # Restore original asset materials & preset studio backdrop/floor
    for obj, orig_mats in saved_slots:
        for i, m in enumerate(orig_mats):
            obj.material_slots[i].material = m
    for ld, col in saved_light_colors:
        ld.color = col
    _find_input(grad_mix, "B", "RGBA").default_value = orig_top
    _find_input(grad_mix, "A", "RGBA").default_value = orig_bot
    floor_bsdf.inputs["Base Color"].default_value = orig_floor_col
    floor_bsdf.inputs["Roughness"].default_value = orig_floor_rough
    if "Specular IOR Level" in floor_bsdf.inputs:
        floor_bsdf.inputs["Specular IOR Level"].default_value = orig_floor_spec
    bpy.data.materials.remove(clay_mat)
    return out_paths


def main() -> int:
    t0 = time.perf_counter()
    args = parse_args()
    spec_path = Path(args.spec).resolve()
    spec = json.loads(spec_path.read_text(encoding="utf-8"))

    input_blend = Path(spec["input_blend"]).resolve()
    output_dir = Path(spec["output_dir"]).resolve()
    output_dir.mkdir(parents=True, exist_ok=True)

    bpy.ops.wm.open_mainfile(filepath=str(input_blend))
    _cleanup_qc_rig()

    scene = bpy.context.scene
    asset_objs = _asset_mesh_objects()
    min_v, max_v, tri_count, poly_count, quad_pct = _compute_bbox(asset_objs)
    dims = max_v - min_v
    center = 0.5 * (min_v + max_v)
    radius = max(0.5 * dims.length, 0.05)

    stage_col = bpy.data.collections.new("Render_Stage")
    scene.collection.children.link(stage_col)

    preset_name = spec.get("lighting_preset", "stylized_emerald_rim")
    if preset_name not in PRESETS:
        raise ValueError(f"Unknown lighting_preset '{preset_name}'; valid={list(PRESETS.keys())}")
    preset = PRESETS[preset_name]

    backend = _configure_cycles_optix(
        scene,
        look=spec.get("look", "AgX - Medium High Contrast"),
        exposure=float(spec.get("exposure", 0.15)),
    )

    hdri_ov = spec.get("hdri", {})
    hdri_cands = [hdri_ov["path"]] + list(preset["hdri_candidates"]) if hdri_ov.get("path") else list(preset["hdri_candidates"])
    world_info = _setup_world_hdri(
        scene,
        hdri_candidates=hdri_cands,
        strength=float(hdri_ov.get("strength", preset["hdri_strength"])),
        glossy_mult=float(hdri_ov.get("glossy_mult", preset.get("hdri_glossy_mult", 1.15))),
        rot_z_deg=float(hdri_ov.get("rot_z_deg", preset["hdri_rot_z_deg"])),
        bg_top_color=tuple(preset["bg_top_color"]),
        bg_bottom_color=tuple(preset["bg_bottom_color"]),
        bg_vignette=float(preset.get("bg_vignette", 0.25)),
    )
    floor_obj, floor_bsdf, _ = _create_infinity_floor(
        stage_col,
        center=center,
        min_z=min_v.z,
        radius=radius,
        floor_color=tuple(preset["floor_color"]),
        roughness=float(preset["floor_roughness"]),
        specular=float(preset.get("floor_specular", 0.32)),
    )
    _create_lights(stage_col, center=center, radius=radius, lights_cfg=preset["lights"])
    _apply_lookdev_overrides(asset_objs, radius=radius, lookdev=spec.get("lookdev", {}))

    comp_cfg = spec.get("compositor", {"bloom": spec.get("bloom", {})})
    _setup_compositor(scene, comp_cfg)

    cam_data = bpy.data.cameras.new("Render_Cam")
    cam_data.clip_start = max(radius * 0.01, 0.002)
    cam_data.clip_end = max(radius * 80.0, 100.0)
    cam_obj = bpy.data.objects.new("Render_Cam", cam_data)
    stage_col.objects.link(cam_obj)
    scene.camera = cam_obj

    stage_blend = spec.get("stage_blend")
    if stage_blend:
        sb_path = Path(stage_blend).resolve()
        sb_path.parent.mkdir(parents=True, exist_ok=True)
        bpy.ops.wm.save_as_mainfile(filepath=str(sb_path))

    manifest_path = output_dir / "render_manifest.json"
    existing_manifest: Dict[str, Any] = {}
    if manifest_path.is_file():
        try:
            existing_manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        except Exception:
            existing_manifest = {}

    manifest: Dict[str, Any] = {
        "asset_name": spec.get("asset_name", input_blend.stem),
        "backend": backend,
        "tri_count": tri_count,
        "poly_count": poly_count,
        "quad_pct": quad_pct,
        "lighting_preset": preset_name,
        "hdri_used": world_info["hdri_used"],
        "hdri_mean_luma": world_info["hdri_mean_luma"],
        "hdri_norm_scale": world_info["hdri_norm_scale"],
        "textures_dir": spec.get("textures_dir"),
        "stage_blend": stage_blend,
        "cameras": existing_manifest.get("cameras", {}) if args.mode in ("turntable", "breakdowns") else {},
        "breakdown": existing_manifest.get("breakdown", {}) if args.mode == "turntable" else {},
        "turntable": existing_manifest.get("turntable", {}) if args.mode in ("stills", "breakdowns") else {},
    }

    still_dir = output_dir / "stills"
    still_dir.mkdir(parents=True, exist_ok=True)

    primary_cam_cfg = None
    for cam_cfg in spec.get("cameras", []):
        if primary_cam_cfg is None or cam_cfg["name"] == "hero_main":
            primary_cam_cfg = cam_cfg

    if args.mode in ("all", "stills"):
        for cam_cfg in spec.get("cameras", []):
            cname = cam_cfg["name"]

            lens = float(cam_cfg.get("lens", 55.0))
            cam_data.lens = lens
            fov = 2.0 * math.atan(cam_data.sensor_width / (2.0 * lens))
            dist = (radius * float(cam_cfg.get("distance_mult", 0.90))) / math.sin(fov * 0.5)
            tgt = center + Vector(cam_cfg.get("target_offset", (0.0, 0.0, 0.0)))
            loc = tgt + _dir_from_az_el(float(cam_cfg["azimuth_deg"]), float(cam_cfg["elevation_deg"])) * dist
            _point_at(cam_obj, loc, tgt)

            if cam_cfg.get("dof_fstop"):
                cam_data.dof.use_dof = True
                cam_data.dof.focus_distance = (tgt - loc).length
                cam_data.dof.aperture_fstop = float(cam_cfg["dof_fstop"])
            else:
                cam_data.dof.use_dof = False

            rx = int(cam_cfg.get("res_x", 1600))
            ry = int(cam_cfg.get("res_y", 1600))
            scene.render.resolution_x = rx
            scene.render.resolution_y = ry
            scene.cycles.samples = int(cam_cfg.get("samples", 128))

            out_png = still_dir / f"{cname}.png"
            scene.render.filepath = str(out_png)
            bpy.ops.render.render(write_still=True)
            manifest["cameras"][cname] = {"path": str(out_png), "res_x": rx, "res_y": ry}

    if args.mode in ("all", "stills", "breakdowns"):
        bd_cfg = spec.get("breakdown", {})
        if bd_cfg.get("enabled", True) and primary_cam_cfg is not None:
            manifest["breakdown"] = _render_breakdown_passes(
                scene=scene,
                asset_objs=asset_objs,
                bd_cfg=bd_cfg,
                primary_cam_cfg=primary_cam_cfg,
                cam_obj=cam_obj,
                cam_data=cam_data,
                center=center,
                radius=radius,
                floor_obj=floor_obj,
                floor_bsdf=floor_bsdf,
                world_info=world_info,
                preset=preset,
                still_dir=still_dir,
            )

    tt_cfg = spec.get("turntable", {})
    if args.mode in ("all", "turntable") and tt_cfg.get("enabled", False):
        n_frames = int(tt_cfg.get("frames", 72))
        tt_dir = output_dir / "turntable_frames"
        tt_dir.mkdir(parents=True, exist_ok=True)
        if not args.resume:
            for old in tt_dir.glob("frame_*.png"):
                old.unlink()

        lens = float(tt_cfg.get("lens", 55.0))
        cam_data.lens = lens
        cam_data.dof.use_dof = False
        fov = 2.0 * math.atan(cam_data.sensor_width / (2.0 * lens))
        dist = (radius * float(tt_cfg.get("distance_mult", 0.92))) / math.sin(fov * 0.5)
        tgt = center + Vector(tt_cfg.get("target_offset", (0.0, 0.0, 0.0)))
        loc = tgt + _dir_from_az_el(float(tt_cfg.get("azimuth_deg", -34.0)), float(tt_cfg.get("elevation_deg", 18.0))) * dist
        _point_at(cam_obj, loc, tgt)

        scene.render.resolution_x = int(tt_cfg.get("res_x", 1024))
        scene.render.resolution_y = int(tt_cfg.get("res_y", 1024))
        scene.cycles.samples = int(tt_cfg.get("samples", 48))

        pivot = bpy.data.objects.new("Render_Turntable_Pivot", None)
        pivot.location = Vector((center.x, center.y, min_v.z))
        stage_col.objects.link(pivot)
        root_assets = [o for o in asset_objs if o.parent is None]
        saved_parents = [(o, o.parent, o.matrix_parent_inverse.copy()) for o in root_assets]
        for o in root_assets:
            o.parent = pivot
            o.matrix_parent_inverse = pivot.matrix_world.inverted()

        prev_persist = scene.render.use_persistent_data
        scene.render.use_persistent_data = True
        try:
            for fidx in range(n_frames):
                out_png = tt_dir / f"frame_{fidx + 1:04d}.png"
                if args.resume and out_png.is_file() and out_png.stat().st_size > 10240:
                    continue
                pivot.rotation_euler.z = math.radians(fidx * 360.0 / n_frames)
                bpy.context.view_layer.update()
                scene.render.filepath = str(out_png)
                bpy.ops.render.render(write_still=True)
                if args.cooldown_sec > 0.0 and fidx + 1 < n_frames:
                    time.sleep(float(args.cooldown_sec))
        finally:
            scene.render.use_persistent_data = prev_persist
            pivot.rotation_euler.z = 0.0
            for o, old_p, old_inv in saved_parents:
                o.parent = old_p
                o.matrix_parent_inverse = old_inv

        manifest["turntable"] = {
            "frames_dir": str(tt_dir),
            "frames": n_frames,
            "fps": int(tt_cfg.get("fps", 24)),
        }

    manifest["elapsed_sec"] = round(time.perf_counter() - t0, 2)
    manifest_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    print(
        f"[render_studio] Mode={args.mode} complete in {manifest['elapsed_sec']}s via {backend} "
        f"({tri_count} tris, {quad_pct}% quads, hdri={world_info['hdri_used']}, scale={world_info['hdri_norm_scale']})"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
