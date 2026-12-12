"""Encode Blender turntable PNG frames into an H.264 MP4 + 8-angle verification strip."""

from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont


def get_font(size: int) -> ImageFont.ImageFont:
    for cand in (
        r"C:\Windows\Fonts\segoeui.ttf",
        r"C:\Windows\Fonts\consola.ttf",
        r"C:\Windows\Fonts\arial.ttf",
    ):
        if Path(cand).is_file():
            try:
                return ImageFont.truetype(cand, size=size)
            except OSError:
                pass
    return ImageFont.load_default()


def find_ffmpeg() -> str:
    exe = shutil.which("ffmpeg")
    if exe:
        return exe
    cand = Path(r"C:\Users\frog\AppData\Local\Microsoft\WinGet\Links\ffmpeg.exe")
    if cand.exists():
        return str(cand)
    raise FileNotFoundError("ffmpeg.exe not found on PATH or WinGet links.")


def build_strip(frames: list[Path], out_strip: Path, tile_size: int = 384) -> None:
    if not frames:
        raise RuntimeError("No turntable PNG frames found.")
    step = len(frames) / 8.0
    indices = [int(i * step) % len(frames) for i in range(8)]

    cols, rows = 4, 2
    pad = 12
    hud_h = 52
    lbl_h = 28
    w = cols * tile_size + (cols + 1) * pad
    h = hud_h + rows * (tile_size + lbl_h) + (rows + 1) * pad

    canvas = Image.new("RGB", (w, h), (12, 16, 20))
    draw = ImageDraw.Draw(canvas)
    f_title = get_font(20)
    f_lbl = get_font(15)

    draw.rectangle([0, 0, w, hud_h], fill=(18, 24, 30))
    draw.line([(0, hud_h - 1), (w, hud_h - 1)], fill=(42, 74, 68), width=2)
    draw.text((16, 14), f"360° Turntable Verification Strip ({len(frames)} frames)", fill=(238, 244, 248), font=f_title)

    for slot, idx in enumerate(indices):
        c = slot % cols
        r = slot // cols
        x = pad + c * (tile_size + pad)
        y = hud_h + pad + r * (tile_size + lbl_h + pad)
        im = Image.open(frames[idx]).convert("RGB").resize((tile_size, tile_size), Image.Resampling.LANCZOS)
        canvas.paste(im, (x, y))
        draw.rectangle([x, y, x + tile_size, y + tile_size + lbl_h], outline=(42, 68, 66), width=1)
        deg = round(idx * 360.0 / len(frames))
        draw.rectangle([x, y + tile_size, x + tile_size, y + tile_size + lbl_h], fill=(18, 24, 30))
        draw.text((x + 10, y + tile_size + 5), f"Frame {idx + 1:03d} ({deg} deg)", fill=(215, 228, 232), font=f_lbl)

    out_strip.parent.mkdir(parents=True, exist_ok=True)
    canvas.save(out_strip)
    print(f"[encode_turntable] Saved strip: {out_strip}")


def main() -> int:
    parser = argparse.ArgumentParser(description="Encode turntable PNG frames to MP4 + 8-frame contact strip.")
    parser.add_argument("--frames-dir", required=True, help="Directory with frame_0001.png ...")
    parser.add_argument("--out-mp4", required=True, help="Output MP4 path")
    parser.add_argument("--out-strip", required=True, help="Output 8-panel verification PNG path")
    parser.add_argument("--fps", type=int, default=24, help="Playback framerate (default 24)")
    parser.add_argument("--crf", type=int, default=16, help="x264 CRF quality (default 16)")
    args = parser.parse_args()

    frames_dir = Path(args.frames_dir).resolve()
    frames = sorted(frames_dir.glob("frame_*.png"))
    if not frames:
        print(f"ERROR: No frame_*.png files in {frames_dir}", file=sys.stderr)
        return 2

    build_strip(frames, Path(args.out_strip).resolve())

    ffmpeg = find_ffmpeg()
    out_mp4 = Path(args.out_mp4).resolve()
    out_mp4.parent.mkdir(parents=True, exist_ok=True)

    cmd = [
        ffmpeg,
        "-y",
        "-framerate", str(args.fps),
        "-i", str(frames_dir / "frame_%04d.png"),
        "-c:v", "libx264",
        "-preset", "medium",
        "-profile:v", "high",
        "-pix_fmt", "yuv420p",
        "-crf", str(args.crf),
        "-movflags", "+faststart",
        str(out_mp4),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True)
    if proc.returncode != 0:
        print(f"ERROR: ffmpeg failed ({proc.returncode}):\n{proc.stderr}", file=sys.stderr)
        return proc.returncode

    print(f"[encode_turntable] Saved MP4 ({len(frames)} frames @ {args.fps}fps, CRF {args.crf}): {out_mp4}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
