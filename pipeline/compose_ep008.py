#!/usr/bin/env python3
"""
Compositor for EP008 using Pillow for captions + ffmpeg xfade transitions.
Bakes captions into images first, then composes with ffmpeg (no drawtext filter needed).
"""
import subprocess
import sys
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

BASE = Path(__file__).resolve().parent.parent
EPISODE = BASE / "episodes" / "EP008"
ASSETS = EPISODE / "assets"
STAGED = BASE / "tmp_media" / "ep008_staged"
AUDIO = EPISODE / "narration.mp3"
OUTPUT = EPISODE / "final.mp4"

SCENES = [
    {"image": "scene_01.png", "duration": 8.0, "caption": "HEART SYSTEM - CONFIRM SHUTDOWN? Y/N"},
    {"image": "scene_02.png", "duration": 10.0, "caption": "SUBJECT: A. MIRI"},
    {"image": "scene_03.png", "duration": 10.0, "caption": "Y/N"},
    {"image": "scene_04.png", "duration": 7.0, "caption": "NEW USER DETECTED - WELCOME, MIRI."},
]

FADE = 0.6
FPS = 24
WIDTH = 1080
HEIGHT = 1920


def find_font() -> str:
    candidates = [
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
        "/usr/share/fonts/truetype/freefont/FreeSansBold.ttf",
    ]
    for c in candidates:
        if Path(c).exists():
            return c
    return ""


def bake_captions(font_path: str) -> None:
    """Bake captions into scene images using Pillow."""
    STAGED.mkdir(parents=True, exist_ok=True)
    font = ImageFont.truetype(font_path, 48) if font_path else ImageFont.load_default()

    for sc in SCENES:
        src = ASSETS / sc["image"]
        dst = STAGED / sc["image"]
        img = Image.open(src).convert("RGB").resize((WIDTH, HEIGHT), Image.LANCZOS)
        draw = ImageDraw.Draw(img)

        caption = sc["caption"]
        bbox = draw.textbbox((0, 0), caption, font=font)
        tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]
        x = (WIDTH - tw) // 2
        y = int(HEIGHT * 0.85) - th // 2
        pad = int(th * 0.35)

        draw.rectangle([x - pad, y - pad, x + tw + pad, y + th + pad], fill=(0, 0, 0, 180))
        draw.text((x, y), caption, font=font, fill=(255, 255, 255))
        img.save(dst, "PNG")
        print(f"[caption] {sc['image']} -> {dst} ({dst.stat().st_size:,} bytes)")


def compose_video() -> int:
    """Compose final video with ffmpeg xfade transitions."""
    n = len(SCENES)

    # Build inputs
    inputs = []
    for i, sc in enumerate(SCENES):
        img = STAGED / sc["image"]
        dur = sc["duration"] + FADE if i < n - 1 else sc["duration"]
        inputs.extend(["-framerate", str(FPS), "-loop", "1", "-t", str(dur), "-i", str(img)])

    if AUDIO.exists():
        inputs.extend(["-i", str(AUDIO)])
        audio_idx = n
    else:
        audio_idx = None

    # Build filter_complex: scale all, then xfade chain
    filters = []
    for i in range(n):
        filters.append(f"[{i}:v]scale={WIDTH}:{HEIGHT}[v{i}]")

    offset = 0.0
    prev = "v0"
    for i in range(1, n):
        offset += SCENES[i - 1]["duration"]
        out_tag = "outv" if i == n - 1 else f"x{i}"
        filters.append(f"[{prev}][v{i}]xfade=transition=fade:duration={FADE}:offset={offset}[{out_tag}]")
        prev = out_tag

    filter_complex = ";".join(filters)

    cmd = ["ffmpeg", "-y"] + inputs + [
        "-filter_complex", filter_complex,
        "-map", "[outv]",
    ]

    if audio_idx is not None:
        cmd.extend(["-map", f"{audio_idx}:a", "-c:a", "aac", "-b:a", "160k", "-ar", "44100", "-ac", "2", "-shortest"])

    cmd.extend(["-c:v", "libx264", "-preset", "veryfast", "-crf", "18", "-pix_fmt", "yuv420p", "-r", str(FPS), str(OUTPUT)])

    print(f"[compose] ffmpeg: {n} scenes, {FADE}s crossfades")
    result = subprocess.run(cmd, capture_output=True, text=True)

    if result.returncode != 0:
        print(f"[compose] FAILED (exit {result.returncode})")
        print(result.stderr[-2000:])
        return 1

    size = OUTPUT.stat().st_size
    print(f"[compose] Success! {OUTPUT} ({size:,} bytes, {size/1024/1024:.1f} MB)")
    return 0


def main() -> int:
    font_path = find_font()
    if not font_path:
        print("[compose] Warning: no font found, captions will use default font")

    print("[compose] Step 1: Baking captions into scene images...")
    bake_captions(font_path)

    print("[compose] Step 2: Composing video with xfade transitions...")
    return compose_video()


if __name__ == "__main__":
    sys.exit(main())
