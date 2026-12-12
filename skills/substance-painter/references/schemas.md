# Substance Painter Skill Schemas

## 1. `paint_spec.json`
```json
{
  "open_spp": "D:/Blender/work/asset/substance/asset_baked.spp",
  "mesh_path": "D:/Blender/exports/asset.fbx",
  "spp_path": "D:/Blender/work/asset/substance/asset.spp",
  "export_dir": "D:/Blender/exports/asset_textures",
  "import_textures": {
    "Projected_Albedo": "D:/Blender/work/asset/proj/projected_albedo_2k.png"
  },
  "import_resources": [
    {
      "file": "D:/Sheft/substance/Sheft/generators/TR Stylized Texture/TR-Stylized-Texture-Generator-remastered.sbsar",
      "usage": "generator",
      "name": "TR_Stylized_Gen"
    }
  ],
  "decompile_spsm": {
    "out_json": "references/decompiled_spsm_library.json",
    "items": [
      {"name": "3dex_Stylized_Material_2.3.1", "file": "D:/Sheft/substance/Sheft/smart-materials/Cartoon/CUSTOMIZE/3dex_Stylized_Material_2.3.1.spsm"}
    ]
  },
  "project": {
    "default_texture_resolution": 2048,
    "normal_map_format": "OpenGL",
    "tangent_space": "PerFragment"
  },
  "bake": {
    "enabled": true,
    "resolution": 2048,
    "use_low_poly_as_high_poly": false,
    "highpoly_mesh": "D:/Blender/exports/asset_high.fbx",
    "cage_mesh": "D:/Blender/exports/asset_cage.fbx",
    "use_cage": false,
    "match_by_name": true,
    "low_suffix": "_low",
    "high_suffix": "_high",
    "max_frontal_distance": 0.035,
    "max_rear_distance": 0.035,
    "antialiasing": "Supersampling 16x",
    "id_color_source": "Vertex Color",
    "curvature_params": {"SamplingRadius": 0.025},
    "ao_params": {"Self_Occlusion": "Only Same Mesh Name"},
    "maps": ["Normal", "WorldSpaceNormal", "ID", "AO", "Curvature", "Position", "Thickness"]
  },
  "export": {
    "preset": "PBR Metallic Roughness",
    "preset_context": "starter_assets",
    "file_format": "png",
    "bit_depth": "8",
    "padding": "infinite",
    "export_mesh_maps": true
  },
  "texture_sets": {
    "MaterialName": {
      "resolution": 2048,
      "clear_default_layers": true,
      "layers": [
        {
          "type": "smart_material | fill | paint | group",
          "name": "ReadableLayerName",
          "resource": "SmartMaterialName",
          "file": "D:/Sheft/substance/Sheft/smart-materials/.../Asset.spsm",
          "usage": "smart_material | generator | filter | smart_mask | material | procedural",
          "context": "starter_assets",
          "overrides": [
            {
              "target": "SubGroup/SubLayerName or SubLayer/Content/EffectName or SubLayer/Mask/EffectName",
              "visible": true,
              "blend": "Normal | Multiply | Overlay",
              "opacity": 0.75,
              "channel_blends": {
                "BaseColor": {"blend": "SoftLight", "opacity": 0.65},
                "Roughness": {"blend": "Normal", "opacity": 0.55}
              },
              "channels": {"BaseColor": {"color": [0.5, 0.25, 0.1]}, "Roughness": {"value": 0.48}},
              "params": {"color1": {"color": [0.3, 0.1, 0.03]}, "Edge_Color": [{"color": [0.9, 0.8, 0.5]}, 1.0]},
              "levels": {"input_min": 0.1, "input_max": 0.9, "gamma": 1.0},
              "tiling": 2.0
            }
          ],
          "blend": "Normal | Multiply | Screen | Overlay | LinearDodge | PassThrough",
          "opacity": 0.85,
          "projection": "Fill | UV | Triplanar",
          "tiling": 1.0,
          "scale": [1.0, 4.0],
          "rotation": 90.0,
          "scale_3d": [1.0, 1.0, 1.0],
          "hardness": 0.65,
          "channels": {
            "BaseColor": {"color": [0.5, 0.25, 0.1], "blend": "Normal", "opacity": 1.0},
            "Roughness": {"value": 0.65},
            "Metallic": {"value": 0.0},
            "Height": {"anchor": "AP_HeightSource", "referenced_channel": "Height"}
          },
          "content_effects": [
            {"type": "anchor_point", "name": "AP_HeightSource"},
            {
              "type": "filter",
              "name": "Stylized_Baked_Light",
              "resource": "baked_lighting_stylized",
              "channels": ["BaseColor"],
              "opacity": 0.30,
              "params": {}
            }
          ],
          "layers": [],
          "mask": {
            "background": "Black | White",
            "effects": [
              {
                "type": "smart_mask | generator | filter | fill | levels | color_selection | anchor_point",
                "name": "OptionalEffectName",
                "resource": "StarterAssetName",
                "context": "starter_assets",
                "params": {"Balance": 0.55, "Contrast": 0.35},
                "inputs": {
                  "Micro_Height": {"anchor": "AP_HeightSource", "referenced_channel": "Height"}
                },
                "color_space": "Raw",
                "colors": [[0.98, 0.63, 0.25]],
                "tolerance": 0.20,
                "hardness": 0.92,
                "blend": "Normal | Multiply | Add | Subtract",
                "opacity": 1.0
              }
            ]
          }
        }
      ]
    }
  }
}
```
Note:
- Direct `"file"` loading works on `smart_material`, `generator`, `filter`, `smart_mask`, `fill`, `material`, and `channels` specs; `sp_batch_runner.py` imports each asset once into `project0` (resolving `.sbsar` package graphs automatically when `usage` is `generator`/`filter`/`material`/`procedural`).
- On `smart_material` `"overrides"`, `"channels"` merges into the sub-layer's existing `active_channels` (it does not clear untouched channels like `Height`/`Normal`). When targeting a `FillEffect` inside a `PaintLayer` (`SubLayer/Content/Fill`), use `"channels": {"Roughness": {"value": 0.30}}` or `"value"` + `"channel"`.
- For `paint` layers (e.g. `blend: "PassThrough"` adjustment stack at top), `"channels"` can be a list of channel names (`["BaseColor", "Roughness"]`) or omitted to affect all stack channels.
- For `levels` effects: `params` accepts `input_min`, `input_max`, `gamma`, `output_min`, `output_max`, `clamp` (floats or 3-element `[r,g,b]` lists), plus `"channel"` when inside `content_effects`.
- See `references/stylized_resources.json`, `references/operator_shelf_index.json`, and `references/decompiled_spsm_library.json` for indexed local `.spsm`/`.sbsar` paths and exact decompiled parameter names.

## 2. `job_result.json`
Written by `sp_batch_runner.py` when Painter finishes:
- `status`: `"PASS"` or `"FAIL"`
- `texture_sets`: list of Texture Set names found in the imported mesh
- `baked_status`: `"BakingStatus.Success"` when baking completed cleanly
- `exported_textures`: map of `"TextureSet/Stack"` -> list of exported texture file paths
- `errors`: list of tracebacks/messages if failed

## 3. `pbr_audit.json`
Written by `gate2_audit_pbr.py`:
- Checks existence, power-of-two resolution, flat-map anomalies (`std < 0.002`), and tangent-space normal Z mean (`>= 0.55`) across `BaseColor`, `Roughness`, `Metallic`, `Normal` for every Texture Set.
