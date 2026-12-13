"""
End-to-End 3-Skill Pipeline Verifier (`blender-modeling` + `substance-painter` + `blender-rendering`).

Blocks shortcut bypasses (e.g. baking procedural vertex-color textures inside Blender and
rendering via custom scripts while skipping Substance Painter or Blender Rendering).
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional


def _norm_path(p: str | Path) -> str:
    return str(Path(p).resolve()).lower()


def _spec_has_painter_craft(layers: List[Dict[str, Any]]) -> bool:
    for lyr in layers:
        if not lyr.get("visible", True):
            continue
        ltype = str(lyr.get("type", "")).lower()
        if ltype == "smart_material" or "material" in lyr:
            return True
        if ltype == "group" and _spec_has_painter_craft(lyr.get("layers", [])):
            return True
        for fx in lyr.get("content_effects", []):
            if str(fx.get("type", "")).lower() in ("generator", "filter", "levels"):
                return True
        for fx in lyr.get("mask", {}).get("effects", []):
            fx_type = str(fx.get("type", "")).lower()
            res = str(fx.get("resource", "")).lower()
            if fx_type in ("generator", "filter") or any(k in res for k in ("albedo_", "patina", "sheen", "proj")):
                return True
        for ch_val in lyr.get("channels", {}).values():
            if isinstance(ch_val, dict):
                res_name = str(ch_val.get("resource", "")).lower()
                file_name = str(ch_val.get("file", "")).lower()
                if any(tok in res_name or tok in file_name for tok in ("delighted", "projected", "albedo_micro", "sbsar")):
                    return True
    return False


def _pick_latest(paths: List[Path]) -> Optional[Path]:
    existing = [p for p in paths if p.is_file()]
    if not existing:
        return None
    return max(existing, key=lambda p: p.stat().st_mtime)


def main() -> int:
    parser = argparse.ArgumentParser(description="Verify complete 3-skill pipeline outputs and cross-skill provenance.")
    parser.add_argument("--work-dir", required=True, help="Asset work directory (e.g. D:\\Blender\\work\\jinx_gramophone)")
    parser.add_argument("--qc-audit", default=None, help="Explicit path to qc_audit.json")
    parser.add_argument("--pbr-audit", default=None, help="Explicit path to pbr_audit.json")
    parser.add_argument("--paint-spec", default=None, help="Explicit path to paint_spec.json")
    parser.add_argument("--render-manifest", default=None, help="Explicit path to render_manifest.json")
    parser.add_argument("--render-audit", default=None, help="Explicit path to render_audit.json")
    parser.add_argument("--out-json", default=None, help="Output summary JSON (default: <work-dir>/full_pipeline_audit.json)")
    args = parser.parse_args()

    work_dir = Path(args.work_dir).resolve()
    errors: List[str] = []
    warnings: List[str] = []

    qc_path = Path(args.qc_audit).resolve() if args.qc_audit else (work_dir / "qc" / "qc_audit.json")
    render_manifest_path = (
        Path(args.render_manifest).resolve()
        if args.render_manifest
        else _pick_latest(list(work_dir.glob("render*/render_manifest.json")))
    )
    render_audit_path = (
        Path(args.render_audit).resolve()
        if args.render_audit
        else (
            _pick_latest(list(render_manifest_path.parent.glob("render_audit*.json")))
            if render_manifest_path
            else _pick_latest(list(work_dir.glob("render*/render_audit*.json")))
        )
    )

    pbr_audit_path: Optional[Path] = Path(args.pbr_audit).resolve() if args.pbr_audit else None
    if pbr_audit_path is None:
        candidates = sorted(work_dir.glob("substance*/pbr_audit*.json"), key=lambda p: p.stat().st_mtime, reverse=True)
        if render_manifest_path and render_manifest_path.is_file():
            rm_tex = json.loads(render_manifest_path.read_text(encoding="utf-8")).get("textures_dir")
            if rm_tex:
                rm_norm = _norm_path(rm_tex)
                for cand in candidates:
                    c_data = json.loads(cand.read_text(encoding="utf-8"))
                    if c_data.get("export_dir") and _norm_path(c_data["export_dir"]) == rm_norm:
                        pbr_audit_path = cand
                        break
        if pbr_audit_path is None and candidates:
            pbr_audit_path = candidates[0]

    # 1. Skill 1: blender-modeling
    qc_summary: Dict[str, Any] = {}
    if not qc_path.is_file():
        errors.append(f"[Skill 1 / Modeling] Missing qc_audit.json: {qc_path}")
    else:
        qc = json.loads(qc_path.read_text(encoding="utf-8"))
        qc_summary = {
            "file": str(qc_path),
            "status": qc.get("status"),
            "profile": qc.get("profile"),
            "issues": qc.get("issues", []),
        }
        if qc.get("status") != "PASS" or qc.get("issues"):
            errors.append(f"[Skill 1 / Modeling] qc_audit status={qc.get('status')} issues={qc.get('issues')}")
        s = qc.get("summary", {})
        if not s.get("all_have_color_id", False):
            errors.append("[Skill 1 / Modeling] Missing ColorID vertex color attribute on asset meshes")
        hp = s.get("highpoly_pair_status", {})
        if not hp.get("has_highpoly_collection") or hp.get("matched_pairs", 0) == 0:
            errors.append("[Skill 1 / Modeling] Missing paired HighPoly_Source (_low/_high) bake geometry")
        if float(s.get("uv_coverage_pct", 0.0)) < 65.0:
            errors.append(f"[Skill 1 / Modeling] UV coverage {s.get('uv_coverage_pct')}% < 65%")
        if float(s.get("quad_pct", 0.0)) < 1.0:
            warnings.append("[Skill 1 / Modeling] _low mesh in .blend has 0% quads (pre-triangulated before export)")

    # 2. Skill 2: substance-painter
    pbr_data: Dict[str, Any] = {}
    pbr_summary: Dict[str, Any] = {}
    if pbr_audit_path is None or not pbr_audit_path.is_file():
        errors.append(f"[Skill 2 / Substance Painter] Missing pbr_audit.json under {work_dir}\\substance* (Substance Painter stage skipped)")
    else:
        pbr_data = json.loads(pbr_audit_path.read_text(encoding="utf-8"))
        pbr_summary = {
            "file": str(pbr_audit_path),
            "status": pbr_data.get("status"),
            "export_dir": pbr_data.get("export_dir"),
            "errors": pbr_data.get("errors", []),
            "warnings": pbr_data.get("warnings", []),
        }
        if pbr_data.get("gate") != "gate2_pbr_audit" or pbr_data.get("status") != "PASS" or pbr_data.get("errors"):
            errors.append(f"[Skill 2 / Substance Painter] pbr_audit status={pbr_data.get('status')} errors={pbr_data.get('errors')}")

        spp_files = [p for p in pbr_audit_path.parent.glob("*.spp") if p.is_file() and p.stat().st_size >= 100_000]
        if not spp_files:
            errors.append(f"[Skill 2 / Substance Painter] Missing saved .spp project (>= 100 KB) in {pbr_audit_path.parent}")
        else:
            pbr_summary["spp_file"] = str(spp_files[0])

        paint_spec_path = (
            Path(args.paint_spec).resolve()
            if args.paint_spec
            else _pick_latest(list(pbr_audit_path.parent.glob("paint_spec*.json")))
        )
        if paint_spec_path and paint_spec_path.is_file():
            spec = json.loads(paint_spec_path.read_text(encoding="utf-8"))
            bake_cfg = spec.get("bake", {})
            if not spec.get("open_spp") and bake_cfg.get("enabled", True) and bake_cfg.get("use_low_poly_as_high_poly", False):
                errors.append(f"[Skill 2 / Substance Painter] {paint_spec_path.name} uses use_low_poly_as_high_poly=true")
            for ts_name, ts_cfg in spec.get("texture_sets", {}).items():
                layers = ts_cfg.get("layers", [])
                if layers and not _spec_has_painter_craft(layers):
                    errors.append(f"[Skill 2 / Substance Painter] TextureSet '{ts_name}' has only static raw PNG fills (no Painter craft)")
        else:
            warnings.append(f"[Skill 2 / Substance Painter] Could not locate paint_spec*.json alongside {pbr_audit_path.name}")

    # 3. Skill 3: blender-rendering
    render_manifest: Dict[str, Any] = {}
    render_summary: Dict[str, Any] = {}
    if render_manifest_path is None or not render_manifest_path.is_file():
        errors.append(f"[Skill 3 / Rendering] Missing render_manifest.json under {work_dir}\\render* (render_studio.py stage skipped)")
    else:
        render_manifest = json.loads(render_manifest_path.read_text(encoding="utf-8"))
        if not render_manifest.get("hdri_used") or not render_manifest.get("lighting_preset"):
            errors.append("[Skill 3 / Rendering] render_manifest.json missing hdri_used/lighting_preset")
        bd = render_manifest.get("breakdown", {})
        if not bd.get("clay") or not bd.get("wire"):
            errors.append("[Skill 3 / Rendering] render_manifest.json missing clay/wire breakdown renders")
        render_summary["manifest_file"] = str(render_manifest_path)
        render_summary["textures_dir"] = render_manifest.get("textures_dir")

    if render_audit_path is None or not render_audit_path.is_file():
        errors.append(f"[Skill 3 / Rendering] Missing render_audit.json under {work_dir}\\render* (gate_audit_render.py stage skipped)")
    else:
        ra = json.loads(render_audit_path.read_text(encoding="utf-8"))
        render_summary["audit_file"] = str(render_audit_path)
        render_summary["status"] = ra.get("status")
        render_summary["presentation"] = ra.get("presentation", {})
        if ra.get("gate") != "gate_render_audit" or ra.get("errors"):
            errors.append(f"[Skill 3 / Rendering] render_audit status={ra.get('status')} errors={ra.get('errors')}")
        pres_file = ra.get("presentation", {}).get("file")
        if not pres_file or not Path(pres_file).is_file():
            errors.append("[Skill 3 / Rendering] Missing composed ArtStation presentation sheet (*_presentation.png)")

    # 4. Cross-Skill Provenance Lock: Render MUST consume Painter's audited export_dir
    if render_manifest and pbr_data:
        rm_tex = render_manifest.get("textures_dir")
        pbr_exp = pbr_data.get("export_dir")
        if not rm_tex or not pbr_exp:
            errors.append("[Cross-Lock] Missing textures_dir in render_manifest.json or export_dir in pbr_audit.json")
        elif _norm_path(rm_tex) != _norm_path(pbr_exp):
            errors.append(
                f"[Cross-Lock] Render textures_dir ({rm_tex}) != Substance Painter export_dir ({pbr_exp})"
            )

    status = "PASS" if not errors else "FAIL"
    if status == "PASS" and warnings:
        status = "WARN"

    report = {
        "gate": "verify_full_pipeline",
        "status": status,
        "work_dir": str(work_dir),
        "modeling": qc_summary,
        "painter": pbr_summary,
        "rendering": render_summary,
        "errors": errors,
        "warnings": warnings,
    }

    out_path = Path(args.out_json).resolve() if args.out_json else (work_dir / "full_pipeline_audit.json")
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(report, indent=2), encoding="utf-8")

    print(f"[verify_full_pipeline] Status={status} Errors={len(errors)} Warnings={len(warnings)}")
    for err in errors:
        print(f"  ERROR: {err}")
    for w in warnings:
        print(f"  WARN: {w}")
    return 0 if not errors else 1


if __name__ == "__main__":
    raise SystemExit(main())
