# Blender Modeling JSON Schemas (v1.0)

## 1. `recipe.json` (Route A — `route_hardsurface.py`)

All units are **meters**. Keep `scale` implicit `(1, 1, 1)` on every part; control dimensions via geometry parameters (`size`, `radius`, `depth`, `points`).

```json
{
  "asset_name": "industrial_lantern",
  "collection": "Asset",
  "auto_ground": true,
  "center_xy": true,
  "smooth_angle_deg": 35.0,
  "materials": {
    "CastIron": {
      "base_color": [0.09, 0.095, 0.105, 1.0],
      "metallic": 0.85,
      "roughness": 0.48
    },
    "ClearGlass": {
      "base_color": [0.92, 0.96, 0.98, 1.0],
      "metallic": 0.0,
      "roughness": 0.06,
      "ior": 1.49,
      "transmission_weight": 0.92
    }
  },
  "parts": [
    {
      "name": "Base_Plate",
      "type": "lathe",
      "role": "asset",
      "material": "CastIron",
      "segments": 48,
      "close_caps": true,
      "points": [[0.0, 0.0], [0.09, 0.0], [0.09, 0.015], [0.075, 0.025], [0.0, 0.025]],
      "location": [0.0, 0.0, 0.0],
      "rotation_deg": [0.0, 0.0, 0.0],
      "modifiers": [
        {"type": "bevel", "width": 0.0015, "segments": 2, "angle_limit_deg": 30},
        {"type": "weighted_normal", "keep_sharp": true}
      ]
    },
    {
      "name": "Vent_Cutter_01",
      "type": "box",
      "role": "cutter",
      "size": [0.012, 0.06, 0.018],
      "location": [0.048, 0.0, 0.24],
      "modifiers": [
        {"type": "array", "radial_count": 6, "radial_axis": "Z"}
      ]
    }
  ]
}
```

### Supported `part.type` Values
- `lathe`: `points: [[r, z], ...]`, `segments` (48), `close_caps` (true)
- `extrude_profile`: `points: [[x, y], ...]`, `depth`, `center_z` (true)
- `box`: `size: [sx, sy, sz]`
- `cylinder`: `radius`, `radius_top` (optional), `depth`, `segments` (32), `cap_ends` (true)
- `torus`: `major_radius`, `minor_radius`, `major_segments` (48), `minor_segments` (20)
- `tube_sweep`: `points: [[x, y, z], ...]`, `radius`, `resolution` (8), `bevel_resolution` (6), `spline_type` (`"NURBS"` | `"POLY"`), `cyclic` (false), `convert_to_mesh` (true)
- `cad_import`: `filepath`, `scale_factor` (1.0)

### Supported `modifiers` Entries
- `mirror`: `axis` (`"X"` | `"Y"` | `"Z"` | `"XY"`), `use_clip`, `use_bisect`, `merge_threshold`
- `solidify`: `thickness`, `offset` (`-1.0`), `use_even_offset` (`true`)
- `boolean`: `operation` (`"DIFFERENCE"` | `"UNION"` | `"INTERSECT"`), `cutter` (part name), `solver` (`"EXACT"` | `"MANIFOLD"`)
- `bevel`: `width`, `segments`, `limit_method` (`"ANGLE"`), `angle_limit_deg`, `miter_outer` (`"MITER_ARC"`), `use_clamp_overlap` (`true`)
- `array`: linear (`count`, `constant_offset` or `relative_offset`) OR radial (`radial_count`, `radial_axis`)
- `subsurf`: `levels`, `render_levels`
- `weighted_normal`: `keep_sharp` (`true`)

---

## 2. `cleanup_config.json` (Route B — `route_mesh_cleanup.py`)

```json
{
  "asset_name": "sculpted_urn",
  "target_height_m": 0.42,
  "join_meshes": true,
  "merge_distance": 1e-5,
  "fill_holes_sides": 0,
  "retopo_mode": "quadriflow",
  "target_faces": 3500,
  "bake_maps": ["normal", "ao", "base_color"],
  "bake_resolution": 2048,
  "bake_samples": 32,
  "cage_extrusion": 0.03
}
```

### Supported `retopo_mode` Values
- `quadriflow`: Quad remesh targeting `target_faces` (auto pre-conditions non-manifold input with Voxel Remesh if direct Quadriflow fails).
- `voxel_decimate`: Watertight Voxel Remesh + Collapse Decimate to `target_faces`.
- `decimate_preserve`: Collapse Decimate only (preserves existing topology if already clean).
