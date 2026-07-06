#!/usr/bin/env python3
"""
offscreen short renderer
Deps: Pillow, edge-tts (only if --tts-engine=edge is selected), ffmpeg.

TTS backend is pluggable: `edge` (default, edge-tts / Microsoft voices),
`voicebox` (local jamiepine/voicebox FastAPI server), or `auto`
(voicebox if its /health is reachable, else edge-tts). See
``docs/VOICEBOX_INTEGRATION.md`` in this project.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import math
import os
import shutil
import subprocess
import sys
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

# ``edge_tts`` is only required when the edge backend is selected. When the
# operator picks ``voicebox`` (or ``auto`` and voicebox is reachable) we
# never need it. We therefore don't crash module-load if it's missing —
# ``synth_voice`` will surface a clearer error.
try:
    import edge_tts  # type: ignore
except Exception as exc:  # noqa: BLE001
    edge_tts = None  # type: ignore
    _EDGE_TTS_MISSING = str(exc)
else:
    _EDGE_TTS_MISSING = None

BASE = Path(__file__).resolve().parent
ASSETS = BASE / "assets"
OUTPUT = BASE / "exports" / "short_1080x1920.mp4"
FRAMES = BASE / "frames"
TMP = BASE / "tmp_media"
WIDTH = 1080
HEIGHT = 1920
DEFAULT_VOICEBOX_URL = "http://127.0.0.1:17493"  # Tauri sidecar port; standalone server defaults to 8000
DEFAULT_VOICEBOX_ENGINE = "kokoro"  # 82M params; runs on CPU, no GPU required.
DEFAULT_VOICEBOX_LANGUAGE = "en"


def ensure_dirs() -> None:
    for d in (ASSETS, BASE / "exports", FRAMES, TMP):
        d.mkdir(parents=True, exist_ok=True)


def _resolve_tts_engine(engine: str, voicebox_url: str | None) -> str:
    """Resolve ``edge``/``voicebox``/``auto`` to a concrete backend.

    ``auto`` probes voicebox ``/health`` first; falls back to edge-tts
    if voicebox is unreachable OR ``voicebox_client`` can't be imported.
    Imports only happen here so picking ``edge`` doesn't pay the cost
    of importing requests.
    """
    if engine != "auto":
        return engine
    try:
        # Ensure the pipeline package is importable regardless of CWD.
        _pipeline_dir = str(BASE / "pipeline")
        if _pipeline_dir not in sys.path:
            sys.path.insert(0, _pipeline_dir)
        from voicebox_client import VoiceboxClient
    except ImportError:
        print(
            "[shorts] tts-engine=auto but voicebox_client.py is not importable; "
            "falling back to edge-tts"
        )
        return "edge"
    client = VoiceboxClient(base_url=voicebox_url or DEFAULT_VOICEBOX_URL)
    if client.is_available():
        print("[shorts] tts-engine=auto; voicebox reachable, using voicebox")
        return "voicebox"
    print(
        f"[shorts] tts-engine=auto; voicebox not reachable at "
        f"{voicebox_url or DEFAULT_VOICEBOX_URL}; using edge-tts"
    )
    return "edge"


def font_path() -> str | None:
    candidates = [
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
        "/usr/share/fonts/truetype/freefont/FreeSansBold.ttf",
    ]
    for p in candidates:
        if Path(p).exists():
            return p
    return None


def fetch_image(url: str, dest: Path) -> None:
    import urllib.request

    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=60) as r, open(dest, "wb") as f:
        f.write(r.read())


def download_scenes(scenes: list[dict]) -> list[Path]:
    paths: list[Path] = []
    for i, sc in enumerate(scenes, start=1):
        out = ASSETS / f"scene_{i:02d}.png"
        url = sc.get("image_url")
        if url:
            if not out.exists():
                print(f"[img] download scene {i}")
                fetch_image(url, out)
        else:
            # fallback placeholder with hue shift
            color = sc.get("color", "#0b1026")
            img = Image.new("RGB", (WIDTH, HEIGHT), color)
            draw = ImageDraw.Draw(img)
            draw.text((80, 1200), f"Scene {i}\n{sc.get('title','')}", fill=(255, 255, 255))
            img.save(out)
        paths.append(out)
    return paths


def build_frames(
    images: list[Path],
    texts: list[str | None],
    per_image_seconds: float | None = None,
    fade_seconds: float = 0.6,
    fps: int = 24,
) -> int:
    if FRAMES.exists():
        shutil.rmtree(FRAMES)
    FRAMES.mkdir(parents=True)

    n = len(images)
    per = per_image_seconds or max(3.5, 6.0 / max(1, n))
    durations = [per] * n
    fade_frames = max(1, int(fade_seconds * fps))

    count = 0
    for idx, (src, txt) in enumerate(zip(images, texts), start=1):
        dur_frames = int(durations[idx - 1] * fps)
        src_img = Image.open(src).convert("RGB").resize((WIDTH, HEIGHT), Image.LANCZOS)
        for i in range(dur_frames):
            alpha = 1.0
            if idx > 1 and i < fade_frames:
                alpha = i / fade_frames
            if idx < len(images) and i >= (dur_frames - fade_frames):
                alpha = max(alpha, (dur_frames - i) / fade_frames)

            if alpha >= 1.0:
                frame = src_img.copy()
            else:
                frame = Image.blend(
                    Image.new("RGB", (WIDTH, HEIGHT), (0, 0, 0)),
                    src_img,
                    alpha,
                )

            if txt:
                try:
                    fp = font_path()
                    if fp:
                        font = ImageFont.truetype(fp, int(HEIGHT * 0.055))
                    else:
                        font = ImageFont.load_default()
                    d = ImageDraw.Draw(frame)
                    bbox = d.textbbox((0, 0), txt, font=font)
                    tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]
                    x = int((WIDTH - tw) / 2)
                    y = int(HEIGHT * 0.82) - th // 2
                    pad = int(th * 0.35)
                    d.rectangle(
                        [
                            x - pad,
                            y - pad,
                            x + tw + pad,
                            y + th + pad,
                        ],
                        fill=(0, 0, 0, 160),
                    )
                    d.text((x, y), txt, font=font, fill=(255, 255, 255))
                except Exception:
                    pass

            frame_path = FRAMES / f"frame_{count:06d}.png"
            frame.save(frame_path, "PNG")
            count += 1

    print(f"[frames] wrote {count}")
    return count


def encode_from_frames(out_mp4: Path, fps: int = 24) -> None:
    out_mp4.parent.mkdir(parents=True, exist_ok=True)
    if shutil.which("ffmpeg"):
        cmd = [
            "ffmpeg",
            "-y",
            "-framerate",
            str(fps),
            "-i", str(FRAMES / "frame_%06d.png"),
            "-c:v", "libx264",
            "-preset", "veryfast",
            "-crf", "18",
            "-pix_fmt", "yuv420p",
            str(out_mp4),
        ]
        print("[ffmpeg] encode")
        subprocess.run(cmd, check=True)
        return
    if shutil.which("gst-launch-1.0"):
        cmd = [
            "gst-launch-1.0",
            "-q",
            "multifilesrc",
            f"location={FRAMES / 'frame_%06d.png'}",
            "index=1",
            f"caps=image/png,framerate={fps}/1",
            "!",
            "pngdec",
            "!",
            "videoconvert",
            "!",
            "videorate",
            f"!video/x-raw,framerate={fps}/1,format=I420",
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
            f"location={out_mp4}",
        ]
        print("[gst] encode")
        subprocess.run(cmd, check=True)
        return
    raise SystemExit("No encoder: install ffmpeg or gst-launch-1.0")


async def synth_voice(
    lines: list[str],
    out_mp3: Path,
    voice: str,
    *,
    tts_engine: str = "edge",
    voicebox_url: str | None = None,
    voicebox_profile: str | None = None,
    voicebox_engine: str | None = None,
    voicebox_language: str | None = None,
    voicebox_fallback: bool = True,
) -> None:
    """Synthesize ``lines`` into a single concatenated ``out_mp3``.

    ``tts_engine`` values:

    - ``edge``: edge-tts, requires ``edge_tts`` import to succeed at load.
    - ``voicebox``: POST each line to ``VOICEBOX_URL``/speak; each
      response is transcoded by ``voicebox_client.speak_to_mp3`` so the
      output is the same envelope as edge-tts and the ffmpeg concat
      below works with ``-c copy`` unchanged.
    - ``auto``: voicebox if ``/health`` succeeds, else edge-tts.

    On any voicebox error (network, HTTP, validation) the call falls
    back to ``edge-tts`` unless ``voicebox_fallback=False``.
    """
    chunk_paths: list[Path] = []
    resolved = _resolve_tts_engine(tts_engine, voicebox_url)

    if resolved == "voicebox":
        try:
            # Ensure the pipeline package is importable regardless of CWD.
            _pipeline_dir = str(BASE / "pipeline")
            if _pipeline_dir not in sys.path:
                sys.path.insert(0, _pipeline_dir)
            from voicebox_client import VoiceboxClient
            client = VoiceboxClient(base_url=voicebox_url or DEFAULT_VOICEBOX_URL)
            for i, line in enumerate(lines, start=1):
                p = TMP / f"tts_voicebox_{i:02d}.mp3"
                client.speak_to_mp3(
                    line,
                    p,                profile=voicebox_profile
                    or os.environ.get("VOICEBOX_PROFILE"),
                engine=voicebox_engine
                    or os.environ.get("VOICEBOX_ENGINE")
                    or DEFAULT_VOICEBOX_ENGINE,
                language=voicebox_language
                    or os.environ.get("VOICEBOX_LANGUAGE")
                    or DEFAULT_VOICEBOX_LANGUAGE,
                )
                chunk_paths.append(p)
        except Exception as exc:  # noqa: BLE001  -- fallback boundary
            if not voicebox_fallback:
                raise
            print(f"[tts] voicebox failed ({exc}); falling back to edge-tts")
            await synth_voice(
                lines,
                out_mp3,
                voice,
                tts_engine="edge",
            )
            return
    else:
        if edge_tts is None:
            raise SystemExit(
                f"edge-tts is required for the 'edge' backend but could not "
                f"be imported: {_EDGE_TTS_MISSING or 'unknown reason'}"
            )
        for i, line in enumerate(lines, start=1):
            p = TMP / f"tts_{i:02d}.mp3"
            communicate = edge_tts.Communicate(line, voice)
            await communicate.save(str(p))
            chunk_paths.append(p)

    # concat via ffmpeg. ``-c copy`` works for both backends because
    # voicebox_client.speak_to_mp3() normalizes to the same mp3 envelope
    # (44.1 kHz stereo 128 kbps) that edge-tts produces.
    list_file = TMP / "concat.txt"
    with open(list_file, "w", encoding="utf-8") as f:
        for p in chunk_paths:
            f.write(f"file '{p.as_posix()}'\n")
    cmd = [
        "ffmpeg",
        "-y",
        "-f", "concat",
        "-safe", "0",
        "-i", str(list_file),
        "-c", "copy",
        str(out_mp3),
    ]
    print("[tts] concat audio")
    subprocess.run(cmd, check=True)


def mux_audio_video(video: Path, audio: Path, out: Path) -> None:
    if shutil.which("ffmpeg"):
        cmd = [
            "ffmpeg",
            "-y",
            "-i", str(video),
            "-i", str(audio),
            "-c:v", "copy",
            "-c:a", "aac",
            "-b:a", "160k",
            "-ar", "44100",
            "-ac", "2",
            "-shortest",
            str(out),
        ]
        print("[ffmpeg] mux")
        subprocess.run(cmd, check=True)
        return
    raise SystemExit("ffmpeg required for muxing")


def render(
    script_path: Path,
    voice: str = "en-US-JennyNeural",
    *,
    tts_engine: str = "edge",
    voicebox_url: str | None = None,
    voicebox_profile: str | None = None,
    voicebox_engine: str | None = None,
    voicebox_language: str | None = None,
    voicebox_fallback: bool = True,
) -> int:
    with open(script_path, "r", encoding="utf-8") as f:
        data = json.load(f)

    scenes = data["scenes"]
    if not (4 <= len(scenes) <= 5):
        raise SystemExit("Need 4-5 scenes")

    ensure_dirs()

    images = download_scenes(scenes)
    captions = [s.get("caption") for s in scenes]

    # audio
    lines = [s["narration"] for s in scenes if s.get("narration")]
    if not lines:
        raise SystemExit("No narration lines")
    out_audio = TMP / "narration.mp3"
    asyncio.run(
        synth_voice(
            lines,
            out_audio,
            voice=voice,
            tts_engine=tts_engine,
            voicebox_url=voicebox_url
            or os.environ.get("VOICEBOX_URL"),
            voicebox_profile=voicebox_profile,
            voicebox_engine=voicebox_engine,
            voicebox_language=voicebox_language,
            voicebox_fallback=voicebox_fallback,
        ),
    )

    per_image = max(2.5, float(data.get("per_image_seconds", 4.5)))
    total = build_frames(
        images=images,
        texts=captions,
        per_image_seconds=per_image,
        fade_seconds=0.6,
        fps=24,
    )

    silent = TMP / "silent.mp4"
    encode_from_frames(silent, fps=24)

    mux_audio_video(silent, out_audio, OUTPUT)
    print(f"[done] {OUTPUT}")
    print(f"      size_bytes={OUTPUT.stat().st_size}")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--script", default=str(BASE / "scripts" / "short_script.json"))
    ap.add_argument("--voice", default="en-US-JennyNeural")
    ap.add_argument("--dur", type=float, default=None)
    ap.add_argument("--images", nargs="*", default=None)
    ap.add_argument("--captions", nargs="*", default=None)
    ap.add_argument(
        "--tts-engine",
        default="edge",
        choices=("edge", "voicebox", "auto"),
        help="TTS backend. 'auto' tries voicebox first (its /health probe "
             "must succeed) and falls back to edge-tts.",
    )
    ap.add_argument("--voicebox-url", default=None)
    ap.add_argument("--voicebox-profile", default=None)
    ap.add_argument("--voicebox-engine", default=None, help=f"kokoro|qwen|chatterbox|... (default: env VOICEBOX_ENGINE or {DEFAULT_VOICEBOX_ENGINE})")
    ap.add_argument("--voicebox-language", default=None, help=f"Language code (default: env VOICEBOX_LANGUAGE or {DEFAULT_VOICEBOX_LANGUAGE})")
    ap.add_argument("--no-voicebox-fallback", action="store_true")
    args = ap.parse_args(argv)
    return render(
        Path(args.script),
        voice=args.voice,
        tts_engine=args.tts_engine,
        voicebox_url=args.voicebox_url,
        voicebox_profile=args.voicebox_profile,
        voicebox_engine=args.voicebox_engine,
        voicebox_language=args.voicebox_language,
        voicebox_fallback=not args.no_voicebox_fallback,
    )


if __name__ == "__main__":
    raise SystemExit(main())
