# 3D Pipeline Skills (Blender + Substance Painter + Cycles OPTIX)

Production-hardened skill suite for automated AAA 3D asset modeling, Substance 3D Painter PBR texturing, and Cycles OPTIX studio rendering.

## Included Skills

- `skills/blender-modeling` — Headless Blender 5.x Route A (`hard_surface` / hero `_low` + `_high` + `_cage` triplets) & Route B (`mesh_cleanup`, retopo, UV unwrap, Cycles baking), enforced by `gate1_audit_mesh.py`, `gate3_render_qc.py`, `compose_qc_sheet.py`, and `gate4_export_verify.py`.
- `skills/substance-painter` — Headless Adobe Substance 3D Painter batch pipeline (`sp_batch_runner.py`, `painter_runner.py`), multi-view projection (`render_proj_views.py`, `project_multiview_to_uv.py`), albedo delighting (`delight_projected_albedo.py`), albedo-driven PBR mask extraction (`derive_albedo_pbr_hints.py`), tileable swatch prep (`prepare_tileable_swatch.py`), indexed `.spsm`/`.sbsar` shelf support, `gate2_audit_pbr.py`, and `gate3_lookdev_verify.py`.
- `skills/blender-rendering` — Blender 5.2 LTS Cycles OPTIX studio rendering (`render_studio.py`, stills-only default with clay AO & `quad_gn` wireframe breakdowns), `encode_turntable.py`, `compose_presentation.py` (`2880x1780` ArtStation sheet), and `gate_audit_render.py`.

## Requirements

- **Blender 5.2 LTS** (`C:\Program Files\Blender Foundation\Blender 5.2\blender.exe`) with GPU OPTIX
- **Adobe Substance 3D Painter** (`painter_runner.py`)
- **Python 3.11+** with `numpy`, `Pillow`, and `opencv-python`
- **ffmpeg / ffprobe** on `PATH` (for optional turntable encoding/audits)

## Sync Skills to Local Agent Roots

Run from the repository root in PowerShell to install/update all 3 skills in both `~/.gemini/config/skills` and `~/.agents/skills`:

```powershell
.\sync_skills.ps1
```
