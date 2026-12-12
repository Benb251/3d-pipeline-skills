# Substance 3D Painter Standards & Stylized PBR Playbook

## 1. Normal Orientation & Color Space Conventions
- **Blender / glTF / OpenGL Standard**: Always configure Painter project `normal_map_format = "OpenGL"` (+Y up).
- **DirectX Target (Unreal / older DX engines)**: Set `"DirectX"` only when targeting Unreal without green-channel flip; never mix OpenGL and DirectX within the same asset.
- **Channel Color Spaces**:
  - `BaseColor`, `Emissive`: sRGB (`GenericColorSpace.sRGB` inside Painter; sRGB PNG on export).
  - `Roughness`, `Metallic`, `Normal`, `AO`, `Height`: Linear / Non-Color (`Non-Color` in Blender image nodes).
  - `color_selection` ID matching: ALWAYS use `GenericColorSpace.Raw` (default in `sp_batch_runner.py`).

## 2. Procedural Stylized PBR Playbook (No Stock Smart-Material Mud)
Never slap raw stock Smart Materials (`Wood Chest Stylized`, `Steel Medieval Stylized`, `Bone Stylized`) directly onto stylized hero props — they inject uncalibrated hue blotches and flat mirror roughness. Build clean procedural stacks instead:
1. **Wider Stylized Curvature Bake**: Default Painter `SamplingRadius = 0.001` only catches 1px creases. Set `curvature_params: {"SamplingRadius": 0.025, "MaxDistanceRelativeScale": true, "NbSecondary": 64, "FilterMethodSecondary": "Only Same Mesh Name"}` for broad, painterly edge bevels.
2. **Organic Grain & Cell Scales via Anchor Points**:
   - Build surface relief (`noise_anisotropic_noise`, `noise_cells_2` + `noise_cells_4` with matching `$randomseed` + `Triplanar`, `noise_clouds_2`) inside a mask, soften edges with `blur_slope` (`intensity: 0.08–0.15`), tighten with `levels`, and drop an `anchor_point` at the bottom of that mask.
   - Feed that anchor into `mg_mask_editor` (`inputs: {"micro_height": {"anchor": "AP_..."}}`, `microdetails_height: 1`) so every carved wood plank or leather polygon scale grows its own secondary curvature rim highlight.
3. **Painterly Edge Breakup**: On metals & edges, stack `mg_metal_edge_wear` -> `blur` (`0.15–0.22`) -> `blur_slope` (`0.10–0.15`) -> `levels` to turn rigid CG wireframes into hand-tapered brushstrokes.
4. **Roughness Breakup Discipline**: Add `matfinish_hammered` / `matfinish_brushed_linear` (`PassThrough` `paint` layer scoped to `["Roughness"]`) or multi-layer roughness masks so `Roughness` IQR >= `0.03` (avoid flat mirror/plastic slabs).
5. **Global Stylized Lighting Unification (`PassThrough` Paint Layer at Top)**:
   - **Mode 1 — Stylized PBR (Overwatch / Wayfinder / Darksiders)**: Steel `Metallic = 0.78–0.88`, `Roughness = 0.22–0.64`; top `baked_lighting_stylized` on `BaseColor` at `opacity: 0.25–0.35` with cool sky top + subtle environment rim/ground bounce.
   - **Mode 2 — Heavy Hand-Painted (Arcane / WoW / Ruined King)**: Steel `Metallic = 0.55–0.70` with painted specular highlights in `BaseColor`, `baked_lighting_stylized` at `opacity: 0.50–0.65`, plus optional subtle `matfx_oil_paint` brushwork.

## 3. Verification Reference
- Exact Painter 10/11 SDK parameter & `image_inputs` names are cataloged in `references/stylized_resources.json` (generated directly from Painter's loaded shelf via `inspect_resources`).
- **Painter SDK Caveats**:
  - `SourceSubstance.set_parameters` rejects Python `bool` (`sp_batch_runner.py` converts `bool` -> `1/0`, and `{"color": [r,g,b]}` -> `sp_cm.Color`).
  - `LevelsEffectNode.affected_channel` cannot be accessed inside a `Mask` stack.
