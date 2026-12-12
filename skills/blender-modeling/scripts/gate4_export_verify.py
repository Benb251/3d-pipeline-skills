"""Gate 4: Master .blend pack + optional joined Substance/Game export + GLB/FBX/USD round-trip verify."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import bpy
from mathutils import Vector


SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))
import aaa_tools  # noqa: E402


def parse_args() -> argparse.Namespace:
    argv = sys.argv[sys.argv.index("--") + 1 :] if "--" in sys.argv else []
    parser = argparse.ArgumentParser(description="Export and round-trip verify asset")
    parser.add_argument("--blend", required=True, help="Source .blend path")
    parser.add_argument("--out-dir", required=True, help="Output directory for master blend & exports")
    parser.add_argument("--asset-name", required=True, help="Output asset base name")
    parser.add_argument("--collection", default="Asset", help="Collection to export")
    parser.add_argument("--formats", default="glb", help="Comma-separated export formats: glb,fbx,usd")
    parser.add_argument(
        "--join-export",
        action="store_true",
        help="Join all Asset meshes (with applied modifiers) into 1 unified mesh for Substance/Game export",
    )
    parser.add_argument(
        "--repack-export-uv",
        action="store_true",
        help="Run average_islands_scale + pack_islands across the joined/applied export mesh",
    )
    parser.add_argument(
        "--aaa-bake-pack",
        action="store_true",
        help="Export Match-by-Name <asset>_low.fbx, <asset>_high.fbx, <asset>_cage.fbx with ColorID + explicit triangulation, plus unified game-ready GLB",
    )
    return parser.parse_args(argv)


def measure_objects(objs: list[bpy.types.Object], evaluated: bool) -> dict:
    depsgraph = bpy.context.evaluated_depsgraph_get() if evaluated else None
    min_v = Vector((float("inf"), float("inf"), float("inf")))
    max_v = Vector((float("-inf"), float("-inf"), float("-inf")))
    total_tris = 0
    total_ngons = 0
    mats: set[str] = set()
    uv_count = 0
    mesh_count = 0

    for obj in objs:
        if obj.type != "MESH" or obj.hide_render:
            continue
        mesh_count += 1
        if evaluated and depsgraph is not None:
            eobj = obj.evaluated_get(depsgraph)
            mesh = eobj.to_mesh()
            mat = eobj.matrix_world
        else:
            mesh = obj.data
            mat = obj.matrix_world

        for v in mesh.vertices:
            wp = mat @ v.co
            min_v.x = min(min_v.x, wp.x)
            min_v.y = min(min_v.y, wp.y)
            min_v.z = min(min_v.z, wp.z)
            max_v.x = max(max_v.x, wp.x)
            max_v.y = max(max_v.y, wp.y)
            max_v.z = max(max_v.z, wp.z)

        total_tris += sum(max(len(p.vertices) - 2, 1) for p in mesh.polygons)
        total_ngons += sum(1 for p in mesh.polygons if len(p.vertices) > 4)
        uv_count += len(obj.data.uv_layers)
        for m in obj.data.materials:
            if m is not None:
                mats.add(m.name)
        if evaluated and depsgraph is not None:
            eobj.to_mesh_clear()

    dims = [round(max_v[i] - min_v[i], 5) for i in range(3)] if mesh_count > 0 else [0.0, 0.0, 0.0]
    return {
        "mesh_count": mesh_count,
        "tris": total_tris,
        "ngons": total_ngons,
        "dimensions_m": dims,
        "material_count": len(mats),
        "materials": sorted(mats),
        "uv_layers_total": uv_count,
    }


def build_joined_export_mesh(
    src_objs: list[bpy.types.Object],
    asset_name: str,
    repack_uv: bool,
) -> bpy.types.Object:
    depsgraph = bpy.context.evaluated_depsgraph_get()
    dups: list[bpy.types.Object] = []

    for o in src_objs:
        eobj = o.evaluated_get(depsgraph)
        new_mesh = bpy.data.meshes.new_from_object(eobj, preserve_all_data_layers=True, depsgraph=depsgraph)
        new_mesh.name = f"{o.name}_Eval"
        dup = bpy.data.objects.new(f"{o.name}_ExportPart", new_mesh)
        dup.matrix_world = o.matrix_world.copy()
        bpy.context.scene.collection.objects.link(dup)
        dups.append(dup)

    bpy.ops.object.select_all(action="DESELECT")
    for d in dups:
        d.select_set(True)
    bpy.context.view_layer.objects.active = dups[0]
    bpy.ops.object.transform_apply(location=True, rotation=True, scale=True)
    if len(dups) > 1:
        bpy.ops.object.join()

    joined = bpy.context.view_layer.objects.active
    joined.name = asset_name
    joined.data.name = f"{asset_name}_Mesh"

    if repack_uv:
        if len(joined.data.uv_layers) == 0:
            joined.data.uv_layers.new(name="UVMap")
        bpy.ops.object.select_all(action="DESELECT")
        joined.select_set(True)
        bpy.context.view_layer.objects.active = joined
        bpy.context.scene.tool_settings.use_uv_select_sync = True
        bpy.ops.object.mode_set(mode="EDIT")
        bpy.ops.mesh.select_all(action="SELECT")
        bpy.ops.uv.select_all(action="SELECT")
        bpy.ops.uv.average_islands_scale()
        bpy.ops.uv.pack_islands(margin=0.005, margin_method="FRACTION", rotate=True, scale=True, shape_method="CONCAVE")
        bpy.ops.object.mode_set(mode="OBJECT")

    return joined


def _export_fbx_eval_collection(
    src_objs: list[bpy.types.Object],
    out_fbx: Path,
    force_triangulate: bool = False,
    stamp_color_id: bool = True,
) -> list[str]:
    depsgraph = bpy.context.evaluated_depsgraph_get()
    temp_objs: list[bpy.types.Object] = []
    exported_names: list[str] = []

    for o in src_objs:
        was_hidden = o.hide_viewport
        was_hide_render = o.hide_render
        o.hide_viewport = False
        o.hide_render = False
        bpy.context.view_layer.update()
        eobj = o.evaluated_get(depsgraph)
        new_mesh = bpy.data.meshes.new_from_object(eobj, preserve_all_data_layers=True, depsgraph=depsgraph)
        if force_triangulate:
            import bmesh
            bm = bmesh.new()
            bm.from_mesh(new_mesh)
            bmesh.ops.triangulate(bm, faces=list(bm.faces), quad_method="SHORT_EDGE", ngon_method="BEAUTY")
            bm.to_mesh(new_mesh)
            bm.free()
        if stamp_color_id and "aaa_color_id" in o:
            rgba = tuple(float(c) for c in o["aaa_color_id"])
            if len(rgba) == 4:
                aaa_tools.assign_vertex_color_id(new_mesh, rgba)
        # Preserve original object name on temp export object so Painter matches _low/_high/_cage names!
        orig_name = o.name
        o.name = f"{orig_name}__ORIG"
        dup = bpy.data.objects.new(orig_name, new_mesh)
        dup.matrix_world = o.matrix_world.copy()
        bpy.context.scene.collection.objects.link(dup)
        temp_objs.append((dup, o, orig_name, was_hidden, was_hide_render))
        exported_names.append(orig_name)

    bpy.ops.object.select_all(action="DESELECT")
    for dup, _, _, _, _ in temp_objs:
        dup.select_set(True)
    if temp_objs:
        bpy.context.view_layer.objects.active = temp_objs[0][0]
    bpy.ops.object.transform_apply(location=True, rotation=True, scale=True)
    bpy.ops.export_scene.fbx(
        filepath=str(out_fbx),
        use_selection=True,
        apply_scale_options="FBX_SCALE_ALL",
        mesh_smooth_type="FACE",
        colors_type="SRGB",
        prioritize_active_color=True,
        use_mesh_modifiers=False,
    )

    for dup, orig_obj, orig_name, was_hidden, was_hide_render in temp_objs:
        mesh_ref = dup.data
        bpy.data.objects.remove(dup, do_unlink=True)
        bpy.data.meshes.remove(mesh_ref)
        orig_obj.name = orig_name
        orig_obj.hide_viewport = was_hidden
        orig_obj.hide_render = was_hide_render
    return exported_names


def main() -> int:
    args = parse_args()
    blend_path = Path(args.blend).resolve()
    out_dir = Path(args.out_dir).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    formats = [f.strip().lower() for f in args.formats.split(",") if f.strip()]

    bpy.ops.wm.open_mainfile(filepath=str(blend_path))

    for cname in ("Cutters", "HighPoly_Source", "Bake_Cage"):
        c = bpy.data.collections.get(cname)
        if c is not None:
            for o in c.objects:
                o.hide_render = True
                o.hide_viewport = True

    try:
        bpy.ops.file.pack_all()
    except Exception as exc:
        print(f"[gate4_export_verify] pack_all note: {exc}")

    # Always save master .blend with live non-destructive modifiers intact
    master_blend = out_dir / f"{args.asset_name}_master.blend"
    bpy.ops.wm.save_as_mainfile(filepath=str(master_blend))

    col = bpy.data.collections.get(args.collection)
    if col is None:
        raise KeyError(f"Collection '{args.collection}' not found")

    src_objs = [o for o in col.objects if o.type == "MESH" and not o.hide_render]
    exported_files: dict[str, str] = {}
    aaa_pair_report: dict[str, object] = {}

    if args.aaa_bake_pack:
        low_fbx = out_dir / f"{args.asset_name}_low.fbx"
        low_names = _export_fbx_eval_collection(src_objs, low_fbx, force_triangulate=True, stamp_color_id=True)
        exported_files["fbx_low"] = str(low_fbx)

        hp_col = bpy.data.collections.get("HighPoly_Source")
        high_names: list[str] = []
        if hp_col is not None:
            hp_objs = [o for o in hp_col.objects if o.type == "MESH"]
            if hp_objs:
                high_fbx = out_dir / f"{args.asset_name}_high.fbx"
                high_names = _export_fbx_eval_collection(hp_objs, high_fbx, force_triangulate=False, stamp_color_id=True)
                exported_files["fbx_high"] = str(high_fbx)

        cage_col = bpy.data.collections.get("Bake_Cage")
        cage_names: list[str] = []
        if cage_col is not None:
            cage_objs = [o for o in cage_col.objects if o.type == "MESH"]
            if cage_objs:
                cage_fbx = out_dir / f"{args.asset_name}_cage.fbx"
                cage_names = _export_fbx_eval_collection(cage_objs, cage_fbx, force_triangulate=False, stamp_color_id=False)
                exported_files["fbx_cage"] = str(cage_fbx)

        low_bases = {aaa_tools.strip_aaa_suffix(n) for n in low_names}
        high_bases = {aaa_tools.strip_aaa_suffix(n) for n in high_names}
        aaa_pair_report = {
            "low_parts": low_names,
            "high_parts": high_names,
            "cage_parts": cage_names,
            "low_high_pairs_matched": (len(low_bases) > 0 and low_bases == high_bases),
            "unmatched_low": sorted(low_bases - high_bases),
            "unmatched_high": sorted(high_bases - low_bases),
        }

        export_objs = [build_joined_export_mesh(src_objs, args.asset_name, repack_uv=False)]
    elif args.join_export:
        export_objs = [build_joined_export_mesh(src_objs, args.asset_name, repack_uv=args.repack_export_uv)]
    else:
        export_objs = src_objs

    pre_metrics = measure_objects(export_objs, evaluated=True)

    bpy.ops.object.select_all(action="DESELECT")
    for o in export_objs:
        o.select_set(True)
    if export_objs:
        bpy.context.view_layer.objects.active = export_objs[0]

    if "glb" in formats:
        glb_path = out_dir / f"{args.asset_name}.glb"
        bpy.ops.export_scene.gltf(
            filepath=str(glb_path),
            export_format="GLB",
            use_selection=True,
            export_apply=True,
            export_normals=True,
            export_texcoords=True,
            export_materials="EXPORT",
        )
        exported_files["glb"] = str(glb_path)

    if "fbx" in formats and not args.aaa_bake_pack:
        fbx_path = out_dir / f"{args.asset_name}.fbx"
        bpy.ops.export_scene.fbx(
            filepath=str(fbx_path),
            use_selection=True,
            apply_scale_options="FBX_SCALE_ALL",
            mesh_smooth_type="FACE",
            colors_type="SRGB",
            prioritize_active_color=True,
            use_mesh_modifiers=True,
        )
        exported_files["fbx"] = str(fbx_path)

    if "usd" in formats:
        usd_path = out_dir / f"{args.asset_name}.usdc"
        bpy.ops.wm.usd_export(filepath=str(usd_path), selected_objects_only=True)
        exported_files["usd"] = str(usd_path)

    roundtrip = {}
    rt_pass = True
    if args.aaa_bake_pack and not aaa_pair_report.get("low_high_pairs_matched", False):
        rt_pass = False
    if "glb" in exported_files:
        bpy.ops.wm.read_factory_settings(use_empty=True)
        bpy.ops.import_scene.gltf(filepath=exported_files["glb"])
        imp_meshes = [o for o in bpy.data.objects if o.type == "MESH"]
        post_metrics = measure_objects(imp_meshes, evaluated=False)
        dim_deltas = [abs(pre_metrics["dimensions_m"][i] - post_metrics["dimensions_m"][i]) for i in range(3)]
        max_dim_delta = round(max(dim_deltas), 5)
        uv_ok = post_metrics["uv_layers_total"] >= pre_metrics["mesh_count"]
        mat_ok = post_metrics["material_count"] >= min(pre_metrics["material_count"], 1)
        tris_ok = post_metrics["tris"] > 0
        rt_pass = rt_pass and (max_dim_delta <= 0.002) and uv_ok and mat_ok and tris_ok
        roundtrip["glb"] = {
            "post_metrics": post_metrics,
            "max_dim_delta_m": max_dim_delta,
            "uv_preserved": uv_ok,
            "materials_preserved": mat_ok,
            "status": "PASS" if rt_pass else "FAIL",
        }

    manifest = {
        "asset_name": args.asset_name,
        "joined_export": bool(args.join_export),
        "repack_export_uv": bool(args.repack_export_uv),
        "aaa_bake_pack": bool(args.aaa_bake_pack),
        "master_blend": str(master_blend),
        "exports": exported_files,
        "aaa_pairing": aaa_pair_report,
        "pre_export": pre_metrics,
        "roundtrip": roundtrip,
        "status": "PASS" if rt_pass else "FAIL",
    }
    manifest_path = out_dir / f"{args.asset_name}_export_manifest.json"
    manifest_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    print(
        f"[gate4_export_verify] status={manifest['status']} joined={args.join_export} "
        f"ngons={pre_metrics['ngons']} -> {manifest_path}"
    )
    return 0 if rt_pass else 1


if __name__ == "__main__":
    raise SystemExit(main())
