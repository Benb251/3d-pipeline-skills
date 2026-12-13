"""
Gate Render Audit: Checks beauty stills, framing fill ratio, breakdown passes,
presentation sheet, and turntable MP4 stream validity.
"""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, List

import numpy as np
from PIL import Image


def _find_ffprobe() -> str | None:
    exe = shutil.which("ffprobe")
    if exe:
        return exe
    cand = Path(r"C:\Users\frog\AppData\Local\Microsoft\WinGet\Links\ffprobe.exe")
    return str(cand) if cand.exists() else None


def _audit_image(
    path: Path,
    expected_w: int | None,
    expected_h: int | None,
    check_framing: bool,
    max_clipped_pct: float,
) -> Dict[str, Any]:
    im = Image.open(path).convert("RGB")
    arr = np.asarray(im, dtype=np.float32) / 255.0
    h, w = arr.shape[:2]
    luma = 0.2126 * arr[..., 0] + 0.7152 * arr[..., 1] + 0.0722 * arr[..., 2]

    clipped_pct = float((luma > 0.985).mean() * 100.0)
    crushed_pct = float((luma < 0.008).mean() * 100.0)
    mean_luma = float(luma.mean())
    std_luma = float(luma.std())

    warnings: List[str] = []
    if expected_w and w != expected_w or expected_h and h != expected_h:
        warnings.append(f"size_mismatch_got_{w}x{h}_expected_{expected_w}x{expected_h}")
    if std_luma < 0.02:
        warnings.append(f"flat_low_contrast_std_{std_luma:.4f}")
    if clipped_pct > max_clipped_pct:
        warnings.append(f"specular_highlight_clipping_{clipped_pct:.2f}pct_gt_{max_clipped_pct}pct")
    if crushed_pct > 35.0:
        warnings.append(f"crushed_blacks_{crushed_pct:.2f}pct")

    edge_touches: List[str] = []
    framing_stats: Dict[str, Any] = {}
    if check_framing:
        top_diff = np.linalg.norm(arr[:4, :, :] - arr[20:24, :, :], axis=-1)
        if float((top_diff > 0.18).mean()) > 0.04:
            edge_touches.append("top")
        left_diff = np.linalg.norm(arr[:, :4, :] - arr[:, 20:24, :], axis=-1)
        if float((left_diff > 0.18).mean()) > 0.04:
            edge_touches.append("left")
        right_diff = np.linalg.norm(arr[:, -4:, :] - arr[:, -24:-20, :], axis=-1)
        if float((right_diff > 0.18).mean()) > 0.04:
            edge_touches.append("right")
        if edge_touches:
            warnings.append(f"subject_near_border_{'+'.join(edge_touches)}")

        # Subject foreground bounding box vs per-row interpolated outer-margin background
        # (handles graded vertical + radial studio cyclorama backdrops cleanly)
        l_bg = np.median(arr[:, :16, :], axis=1)[:, None, :]
        r_bg = np.median(arr[:, -16:, :], axis=1)[:, None, :]
        t_x = np.linspace(0.0, 1.0, w, dtype=np.float32)[None, :, None]
        bg_est = l_bg * (1.0 - t_x) + r_bg * t_x
        fg_mask = np.linalg.norm(arr - bg_est, axis=-1) > 0.16
        row_ok = np.where(fg_mask.mean(axis=1) > 0.02)[0]
        col_ok = np.where(fg_mask.mean(axis=0) > 0.02)[0]
        if len(row_ok) > 0 and len(col_ok) > 0:
            fill_w = float((col_ok.max() - col_ok.min() + 1) / w)
            fill_h = float((row_ok.max() - row_ok.min() + 1) / h)
            area_pct = float(fg_mask.mean() * 100.0)
            framing_stats = {
                "fg_bbox_fill_w": round(fill_w, 3),
                "fg_bbox_fill_h": round(fill_h, 3),
                "fg_area_pct": round(area_pct, 2),
            }
            if fill_h < 0.35:
                warnings.append(f"subject_too_small_fill_h_{fill_h:.2f}")
            elif fill_h > 0.96 or fill_w > 0.96:
                warnings.append(f"subject_too_tight_fill_{fill_w:.2f}x{fill_h:.2f}")

    res = {
        "file": str(path),
        "width": w,
        "height": h,
        "mean_luma": round(mean_luma, 4),
        "std_luma": round(std_luma, 4),
        "clipped_white_pct": round(clipped_pct, 3),
        "crushed_black_pct": round(crushed_pct, 3),
        "edge_touches": edge_touches,
        "warnings": warnings,
    }
    res.update(framing_stats)
    return res


def _audit_mp4(mp4_path: Path) -> Dict[str, Any]:
    if not mp4_path.exists():
        return {"exists": False, "error": f"MP4 missing: {mp4_path}"}
    ffprobe = _find_ffprobe()
    info: Dict[str, Any] = {"exists": True, "file": str(mp4_path), "size_bytes": mp4_path.stat().st_size}
    if ffprobe:
        cmd = [
            ffprobe, "-v", "error", "-select_streams", "v:0",
            "-show_entries", "stream=codec_name,width,height,nb_frames,r_frame_rate,duration",
            "-of", "json", str(mp4_path),
        ]
        proc = subprocess.run(cmd, capture_output=True, text=True)
        if proc.returncode == 0:
            parsed = json.loads(proc.stdout)
            streams = parsed.get("streams", [])
            if streams:
                s = streams[0]
                info.update({
                    "codec": s.get("codec_name"),
                    "width": s.get("width"),
                    "height": s.get("height"),
                    "nb_frames": int(s.get("nb_frames", 0)) if str(s.get("nb_frames", "")).isdigit() else s.get("nb_frames"),
                    "fps": s.get("r_frame_rate"),
                    "duration_sec": round(float(s.get("duration", 0.0)), 2),
                })
    return info


def main() -> int:
    parser = argparse.ArgumentParser(description="Audit rendered beauty stills, breakdowns, presentation, and turntable MP4.")
    parser.add_argument("--manifest", required=True, help="Path to render_manifest.json")
    parser.add_argument("--mp4", default=None, help="Path to turntable MP4")
    parser.add_argument("--presentation", default=None, help="Path to composed presentation PNG")
    parser.add_argument("--max-clipped", type=float, default=1.5, help="Max allowed clipped-white %% (default 1.5)")
    parser.add_argument("--qc-audit", default=None, help="Optional explicit qc_audit.json path (auto-discovered from work_dir/qc/qc_audit.json)")
    parser.add_argument("--pbr-audit", default=None, help="Optional explicit pbr_audit.json path (auto-discovered from work_dir/substance*/pbr_audit*.json)")
    parser.add_argument("--allow-no-presentation", action="store_true", help="Allow omitting --presentation sheet check")
    parser.add_argument("--allow-no-breakdown", action="store_true", help="Allow missing clay/wire breakdowns or render_studio metadata")
    parser.add_argument("--allow-standalone-render", action="store_true", help="Skip cross-skill check requiring qc_audit.json + pbr_audit.json + .spp")
    parser.add_argument("--out-json", required=True, help="Output render_audit.json")
    args = parser.parse_args()

    manifest_path = Path(args.manifest).resolve()
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    preset_name = manifest.get("lighting_preset", "")
    max_clipped = 15.0 if preset_name == "bright_product_white" else float(args.max_clipped)

    report: Dict[str, Any] = {
        "gate": "gate_render_audit",
        "status": "PASS",
        "images": {},
        "presentation": {},
        "turntable_video": {},
        "cross_skill": {},
        "errors": [],
        "warnings": [],
    }

    if not args.allow_standalone_render:
        work_dir = manifest_path.parent.parent
        qc_p = Path(args.qc_audit).resolve() if args.qc_audit else (work_dir / "qc" / "qc_audit.json")
        if not qc_p.is_file():
            report["errors"].append(f"Cross-skill lock: missing blender-modeling qc_audit.json at {qc_p}")
            report["status"] = "FAIL"
        else:
            qc_d = json.loads(qc_p.read_text(encoding="utf-8"))
            report["cross_skill"]["qc_audit"] = {"file": str(qc_p), "status": qc_d.get("status")}
            if qc_d.get("status") != "PASS":
                report["errors"].append(f"Cross-skill lock: qc_audit.json status={qc_d.get('status')}")
                report["status"] = "FAIL"

        pbr_p = Path(args.pbr_audit).resolve() if args.pbr_audit else None
        rm_tex = manifest.get("textures_dir")
        if pbr_p is None:
            cands = sorted(work_dir.glob("substance*/pbr_audit*.json"), key=lambda x: x.stat().st_mtime, reverse=True)
            if rm_tex:
                rm_norm = str(Path(rm_tex).resolve()).lower()
                for c in cands:
                    cd = json.loads(c.read_text(encoding="utf-8"))
                    if cd.get("export_dir") and str(Path(cd["export_dir"]).resolve()).lower() == rm_norm:
                        pbr_p = c
                        break
            if pbr_p is None and cands:
                pbr_p = cands[0]
        if pbr_p is None or not pbr_p.is_file():
            report["errors"].append(f"Cross-skill lock: missing substance-painter pbr_audit.json under {work_dir}\\substance*")
            report["status"] = "FAIL"
        else:
            pbr_d = json.loads(pbr_p.read_text(encoding="utf-8"))
            spps = [sp for sp in pbr_p.parent.glob("*.spp") if sp.is_file() and sp.stat().st_size >= 100_000]
            report["cross_skill"]["pbr_audit"] = {
                "file": str(pbr_p),
                "status": pbr_d.get("status"),
                "export_dir": pbr_d.get("export_dir"),
                "spp_count": len(spps),
            }
            if pbr_d.get("status") != "PASS" or pbr_d.get("errors"):
                report["errors"].append(f"Cross-skill lock: pbr_audit status={pbr_d.get('status')} errors={pbr_d.get('errors')}")
                report["status"] = "FAIL"
            if not spps:
                report["errors"].append(f"Cross-skill lock: missing saved Substance .spp project in {pbr_p.parent}")
                report["status"] = "FAIL"
            if rm_tex and pbr_d.get("export_dir"):
                if str(Path(rm_tex).resolve()).lower() != str(Path(pbr_d["export_dir"]).resolve()).lower():
                    report["errors"].append(f"Cross-skill lock: render textures_dir ({rm_tex}) != pbr_audit export_dir ({pbr_d['export_dir']})")
                    report["status"] = "FAIL"

    if not args.allow_no_breakdown:
        if not manifest.get("hdri_used") or not manifest.get("lighting_preset"):
            report["errors"].append("Manifest missing render_studio HDRI/lighting_preset metadata (must use render_studio.py, not custom render scripts)")
            report["status"] = "FAIL"
        bd = manifest.get("breakdown", {})
        if "clay" not in bd or "wire" not in bd:
            report["errors"].append("Missing mandatory clay and quad_gn wire breakdown passes in render_manifest.json")
            report["status"] = "FAIL"

    for cname, info in manifest.get("cameras", {}).items():
        p = Path(info["path"])
        if not p.exists():
            report["errors"].append(f"Missing camera render: {p}")
            report["status"] = "FAIL"
            continue
        check_framing = cname in ("hero_main", "hero_back")
        stats = _audit_image(p, info.get("res_x"), info.get("res_y"), check_framing=check_framing, max_clipped_pct=max_clipped)
        report["images"][cname] = stats
        for w in stats["warnings"]:
            report["warnings"].append(f"{cname}: {w}")

    for bname, p_str in manifest.get("breakdown", {}).items():
        p = Path(p_str)
        if not p.exists():
            report["errors"].append(f"Missing breakdown render: {p}")
            report["status"] = "FAIL"
            continue
        stats = _audit_image(p, None, None, check_framing=False, max_clipped_pct=max_clipped)
        report["images"][f"breakdown_{bname}"] = stats
        for w in stats["warnings"]:
            report["warnings"].append(f"breakdown_{bname}: {w}")

    if args.presentation:
        pres_p = Path(args.presentation)
        if not pres_p.exists():
            report["errors"].append(f"Missing presentation sheet: {pres_p}")
            report["status"] = "FAIL"
        else:
            with Image.open(pres_p) as pim:
                pw, ph = pim.size
            report["presentation"] = {"file": str(pres_p), "width": pw, "height": ph}
            if pw < 1920 or ph < 1080:
                report["warnings"].append(f"presentation_low_res_{pw}x{ph}")
    elif not args.allow_no_presentation:
        report["errors"].append("Missing required --presentation portfolio sheet check")
        report["status"] = "FAIL"

    if args.mp4:
        mp4_info = _audit_mp4(Path(args.mp4))
        report["turntable_video"] = mp4_info
        expected_frames = manifest.get("turntable", {}).get("frames")
        if not mp4_info.get("exists") or mp4_info.get("size_bytes", 0) < 50000:
            report["errors"].append("Invalid or undersized turntable MP4")
            report["status"] = "FAIL"
        else:
            if mp4_info.get("codec") and mp4_info.get("codec") != "h264":
                report["warnings"].append(f"unexpected_mp4_codec_{mp4_info.get('codec')}")
            if expected_frames and mp4_info.get("nb_frames") != expected_frames:
                report["warnings"].append(f"mp4_frame_count_{mp4_info.get('nb_frames')}_expected_{expected_frames}")
            if mp4_info.get("width", 0) < 720:
                report["warnings"].append(f"mp4_low_res_{mp4_info.get('width')}")

    if report["status"] == "PASS" and report["warnings"]:
        report["status"] = "WARN"

    out_json = Path(args.out_json).resolve()
    out_json.parent.mkdir(parents=True, exist_ok=True)
    out_json.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(f"[gate_audit_render] Status={report['status']} Errors={len(report['errors'])} Warnings={len(report['warnings'])}")
    return 0 if len(report["errors"]) == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
