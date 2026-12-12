# Blender Rendering Schemas

## 1. `render_spec.json`
```json
{
  "asset_name": "viking_tankard_v2_aaa",
  "input_blend": "D:/Blender/work/asset/substance/asset_textured.blend",
  "stage_blend": "D:/Blender/work/asset/render_aaa/asset_stage.blend",
  "output_dir": "D:/Blender/work/asset/render_aaa",
  "export_dir": "D:/Blender/exports/asset_renders_aaa",
  "textures_dir": "D:/Blender/exports/asset_textures",
  "lighting_preset": "stylized_emerald_rim",
  "exposure": 0.22,
  "look": "AgX - Medium High Contrast",
  "hdri": {
    "path": "D:/Sheft/substance/Sheft/environments/Photo Studio vol 2.0/sftbx_rflctr_wrm.hdr",
    "strength": 0.52,
    "glossy_mult": 1.22,
    "rot_z_deg": 28.0
  },
  "lookdev": {
    "ao_cavity_strength": 0.14,
    "normal_strength": 1.05
  },
  "compositor": {
    "bloom": { "enabled": true, "threshold": 1.25, "strength": 0.08, "size": 0.65 },
    "color_balance": {
      "enabled": true,
      "factor": 0.18,
      "lift": [0.97, 1.00, 1.01, 1.0],
      "gamma": [1.00, 1.00, 1.00, 1.0],
      "gain": [1.02, 1.01, 0.98, 1.0]
    },
    "vignette": { "enabled": true, "strength": 0.22, "size": [0.90, 0.90], "blur_px": 240 }
  },
  "cameras": [
    {
      "name": "hero_main",
      "azimuth_deg": -34,
      "elevation_deg": 18,
      "distance_mult": 0.86,
      "lens": 65,
      "target_offset": [0.008, 0.0, 0.0],
      "res_x": 1920,
      "res_y": 1920,
      "samples": 160
    }
  ],
  "breakdown": {
    "enabled": true,
    "res_x": 1440,
    "res_y": 1440,
    "samples": 64,
    "wire_mode": "quad_gn"
  },
  "turntable": {
    "enabled": false,
    "frames": 72,
    "fps": 24,
    "res_x": 1024,
    "res_y": 1024,
    "samples": 24,
    "azimuth_deg": -34,
    "elevation_deg": 18,
    "distance_mult": 0.90,
    "lens": 60,
    "target_offset": [0.0, 0.0, 0.0]
  }
}
```

## 2. `render_manifest.json` & `render_audit.json`
- `render_manifest.json` records `backend`, `tri_count`, `poly_count`, `quad_pct`, `lighting_preset`, `hdri_used`, `hdri_mean_luma`, `hdri_norm_scale`, `cameras`, `breakdown`, `turntable`, and `elapsed_sec`.
- `render_audit.json` (written by `gate_audit_render.py`) contains:
  - `status`: `"PASS"`, `"WARN"`, or `"FAIL"`
  - Per-image metrics: `width`, `height`, `mean_luma`, `std_luma`, `clipped_white_pct`, `crushed_black_pct`, `edge_touches`, plus `fg_bbox_fill_w`, `fg_bbox_fill_h`, `fg_area_pct` on `hero_main` / `hero_back` (computed against per-row interpolated outer margins)
  - `presentation`: `file`, `width`, `height`
  - `turntable_video`: `exists`, `size_bytes`, `codec`, `width`, `height`, `nb_frames`, `fps`, `duration_sec` via `ffprobe`.
