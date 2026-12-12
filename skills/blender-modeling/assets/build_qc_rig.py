"""Generate studio_qc_rig.blend with neutral cyclorama, 3-point lights, and diagnostic materials."""

from __future__ import annotations

import argparse
import math
import sys
from pathlib import Path

import bmesh
import bpy
from mathutils import Euler, Vector


def parse_args() -> argparse.Namespace:
    argv = sys.argv[sys.argv.index("--") + 1 :] if "--" in sys.argv else []
    parser = argparse.ArgumentParser(description="Build studio_qc_rig.blend")
    parser.add_argument(
        "--out",
        default=str(Path(__file__).resolve().parent / "studio_qc_rig.blend"),
        help="Output .blend path",
    )
    return parser.parse_args(argv)


def ensure_node_tree(mat: bpy.types.Material) -> bpy.types.NodeTree:
    if mat.node_tree is None:
        mat.use_nodes = True
    nt = mat.node_tree
    nt.nodes.clear()
    return nt


def set_bsdf_input(bsdf: bpy.types.Node, names: tuple[str, ...], value) -> None:
    for name in names:
        if name in bsdf.inputs:
            bsdf.inputs[name].default_value = value
            return


def make_backdrop(collection: bpy.types.Collection, parent: bpy.types.Object) -> bpy.types.Object:
    mesh = bpy.data.meshes.new("QC_Backdrop_Mesh")
    bm = bmesh.new()

    width = 14.0
    x_segs = 4
    curve_pts: list[tuple[float, float]] = [
        (-5.5, 0.0),
        (-2.5, 0.0),
        (1.6, 0.0),
    ]
    # Quarter-circle fillet from Y=1.6..3.6, Z=0.0..2.0, then vertical back wall to Z=6.5.
    radius = 2.0
    arc_steps = 12
    for i in range(1, arc_steps + 1):
        theta = (math.pi * 0.5) * (i / arc_steps)
        y = 1.6 + radius * math.sin(theta)
        z = radius * (1.0 - math.cos(theta))
        curve_pts.append((y, z))
    curve_pts.append((3.6, 6.5))

    rows: list[list[bmesh.types.BMVert]] = []
    for y, z in curve_pts:
        row = []
        for ix in range(x_segs + 1):
            x = -width * 0.5 + width * (ix / x_segs)
            row.append(bm.verts.new((x, y, z)))
        rows.append(row)

    for r in range(len(rows) - 1):
        for c in range(x_segs):
            v00 = rows[r][c]
            v10 = rows[r][c + 1]
            v11 = rows[r + 1][c + 1]
            v01 = rows[r + 1][c]
            bm.faces.new((v00, v10, v11, v01))

    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    for f in bm.faces:
        f.smooth = True
    bm.to_mesh(mesh)
    bm.free()

    obj = bpy.data.objects.new("QC_Backdrop", mesh)
    collection.objects.link(obj)
    obj.parent = parent

    mat = bpy.data.materials.new("QC_Mat_Backdrop")
    mat.use_fake_user = True
    nt = ensure_node_tree(mat)
    out = nt.nodes.new("ShaderNodeOutputMaterial")
    bsdf = nt.nodes.new("ShaderNodeBsdfPrincipled")
    set_bsdf_input(bsdf, ("Base Color",), (0.115, 0.125, 0.140, 1.0))
    set_bsdf_input(bsdf, ("Roughness",), 0.88)
    set_bsdf_input(bsdf, ("Specular IOR Level", "Specular"), 0.25)
    nt.links.new(bsdf.outputs["BSDF"], out.inputs["Surface"])
    obj.data.materials.append(mat)
    return obj


def add_area_light(
    collection: bpy.types.Collection,
    parent: bpy.types.Object,
    name: str,
    location: tuple[float, float, float],
    target: tuple[float, float, float],
    energy: float,
    color: tuple[float, float, float],
    size: float,
    size_y: float,
) -> bpy.types.Object:
    ldata = bpy.data.lights.new(name=name, type="AREA")
    ldata.energy = energy
    ldata.color = color
    ldata.shape = "RECTANGLE"
    ldata.size = size
    ldata.size_y = size_y
    if hasattr(ldata, "spread"):
        ldata.spread = math.radians(110.0)

    lobj = bpy.data.objects.new(name, ldata)
    collection.objects.link(lobj)
    lobj.parent = parent
    lobj.location = Vector(location)
    direction = Vector(target) - Vector(location)
    lobj.rotation_euler = direction.to_track_quat("-Z", "Y").to_euler()
    return lobj


def build_diagnostic_materials() -> None:
    # 1. Clay + Pointiness Cavity (OPTIX-safe, zero AO ray-loop hang)
    m_clay = bpy.data.materials.new("QC_Mat_Clay")
    m_clay.use_fake_user = True
    nt = ensure_node_tree(m_clay)
    out = nt.nodes.new("ShaderNodeOutputMaterial")
    bsdf = nt.nodes.new("ShaderNodeBsdfPrincipled")
    geom_c = nt.nodes.new("ShaderNodeNewGeometry")
    ramp = nt.nodes.new("ShaderNodeValToRGB")
    ramp.color_ramp.elements[0].position = 0.44
    ramp.color_ramp.elements[0].color = (0.48, 0.46, 0.44, 1.0)
    ramp.color_ramp.elements[1].position = 0.56
    ramp.color_ramp.elements[1].color = (0.72, 0.69, 0.65, 1.0)
    nt.links.new(geom_c.outputs["Pointiness"], ramp.inputs["Fac"])
    nt.links.new(ramp.outputs["Color"], bsdf.inputs["Base Color"])
    set_bsdf_input(bsdf, ("Roughness",), 0.50)
    set_bsdf_input(bsdf, ("Specular IOR Level", "Specular"), 0.35)
    nt.links.new(bsdf.outputs["BSDF"], out.inputs["Surface"])

    # 2. Wireframe Topology
    m_wire = bpy.data.materials.new("QC_Mat_Wireframe")
    m_wire.use_fake_user = True
    nt = ensure_node_tree(m_wire)
    out = nt.nodes.new("ShaderNodeOutputMaterial")
    wf = nt.nodes.new("ShaderNodeWireframe")
    wf.use_pixel_size = True
    wf.inputs["Size"].default_value = 1.35
    bsdf_fill = nt.nodes.new("ShaderNodeBsdfPrincipled")
    set_bsdf_input(bsdf_fill, ("Base Color",), (0.74, 0.77, 0.81, 1.0))
    set_bsdf_input(bsdf_fill, ("Roughness",), 0.62)
    emit_line = nt.nodes.new("ShaderNodeEmission")
    emit_line.inputs["Color"].default_value = (0.04, 0.05, 0.07, 1.0)
    emit_line.inputs["Strength"].default_value = 1.0
    mix_sh = nt.nodes.new("ShaderNodeMixShader")
    nt.links.new(wf.outputs["Fac"], mix_sh.inputs["Fac"])
    nt.links.new(bsdf_fill.outputs["BSDF"], mix_sh.inputs[1])
    nt.links.new(emit_line.outputs["Emission"], mix_sh.inputs[2])
    nt.links.new(mix_sh.outputs["Shader"], out.inputs["Surface"])

    # 3. Face Orientation (Blue front / Alarm Red back)
    m_face = bpy.data.materials.new("QC_Mat_FaceOrientation")
    m_face.use_fake_user = True
    nt = ensure_node_tree(m_face)
    out = nt.nodes.new("ShaderNodeOutputMaterial")
    geom = nt.nodes.new("ShaderNodeNewGeometry")
    bsdf_front = nt.nodes.new("ShaderNodeBsdfPrincipled")
    set_bsdf_input(bsdf_front, ("Base Color",), (0.09, 0.36, 0.96, 1.0))
    set_bsdf_input(bsdf_front, ("Roughness",), 0.58)
    set_bsdf_input(bsdf_front, ("Specular IOR Level", "Specular"), 0.25)
    emit_back = nt.nodes.new("ShaderNodeEmission")
    emit_back.inputs["Color"].default_value = (1.0, 0.04, 0.06, 1.0)
    emit_back.inputs["Strength"].default_value = 1.6
    mix_sh = nt.nodes.new("ShaderNodeMixShader")
    nt.links.new(geom.outputs["Backfacing"], mix_sh.inputs["Fac"])
    nt.links.new(bsdf_front.outputs["BSDF"], mix_sh.inputs[1])
    nt.links.new(emit_back.outputs["Emission"], mix_sh.inputs[2])
    nt.links.new(mix_sh.outputs["Shader"], out.inputs["Surface"])

    # 4. UV Checker Color Grid
    m_uv = bpy.data.materials.new("QC_Mat_UVChecker")
    m_uv.use_fake_user = True
    nt = ensure_node_tree(m_uv)
    out = nt.nodes.new("ShaderNodeOutputMaterial")
    tc = nt.nodes.new("ShaderNodeTexCoord")
    tex = nt.nodes.new("ShaderNodeTexImage")
    img = bpy.data.images.new("QC_ColorGrid", width=1024, height=1024)
    img.generated_type = "COLOR_GRID"
    img.pack()
    img.use_fake_user = True
    tex.image = img
    bsdf = nt.nodes.new("ShaderNodeBsdfPrincipled")
    set_bsdf_input(bsdf, ("Roughness",), 0.65)
    nt.links.new(tc.outputs["UV"], tex.inputs["Vector"])
    nt.links.new(tex.outputs["Color"], bsdf.inputs["Base Color"])
    nt.links.new(bsdf.outputs["BSDF"], out.inputs["Surface"])


def main() -> int:
    args = parse_args()
    out_path = Path(args.out).resolve()
    out_path.parent.mkdir(parents=True, exist_ok=True)

    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    scene.unit_settings.system = "METRIC"
    scene.unit_settings.scale_length = 1.0

    col = bpy.data.collections.new("QC_Studio_Rig")
    scene.collection.children.link(col)

    root = bpy.data.objects.new("QC_Rig_Root", None)
    root.empty_display_type = "PLAIN_AXES"
    root.empty_display_size = 0.2
    col.objects.link(root)

    make_backdrop(col, root)

    # Lights calibrated around unit radius 1.0m asset centered at (0,0,0.5)
    target = (0.0, 0.0, 0.5)
    add_area_light(col, root, "QC_Light_Key", (2.4, -2.5, 2.6), target, 240.0, (1.0, 0.97, 0.92), 1.6, 1.6)
    add_area_light(col, root, "QC_Light_Fill", (-2.6, -2.0, 1.8), target, 95.0, (0.84, 0.91, 1.0), 2.2, 2.2)
    add_area_light(col, root, "QC_Light_Rim", (-1.4, 2.4, 2.8), target, 175.0, (0.96, 0.98, 1.0), 1.5, 0.9)

    build_diagnostic_materials()
    bpy.ops.wm.save_as_mainfile(filepath=str(out_path))
    print(f"[build_qc_rig] Saved {out_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
