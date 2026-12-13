---
name: blender-modeling
description: Production headless Blender 5.x modeling pipeline with Hybrid routing — Route A (parametric hard-surface, lathe/sweep/extrude/CAD import + live non-destructive modifier stacks) and Route B (high-poly/3D-gen mesh cleanup, Quadriflow/voxel retopology, UV unwrap, and Cycles GPU OPTIX normal/AO/base-color baking) — enforced by 4 deterministic Quality Gates (Geometry/UV audit, 6-view + 4-diagnostic visual contact sheets, pixel-level flipped-normal check, and fresh GLB/FBX round-trip verification).
---

# Blender Modeling Pipeline (v1.0 — Hybrid)

Build clean, non-destructive `.blend` assets (`Metric 1.0m`, grounded on `Z = 0`, centered XY, live modifiers or baked PBR maps) and verified `.glb` / `.fbx` / `.usdc` exports using headless Blender 5.x (`--background --factory-startup`).

All scripts live in `<SKILL>/scripts/` (`C:\Users\frog\.gemini\config\skills\blender-modeling\scripts\`).
Bundled QC rig: `<SKILL>/assets/studio_qc_rig.blend` (rebuilt via `<SKILL>/assets/build_qc_rig.py`).

---

## 1. Route the Request & Anti-Shortcut Contract

Never sculpt organic/character geometry by guessing raw vertex coordinates (`primitive soup`), and never fabricate ad-hoc replacement builders/auditors when the pipeline scripts exist. Route every request to the right mechanism:

| Route | Starting Input / Use Case | Builder Script / Pattern |
|---|---|---|
| **Route A — `hard_surface` / Hero Prop** | Props, mechanical hardware, product design, stylized reference props | `route_hardsurface.py` (`recipe.json`) or custom `_low` + `_high` + `_cage` script using `aaa_tools.py` & `uv_tools.py` |
| **Route B — `mesh_cleanup`** | High-poly sculpts or 3D-Gen outputs (Tripo, Hunyuan3D, TRELLIS, Meshy, ZBrush `.glb`/`.obj`/`.fbx`) needing retopo, UV & normal/AO bake | `route_mesh_cleanup.py` (`cleanup_config.json`) |

### Mandatory Reference-Prop & AAA Rules
- **No self-baked low-poly fakes**: Whenever matching a concept art / reference image with bevels, carved grain, notched rims, or hammered metal facets, you **must build a genuine High-Poly (`_high`) + Cage (`_cage`) + Low-Poly (`_low`) triplet** matching by mesh name and export with `--aaa-bake-pack`. Do not leave `use_low_poly_as_high_poly=true` in Painter.
- **BAN Blender Vertex-Color PBR Bake Bypasses**: **NEVER** write custom Blender scripts (`carve.py`, `bake.py`, `EMIT` baking from `numpy` vertex colors) to synthesize final `Albedo`/`Roughness`/`Metallic` textures inside Blender and skip `substance-painter`. `blender-modeling` ends at audited `_low`/`_high`/`_cage` meshes (`Gate 4`); all texturing **must** go through `substance-painter` (`painter_runner.py` -> `.spp` + `gate2_audit_pbr.py` -> `pbr_audit.json`) and final rendering **must** go through `blender-rendering` (`verify_full_pipeline.py` enforces this end-to-end).
- **Preserve Clean Quad Topology in `.blend`**: Keep `_low` faces as clean quads in the modeling `.blend` (do not pre-triangulate `_low` before saving master `.blend`; let FBX/glTF exporters triangulate when needed so wireframes stay clean quads).
- **Silhouette & seam fidelity**: Match the reference wireframe's structural chunkiness and avoid razor-thin gaps between stave/panel pieces that show black seams under studio light; seal contact seams or embed collars cleanly.
- **No raw manual UV hacks**: Use Blender smart/seam unwrapping (`uv_tools.py`) with uniform texel density (`td_cv <= 0.25`) and `uv_coverage >= 65%` under `--profile aaa_game_prop`.
- **Mandatory Gate scripts**: Always run `gate1_audit_mesh.py`, `gate3_render_qc.py` + `compose_qc_sheet.py`, and `gate4_export_verify.py` directly — custom geometry summaries do not replace the Gate scripts.

---

## 2. Four Mandatory Quality Gates

| Gate | Script | Pass Criterion |
|---|---|---|
| **Gate 1 & 2 — Geometry, Manifold, Scale & UV Audit** | `gate1_audit_mesh.py` | `non_manifold_edges == 0`, `inverted_normals_closed == false`, `unapplied_scale == false`, UV layer present, `uv_oob_pct <= 0.5%`, cross-object UV overlap `<= 1.0%` (`game_prop`), plus `hard_edges_without_uv_seam == 0`, `ColorID` attribute, `<= 2` mats, `uv_coverage >= 65%` (`aaa_game_prop`). |
| **Gate 3 — 6-View Beauty + 4-Diagnostic Proof Sheets** | `gate3_render_qc.py` + `compose_qc_sheet.py` | Renders 6 studio views + Clay/AO, Wireframe, Face Orientation, UV Checker via Cycles OPTIX; `flipped_face_pixel_pct <= 0.25%`. Agent **must open** both `qc_sheet_*.png` and `qc_diagnostics_*.png` with `read_file`. |
| **Gate 4 — Master `.blend` & Fresh Round-Trip Verify** | `gate4_export_verify.py` | Packs textures, hides `Cutters` / `HighPoly_Source`, exports `.glb`/`.fbx`, re-imports into factory-empty scene, verifies `max_dim_delta_m <= 0.002` and intact UVs/materials. |

---

## 3. Workspace Convention (`D:\Blender\`)

```text
D:\Blender\
  Addons\                   # Preserved user addons (never modify)
  inputs\                   # Raw 3D-Gen / CAD / reference files
  work\<asset>\             # recipe.json or cleanup_config.json, model.blend, textures\, qc\
  exports\                  # <asset>_master.blend, <asset>.glb, <asset>_export_manifest.json
  library\                  # Reusable material presets & kitbash parts
```

---

## 4. Route A Execution (`hard_surface`)

1. Author `D:\Blender\work\<asset>\recipe.json` (see `references/schemas.md` & `references/modeling_standards.md`).
2. Build live `.blend`:
   ```powershell
   python "<SKILL>\scripts\blender_runner.py" --script "<SKILL>\scripts\route_hardsurface.py" -- --recipe "D:\Blender\work\<asset>\recipe.json" --out-blend "D:\Blender\work\<asset>\<asset>.blend"
   ```
3. Run Gates 1–4 (Section 6).

---

## 5. Route B Execution (`mesh_cleanup`)

1. Author `D:\Blender\work\<asset>\cleanup_config.json` (see `references/schemas.md`).
2. Clean, normalize scale/origin, retopologize, unwrap, and GPU-bake maps:
   ```powershell
   python "<SKILL>\scripts\blender_runner.py" --script "<SKILL>\scripts\route_mesh_cleanup.py" -- --input "D:\Blender\inputs\<raw.glb>" --config "D:\Blender\work\<asset>\cleanup_config.json" --out-blend "D:\Blender\work\<asset>\<asset>.blend" --bake-dir "D:\Blender\work\<asset>\textures"
   ```
3. Run Gates 1–4 (Section 6).

---

## 6. Gate Execution & Mandatory Visual Inspection

1. **Gate 1 & 2 Audit**:
   ```powershell
   python "<SKILL>\scripts\blender_runner.py" --script "<SKILL>\scripts\gate1_audit_mesh.py" -- --blend "D:\Blender\work\<asset>\<asset>.blend" --out-json "D:\Blender\work\<asset>\qc\qc_audit.json" --profile aaa_game_prop --uv-layout-png "D:\Blender\work\<asset>\qc\uv_atlas_raw.png"
   ```
2. **Gate 3 Render (10 Views, OPTIX)**:
   ```powershell
   python "<SKILL>\scripts\blender_runner.py" --script "<SKILL>\scripts\gate3_render_qc.py" -- --blend "D:\Blender\work\<asset>\<asset>.blend" --out-dir "D:\Blender\work\<asset>\qc" --samples 32 --res 768
   ```
3. **Gate 3 Contact Sheets + Pixel Normal & UV Layout Audit**:
   ```powershell
   python "<SKILL>\scripts\compose_qc_sheet.py" --qc-dir "D:\Blender\work\<asset>\qc" --audit-json "D:\Blender\work\<asset>\qc\qc_audit.json" --asset-name "<asset>"
   ```
4. **Visual Inspection**: Read `qc_sheet_<asset>.png`, `qc_diagnostics_<asset>.png`, and `qc_uv_layout_<asset>.png` (if generated) with `read_file`. Check silhouette cohesion, bevel catches, absence of floating/clipping parts, blue outward face orientation (zero red patches), zero magenta UV overlaps, and clean UV grid without stretched bands. If any defect exists, fix the recipe/config and re-run before Gate 4.
5. **Gate 4 Export & Round-Trip Verification**:
   - Standard Substance/Lookdev multi-set: `--join-export --repack-export-uv --formats glb,fbx`
   - AAA Match-by-Name Single-Atlas (`_low`/`_high`/`_cage` FBX + game GLB): `--aaa-bake-pack --formats glb,fbx`
   ```powershell
   python "<SKILL>\scripts\blender_runner.py" --script "<SKILL>\scripts\gate4_export_verify.py" -- --blend "D:\Blender\work\<asset>\<asset>.blend" --out-dir "D:\Blender\exports" --asset-name "<asset>" --formats glb,fbx --aaa-bake-pack
   ```

---

## Reference Files

- `references/schemas.md` — Full JSON schemas for `recipe.json` and `cleanup_config.json`.
- `references/modeling_standards.md` — Blender 5.x API rules, scale/pivot conventions, and Gate threshold reference.
