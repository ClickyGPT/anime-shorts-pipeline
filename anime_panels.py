#!/usr/bin/env python3
"""
lean video assembler
deps: PIL (Pillow), gst-launch-1.0 (system)
"""

from __future__ import annotations

import os
import sys
import shutil
import subprocess
from pathlib import Path

try:
    from PIL import Image, ImageDraw, ImageFont
except Exception as exc:  # pragma: no cover
    raise SystemExit(f"PIL required: {exc}")


def _hex_to_rgb(hex_color: str) -> tuple[int, int, int]:
    hex_color = hex_color.lstrip("#")
    return tuple(int(hex_color[i : i + 2], 16) for i in (0, 2, 4))


def make_solid_panel(path: Path, width: int, height: int, hex_color: str) -> None:
    img = Image.new("RGB", (width, height), _hex_to_rgb(hex_color))
    draw = ImageDraw.Draw(img)

    cx, cy = width // 2, height // 2
    radius = min(width, height) // 4

    for r in range(radius, 0, -4):
        intensity = int(255 * (r / radius) * 0.08)
        color = (min(255, intensity + 20), min(255, intensity + 30), min(255, intensity + 40))
        draw.ellipse([cx - r, cy - r, cx + r, cy + r], fill=color)

    img.save(path)
    print(f"[made] {path}")


def build_composite_frames(
    output_dir: Path,
    images: list[Path] | None,
    width: int = 1080,
    height: int = 1920,
    fps: int = 24,
    per_image_duration: float | None = None,
    captions: list[str | None] | None = None,
    fade_seconds: float = 0.5,
) -> tuple[int, Path]:
    """
    Build a frame sequence as raw RGB frames inside output_dir/frames/

      images: ordered list of source image paths
      per_image_duration: duration per image; overrides old 3-panel seperate durations
      captions: same-length list of strings (or Nones) for burn-in text

    Returns (total_frames, frames_dir)
    """
    frames_dir = output_dir / "frames"
    if frames_dir.exists():
        shutil.rmtree(frames_dir)
    frames_dir.mkdir(parents=True)

    if not images:
        return 0, frames_dir

    durations = [per_image_duration or (5.0 / max(1, len(images)))] * len(images)
    fade_frames = max(1, int(fade_seconds * fps))

    frame_paths: list[Path] = []
    for idx, (src, dur) in enumerate(zip(images, durations, strict=True), start=1):
        n = int(dur * fps)
        if n <= 0:
            continue
        try:
            src_img = Image.open(src).convert("RGB").resize((width, height), Image.LANCZOS)
        except Exception as exc:
            raise SystemExit(f"cannot open image {src}: {exc}")

        caption = captions[idx - 1] if captions and (idx - 1) < len(captions) else None

        # caption font: cap by image size
        font_size = max(28, min(int(height * 0.07), 96))
        caption_y = int(height * 0.08)

        for i in range(n):
            alpha = 1.0
            if idx > 1 and i < fade_frames:
                alpha = i / fade_frames
            if idx < len(images) and i >= (n - fade_frames):
                alpha = float(min(alpha, (n - i) / fade_frames))

            frame = Image.new("RGB", (width, height), (0, 0, 0))
            if alpha >= 1.0:
                frame.paste(src_img, (0, 0))
            else:
                blended = Image.blend(Image.new("RGB", (width, height), (0, 0, 0)), src_img, alpha)
                frame.paste(blended, (0, 0))

            if caption:
                try:
                    try:
                        font = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", font_size)
                    except Exception:
                        font = ImageFont.load_default()
                    d = ImageDraw.Draw(frame)
                    # pill background
                    bbox = d.textbbox((0, caption_y), caption, font=font)
                    pad_x = int(font_size * 0.4)
                    pad_y = int(font_size * 0.2)
                    d.rectangle(
                        [
                            (int(width * 0.04) - pad_x, bbox[1] - pad_y),
                            (int(width * 0.96) + pad_x, bbox[3] + pad_y),
                        ],
                        fill=(0, 0, 0, 170),
                    )
                    # centered text
                    d.text((int(width * 0.04), caption_y), caption, font=font, fill=(255, 255, 255))
                except Exception:
                    pass

            frame_path = frames_dir / f"frame_{len(frame_paths):06d}.png"
            frame.save(frame_path, "PNG")
            frame_paths.append(frame_path)

    total_frames = len(frame_paths)
    print(f"[frames] wrote {total_frames} frames -> {frames_dir}")
    return total_frames, frames_dir


def encode_h264_from_frames(
    frames_dir: Path,
    output_mp4: Path,
    width: int = 1080,
    height: int = 1920,
    fps: int = 24,
) -> None:
    output_mp4.parent.mkdir(parents=True, exist_ok=True)

    if shutil.which("gst-launch-1.0"):
        location = str(frames_dir / "frame_%06d.png")
        cmd = [
            "gst-launch-1.0",
            "-q",
            "multifilesrc",
            f"location={location}",
            "index=1",
            "caps=image/png,framerate={}/1".format(fps),
            "!",
            "pngdec",
            "!",
            "videoconvert",
            "!",
            "videorate",
            "!",
            "video/x-raw,framerate={}/1,format=I420".format(fps),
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
        print(f"[gst] encoding H.264 -> {output_mp4}")
        print(f"[gst] cmd: {' '.join(cmd)}")
        subprocess.run(cmd, check=True)
    else:
        raise SystemExit("No encoder available. Need gst-launch-1.0 with libav/x264.")


def run(argv: list[str] | None = None) -> int:
    base = Path(__file__).resolve().parent
    assets = base / "assets"
    exports = base / "exports"
    assets.mkdir(exist_ok=True)
    exports.mkdir(exist_ok=True)

    panel_a = assets / "panelA.png"
    panel_b = assets / "panelB.png"
    panel_c = assets / "panelC.png"
    out = exports / "midnight_shift_1080x1920.mp4"

    # Create placeholders if missing
    for path, color in [(panel_a, "#0f172a"), (panel_b, "#1e293b"), (panel_c, "#0b1a2e")]:
        if not path.exists():
            print(f"[placeholder] generating {path}")
            img = Image.new("RGB", (1080, 1920), _hex_to_rgb(color))
            d = ImageDraw.Draw(img)
            d.text((80, 180), path.name, fill=(255, 255, 255))
            img.save(path)

    total_frames, frames_dir = build_composite_frames(
        output_dir=base,
        images=[panel_a, panel_b, panel_c],
        width=1080,
        height=1920,
        fps=24,
    )

    encode_h264_from_frames(
        frames_dir=frames_dir,
        output_mp4=out,
        width=1080,
        height=1920,
        fps=24,
    )

    print(f"[done] {out}")
    return 0


if __name__ == "__main__":
    sys.exit(run(sys.argv[1:]))
