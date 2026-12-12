#!/usr/bin/env python3
"""Headless Blender runner for the blender-modeling skill."""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path


DEFAULT_BLENDER_CANDIDATES = [
    r"C:\Program Files\Blender Foundation\Blender 5.2\blender.exe",
    r"C:\Program Files\Blender Foundation\Blender 5.1\blender.exe",
    r"C:\Program Files\Blender Foundation\Blender 5.0\blender.exe",
    r"C:\Program Files\Blender Foundation\Blender 4.5\blender.exe",
]


def resolve_blender(explicit: str | None = None) -> str:
    if explicit:
        p = Path(explicit)
        if p.is_file():
            return str(p)
        raise FileNotFoundError(f"Explicit Blender binary not found: {explicit}")

    env_bin = os.environ.get("BLENDER_BIN")
    if env_bin and Path(env_bin).is_file():
        return env_bin

    for cand in DEFAULT_BLENDER_CANDIDATES:
        if Path(cand).is_file():
            return cand

    for root in [
        Path(r"C:\Program Files\Blender Foundation"),
        Path(r"D:\Program Files\Blender Foundation"),
    ]:
        if root.is_dir():
            exes = sorted(root.glob("Blender */blender.exe"), reverse=True)
            if exes:
                return str(exes[0])

    which_bin = shutil.which("blender")
    if which_bin:
        return which_bin

    raise FileNotFoundError("Could not locate blender.exe. Pass --blender or set BLENDER_BIN.")


def main() -> int:
    parser = argparse.ArgumentParser(description="Run a Blender Python script headlessly.")
    parser.add_argument("--blender", default=None, help="Path to blender.exe")
    parser.add_argument("--blend", default=None, help="Optional .blend file to open before running script")
    parser.add_argument("--script", required=True, help="Path to Blender Python script")
    parser.add_argument("--log", default=None, help="Optional log file path")
    parser.add_argument("--timeout", type=int, default=600, help="Subprocess timeout in seconds")
    parser.add_argument("script_args", nargs=argparse.REMAINDER, help="Arguments passed after -- to the script")
    args = parser.parse_args()

    script_args = list(args.script_args)
    if script_args and script_args[0] == "--":
        script_args = script_args[1:]

    blender_bin = resolve_blender(args.blender)
    script_path = Path(args.script).resolve()
    if not script_path.is_file():
        raise FileNotFoundError(f"Blender script not found: {script_path}")

    cmd = [blender_bin, "--background", "--factory-startup"]
    if args.blend:
        blend_path = Path(args.blend).resolve()
        if not blend_path.is_file():
            raise FileNotFoundError(f"Input .blend not found: {blend_path}")
        cmd.append(str(blend_path))
    cmd.extend(["--python-exit-code", "1", "--python", str(script_path), "--", *script_args])

    t0 = time.perf_counter()
    proc = subprocess.run(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=args.timeout,
    )
    elapsed = time.perf_counter() - t0

    output = proc.stdout or ""
    if args.log:
        log_path = Path(args.log)
        log_path.parent.mkdir(parents=True, exist_ok=True)
        log_path.write_text(output, encoding="utf-8")

    sys.stdout.write(output)
    if not output.endswith("\n"):
        sys.stdout.write("\n")
    print(f"[blender_runner] exit={proc.returncode} elapsed={elapsed:.2f}s bin={blender_bin}")

    if proc.returncode != 0:
        return proc.returncode
    if "Traceback (most recent call last):" in output:
        print("[blender_runner] Detected unhandled Python traceback in Blender output.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
