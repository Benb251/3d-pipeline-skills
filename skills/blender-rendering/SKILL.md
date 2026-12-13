---
name: blender-rendering
description: AAA Studio presentation rendering pipeline in headless Blender 5.2 LTS (Cycles GPU OPTIX + AgX + Shelf Studio HDRI + Blender 5.2 Compositor + ffmpeg MP4 turntable). Produces beauty shots, raytraced AO clay and quad wireframe breakdowns, seamless 360 turntable MP4s, ArtStation portfolio sheets with PBR map strips, and quantitative render audits.
---

# Blender Rendering Skill (Cycles OPTIX AAA Presentation)

Turns a textured `.blend` asset into AAA studio beauty shots, neutral AO clay + detriangulated quad wireframe breakdowns, a 360-degree MP4 turntable, and a verified ArtStation portfolio sheet.

## Pipeline Components
1. **`scripts/render_studio.py`**: Headless Blender 5.2 Cycles OPTIX renderer.
   - Loads verified 2:1 studio HDRIs from `D:\Sheft\substance\Sheft\environments\Photo Studio vol 2.0\` (`sftbx_rflctr_wrm.hdr`, `sftbx_rflctr_cld.hdr`) with automatic radiometric luminance normalization (`0.55 / hdri_mean_luma`) and glossy reflection boost (`Is Glossy Ray`).
   - Decouples `Is Camera Ray` into a procedural vertical + radial cyclorama vignette (`Window` texture space) paired with a `SMOOTHERSTEP` infinity floor for seamless horizon-free transitions and crisp contact shadows.
   - Uses shaped `RECTANGLE` / `DISK` softboxes with `spread`-compensated flux energy (`sin^2(spread/2)`) plus optional non-destructive lookdev cavity AO / normal strength overrides.
   - Wires a Blender 5.2 `CompositorNodeTree` (`Fog Glow Bloom` -> `ColorBalance` -> optional `Lensdist` -> `EllipseMask + Blur + ShaderNodeMix` Vignette -> `NodeGroupOutput`).
   - Renders neutral slate-floored AO clay (`breakdown_clay.png`) and Geometry Nodes quad wireframe (`breakdown_wire.png`, auto-running `bmesh.ops.join_triangles` on temporary wire overlay copies when imported FBX meshes are triangulated).
   - Supports `--mode all|stills|breakdowns|turntable`, `--resume` (skip completed turntable frames), `--cooldown-sec` (inter-frame GPU/PSU breathing delay), and `use_persistent_data = True` during turntable loops.
2. **`scripts/encode_turntable.py`**: Encodes turntable PNG sequence to High-Profile H.264 `.mp4` (`libx264`, `yuv420p`, `crf 16`) via `ffmpeg` and generates an 8-angle verification contact strip (`qc_turntable_strip.png`).
3. **`scripts/compose_presentation.py`**: Composes the `2880x1780` ArtStation portfolio sheet (`*_presentation.png`) combining Hero Beauty, Back/3-Quarter, Macro Close-up, Clay + Cavity AO, Quad Wireframe, spec telemetry pills, and a bottom 5-panel PBR Map + Interior QC strip (`--textures-dir`), or `2560x1500` 5-panel layout without `--textures-dir`.
4. **`scripts/gate_audit_render.py`**: Audits resolution, exposure/specular clipping (`<= 1.5%` default, `15%` for `bright_product_white`), crushed blacks, cyclorama-aware framing bounding-box fill ratio (`0.35–0.96`), presentation resolution, optional MP4 stream validity, and **cross-skill provenance** (`qc_audit.json` + matching `pbr_audit.json` + `.spp` matching `textures_dir`, unless `--allow-standalone-render`), writing `render_audit.json`.
5. **`scripts/verify_full_pipeline.py`**: Mandatory end-to-end 3-skill validator verifying Modeling (`qc_audit.json`), Painter (`.spp` + `pbr_audit.json` + `paint_spec.json` craft), Rendering (`render_manifest.json` + `*_presentation.png` + `render_audit.json`), and exact path provenance (`render_manifest.textures_dir == pbr_audit.export_dir`) in one pass (`full_pipeline_audit.json`).

## Execution Commands (Default: Stills Only — No 360 Turntable)
Run directly in Blender 5.2 LTS (`--factory-startup --python-exit-code 1`) or via `blender-modeling/scripts/blender_runner.py`.
By default, **only render static beauty stills, breakdowns, and the ArtStation portfolio sheet** (`"turntable": {"enabled": false}`). Only run `--mode turntable` + `encode_turntable.py` when explicitly requested.
```powershell
& "C:\Program Files\Blender Foundation\Blender 5.2\blender.exe" --background --factory-startup --python-exit-code 1 --python C:\Users\frog\.gemini\config\skills\blender-rendering\scripts\render_studio.py -- --spec <render_spec.json> --mode stills
python C:\Users\frog\.gemini\config\skills\blender-rendering\scripts\compose_presentation.py --manifest <output_dir>\render_manifest.json --out <export_dir>\<asset>_presentation.png --textures-dir <textures_dir> --title "<Title>" --subtitle "<Subtitle>" --spec-badge "<Badge>"
python C:\Users\frog\.gemini\config\skills\blender-rendering\scripts\gate_audit_render.py --manifest <output_dir>\render_manifest.json --presentation <export_dir>\<asset>_presentation.png --out-json <output_dir>\render_audit.json
python C:\Users\frog\.gemini\config\skills\blender-rendering\scripts\verify_full_pipeline.py --work-dir D:\Blender\work\<asset>
```
Optional 360° turntable pass (only when requested):
```powershell
& "C:\Program Files\Blender Foundation\Blender 5.2\blender.exe" --background --factory-startup --python-exit-code 1 --python C:\Users\frog\.gemini\config\skills\blender-rendering\scripts\render_studio.py -- --spec <render_spec.json> --mode turntable --resume --cooldown-sec 0.25
python C:\Users\frog\.gemini\config\skills\blender-rendering\scripts\encode_turntable.py --frames-dir <output_dir>\turntable_frames --out-mp4 <export_dir>\<asset>_turntable.mp4 --out-strip <output_dir>\qc_turntable_strip.png --fps 24 --crf 16
```

## Anti-Shortcut & Lookdev Calibration Rules
- **Never** replace `render_studio.py` + `compose_presentation.py` + `gate_audit_render.py` with ad-hoc 30-line Blender render scripts (`finish.py`). Only outputs audited by `gate_audit_render.py` (`render_manifest.json`, `*_presentation.png` `2880x1780`, `render_audit.json`) count as complete.
- **Stylized Lookdev Defaults**: Use `AgX - Base Contrast` (or `AgX - Medium High Contrast` when specifically aiming for moody contrast), `ao_cavity_strength <= 0.06` when albedo already carries painted shading, and `sftbx_rflctr_wrm.hdr` (`warm_dramatic_hero`) or `sftbx_rflctr_cld.hdr` (`neutral_studio_grey` / `artstation_dark_moody`) matching the concept temperature.
- **Never** call `cycles.preferences.refresh_devices()`; set `compute_device_type = 'OPTIX'` and `get_devices_for_type('OPTIX')` directly.
- **HDRI aspect rule**: Only feed equirectangular `2:1` HDRIs (`Photo Studio vol 2.0\*.hdr`) into `ShaderNodeTexEnvironment`; avoid `vol 3.0`/`vol 4.0` single light cards as world domes.
- **Blender 5.2 Compositor**: Use `scene.compositing_node_group` (`NodeGroupOutput` + `NodeSocketColor`) and `ShaderNodeMix` (`data_type='RGBA'`), never legacy `CompositorNodeMixRGB` or `CompositorNodeComposite`. On `CompositorNodeColorBalance`, match `(inp.name == key and inp.type == 'RGBA')`.
- **PSU transient safety**: On high-TDP GPUs (e.g., 300W RTX 2080 Ti), cap power limit cleanly via `nvidia-smi -pl 185`, prefer `--mode stills` by default, and if an optional turntable is requested run `--mode turntable --resume --cooldown-sec 0.25`.
- Always inspect generated beauty stills, breakdown passes, and presentation sheet via `read_file` before delivering. When a concept/reference image was provided, explicitly check a side-by-side `CONCEPT REF vs RENDER` check across 4 axes: (1) silhouette & tight plank/part seams, (2) real High-Poly bevel/hammered Normal relief, (3) top/bottom value gradient & matte-vs-glossy roughness breakup (no uniform plastic or flat `Metallic=1.0`), and (4) warm/cool studio key-rim separation.
