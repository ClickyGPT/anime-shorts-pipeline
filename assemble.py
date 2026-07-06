#!/usr/bin/env python3
"""
anime-shorts-pipeline assemble driver
"""

from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
from pathlib import Path

BASE = Path(__file__).resolve().parent
ASSETS = BASE / "assets"
EXPORTS = BASE / "exports"
FRAMES = BASE / "frames"
PLAN_DIR = BASE / "scripts"

OUTPUT = EXPORTS / "midnight_shift_1080x1920.mp4"
WIDTH = 1080
HEIGHT = 1920


def print_plan():
    print("\n=== PLANNING DOCS ===\n")
    for name in ["script.txt", "storyboard.txt", "cover-plan.txt", "capcut-steps.txt"]:
        p = PLAN_DIR / name
        if p.exists():
            print(f"--- {name} ---")
            print(p.read_text(encoding="utf-8").strip())
            print()


def detect_encoder() -> str | None:
    if shutil.which("gst-launch-1.0"):
        return "gst"
    return None


def encode_with_gst(frames_dir: Path, output_mp4: Path, fps: int) -> None:
    location = str(frames_dir / "frame_%06d.png")
    cmd = [
        "gst-launch-1.0",
        "-q",
        "multifilesrc",
        f"location={location}",
        "index=1",
        f"caps=image/png,framerate={fps}/1",
        "!",
        "pngdec",
        "!",
        "videoconvert",
        "!",
        "videorate",
        "!",
        f"video/x-raw,framerate={fps}/1,format=I420",
        "!",
        "x264enc",
        "speed-preset=ultrafast",
        "bitrate=4000",
        "key-int-max=48",
        "byte-stream=true",
        "!",
        "h264parse",
        "!",
        "mp4mux",
        "!",
        "filesink",
        f"location={output_mp4}",
    ]
    print(f"[gst] encoding -> {output_mp4}")
    subprocess.run(cmd, check=True)


def encode_with_ffmpeg(frames_dir: Path, output_mp4: Path, fps: int) -> None:
    cmd = [
        "ffmpeg",
        "-y",
        "-framerate",
        str(fps),
        "-i",
        str(frames_dir / "frame_%06d.png"),
        "-c:v",
        "libx264",
        "-preset",
        "veryfast",
        "-crf",
        "18",
        "-pix_fmt",
        "yuv420p",
        "-shortest",
        str(output_mp4),
    ]
    print(f"[ffmpeg] encoding -> {output_mp4}")
    subprocess.run(cmd, check=True)


def ensure_backend():
    sys.path.insert(0, str(BASE))
    try:
        import backend as bd  # type: ignore

        return bd
    except Exception as exc:
        print(f"[ERROR] backend.py import failed: {exc}")
        return None


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Assemble anime-shorts vertical MP4")
    parser.add_argument("--clean", action="store_true", help="remove intermediate frames before rendering")
    parser.add_argument("--fps", type=int, default=24)
    parser.add_argument(
        "--dur",
        type=float,
        default=None,
        help="target total duration in seconds; images are divided evenly across this span",
    )
    parser.add_argument("--width", type=int, default=WIDTH, help="output width, default 1080")
    parser.add_argument("--height", type=int, default=HEIGHT, help="output height, default 1920")
    parser.add_argument("--backend", default="auto", choices=["auto", "comfyui", "placeholder", "folder", "clipboard"])
    parser.add_argument("--images", nargs="*", default=None, help="explicit image paths in display order")
    parser.add_argument("--captions", nargs="*", default=None, help="optional captions, same count as images")
    args = parser.parse_args(argv)

    # legacy single-image aliases (backward-compatible)
    for legacy in ("panel-a", "panel-b", "panel-c"):
        if hasattr(args, legacy):
            print("[assemble] Ignoring legacy single-panel flags; use --images instead.")
            return 2

    print_plan()

    encoder = detect_encoder()
    if encoder is None:
        print("[ERROR] No encoder found. Need gst-launch-1.0 on PATH.")
        return 1

    ASSETS.mkdir(parents=True, exist_ok=True)
    EXPORTS.mkdir(parents=True, exist_ok=True)

    bd = ensure_backend()
    mode = "placeholder"
    if bd:
        mode, ok = bd.resolve_backend(args.backend)
        if not ok:
            print(bd.comfyui_instructions())
            return 2

    images: list[Path] = []
    if args.images:
        images = [Path(p) for p in args.images]
    elif args.backend == "folder":
        candidates = bd.resolve_n_candidates(count=5) if bd else []
        if candidates:
            images.extend(candidates)
        else:
            print("[assemble] No source images discovered for folder mode.")
            return 2
    else:
        print("[assemble] No input images configured. Use --images panel.png ...")
        return 2

    preview_images = [p for p in images if Path(p).exists()]
    if not preview_images:
        print("[assemble] No valid image inputs resolved.")
        return 2

    captions: list[str | None] = []
    if args.captions:
        for c in args.captions:
            captions.append(c if c.lower() not in ("none", "null", "~", "") else None)

    try:
        from PIL import Image, ImageDraw  # noqa: F401
    except Exception as exc:
        print(f"[ERROR] Pillow required for frame composition: {exc}")
        return 1

    sys.path.insert(0, str(BASE))
    try:
        import anime_panels as ap  # type: ignore
    except Exception as exc:
        print(f"[ERROR] Failed to import anime_panels.py: {exc}")
        return 1

    duration_per_image = (args.dur / max(1, len(preview_images))) if args.dur else None
    if duration_per_image is not None and duration_per_image <= 0:
        print("[assemble] Invalid --dur.")
        return 2

    try:
        total_frames, frames_dir = ap.build_composite_frames(
            output_dir=BASE,
            images=preview_images,
            width=args.width,
            height=args.height,
            fps=args.fps,
            per_image_duration=duration_per_image,
            captions=captions,
        )
    except Exception as exc:
        print(f"[ERROR] Frame composition failed: {exc}")
        return 2

    if total_frames <= 0:
        print("[ERROR] No frames were generated.")
        return 2

    if args.clean and FRAMES.exists():
        shutil.rmtree(FRAMES)
        FRAMES.mkdir(parents=True, exist_ok=True)

    try:
        encode_with_gst(FRAMES, OUTPUT, args.fps)
    except subprocess.CalledProcessError as exc:
        print(f"[ERROR] Encoding failed: {exc}")
        return 2

    print(f"\n[done] {OUTPUT}")
    print(f"      {args.width}x{args.height}  frames={total_frames}  fps={args.fps}  size_bytes={OUTPUT.stat().st_size}")
    print("\nNext:")
    print("  - Preview with any MP4 player")
    print("  - For final cut/overlays, follow CapCut steps in scripts/capcut-steps.txt")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
