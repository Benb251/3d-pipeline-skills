"""
Host CLI launcher for Substance 3D Painter batch texturing.

Injects the skill's `sp_plugin` directory via SUBSTANCE_PAINTER_PLUGINS_PATH,
passes SP_BATCH_SPEC and SP_BATCH_RESULT, disables mesh/shader lockups safely,
enforces a timeout, and validates the resulting JSON summary.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

DEFAULT_PAINTER_EXE = r"C:\Program Files\Adobe\Adobe Substance 3D Painter\Adobe Substance 3D Painter.exe"


def find_painter_exe(explicit: str | None) -> Path:
    if explicit:
        p = Path(explicit)
        if not p.exists():
            raise FileNotFoundError(f"Substance Painter binary not found: {p}")
        return p
    env_p = os.environ.get("SUBSTANCE_PAINTER_EXE")
    if env_p and Path(env_p).exists():
        return Path(env_p)
    p = Path(DEFAULT_PAINTER_EXE)
    if p.exists():
        return p
    raise FileNotFoundError("Could not locate Adobe Substance 3D Painter.exe; pass --painter-exe.")


def main() -> int:
    parser = argparse.ArgumentParser(description="Run Substance 3D Painter headlessly on a JSON paint spec.")
    parser.add_argument("--spec", required=True, help="Path to paint_spec.json")
    parser.add_argument("--result", default=None, help="Output job_result.json path (default: sibling of spec)")
    parser.add_argument("--painter-exe", default=None, help="Override Adobe Substance 3D Painter.exe path")
    parser.add_argument("--timeout", type=int, default=600, help="Subprocess timeout in seconds (default 600)")
    parser.add_argument("--show-window", action="store_true", help="Show Substance Painter window instead of launching hidden on Windows")
    args = parser.parse_args()

    spec_path = Path(args.spec).resolve()
    if not spec_path.exists():
        print(f"ERROR: spec not found: {spec_path}", file=sys.stderr)
        return 2

    result_path = Path(args.result).resolve() if args.result else spec_path.with_name("job_result.json")
    if result_path.exists():
        result_path.unlink()

    painter_exe = find_painter_exe(args.painter_exe)
    skill_dir = Path(__file__).resolve().parent.parent
    plugin_dir = skill_dir / "sp_plugin"

    env = os.environ.copy()
    existing_plugins = env.get("SUBSTANCE_PAINTER_PLUGINS_PATH", "")
    env["SUBSTANCE_PAINTER_PLUGINS_PATH"] = (
        f"{plugin_dir}{os.pathsep}{existing_plugins}" if existing_plugins else str(plugin_dir)
    )
    env["SP_BATCH_SPEC"] = str(spec_path)
    env["SP_BATCH_RESULT"] = str(result_path)
    env["SP_HIDE_WINDOW"] = "0" if args.show_window else "1"

    log_path = result_path.with_name("painter_stdout.log")
    cmd = [str(painter_exe), "--disable-version-checking"]

    print(f"[painter_runner] Launching: {' '.join(cmd)}")
    print(f"[painter_runner] Spec: {spec_path}")
    print(f"[painter_runner] Plugin dir: {plugin_dir}")

    run_kwargs: dict = {
        "env": env,
        "capture_output": True,
        "text": True,
        "timeout": args.timeout,
    }
    if sys.platform == "win32" and not args.show_window:
        startupinfo = subprocess.STARTUPINFO()
        startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        startupinfo.wShowWindow = 0  # SW_HIDE
        run_kwargs["startupinfo"] = startupinfo

    try:
        proc = subprocess.run(cmd, **run_kwargs)
    except subprocess.TimeoutExpired as exc:
        log_path.write_text((exc.stdout or "") + "\n--- STDERR ---\n" + (exc.stderr or ""), encoding="utf-8", errors="replace")
        print(f"ERROR: Painter timed out after {args.timeout}s. Log: {log_path}", file=sys.stderr)
        return 3

    combined_log = (proc.stdout or "") + "\n--- STDERR ---\n" + (proc.stderr or "")
    log_path.write_text(combined_log, encoding="utf-8", errors="replace")

    if not result_path.exists():
        print(f"ERROR: Painter exited ({proc.returncode}) without writing {result_path}. Log: {log_path}", file=sys.stderr)
        return 4

    data = json.loads(result_path.read_text(encoding="utf-8"))
    print(f"[painter_runner] Status={data.get('status')} ExitCode={proc.returncode} Log={log_path}")
    if data.get("status") != "PASS":
        print(f"ERROR: Batch failed: {json.dumps(data.get('errors', []), indent=2)}", file=sys.stderr)
        return 5

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
