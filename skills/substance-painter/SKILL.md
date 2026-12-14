---
name: substance-painter
description: Headless-automated Adobe Substance 3D Painter texturing pipeline with JSON layer-stack synthesis, 2K GPU mesh map baking, PBR map audit (Gate 2), and Blender 5.2 OPTIX lookdev verification (Gate 3). Use when pushing an FBX/GLB asset into Substance Painter to bake mesh maps, author non-destructive stylized/realistic smart-material layer stacks, save .spp projects, and export calibrated PBR textures.
---

# Substance Painter Texturing Pipeline

Automates Adobe Substance 3D Painter from JSON specs without polluting interactive Painter preferences or `Documents/Adobe`.

## When to Use
- Texturing an audited `blender-modeling` export (FBX with clean Material IDs and non-overlapping UVs) in Substance 3D Painter.
- Baking mesh maps (`Normal`, `WorldSpaceNormal`, `AO`, `Curvature`, `Position`, `Thickness`) and building editable `.spp` layer stacks with PBR texture export.

## Core Architecture
1. **Plugin Injection (`sp_plugin/startup/sp_batch_runner.py`)**: Loaded via `SUBSTANCE_PAINTER_PLUGINS_PATH` only when invoked by `scripts/painter_runner.py`. Dormant unless `SP_BATCH_SPEC` is set. Supports HP→LP `By Mesh Name` baking (`Supersampling 16x`, tuned `Curvature`/`AO` bakers), `import_textures` / `import_resources` + direct `"file"` loading of external `.spsm`/`.sbsar`/`.spmsk`/textures, `"decompile_spsm"` recursive smart-material tree dumping, `overrides` for non-destructive sub-layer/effect customization on `.spsm` smart materials, `ColorID` (`GenericColorSpace.Raw`), `PassThrough` paint adjustment layers, `content_effects`, `AnchorPoint` + `SourceReference` micro-detail wiring, `LevelsParams`, and `Triplanar`/`UV` transforms.
2. **Operator Shelf Indexing & Decompilation (`scripts/index_shelf.py`)**: Scans `D:\Sheft\substance\Sheft` (excluding `.alg_meta`) into `references/operator_shelf_index.json` (1,337 assets: 580 `.spsm`, 499 `.sbsar`, 80 `.spmsk`, 170 HDRI/EXR, 4 `.sbsar` generators, 4 presets). Key stylized packs (`3dex`, `JR_Stylized`, `TR Stylized`, `Poligon AAA`, `MK_Collection_Leather`, `MG-bone`) are pre-decompiled in `references/decompiled_spsm_library.json` so `paint_spec.json` can target exact sub-layer paths via `overrides`.
3. **Concept-Driven Multi-View Projection + Albedo-PBR (`scripts/render_proj_views.py` + `scripts/project_multiview_to_uv.py` + `scripts/delight_projected_albedo.py` + `scripts/derive_albedo_pbr_hints.py`) — Primary Stylized Hero Workflow (Direction C)**: Bakes 2K UV geometry maps (`uv_world_pos`, `uv_world_nrm`, `uv_valid_mask`), renders 6 calibrated silhouette/depth/guide views, auto-aligns repainted multi-view plates (IoU registration), projects form-aware hand-painted albedo with ColorID-isolated inpainting, delights baked shadows (`delight_projected_albedo.py`), extracts per-zone `albedo_patina_mask` / `albedo_sheen_mask` / `albedo_micro_height` (`derive_albedo_pbr_hints.py`), and drives stylized low-metallic PBR (`0.18–0.34`, `Roughness` flat metal `>= 0.44`, edge gloss `>= 0.36`, subtle `matfinish_hammered`).
4. **Tileable Concept Swatches + `.spsm` Pipeline (`scripts/prepare_tileable_swatch.py`) — Secondary Repeating Material Library (Direction D)**: Generates 1:1 flat-lit material swatches, levels illumination via circular low-pass normalization, removes wrap seams via 2D DP min-error boundary cuts (`_deseam_cosine` / min-cut), extracts `Height` maps, and shades via `.spsm` (`channel_blends`). Best for reusable tileable textures/kitbash libraries where form-aware localized painting is not needed.
5. **Host Launcher (`scripts/painter_runner.py`)**: Spawns `Adobe Substance 3D Painter.exe --disable-version-checking` hidden by default on Windows (`SW_HIDE` + `SP_HIDE_WINDOW=1`; pass `--show-window` to view GUI), enforces timeout, captures `painter_stdout.log`, and verifies `job_result.json`. Execute this script directly from `<SKILL>/scripts/` — never copy/patch `sp_plugin` or re-implement a custom wrapper.
6. **Gate 2 PBR Audit (`scripts/gate2_audit_pbr.py`)**: Verifies all exported channels (`BaseColor`, `Roughness`, `Metallic`, `Normal`), power-of-two sizing, normal orientation integrity, roughness IQR breakup (`>= 0.05`), metallic non-flatness (`std >= 0.01`), albedo clipping guard (`p95 <= 0.985`), genuine High-Poly+Cage baking (fails `use_low_poly_as_high_poly=true`), and real Painter craft in `paint_spec.json` (fails raw PNG fill-only passthrough stacks), writing `pbr_audit.json` + labeled contact sheet.
7. **Gate 3 Lookdev Verification (`scripts/gate3_lookdev_verify.py`)**: Loads the FBX inside Blender 5.2 + `studio_qc_rig.blend`, wires OpenGL PBR maps (`BaseColor`, `Metallic`, `Roughness`, `Normal`, and optional `Emissive` via `--emissive-strength`) into Principled BSDF materials, saves `*_textured.blend` and `*_textured.glb`, and renders 6-view studio lookdev images on GPU OPTIX for visual comparison against the concept art.

## Execution Workflow
1. Ensure input mesh passes `blender-modeling` Gate 1 (`--profile aaa_game_prop`) & Gate 4 (`_low`/`_high`/`_cage` FBX with `ColorID` and/or named Material IDs).
2. Choose texturing strategy by benchmark priority:
   - **Primary — Stylized Hero Asset with Concept Art (Direction C)**: Run `render_proj_views.py` -> repaint 6 plates (via `image-generator` or image API; never `numpy` code) -> `project_multiview_to_uv.py` (`--color-classes-json`) -> `delight_projected_albedo.py` -> `derive_albedo_pbr_hints.py`, then build Stylized Low-Metallic + Patina/Sheen/MicroHeight Painter stack.
   - **Primary Fallback when `image-generator` is unavailable — Real `.spsm` / `.sbsar` Craft (Direction A)**: Drive directly with indexed `.spsm` / `.sbsar` packs from `references/operator_shelf_index.json` + `references/decompiled_spsm_library.json` (e.g. `3dex`, `JR_Stylized`, `TR Stylized`, `Poligon AAA`) tuned via `"overrides"` over baked High-Poly `Normal` + `Curvature` + `AO`.
   - **Secondary — Repeating Material Swatch Sets / 360° Backfill (Direction D)**: Generate flat-lit concept swatches (`image-generator`), run `prepare_tileable_swatch.py` + inspect `*_tile2x2_qc.png`, import `_albedo` + `_height` into ColorID-scoped `UV` Fill layers, and shade with `.spsm` (`channel_blends`) + `TR Stylized`.
3. Author `paint_spec.json` following `references/schemas.md` and `references/painter_standards.md`.
4. Run Painter batch job (`BypassSandbox: true` on Windows):
   ```powershell
   python C:\Users\frog\.gemini\config\skills\substance-painter\scripts\painter_runner.py --spec <paint_spec.json> --result <job_result.json>
   ```
5. Run Gate 2 PBR audit:
   ```powershell
   python C:\Users\frog\.gemini\config\skills\substance-painter\scripts\gate2_audit_pbr.py --export-dir <export_dir> --spec <paint_spec.json> --out-json <pbr_audit.json> --out-sheet <qc_pbr_maps.png>
   ```
6. Run Gate 3 lookdev render via Blender (`BypassSandbox: true`), then compose QC sheet & ref comparison using `blender-rendering` compositors and visually inspect all outputs via `read_file`.

## Guardrails & Anti-Shortcut Contract
- **BAN Procedural Python & Blender-VertexColor Fake Textures**: **NEVER** synthesize `BaseColor`, `Roughness`, or `Normal` maps from scratch in Python (`numpy`/`PIL` `sin()` wood waves, `np.random` + `GaussianBlur` upscaled noise) OR by baking procedural `numpy` vertex-color/EMIT attributes inside Blender (`carve.py`/`bake.py`) to skip Substance Painter. Python image scripts (`delight_projected_albedo.py`, `derive_albedo_pbr_hints.py`, `prepare_tileable_swatch.py`) are strictly post-processors for real AI-painted/Concept multi-view plates or scanned swatches.
- **Mandatory Hand-Off & End-to-End Provenance**: Always save `.spp`, run `gate2_audit_pbr.py`, run `gate3_lookdev_verify.py`, and hand `*_textured.blend` + exported textures cleanly to `blender-rendering` (`render_studio.py` -> `compose_presentation.py` -> `gate_audit_render.py` -> `verify_full_pipeline.py`).
- **No Empty PNG Passthrough Stacks**: Never use Substance Painter solely to open and re-export static Python-generated PNGs (`gate2_audit_pbr.py` now rejects raw-fill-only stacks without smart materials, generators, filters, or projection masks, and rejects `use_low_poly_as_high_poly=true`).
- **If `image-generator` is unavailable in the host runtime**: Do NOT fall back to `numpy` procedural textures. Use **Direction A** with real indexed `.spsm` / `.sbsar` smart materials from `D:\Sheft\substance\Sheft` (`references/decompiled_spsm_library.json`) layered over baked High-Poly `Normal` + `Curvature` + `AO` + Painter generators (`mg_curvature`, `mg_ambient_occlusion`, `Noise_Clouds_2`, `matfinish_hammered`).
- **Direction C — V2/V3 Stylized Hero Standard**:
  1. Register/project 6 repainted plates (`render_proj_views.py` -> `project_multiview_to_uv.py` with `--color-classes-json`).
  2. Run `delight_projected_albedo.py` (`--ao-unbake 0.35 --shadow-lift 0.45`) to lift baked shadows while keeping brushwork intact.
  3. Run `derive_albedo_pbr_hints.py` to generate ColorID-isolated `albedo_patina_mask.png`, `albedo_sheen_mask.png`, and `albedo_micro_height.png`.
  4. Build Painter stack with **Stylized Low-Metallic** (`Copper/Brass/Bronze` `0.18–0.32` base, `0.34–0.40` edge/sheen, `0.04` patina matte; never lock stylized forged metal to flat `Metallic=1.0, std=0.0`), soft `Crevice_Contact_AO_Lock` (`opacity 0.12–0.16`), and optional ColorID-clamped `_Emissive.png` (`gate3_lookdev_verify.py` wires it cleanly).
- **Concept Surface-Craft Verification**: Inspect actual craft semantics in the concept art (e.g., borderless hand-gouged chisel scoops vs outlined lizard/turtle scales, forged hammered facets vs smooth chrome) before selecting procedural masks or writing swatch prompts.
- **Anti-Glare Metal Roughness**: Keep large flat stylized metal faces at `Roughness >= 0.44` (bevel curvature gloss `>= 0.36`, hammered pockets matte `~0.68–0.84`) to avoid square studio key-light glare in AgX renders.
- **2K Bake Mesh Maps Default (`bake.resolution: 2048`)**: Bake HP→LP mesh maps (`Normal`, `AO`, `Curvature`, `ID`) at `2048` (`4x` or `16x` SSAA) — never `4096` bake resolution unless explicitly requested, as 4K `16x` baking quadruples GPU/PSU load and bloats `.spp` files (`>160 MB`). Exported PBR `texture_sets.resolution` can still be `2048` or `4096`.
- Always use `OpenGL` normal format (`+Y`) when exporting for Blender / glTF / three.js.
- **Mandatory Side-by-Side Inspection**: Never declare lookdev done without inspecting `qc_pbr_maps_*.png` and a `CONCEPT REF vs RENDER` comparison sheet via `read_file` against silhouette, value gradient, roughness breakup, and color fidelity.
- Keep `.spp` saved with `ProjectSaveMode.Full` so Operator can open and tweak any layer non-destructively inside Painter.
