# Studio Lighting Presets (`blender-rendering`)

All light energies auto-scale by `radius^2 * distance_mult^2 * sin^2(spread_rad / 2)` so assets of any scale receive consistent illumination when tightening honeycomb softbox `spread_deg`. World HDRIs auto-normalize to target studio radiance `0.55 / hdri_mean_luma`.

## 1. `stylized_emerald_rim` (Default Stylized Hero)
- **HDRI**: `D:\Sheft\substance\Sheft\environments\Photo Studio vol 2.0\sftbx_rflctr_wrm.hdr` (`strength=0.52`, `glossy_mult=1.22`, `rot_z=28 deg`), fallback `sftbx_rflctr_cld.hdr` -> `studio.exr`.
- **Cyclorama Backdrop**: Procedural `Window` gradient from dark emerald `#071711` bottom to `#010605` top + `0.22` radial vignette.
- **Floor**: Smooth radial infinity disc (`#05110D`, `Roughness=0.74`, `Specular=0.20`), `SMOOTHERSTEP` fade `1.1R -> 3.4R`.
- **Lights**:
  - `Render_Key`: `RECTANGLE` `1.8x1.3`, `spread=85 deg`, warm `[1.0, 0.92, 0.80]`, `az=-46`, `el=36`, `energy=5.6`
  - `Render_Fill`: `RECTANGLE` `3.2x2.2`, `spread=120 deg`, cool teal `[0.45, 0.75, 0.84]`, `az=62`, `el=18`, `energy=1.35`
  - `Render_Rim_Emerald`: `RECTANGLE` `0.85x2.4`, `spread=68 deg`, side-rim cyan-emerald `[0.36, 0.96, 0.80]`, `az=112`, `el=18`, `energy=4.4` (sculpts edge silhouette without tinting back wood/horn green)
  - `Render_Rim_BackLeft`: `RECTANGLE` `0.9x1.8`, `spread=78 deg`, crisp neutral `[0.94, 0.96, 1.0]`, `az=-145`, `el=30`, `energy=4.2`
  - `Render_Top_Kick`: `DISK` `1.9`, `spread=90 deg`, `[0.96, 0.98, 1.0]`, `az=5`, `el=76`, `energy=1.5`
  - `Render_Ground_Bounce`: `RECTANGLE` `2.4x1.5`, `spread=95 deg`, `[0.28, 0.86, 0.66]`, `az=25`, `el=-8`, `energy=0.95`, `cast_shadow=False`

## 2. `neutral_studio_grey` (Lookdev Calibration)
- **HDRI**: `sftbx_rflctr_cld.hdr` (`strength=0.68`, `glossy_mult=1.15`), fallback `studio.exr`.
- **Cyclorama / Floor**: Neutral dark-slate gradient (`#161920` -> `#0B0C10`), matte floor (`Roughness=0.64`).
- **Lights**: Neutral gridded Key/Fill/Rim/Top for unbiased PBR albedo and roughness checks.

## 3. `warm_dramatic_hero`
- **HDRI**: `sftbx_rflctr_wrm.hdr` (`strength=0.48`, `glossy_mult=1.30`), fallback `courtyard.exr`.
- **Lights**: Warm amber key (`[1.0, 0.80, 0.56]`, `spread=74 deg`) + cool steel fill & crisp rim.

## 4. `artstation_dark_moody`
- **HDRI**: `sftbx_rflctr_cld.hdr` (`strength=0.44`, `glossy_mult=1.35`), fallback `studio.exr`.
- **Cyclorama / Floor**: Deep charcoal cyclorama (`0.34` vignette) + subtle satin floor (`Roughness=0.48`, `Specular=0.42`) + dual warm/cool opposing strip rims.

## 5. `bright_product_white`
- **HDRI**: `sftbx_rflctr_cld.hdr` (`strength=0.88`, `glossy_mult=1.05`).
- **Cyclorama / Floor**: High-key studio sweep (`max_clipped=15.0` auto-applied in `gate_audit_render.py`).

## Breakdown Pass Override (Clay + Quad Wireframe)
During `breakdown_clay` and `breakdown_wire`, `_render_breakdown_passes` temporarily switches the cyclorama to neutral dark slate, neutralizes saturated colored rim lights, sets floor specular to `0.04` (`Roughness=0.82`), applies raytraced `ShaderNodeAmbientOcclusion` clay (`0.62, 0.60, 0.57`), and builds a camera-ray-only Geometry Nodes quad wireframe overlay (`bmesh.ops.join_triangles` when needed). All original scene states are restored afterward.
