# Blender Modeling Standards & Blender 5.x API Guardrails

## 1. Blender 5.2 LTS Verified Runtime Rules
- **OPTIX Fast Init**: Never call `prefs.refresh_devices()` (triggers ~23s AMD HIPEW probe). Set `prefs.compute_device_type = 'OPTIX'` and call `prefs.get_devices_for_type('OPTIX')` (~0.03s).
- **Material Nodes**: Use `if mat.node_tree is None: mat.use_nodes = True` to avoid Blender 6.0 deprecation warnings.
- **Smooth & Sharp Normals**: Never reference removed `mesh.use_auto_smooth`. Mark smooth faces + sharp edge flags in `bmesh` (`edge.smooth = False` above angle threshold) + `WEIGHTED_NORMAL` (`keep_sharp=True`).
- **Diagnostic `material_override`**: Always hide `QC_Backdrop` and render against `#12151C` world background during override passes so the backdrop never pollutes red backface pixel counts.
- **Avoid `ShaderNodeAmbientOcclusion` in Cycles OPTIX `material_override`**: Causes render hangs in Blender 5.2 LTS; use `ShaderNodeNewGeometry.Pointiness` cavity modulation instead.
- **Boolean Solver**: Prefer `solver = "MANIFOLD"` for boolean modifiers on watertight solids in Blender 5.2 LTS (`EXACT` can collapse when combined with certain radial cutter arrays).
- **No Unapplied Scale**: Every asset mesh in `Asset` collection must maintain `scale == (1.0, 1.0, 1.0)`.

## 2. Audit Profiles (`gate1_audit_mesh.py`)

| Profile | Max Ngons | Open Boundaries | Hard Edge No Seam | Min UV Coverage | Max Cross-Obj Overlap | Max TD CV | ColorID & Mats |
|---|---|---|---|---|---|---|---|
| `hard_surface` | Allowed | Allowed | Allowed | 10% | N/A | N/A | Optional |
| `game_prop` | `0` | `0` | Allowed | 25% | `1.0%` | `0.35` | Optional |
| `hero_lookdev` | Allowed | Allowed | Allowed | 15% | `1.0%` (same-mat) | `0.50` | Optional |
| `aaa_game_prop` | `0` | `0` | `0` (Locked) | `65%` (Hard Gate) | `1.0%` | `0.25` | `ColorID` required, `<= 2` mats |

## 3. AAA Game-Ready Workflow (v2.0 — Phase M1)
- **Dual-Mesh Match-by-Name (`_low` / `_high` / `_cage`)**: Name every game-ready part `<Part>_low` in `Asset`, paired 1:1 with sculpted/voxel-remeshed `<Part>_high` in `HighPoly_Source` and smooth normal-inflated `<Part>_cage` in `Bake_Cage`.
- **Single-Atlas + `ColorID` Attribute**: Assign 1 shared Material slot (`M_HeroProp_AAA`) across the prop and stamp `BYTE_COLOR` `CORNER` vertex attribute `ColorID` per part (`aaa_tools.assign_vertex_color_id`) so Substance Painter bakes an automatic ID Map in 1 draw call.
- **Hard-Edge ↔ UV-Seam Lock**: Every non-smooth sharp edge on low-poly must have `e.seam = True` (`uv_tools.lock_hard_edges_to_seams`). Avoid live `BEVEL` modifiers on `_low` meshes after UV unwrap (bake smooth bevels onto `_high` instead, keeping base chamfers on `_low` + `WeightedNormal(keep_sharp=True)`).
- **Explicit Triangulation Export**: Use `--aaa-bake-pack --formats glb,fbx` in `gate4_export_verify.py` to export `<asset>_low.fbx`, `<asset>_high.fbx`, `<asset>_cage.fbx` (with `colors_type='SRGB'`), and unified `<asset>.glb`.

## 3. Gate 3 Pass Thresholds
- `flipped_face_pixel_pct <= 0.25%` (`> 0.25%` = `WARN`, `> 2.0%` = `FAIL`).
- No floating parts, obvious interpenetration, z-fighting, or squashed UV checker tiles in `qc_sheet_*.png` / `qc_diagnostics_*.png`.
