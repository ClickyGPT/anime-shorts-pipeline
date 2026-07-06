#!/usr/bin/env python3
"""
OpenMontage Pipeline — GREY//GHOST EP001: Ghost Protocol
=========================================================
Animation pipeline using:
  - FAL (flux_image) for anime keyframe generation
  - Pexels for stock atmospheric footage
  - edge-tts for narration (default); set VOICEBOX_URL etc. to use the
    local jamiepine/voicebox FastAPI server.
  - ffmpeg for composition
"""

import json
import os
import shutil
import subprocess
import sys
import time
import urllib.request
import urllib.parse
from pathlib import Path

# ── Load environment ──────────────────────────────────────────────────────────
# Try to load .env from this project, then OpenMontage, then home
THIS_DIR = Path(__file__).resolve().parent
PROJECT_BASE = THIS_DIR.parent
for env_path in (PROJECT_BASE / ".env", Path("/home/chairmanmalware/OpenMontage/.env"),
                 Path.home() / ".env"):
    if env_path.exists():
        try:
            from dotenv import load_dotenv
            load_dotenv(env_path)
            break
        except ImportError:
            pass

FAL_KEY = os.getenv("FAL_KEY", "")
PEXELS_KEY = os.getenv("PEXELS_API_KEY", "")

# This project's structure (was hardcoded to an OpenMontage path)
PROJECT_DIR = PROJECT_BASE / "episodes" / "EP001"
ASSETS_DIR = PROJECT_DIR / "assets"
RENDERS_DIR = PROJECT_BASE / "exports" / "EP001"
ARTIFACTS_DIR = PROJECT_DIR  # script.json lives at the episode root

ASSETS_DIR.mkdir(parents=True, exist_ok=True)
RENDERS_DIR.mkdir(parents=True, exist_ok=True)

# ── Load EP001 script ────────────────────────────────────────────────────────
with open(ARTIFACTS_DIR / "script.json") as f:
    script = json.load(f)

BEATS = script["beats"]
SPECS = script["technical_specs"]
WIDTH, HEIGHT = 1080, 1920  # vertical 9:16
FPS = SPECS["frame_rate"]
DURATION = script["duration"]

# ── Negative prompt for anime style consistency ───────────────────────────────
NEGATIVE_PROMPT = (
    "photorealistic, 3d render, cgi, blurry, low quality, watermark, text overlay, "
    "deformed, ugly, extra limbs, bad anatomy, nsfw, cartoon, chibi"
)

# STYLE_SUFFIX removed: the adapter-built script.json already includes the
# bible's style suffix in each `image_prompt`. Appending again would
# double-style the prompt. The concat site uses the raw image_prompt directly.


# ══════════════════════════════════════════════════════════════════════════════
#  STAGE 1: Generate Keyframe Images via FAL
# ══════════════════════════════════════════════════════════════════════════════
def generate_keyframes():
    """Generate 6 anime keyframe images using FAL flux-pro/v1.1."""
    print("\n" + "=" * 60)
    print("  STAGE 1: Generating Keyframe Images (FAL flux-pro/v1.1)")
    print("=" * 60)

    import fal_client

    images = []
    for beat in BEATS:
        scene_num = beat["scene"]
        output_path = ASSETS_DIR / f"scene_{scene_num:02d}.png"
        # image_prompt already includes the bible's style suffix (set by the
        # adapter in derive_prompts). No additional suffix is appended here.
        prompt = beat["image_prompt"]

        print(f"\n  -> Scene {scene_num}: Generating keyframe...")
        print(f"    Prompt: {prompt[:80]}...")

        try:
            result = fal_client.run(
                "fal-ai/flux-pro/v1.1",
                arguments={
                    "prompt": prompt,
                    "negative_prompt": NEGATIVE_PROMPT,
                    "image_size": {"width": WIDTH, "height": HEIGHT},
                    "num_images": 1,
                },
            )
            image_url = result["images"][0]["url"]
            urllib.request.urlretrieve(image_url, str(output_path))
            print(f"    OK Saved: {output_path}")
            images.append(str(output_path))
        except Exception as e:
            print(f"    FAIL FAL error: {e}")
            _create_placeholder(output_path, beat["visual"])
            images.append(str(output_path))

        time.sleep(1)

    print(f"\n  Generated {len(images)} keyframes")
    return images


def _create_placeholder(path, text):
    """Create a dark placeholder image if FAL fails."""
    try:
        from PIL import Image, ImageDraw
        img = Image.new("RGB", (WIDTH, HEIGHT), (10, 10, 15))
        draw = ImageDraw.Draw(img)
        for y in range(0, HEIGHT, 80):
            alpha = int(255 * (1 - y / HEIGHT) * 0.1)
            draw.line([(0, y), (WIDTH, y)], fill=(0, alpha, alpha), width=1)
        draw.text((WIDTH // 2, HEIGHT // 2), text[:60], fill=(0, 200, 200))
        img.save(str(path))
        print(f"    Created placeholder: {path}")
    except Exception:
        with open(path, "wb") as f:
            f.write(b"")


# ══════════════════════════════════════════════════════════════════════════════
#  STAGE 2: Source Stock Footage from Pexels
# ══════════════════════════════════════════════════════════════════════════════
# Stock footage search queries are derived from each scene's `visual` field in
# script.json (see `derive_stock_searches` below). This keeps them in sync with
# the bible — no more hardcoded per-EP01 queries.
def derive_stock_searches() -> list:
    """Build a [{scene, query}] list from the current script.json."""
    try:
        with open(PROJECT_DIR / "script.json", "r", encoding="utf-8") as f:
            script = json.load(f)
    except Exception:
        return []

    # Map visual keywords to Pexels-friendly queries.
    KEYWORD_QUERY = {
        "rain": "rain city night",
        "rooftop": "rooftop city night",
        "screens": "digital screen data scrolling",
        "phone": "smartphone screen close up",
        "keyboard": "keyboard typing dark",
        "alley": "dark alley night",
        "warehouse": "industrial warehouse night",
        "drone": "drone overhead city",
        "fire": "fire flames night",
        "data center": "server room data center",
        "server": "server room data center",
        "monitors": "multiple monitors dark room",
        "glitch": "static noise tv glitch",
        "handshake": "hands exchange dark",
        "gun": "silhouette gun dark",
        "running": "running alley night",
        "surveillance": "security camera feed",
        "feeds": "security camera feed",
        "decryption": "digital data scrolling",
        "code": "code terminal dark",
        "documents": "spreading documents table",
        "memory": "vhs tracking error memory",
        "eye": "extreme close-up eye",
        "terminal": "terminal command line",
    }

    searches = []
    for beat in script.get("beats", []):
        visual = (beat.get("visual") or "").lower()
        query = next(
            (q for k, q in KEYWORD_QUERY.items() if k in visual),
            visual[:60] or "cyberpunk night city",
        )
        searches.append({"query": query, "scene": beat["scene"]})
    return searches


STOCK_SEARCHES = derive_stock_searches()


def source_stock():
    """Download stock footage from Pexels for atmospheric overlays."""
    print("\n" + "=" * 60)
    print("  STAGE 2: Sourcing Stock Footage (Pexels)")
    print("=" * 60)

    if not PEXELS_KEY:
        print("  No PEXELS_API_KEY set - skipping stock footage")
        return {}

    stock_files = {}
    for item in STOCK_SEARCHES:
        scene_num = item["scene"]
        output_path = ASSETS_DIR / f"stock_{scene_num:02d}.mp4"

        print(f"\n  -> Scene {scene_num}: Searching Pexels for '{item['query']}'...")

        try:
            encoded_query = urllib.parse.quote(item['query'])
            search_url = (
                f"https://api.pexels.com/videos/search"
                f"?query={encoded_query}&per_page=1&orientation=portrait"
            )
            req = urllib.request.Request(
                search_url, headers={"Authorization": PEXELS_KEY}
            )
            with urllib.request.urlopen(req, timeout=15) as resp:
                data = json.loads(resp.read())

            if data.get("videos"):
                video = data["videos"][0]
                video_file = None
                for vf in video.get("video_files", []):
                    if vf.get("quality") == "hd" and vf.get("file_type") == "video/mp4":
                        video_file = vf
                        break
                if not video_file and video.get("video_files"):
                    video_file = video["video_files"][0]

                if video_file:
                    urllib.request.urlretrieve(video_file["link"], str(output_path))
                    print(f"    Downloaded: {output_path}")
                    stock_files[scene_num] = str(output_path)
                else:
                    print(f"    No suitable video file found")
            else:
                print(f"    No results found")

        except Exception as e:
            print(f"    Pexels error: {e}")

        time.sleep(0.5)

    print(f"\n  Downloaded {len(stock_files)} stock clips")
    return stock_files# ══════════════════════════════════════════════════════════════════════════════
#  STAGE 3: Generate TTS Narration
# ══════════════════════════════════════════════════════════════════════════════
def _resolve_openmontage_tts_engine() -> str:
    """Map the legacy env-var switches to a ``tts_engine`` value.

    - ``VOICEBOX_DISABLED=1`` → ``edge``
    - ``EDGE_TTS_DISABLED=1`` → ``voicebox``
    - ``AUTO=1`` (or unset) → ``auto`` (voicebox if /health succeeds, else edge)
    """
    edge_disabled = bool(os.environ.get("EDGE_TTS_DISABLED"))
    voicebox_disabled = bool(os.environ.get("VOICEBOX_DISABLED"))
    if edge_disabled and not voicebox_disabled:
        return "voicebox"
    if voicebox_disabled:
        return "edge"
    return "auto"  # AUTO=1 default


def generate_narration():
    """Generate TTS narration for voiceover lines.

    Delegates to ``AudioPipeline.synth_voice()`` which handles engine
    resolution (edge / voicebox / auto) and transparent fallback.
    Each scene gets its own MP3 file so ``compose_video()`` can place
    narration at the correct time offset.
    """
    import asyncio
    try:
        from audio_pipeline import AudioPipeline  # type: ignore[import-untyped]
    except ImportError:
        sys.path.insert(0, str(THIS_DIR))
        from audio_pipeline import AudioPipeline  # type: ignore[import-untyped, no-redef]

    engine = _resolve_openmontage_tts_engine()

    print("\n" + "=" * 60)
    print(f"  STAGE 3: Generating TTS Narration (engine={engine})")
    print("=" * 60)

    pipeline = AudioPipeline(
        config_base=PROJECT_BASE,
        output_base=PROJECT_DIR,
        tts_engine=engine,
        voicebox_url=os.environ.get("VOICEBOX_URL"),
        voicebox_profile=os.environ.get("VOICEBOX_PROFILE"),
        voicebox_engine=os.environ.get("VOICEBOX_ENGINE"),
        voicebox_language=os.environ.get("VOICEBOX_LANGUAGE"),
    )

    voice = "en-US-GuyNeural"
    edge_rate = "-10%"  # slightly slower for noir narration cadence
    edge_pitch = "-5Hz"  # deeper tone for cyberpunk atmosphere
    narration_files: dict[int, str] = {}

    for beat in BEATS:
        scene_num = beat["scene"]
        vo = beat.get("voiceover", "").strip()
        if not vo:
            continue

        output_path = ASSETS_DIR / f"narration_{scene_num:02d}.mp3"
        print(f"\n  -> Scene {scene_num}: Generating TTS...")
        print(f"    Text: \"{vo}\"")

        try:
            # Feed one line at a time so we get per-scene files for
            # the adelay-based mixing in compose_video().
            asyncio.run(pipeline.synth_voice(
                [vo], output_path, voice=voice,
                rate=edge_rate, pitch=edge_pitch,
            ))
            narration_files[scene_num] = str(output_path)
            print(f"    Saved: {output_path}")
        except Exception as e:
            print(f"    TTS error for Scene {scene_num}: {e}")

    print(f"\n  Generated {len(narration_files)} narration clips")

    # ── Generate ambient audio layers ───────────────────────────────
    # Use AudioPipeline's real ambient generators to create a pre-mixed
    # ambient-only base track. This replaces the silent audio placeholder
    # in compose_video() with real cyberpunk atmosphere.
    ambient_base_path = ASSETS_DIR / "ambient_base.mp3"
    try:
        ambient_layers = pipeline.generate_ambient_layers(BEATS)
        if ambient_layers:
            pipeline.mix_audio_layers(ambient_layers, ambient_base_path)
            print(f"  Ambient base track: {ambient_base_path}")
        else:
            ambient_base_path = None
            print("  No ambient layers requested by scenes — skipping")
    except Exception as exc:
        print(f"  Ambient generation failed ({exc}); using silence fallback")
        ambient_base_path = None

    return narration_files, ambient_base_path


# ══════════════════════════════════════════════════════════════════════════════
#  STAGE 4: Compose Final Video
# ══════════════════════════════════════════════════════════════════════════════
def compose_video(images, stock_files, narration_files, ambient_base_path: Path | None = None):
    """Compose all assets into a 45-second vertical video using ffmpeg."""
    print("\n" + "=" * 60)
    print("  STAGE 4: Composing Final Video (ffmpeg)")
    print("=" * 60)

    scene_durations = {}
    for beat in BEATS:
        scene_num = beat["scene"]
        time_range = beat["time"].split("-")
        start = float(time_range[0])
        end = float(time_range[1])
        scene_durations[scene_num] = end - start

    scene_clips = []
    concat_list = ASSETS_DIR / "concat.txt"

    for beat in BEATS:
        scene_num = beat["scene"]
        duration = scene_durations[scene_num]
        image_path = ASSETS_DIR / f"scene_{scene_num:02d}.png"
        scene_clip = ASSETS_DIR / f"clip_{scene_num:02d}.mp4"
        stock_clip = stock_files.get(scene_num)

        if not image_path.exists():
            print(f"  Scene {scene_num}: Image not found, skipping")
            continue

        print(f"\n  -> Scene {scene_num}: Creating clip ({duration}s)...")

        frames = int(duration * FPS)
        stock_input = []
        filter_str = ""

        if stock_clip and Path(stock_clip).exists():
            # Ken Burns on keyframe + stock overlay
            filter_str = (
                f"[0:v]scale={WIDTH}:{HEIGHT},setsar=1,"
                f"zoompan=z='min(zoom+0.0005,1.12)':d={frames}"
                f":x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)'"
                f":s={WIDTH}x{HEIGHT}:fps={FPS}[base];"
                f"[1:v]scale={WIDTH}:{HEIGHT},setsar=1,"
                f"format=yuva420p,colorchannelmixer=aa=0.2[stock];"
                f"[base][stock]overlay=0:0:shortest=1"
            )
            stock_input = ["-loop", "1", "-t", str(duration), "-i", str(stock_clip)]
        else:
            filter_str = (
                f"[0:v]scale={WIDTH}:{HEIGHT},setsar=1,"
                f"zoompan=z='min(zoom+0.0005,1.12)':d={frames}"
                f":x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)'"
                f":s={WIDTH}x{HEIGHT}:fps={FPS}"
            )

        # Scene-specific effects
        if scene_num == 1:
            filter_str += ",fade=t=in:st=0:d=1"
        elif scene_num == 6:
            filter_str += ",fade=t=in:st=0:d=0.5,fade=t=out:st=2:d=1"
        elif scene_num == 4:
            filter_str += ",eq=brightness=0.05:contrast=1.2"

        cmd = (
            ["ffmpeg", "-y",
             "-loop", "1", "-t", str(duration), "-i", str(image_path)]
            + stock_input
            + ["-filter_complex", filter_str,
               "-c:v", "libx264", "-pix_fmt", "yuv420p",
               "-t", str(duration), "-r", str(FPS),
               str(scene_clip)]
        )

        result = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
        if result.returncode == 0:
            print(f"    Created clip: {scene_clip}")
            scene_clips.append(scene_clip)
        else:
            print(f"    ffmpeg error: {result.stderr[-300:]}")

    if not scene_clips:
        print("\n  No clips generated - cannot compose")
        return None

    # Concatenate
    print("\n  -> Concatenating scene clips...")
    with open(concat_list, "w") as f:
        for clip in scene_clips:
            f.write(f"file '{clip}'\n")

    concat_output = ASSETS_DIR / "concat_video.mp4"
    cmd = [
        "ffmpeg", "-y", "-f", "concat", "-safe", "0",
        "-i", str(concat_list),
        "-c:v", "libx264", "-pix_fmt", "yuv420p",
        "-r", str(FPS),
        str(concat_output),
    ]
    result = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
    if result.returncode != 0:
        print(f"  Concat error: {result.stderr[-300:]}")
        return None
    print(f"  Concatenated: {concat_output}")

    # Mix narration audio
    final_output = RENDERS_DIR / "grey_ghost_ep001.mp4"

    if narration_files:
        print("\n  -> Mixing narration audio...")

        # Use the real ambient base track if available, otherwise fall back
        # to a silent placeholder so the amix graph always has input [1].
        if ambient_base_path and Path(ambient_base_path).exists():
            base_audio = str(ambient_base_path)
            print(f"    Ambient base: {base_audio}")
        else:
            base_audio = str(ASSETS_DIR / "silent.aac")
            cmd = [
                "ffmpeg", "-y",
                "-f", "lavfi", "-i", "anullsrc=r=44100:cl=stereo",
                "-t", str(DURATION),
                "-c:a", "aac",
                base_audio,
            ]
            r = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
            if r.returncode != 0:
                print(f"  Silent audio gen failed: {r.stderr[-200:]}")
                shutil.copy(concat_output, final_output)
                print(f"\n  Final video: {final_output}")
                return final_output

        # Input ordering: [0]=video, [1]=base_audio, [2+]=narration
        # The filter graph operates only on audio inputs [1:]
        audio_inputs = ["-i", base_audio]
        filter_parts = []
        mix_inputs = "[1:a]"
        input_idx = 2

        for beat in BEATS:
            scene_num = beat["scene"]
            if scene_num in narration_files:
                time_range = beat["time"].split("-")
                offset = float(time_range[0])
                audio_inputs += ["-i", str(narration_files[scene_num])]
                delay_ms = int(offset * 1000)
                filter_parts.append(
                    f"[{input_idx}:a]adelay={delay_ms}|{delay_ms},"
                    f"aresample=44100[a{input_idx}]"
                )
                mix_inputs += f"[a{input_idx}]"
                input_idx += 1

        if filter_parts:
            n_mix = input_idx - 1  # count of audio inputs (1 silent + N narration)
            audio_filter = (
                ";".join(filter_parts)
                + f";{mix_inputs}amix=inputs={n_mix}:duration=first:"
                  f"dropout_transition=0[out]"
            )
            cmd = (
                ["ffmpeg", "-y", "-i", str(concat_output)]
                + audio_inputs
                + ["-filter_complex", audio_filter,
                   "-map", "0:v", "-map", "[out]",
                   "-c:v", "copy", "-c:a", "aac",
                   "-b:a", "192k",
                   str(final_output)]
            )
            result = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
            if result.returncode != 0:
                print(f"  Audio mix failed: {result.stderr[-200:]}")
                print("  Falling back to video-only output")
                shutil.copy(concat_output, final_output)
        else:
            shutil.copy(concat_output, final_output)
    else:
        shutil.copy(concat_output, final_output)

    print(f"\n  Final video: {final_output}")
    return final_output


# ══════════════════════════════════════════════════════════════════════════════
#  STAGE 5: Validate Output
# ══════════════════════════════════════════════════════════════════════════════
def validate_output(video_path):
    """Validate the final video using ffprobe."""
    print("\n" + "=" * 60)
    print("  STAGE 5: Validating Output")
    print("=" * 60)

    if not video_path or not Path(video_path).exists():
        print("  No video file to validate")
        return False

    try:
        cmd = [
            "ffprobe", "-v", "quiet",
            "-print_format", "json",
            "-show_format", "-show_streams",
            str(video_path),
        ]
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=15)
        info = json.loads(result.stdout)

        fmt = info.get("format", {})
        duration = float(fmt.get("duration", 0))
        size_mb = int(fmt.get("size", 0)) / (1024 * 1024)

        video_stream = None
        audio_stream = None
        for s in info.get("streams", []):
            if s["codec_type"] == "video":
                video_stream = s
            elif s["codec_type"] == "audio":
                audio_stream = s

        print(f"\n  Validation Report:")
        print(f"  Duration:     {duration:.1f}s (target: {DURATION}s)")
        print(f"  File size:    {size_mb:.1f} MB")

        if video_stream:
            w = int(video_stream.get("width", 0))
            h = int(video_stream.get("height", 0))
            fps_str = video_stream.get("r_frame_rate", "0/1")
            print(f"  Resolution:   {w}x{h} (target: {WIDTH}x{HEIGHT})")
            print(f"  Frame rate:   {fps_str}")
            print(f"  Video codec:  {video_stream.get('codec_name', 'unknown')}")

        if audio_stream:
            print(f"  Audio codec:  {audio_stream.get('codec_name', 'none')}")
            print(f"  Sample rate:  {audio_stream.get('sample_rate', 'none')} Hz")
            print(f"  Channels:     {audio_stream.get('channels', 0)}")
        else:
            print(f"  Audio:        None (video-only)")

        issues = []
        if abs(duration - DURATION) > DURATION * 0.15:
            issues.append(
                f"Duration drift: {duration:.1f}s vs {DURATION}s target"
            )
        if video_stream:
            if int(video_stream.get("width", 0)) != WIDTH:
                issues.append(
                    f"Width mismatch: {video_stream.get('width')} vs {WIDTH}"
                )
            if int(video_stream.get("height", 0)) != HEIGHT:
                issues.append(
                    f"Height mismatch: {video_stream.get('height')} vs {HEIGHT}"
                )

        print(f"\n  {'PASSED' if not issues else 'WARNINGS'}")
        for issue in issues:
            print(f"    - {issue}")

        return len(issues) == 0

    except Exception as e:
        print(f"  Validation error: {e}")
        return False


# ══════════════════════════════════════════════════════════════════════════════
#  MAIN
# ══════════════════════════════════════════════════════════════════════════════
def main():
    print("=" * 60)
    print("  OpenMontage Pipeline - GREY//GHOST EP001: Ghost Protocol")
    print("  Mode: image_animation (FAL + Pexels + edge-tts + ffmpeg)")
    print("=" * 60)

    start_time = time.time()

    images = generate_keyframes()
    stock_files = source_stock()
    narration_files, ambient_base_path = generate_narration()
    video_path = compose_video(images, stock_files, narration_files, ambient_base_path)
    valid = validate_output(video_path)

    elapsed = time.time() - start_time
    print(f"\n{'=' * 60}")
    print(f"  Pipeline complete in {elapsed:.1f}s")
    if video_path and Path(video_path).exists():
        size_mb = Path(video_path).stat().st_size / (1024 * 1024)
        print(f"  Output: {video_path} ({size_mb:.1f} MB)")
        print(f"  Status: {'SUCCESS' if valid else 'COMPLETED WITH WARNINGS'}")
    else:
        print(f"  Status: FAILED")
    print(f"{'=' * 60}")

    return video_path


if __name__ == "__main__":
    main()
