#!/usr/bin/env python3
"""
Ambient Audio Generator — GREY//GHOST EP001
============================================
Generates synthesized ambient audio layers using ffmpeg lavfi filters
and mixes them with narration at the levels defined in script.json.

Layers:
  - ambience: filtered brown noise for rain/wind
  - tech: CRT hum (60Hz + harmonics), keyboard clicks (burst noise)
  - music: low synth drone (sine waves)
  - fx: heartbeat (pulsed sine), static (white noise bursts)

Output: final video with full audio mix
"""

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

# ── Paths ────────────────────────────────────────────────────────────────────
THIS_DIR = Path(__file__).resolve().parent
PROJECT_BASE = THIS_DIR.parent
PROJECT_DIR = PROJECT_BASE / "episodes" / "EP001"
ASSETS_DIR = PROJECT_DIR / "assets"
RENDERS_DIR = PROJECT_BASE / "exports" / "EP001"
TEMP_DIR = ASSETS_DIR  # reuse assets for temp files
VIDEO_IN = RENDERS_DIR / "grey_ghost_ep001.mp4"
VIDEO_OUT = RENDERS_DIR / "grey_ghost_ep001_full_audio.mp4"

# ── Load script ──────────────────────────────────────────────────────────────
SCRIPT_PATH = PROJECT_DIR / "script.json"
with open(SCRIPT_PATH) as f:
    script = json.load(f)

BEATS = script["beats"]
DURATION = script["duration"]
MIXING = script["audio_layers"]["mixing"]


def db_to_linear(db):
    """Convert decibels to linear gain."""
    return 10 ** (db / 20)


# ══════════════════════════════════════════════════════════════════════════════
#  LAYER GENERATORS — each returns a stereo WAV at 44100Hz
# ══════════════════════════════════════════════════════════════════════════════

def generate_rain_ambience(output_path, duration):
    """
    Rain ambience: filtered brown noise with low-pass at 800Hz
    simulates steady rain with distant rumble.
    """
    cmd = [
        "ffmpeg", "-y",
        "-f", "lavfi", "-i",
        f"anoisesrc=d={duration}:c=pink:r=44100:a=0.03",
        "-af", (
            "lowpass=f=800,"
            "highpass=f=100,"
            "volume=0.4"
        ),
        "-ar", "44100", "-ac", "2",
        str(output_path)
    ]
    subprocess.run(cmd, capture_output=True, text=True, timeout=30)
    return output_path


def generate_heavy_rain(output_path, duration):
    """Heavy rain: louder pink noise with wider frequency band."""
    cmd = [
        "ffmpeg", "-y",
        "-f", "lavfi", "-i",
        f"anoisesrc=d={duration}:c=pink:r=44100:a=0.06",
        "-af", (
            "lowpass=f=1200,"
            "highpass=f=80,"
            "volume=0.55"
        ),
        "-ar", "44100", "-ac", "2",
        str(output_path)
    ]
    subprocess.run(cmd, capture_output=True, text=True, timeout=30)
    return output_path


def generate_wind(output_path, duration):
    """Wind: slowly modulated brown noise."""
    cmd = [
        "ffmpeg", "-y",
        "-f", "lavfi", "-i",
        f"anoisesrc=d={duration}:c=brown:r=44100:a=0.04",
        "-af", (
            "lowpass=f=400,"
            "tremolo=f=0.3:d=0.6,"
            "volume=0.35"
        ),
        "-ar", "44100", "-ac", "2",
        str(output_path)
    ]
    subprocess.run(cmd, capture_output=True, text=True, timeout=30)
    return output_path


def generate_crt_hum(output_path, duration):
    """
    CRT hum: 60Hz fundamental + 120Hz harmonic + subtle 180Hz
    with very low amplitude for background presence.
    """
    cmd = [
        "ffmpeg", "-y",
        "-f", "lavfi", "-i",
        f"sine=f=60:d={duration}:r=44100",
        "-f", "lavfi", "-i",
        f"sine=f=120:d={duration}:r=44100",
        "-f", "lavfi", "-i",
        f"sine=f=180:d={duration}:r=44100",
        "-filter_complex", (
            "[0:a]volume=0.015[a1];"
            "[1:a]volume=0.008[a2];"
            "[2:a]volume=0.003[a3];"
            "[a1][a2][a3]amix=inputs=3:duration=first:dropout_transition=0,"
            "pan=stereo|c0=c0|c1=c0"
        ),
        "-ar", "44100", "-ac", "2",
        str(output_path)
    ]
    subprocess.run(cmd, capture_output=True, text=True, timeout=30)
    return output_path


def generate_synth_drone(output_path, duration):
    """
    Low synth drone: layered sine waves at very low frequencies
    (40Hz, 55Hz, 80Hz) with slow tremolo for breathing effect.
    """
    cmd = [
        "ffmpeg", "-y",
        "-f", "lavfi", "-i",
        f"sine=f=40:d={duration}:r=44100",
        "-f", "lavfi", "-i",
        f"sine=f=55:d={duration}:r=44100",
        "-f", "lavfi", "-i",
        f"sine=f=80:d={duration}:r=44100",
        "-filter_complex", (
            "[0:a]volume=0.06,tremolo=f=0.15:d=0.4[a1];"
            "[1:a]volume=0.04,tremolo=f=0.2:d=0.3[a2];"
            "[2:a]volume=0.025,tremolo=f=0.1:d=0.5[a3];"
            "[a1][a2][a3]amix=inputs=3:duration=first:dropout_transition=0,"
            "pan=stereo|c0=c0|c1=c0"
        ),
        "-ar", "44100", "-ac", "2",
        str(output_path)
    ]
    subprocess.run(cmd, capture_output=True, text=True, timeout=30)
    return output_path


def generate_static(output_path, duration):
    """Static/white noise for radio interference effects."""
    cmd = [
        "ffmpeg", "-y",
        "-f", "lavfi", "-i",
        f"anoisesrc=d={duration}:c=white:r=44100:a=0.02",
        "-af", (
            "highpass=f=2000,"
            "lowpass=f=8000,"
            "tremolo=f=8:d=0.9,"
            "volume=0.25"
        ),
        "-ar", "44100", "-ac", "2",
        str(output_path)
    ]
    subprocess.run(cmd, capture_output=True, text=True, timeout=30)
    return output_path


def generate_heartbeat(output_path, duration):
    """
    Heartbeat: pulsed 45Hz sine wave with attack/decay envelope.
    Two quick pulses followed by a pause (~72 BPM).
    """
    # Generate a longer heartbeat pattern and trim
    cmd = [
        "ffmpeg", "-y",
        "-f", "lavfi", "-i",
        f"sine=f=45:d={duration + 2}:r=44100",
        "-af", (
            "tremolo=f=1.2:d=0.95,"
            "lowpass=f=100,"
            "volume=0.15"
        ),
        "-ar", "44100", "-ac", "2",
        "-t", str(duration),
        str(output_path)
    ]
    subprocess.run(cmd, capture_output=True, text=True, timeout=30)
    return output_path


def generate_deep_bass_impact(output_path, duration):
    """Deep bass impact: decaying 30Hz sine for dramatic moments."""
    cmd = [
        "ffmpeg", "-y",
        "-f", "lavfi", "-i",
        f"sine=f=30:d={duration}:r=44100",
        "-af", (
            "afade=t=in:st=0:d=0.05,"
            "afade=t=out:st=0.3:d=1.5,"
            "volume=0.2"
        ),
        "-ar", "44100", "-ac", "2",
        str(output_path)
    ]
    subprocess.run(cmd, capture_output=True, text=True, timeout=30)
    return output_path


def generate_low_drone(output_path, duration):
    """Low frequency drone for finale: 35Hz sine with fade."""
    cmd = [
        "ffmpeg", "-y",
        "-f", "lavfi", "-i",
        f"sine=f=35:d={duration}:r=44100",
        "-af", (
            "tremolo=f=0.5:d=0.7,"
            "lowpass=f=80,"
            "volume=0.12"
        ),
        "-ar", "44100", "-ac", "2",
        str(output_path)
    ]
    subprocess.run(cmd, capture_output=True, text=True, timeout=30)
    return output_path


# ══════════════════════════════════════════════════════════════════════════════
#  SCENE-LEVEL MIXING
# ══════════════════════════════════════════════════════════════════════════════

# Scene sound mappings: which layers to mix per scene.
# Derived from the current script.json + scenes_data.json `ambient_layers`
# (the brief says "ambient_layers replaces the hardcoded SCENE_LAYERS dict").
# Missing layers become None; the mixer silently skips them.
def _derive_scene_layers() -> dict:
    try:
        with open(SCRIPT_PATH, "r", encoding="utf-8") as f:
            script = json.load(f)
    except Exception:
        return {}

    # Load ambient_layers per scene from scenes_data.json once (the adapter
    # puts them there; script.json only carries the derived audio_layers
    # structure that the scene_generator produces).
    ambient_by_scene: dict = {}
    try:
        with open(PROJECT_DIR / "scenes_data.json", "r", encoding="utf-8") as f:
            for s in json.load(f):
                ambient_by_scene[s["scene_number"]] = s.get("ambient_layers", {})
    except Exception:
        pass

    layers = {}
    for beat in script.get("beats", []):
        ambient = ambient_by_scene.get(beat["scene"], {}) or {}
        layers[beat["scene"]] = {
            "ambience": ambient.get("ambience"),
            "tech": ambient.get("tech"),
            "music": ambient.get("music"),
            "fx": ambient.get("fx"),
        }
    return layers


SCENE_LAYERS = _derive_scene_layers()


def generate_all_layers():
    """Pre-generate all unique ambient layers."""
    print("\n  Generating ambient audio layers...")
    layers = {}

    layers["rain"] = generate_rain_ambience(TEMP_DIR / "layer_rain.wav", DURATION)
    layers["heavy_rain"] = generate_heavy_rain(TEMP_DIR / "layer_heavy_rain.wav", DURATION)
    layers["wind"] = generate_wind(TEMP_DIR / "layer_wind.wav", DURATION)
    layers["crt_hum"] = generate_crt_hum(TEMP_DIR / "layer_crt_hum.wav", DURATION)
    layers["synth_drone"] = generate_synth_drone(TEMP_DIR / "layer_synth_drone.wav", DURATION)
    layers["static"] = generate_static(TEMP_DIR / "layer_static.wav", DURATION)
    layers["heartbeat"] = generate_heartbeat(TEMP_DIR / "layer_heartbeat.wav", DURATION)
    layers["low_drone"] = generate_low_drone(TEMP_DIR / "layer_low_drone.wav", DURATION)

    generated = {k: v for k, v in layers.items() if v and v.exists()}
    print(f"  Generated {len(generated)} ambient layers")
    return generated


def mix_ambient_with_narration(layers):
    """
    Mix all ambient layers with narration into a single audio track.
    
    Uses ffmpeg amix to combine:
    - narration at -3dB (primary)
    - ambience at -12dB 
    - tech at -15dB
    - music at -18dB
    - fx at -6dB
    
    All layers are trimmed to DURATION and mixed.
    """
    print("\n  Mixing ambient + narration audio...")

    # Collect all active inputs for the mix
    # We'll mix everything at once using amix
    inputs = []
    filter_parts = []
    input_idx = 0
    mix_labels = []

    # Check for narration file
    narration_files = {}
    for beat in BEATS:
        scene_num = beat["scene"]
        narration_path = ASSETS_DIR / f"narration_{scene_num:02d}.mp3"
        if narration_path.exists():
            narration_files[scene_num] = narration_path

    # Build a single mixed ambient track first, then combine with narration
    # This is cleaner than trying to mix 20+ streams

    # Step 1: Create per-scene ambient tracks
    scene_ambient_files = []
    for beat in BEATS:
        scene_num = beat["scene"]
        time_range = beat["time"].split("-")
        start = float(time_range[0])
        end = float(time_range[1])
        scene_dur = end - start

        scene_mapping = SCENE_LAYERS.get(scene_num, {})
        scene_inputs = []
        scene_filter_parts = []
        scene_mix_labels = []
        scene_input_idx = 0

        for layer_type, layer_name in scene_mapping.items():
            if layer_name and layer_name in layers:
                scene_inputs.extend([
                    "-i", str(layers[layer_name])
                ])
                level_db = MIXING.get(f"{layer_type}_level", -15)
                gain = db_to_linear(level_db)
                # Trim to scene duration and apply gain
                scene_filter_parts.append(
                    f"[{scene_input_idx}:a]atrim=0:{scene_dur},"
                    f"asetpts=PTS-STARTPTS,"
                    f"volume={gain:.4f}"
                    f"[s{scene_input_idx}]"
                )
                scene_mix_labels.append(f"[s{scene_input_idx}]")
                scene_input_idx += 1

        if not scene_mix_labels:
            # No ambient layers for this scene — create silence
            scene_ambient_path = TEMP_DIR / f"ambient_scene_{scene_num:02d}.wav"
            cmd = [
                "ffmpeg", "-y", "-f", "lavfi", "-i",
                f"anullsrc=r=44100:cl=stereo",
                "-t", str(scene_dur),
                "-ar", "44100", "-ac", "2",
                str(scene_ambient_path)
            ]
            subprocess.run(cmd, capture_output=True, text=True, timeout=15)
            scene_ambient_files.append(scene_ambient_path)
            continue

        scene_ambient_path = TEMP_DIR / f"ambient_scene_{scene_num:02d}.wav"
        n = len(scene_mix_labels)
        filter_str = (
            ";".join(scene_filter_parts)
            + f";{''.join(scene_mix_labels)}amix=inputs={n}:"
              f"duration=first:dropout_transition=0,"
              f"aresample=44100[out]"
        )

        cmd = (
            ["ffmpeg", "-y"] + scene_inputs
            + ["-filter_complex", filter_str,
               "-map", "[out]",
               "-ar", "44100", "-ac", "2",
               "-t", str(scene_dur),
               str(scene_ambient_path)]
        )
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
        if result.returncode == 0:
            scene_ambient_files.append(scene_ambient_path)
            print(f"    Scene {scene_num}: ambient mixed ({scene_dur}s)")
        else:
            # Fallback: silence
            cmd = [
                "ffmpeg", "-y", "-f", "lavfi", "-i",
                f"anullsrc=r=44100:cl=stereo",
                "-t", str(scene_dur),
                "-ar", "44100", "-ac", "2",
                str(scene_ambient_path)
            ]
            subprocess.run(cmd, capture_output=True, text=True, timeout=15)
            scene_ambient_files.append(scene_ambient_path)
            print(f"    Scene {scene_num}: fallback to silence")

    # Step 2: Concatenate all scene ambient tracks
    ambient_concat = TEMP_DIR / "ambient_concat.txt"
    with open(ambient_concat, "w") as f:
        for af in scene_ambient_files:
            f.write(f"file '{af}'\n")

    ambient_full = TEMP_DIR / "ambient_full.wav"
    cmd = [
        "ffmpeg", "-y", "-f", "concat", "-safe", "0",
        "-i", str(ambient_concat),
        "-c", "copy",
        str(ambient_full)
    ]
    result = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
    if result.returncode != 0:
        print(f"  Ambient concat failed: {result.stderr[-200:]}")
        return None
    print(f"  Concatenated ambient: {ambient_full}")

    # Step 3: Mix narration + ambient
    # Build narration track with proper timing
    narration_track = TEMP_DIR / "narration_timed.wav"

    if narration_files:
        # Create silent base
        silent = TEMP_DIR / "silent_44k.wav"
        cmd = [
            "ffmpeg", "-y", "-f", "lavfi", "-i",
            "anullsrc=r=44100:cl=stereo",
            "-t", str(DURATION),
            str(silent)
        ]
        subprocess.run(cmd, capture_output=True, text=True, timeout=15)

        # Build filter for delayed narration clips
        narr_inputs = ["-i", str(silent)]
        narr_filter_parts = []
        narr_mix = "[0:a]"
        nidx = 1

        for beat in BEATS:
            scene_num = beat["scene"]
            if scene_num in narration_files:
                time_range = beat["time"].split("-")
                offset = float(time_range[0])
                delay_ms = int(offset * 1000)
                narr_inputs.extend(["-i", str(narration_files[scene_num])])
                narr_filter_parts.append(
                    f"[{nidx}:a]adelay={delay_ms}|{delay_ms},"
                    f"aresample=44100[n{nidx}]"
                )
                narr_mix += f"[n{nidx}]"
                nidx += 1

        if narr_filter_parts:
            narr_gain = db_to_linear(MIXING["narration_level"])
            filter_str = (
                ";".join(narr_filter_parts)
                + f";{narr_mix}amix=inputs={nidx}:duration=first:"
                  f"dropout_transition=0,volume={narr_gain:.4f}[out]"
            )
            cmd = (
                ["ffmpeg", "-y"] + narr_inputs
                + ["-filter_complex", filter_str,
                   "-map", "[out]",
                   "-ar", "44100", "-ac", "2",
                   "-t", str(DURATION),
                   str(narration_track)]
            )
            result = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
            if result.returncode != 0:
                print(f"  Narration mix failed: {result.stderr[-200:]}")
                # Fallback: use ambient only
                shutil.copy(ambient_full, narration_track)
        else:
            # No narration — use silence
            shutil.copy(silent, narration_track)
    else:
        # No narration files — use silent track
        cmd = [
            "ffmpeg", "-y", "-f", "lavfi", "-i",
            "anullsrc=r=44100:cl=stereo",
            "-t", str(DURATION),
            str(narration_track)
        ]
        subprocess.run(cmd, capture_output=True, text=True, timeout=15)

    # Step 4: Final mix — narration + ambient
    final_audio = TEMP_DIR / "final_audio.wav"
    cmd = [
        "ffmpeg", "-y",
        "-i", str(narration_track),
        "-i", str(ambient_full),
        "-filter_complex", (
            "[0:a]volume=1.0[narr];"
            "[1:a]volume=1.0[amb];"
            "[narr][amb]amix=inputs=2:duration=first:"
            "dropout_transition=0[out]"
        ),
        "-map", "[out]",
        "-ar", "44100", "-ac", "2",
        "-t", str(DURATION),
        str(final_audio)
    ]
    result = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
    if result.returncode != 0:
        print(f"  Final audio mix failed: {result.stderr[-200:]}")
        return None

    print(f"  Final mixed audio: {final_audio}")
    return final_audio


def mux_audio_with_video(audio_path):
    """Replace the audio track in the video with the mixed audio."""
    print("\n  Muxing audio with video...")

    if not VIDEO_IN.exists():
        print(f"  Error: Input video not found: {VIDEO_IN}")
        return None

    cmd = [
        "ffmpeg", "-y",
        "-i", str(VIDEO_IN),
        "-i", str(audio_path),
        "-c:v", "copy",
        "-c:a", "aac", "-b:a", "192k",
        "-map", "0:v:0", "-map", "1:a:0",
        "-shortest",
        str(VIDEO_OUT)
    ]
    result = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
    if result.returncode != 0:
        print(f"  Mux failed: {result.stderr[-300:]}")
        return None

    print(f"  Final video: {VIDEO_OUT}")
    return VIDEO_OUT


def validate(video_path):
    """Validate the output video."""
    print("\n  Validating output...")
    cmd = [
        "ffprobe", "-v", "quiet",
        "-print_format", "json",
        "-show_streams", "-show_format",
        str(video_path)
    ]
    result = subprocess.run(cmd, capture_output=True, text=True, timeout=15)
    info = json.loads(result.stdout)

    fmt = info.get("format", {})
    duration = float(fmt.get("duration", 0))
    size_mb = int(fmt.get("size", 0)) / (1024 * 1024)

    has_video = False
    has_audio = False
    for s in info.get("streams", []):
        if s["codec_type"] == "video":
            has_video = True
            print(f"  Video: {s.get('width')}x{s.get('height')} {s.get('codec_name')}")
        elif s["codec_type"] == "audio":
            has_audio = True
            print(f"  Audio: {s.get('codec_name')} {s.get('sample_rate')}Hz "
                  f"{s.get('channels')}ch")

    print(f"  Duration: {duration:.1f}s")
    print(f"  Size: {size_mb:.1f} MB")
    print(f"  Status: {'PASS' if has_video and has_audio else 'FAIL'}")
    return has_video and has_audio


def main():
    print("=" * 60)
    print("  Ambient Audio Generator — GREY//GHOST EP001")
    print("  Layers: rain, wind, CRT hum, synth drone, heartbeat,")
    print("          static, deep bass, low drone")
    print("=" * 60)

    # Generate all ambient layers
    layers = generate_all_layers()

    # Mix ambient + narration
    audio_path = mix_ambient_with_narration(layers)
    if not audio_path:
        print("\n  Failed to generate audio mix")
        return

    # Mux with video
    video_path = mux_audio_with_video(audio_path)
    if not video_path:
        print("\n  Failed to mux audio with video")
        return

    # Validate
    validate(video_path)

    print(f"\n{'=' * 60}")
    print(f"  Done! Output: {video_path}")
    print(f"{'=' * 60}")


if __name__ == "__main__":
    main()
