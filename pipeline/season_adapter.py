#!/usr/bin/env python3
"""
Season Adapter — anime-shorts-pipeline
======================================
Bridges `episode_prompts.json` (canonical season bible) and the per-episode
artifact schema that the existing orchestrator/scene_generator/prompt_builder
expect (script.json with `beats[]`, scenes_data.json, enhanced_prompts.json,
etc.).

Usage:
    # Build ALL episodes
    python pipeline/season_adapter.py --all

    # Build a single episode
    python pipeline/season_adapter.py --episode 1

    # Validate only (no writes)
    python pipeline/season_adapter.py --validate

The adapter is idempotent: re-running overwrites per-episode files derived
from the current bible contents. Image and audio binaries are NOT generated —
only their manifest placeholders.

The bible is the source of truth. Per-episode files are derived and can be
regenerated any time the bible changes.
"""

from __future__ import annotations

import argparse
import json
import random
import re
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

# Deterministic sampling for reproducible enhanced_prompts output across adapter runs.
_ADAPTER_RNG = random.Random(42)


# ── Paths ────────────────────────────────────────────────────────────────────
PROJECT_BASE = Path(__file__).resolve().parent.parent
BIBLE_PATH = PROJECT_BASE / "episode_prompts.json"
EPISODES_BASE = PROJECT_BASE / "episodes"
CONFIG_BASE = PROJECT_BASE / "config"


# ── Helpers ──────────────────────────────────────────────────────────────────

def _load_json(path: Path) -> Dict[str, Any]:
    if not path.exists():
        raise FileNotFoundError(f"Required file not found: {path}")
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def _dump_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)
    print(f"  wrote {path.relative_to(PROJECT_BASE)}")


def _write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)
    print(f"  wrote {path.relative_to(PROJECT_BASE)}")


def _parse_duration(time_range: str) -> float:
    try:
        start, end = time_range.split("-")
        return float(end) - float(start)
    except (ValueError, AttributeError):
        return 4.0


def _emotion_color_grade(emotion: str) -> Dict[str, float]:
    """Match the scene_generator's emotion-based color grading."""
    base = {
        "shadow_lift": 0.1,
        "black_crush": 0.85,
        "cyan_midtone_saturation": 1.3,
        "amber_highlight_intensity": 1.2,
        "magenta_bloom_strength": 0.8,
        "film_grain_intensity": 0.15,
        "chromatic_aberration": 0.3,
        "bloom_threshold": 0.7,
        "bloom_intensity": 0.5,
        "scanline_strength": 0.2,
    }
    modifiers = {
        "curiosity": {"cyan_midtone_saturation": 1.4, "bloom_intensity": 0.6},
        "suspense": {"magenta_bloom_strength": 1.0, "shadow_crush": 0.9},
        "danger": {"emergency_red": 0.3, "chromatic_aberration": 0.4},
        "shock": {"rgb_split": 0.5, "film_grain_intensity": 0.2},
        "question": {"cyan_midtone_saturation": 1.2, "bloom_threshold": 0.8},
        "horror": {"shadow_crush": 0.95, "chromatic_aberration": 0.5, "film_grain_intensity": 0.25},
        "tension": {"magenta_bloom_strength": 0.9, "chromatic_aberration": 0.35},
        "dread": {"chromatic_aberration": 0.45, "shadow_crush": 0.9},
        "devastation": {"cyan_midtone_saturation": 1.1, "magenta_bloom_strength": 0.5},
        "betrayal": {"emergency_red": 0.4, "chromatic_aberration": 0.4},
        "panic": {"chromatic_aberration": 0.5, "film_grain_intensity": 0.2},
        "stillness": {"shadow_crush": 0.9, "bloom_intensity": 0.3},
        "frozen grief": {"shadow_crush": 0.95, "magenta_bloom_strength": 0.4},
        "paranoia": {"chromatic_aberration": 0.4, "scanline_strength": 0.3},
        "unease": {"magenta_bloom_strength": 0.7, "film_grain_intensity": 0.18},
        "cold dread": {"cyan_midtone_saturation": 1.4, "bloom_intensity": 0.4},
        "trembling anticipation": {"chromatic_aberration": 0.35},
        "anticipation": {"magenta_bloom_strength": 0.9},
        "decision": {"shadow_crush": 0.9, "cyan_midtone_saturation": 1.1},
        "hope": {"amber_highlight_intensity": 1.4, "cyan_midtone_saturation": 1.0},
        "memory fracture": {"chromatic_aberration": 0.6, "film_grain_intensity": 0.3},
        "flight": {"chromatic_aberration": 0.5, "film_grain_intensity": 0.2},
        "love and dread": {"amber_highlight_intensity": 1.4, "cyan_midtone_saturation": 1.1},
        "focus": {"cyan_midtone_saturation": 1.3, "bloom_intensity": 0.5},
        "unresolved": {"shadow_crush": 0.95, "bloom_intensity": 0.3},
        "devastating hope": {"amber_highlight_intensity": 1.5, "cyan_midtone_saturation": 1.0},
        "dawning horror": {"chromatic_aberration": 0.45, "shadow_crush": 0.9},
        "clinical dread": {"bloom_intensity": 0.3, "magenta_bloom_strength": 0.3},
        "ground disappears": {"shadow_crush": 0.95},
    }
    if emotion in modifiers:
        base.update(modifiers[emotion])
    return base


def _transition_object(transition: str) -> Dict[str, Any]:
    """Map a freeform transition string to the scene_generator's dict shape."""
    if "→" in transition:
        return {
            "type": "complex",
            "sequence": [t.strip() for t in transition.split("→")],
            "duration": 0.5,
        }
    key = (transition or "hard_cut").lower().strip()
    if key in {"hard_cut", "hard cut", "cut"}:
        return {"type": "hard_cut", "duration": 0.0}
    return {"type": key.replace(" ", "_"), "duration": 0.6}


# ── Derivation functions ────────────────────────────────────────────────────

def derive_script(episode: Dict[str, Any], season_meta: Dict[str, Any]) -> Dict[str, Any]:
    """Produce episodes/EP00X/script.json shape (with beats[])."""
    beats: List[Dict[str, Any]] = []
    for s in episode["scenes"]:
        beats.append({
            "scene": s["scene"],
            "time": s["time"],
            "camera": s.get("camera", ""),
            "emotion": s.get("emotion", "neutral"),
            "dialogue": s.get("dialogue", ""),
            "voiceover": s.get("voiceover", ""),
            "visual": s.get("visual", ""),
            "sound": s.get("sound", ""),
            "transition": s.get("transition", "hard_cut"),
            "caption": s.get("caption", ""),
            "image_prompt": s.get("prompt", ""),
        })

    return {
        "episode": f"{episode['episode']:03d}",
        "title": episode["title"],
        "duration": episode.get("duration", sum(_parse_duration(b["time"]) for b in beats)),
        "theme": episode.get("mood", ""),
        "hook": episode.get("mystery", ""),
        "act": episode.get("act"),
        "mystery": episode.get("mystery"),
        "cinematic_moment": episode.get("cinematic_moment"),
        "emotional_reveal": episode.get("emotional_reveal"),
        "unanswered_question": episode.get("unanswered_question"),
        "character_arc_note": episode.get("character_arc_note"),
        "dominant_color": episode.get("dominant_color"),
        "color_shift": episode.get("color_shift"),
        "emotional_curve": [b["emotion"] for b in beats],
        "beats": beats,
        "audio_layers": {
            "master": {
                "narration": "primary voiceover",
                "ambience": ["rain", "wind"],
                "tech": ["crt_hum", "keyboard_clicks", "radio_static"],
                "music": ["low_synth_drone", "deep_bass_impact"],
                "fx": ["glitch_fx", "heartbeat", "static"],
                "transition": "signal_loss_static",
            },
            "mixing": season_meta.get("audio_mixing", {}),
        },
        "technical_specs": season_meta.get("technical_specs", {}),
    }


def derive_scenes(episode: Dict[str, Any], palette: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Produce episodes/EP00X/scenes_data.json shape (list of scene dicts)."""
    base_grade = palette.get("colors", {}).get("grading", {})
    out: List[Dict[str, Any]] = []
    for s in episode["scenes"]:
        grade = dict(base_grade)
        grade.update(_emotion_color_grade(s.get("emotion", "neutral")))

        ambient = s.get("ambient_layers", {}) or {}
        audio_layers = {
            "ambience": [ambient["ambience"]] if ambient.get("ambience") else [],
            "tech": [ambient["tech"]] if ambient.get("tech") else [],
            "music": [ambient["music"]] if ambient.get("music") else [],
            "fx": [ambient["fx"]] if ambient.get("fx") else [],
        }

        out.append({
            "scene_number": s["scene"],
            "time_range": s["time"],
            "duration_seconds": _parse_duration(s["time"]),
            "camera": s.get("camera", ""),
            "emotion": s.get("emotion", "neutral"),
            "dialogue": s.get("dialogue", ""),
            "voiceover": s.get("voiceover", ""),
            "visual": s.get("visual", ""),
            "sound": s.get("sound", ""),
            "transition": _transition_object(s.get("transition", "hard_cut")),
            "caption": s.get("caption", ""),
            "image_prompt": s.get("prompt", ""),
            "ambient_layers": ambient,
            "audio_layers": audio_layers,
            "color_grade": grade,
        })
    return out


def derive_prompts(episode: Dict[str, Any], style_suffix: str, negative: str) -> List[Dict[str, Any]]:
    """Produce episodes/EP00X/prompts.json (base_style + scene_prompts)."""
    scene_prompts = []
    for s in episode["scenes"]:
        scene_prompts.append({
            "scene": s["scene"],
            "enhanced_prompt": (s.get("prompt", "") + style_suffix).strip(),
        })
    return {
        "base_style": (
            "Classic 1990s hand-painted anime style inspired by Neon Genesis Evangelion, "
            "Akira, and Ghost in the Shell, Ghost in the Shell lighting aesthetic; "
            "expressive line art, painterly cel shading, cinematic neon lighting, "
            "rain-soaked environments, high contrast, volumetric fog, film grain, "
            "vertical 9:16."
        ),
        "scene_prompts": scene_prompts,
        "negative_prompt": negative,
    }


def derive_enhanced_prompts(
    episode: Dict[str, Any],
    character: Dict[str, Any],
    style: Dict[str, Any],
    palette: Dict[str, Any],
    style_suffix: str,
    negative: str,
) -> List[Dict[str, Any]]:
    """Produce episodes/EP00X/enhanced_prompts.json (prompt_builder output shape)."""
    protagonist = character["protagonist"]
    physical = protagonist["physical_traits"]
    base_desc = f"{protagonist['age']}-year-old {protagonist['nationality']} male"
    hair = physical["hair"]
    eyes = physical["eyes"]
    build = physical["build"]
    features = physical["distinguishing_features"]
    style_refs = ", ".join(protagonist["style_consistency"]["key_visual_references"])
    palette_primary = palette["colors"]["primary"]
    palette_str = ", ".join(
        [palette_primary["deep_blacks"], palette_primary["cold_cyan"],
         palette_primary["magenta"], palette_primary["amber_highlights"]]
    )

    out: List[Dict[str, Any]] = []
    for s in episode["scenes"]:
        env_keywords: List[str] = []
        prompt_lower = s.get("prompt", "").lower()
        for kw in style["visual_identity"]["environment_keywords"]:
            if kw.lower() in prompt_lower:
                env_keywords.append(kw)
        if not env_keywords:
            env_keywords = ["night city", "rain"]

        anim_keywords = _ADAPTER_RNG.sample(
            style["visual_identity"]["animation_keywords"],
            min(5, len(style["visual_identity"]["animation_keywords"])),
        )

        full = (
            f"{base_desc} with {hair}, {eyes}, {build}, {features}.\n"
            f"{s.get('prompt', '')}\n"
            f"Camera: {s.get('camera', '')}\n"
            f"Emotion: {s.get('emotion', '')}\n"
            f"Environment: {', '.join(env_keywords)}\n"
            f"Animation style: {', '.join(anim_keywords)}\n"
            f"Reference character from portrait directory while preserving facial identity and silhouette. "
            f"Transform into a classic 1990s hand-painted anime aesthetic inspired by {style_refs}; "
            f"featuring expressive linework, painterly cel shading, cinematic neon lighting, "
            f"rain-soaked streets, wet asphalt reflections, volumetric fog, subtle film grain, "
            f"dynamic perspective, dramatic composition, and vertical 9:16 framing.\n\n"
            f"Color palette: {palette_str}.\n"
            f"Mood: psychological cyber-thriller.\n"
            f"No photorealism. Feature-film quality. Consistent character design."
        )

        out.append({
            "scene_number": s["scene"],
            "positive_prompt": full,
            "negative_prompt": negative,
            "style_weight": 1.2,
            "character_weight": 1.5,
            "environment_weight": 1.0,
        })
    return out


def derive_storyboard(episode: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Produce episodes/EP00X/storyboard.json shape."""
    out: List[Dict[str, Any]] = []
    for s in episode["scenes"]:
        duration = _parse_duration(s["time"])
        out.append({
            "scene": s["scene"],
            "seconds": s["time"],
            "duration_seconds": duration,
            "camera": s.get("camera", ""),
            "emotion": s.get("emotion", ""),
            "transition": s.get("transition", "hard_cut"),
            "key_frames": max(2, int(duration * 4)),  # ~4 keyframes/sec for animation
            "action": s.get("visual", ""),
            "voiceover": s.get("voiceover", ""),
            "caption": s.get("caption", ""),
        })
    return out


def derive_voice_txt(episode: Dict[str, Any]) -> str:
    """Produce episodes/EP00X/voice.txt (one VO line per scene with content)."""
    lines = [s["voiceover"] for s in episode["scenes"] if s.get("voiceover", "").strip()]
    return "\n".join(lines) + ("\n" if lines else "")


def derive_image_manifest(episode: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Produce episodes/EP00X/image_manifest.json (skeleton, marked not generated)."""
    return [
        {
            "scene_number": s["scene"],
            "path": f"episodes/EP{episode['episode']:03d}/assets/scene_{s['scene']:02d}.png",
            "exists": False,
            "size_bytes": 0,
            "source": "bible",
            "needs_generation": True,
        }
        for s in episode["scenes"]
    ]


def derive_audio_manifest(episode: Dict[str, Any]) -> Dict[str, Any]:
    """Produce episodes/EP00X/audio_manifest.json (skeleton)."""
    return {
        "path": f"episodes/EP{episode['episode']:03d}/narration.mp3",
        "exists": False,
        "size_bytes": 0,
        "duration_seconds": 0,
        "source": "bible",
        "needs_generation": True,
    }


# ── Per-episode build ───────────────────────────────────────────────────────

def build_episode(episode: Dict[str, Any], bible: Dict[str, Any], config: Dict[str, Any]) -> None:
    ep_num = episode["episode"]
    ep_dir = EPISODES_BASE / f"EP{ep_num:03d}"
    ep_dir.mkdir(parents=True, exist_ok=True)

    print(f"\n[EP{ep_num:03d}] {episode['title']} ({len(episode['scenes'])} scenes)")

    style_suffix = bible.get("style_suffix", "")
    negative = bible.get("negative_prompt", "")

    _dump_json(ep_dir / "script.json", derive_script(episode, bible))
    _dump_json(ep_dir / "scenes_data.json", derive_scenes(episode, config["palette"]))
    _dump_json(ep_dir / "prompts.json", derive_prompts(episode, style_suffix, negative))
    _dump_json(ep_dir / "enhanced_prompts.json", derive_enhanced_prompts(
        episode, config["character"], config["style"], config["palette"], style_suffix, negative
    ))
    _dump_json(ep_dir / "storyboard.json", derive_storyboard(episode))
    _write_text(ep_dir / "voice.txt", derive_voice_txt(episode))
    _dump_json(ep_dir / "image_manifest.json", derive_image_manifest(episode))
    _dump_json(ep_dir / "audio_manifest.json", derive_audio_manifest(episode))


# ── Validation ──────────────────────────────────────────────────────────────

def validate_bible(bible: Dict[str, Any]) -> List[str]:
    issues: List[str] = []
    if bible.get("season") != 1:
        issues.append("season field is not 1")
    if "episodes" not in bible or not isinstance(bible["episodes"], list):
        issues.append("episodes array missing")
        return issues
    if len(bible["episodes"]) != 8:
        issues.append(f"expected 8 episodes, found {len(bible['episodes'])}")
    for i, ep in enumerate(bible["episodes"]):
        if "scenes" not in ep or not ep["scenes"]:
            issues.append(f"EP{ep.get('episode', i+1)}: no scenes")
        for s in ep.get("scenes", []):
            for key in ("scene", "time", "prompt", "ambient_layers"):
                if key not in s:
                    issues.append(f"EP{ep.get('episode', i+1)} scene {s.get('scene','?')}: missing {key}")
    return issues


# ── CLI ──────────────────────────────────────────────────────────────────────

def main() -> int:
    parser = argparse.ArgumentParser(description="Generate per-episode artifacts from episode_prompts.json")
    parser.add_argument("--episode", type=int, help="build only this episode number (1-8)")
    parser.add_argument("--all", action="store_true", help="build all 8 episodes (default behavior)")
    parser.add_argument("--validate", action="store_true", help="validate bible without writing")
    parser.add_argument("--project-base", default=str(PROJECT_BASE), help="project base directory")
    args = parser.parse_args()

    base = Path(args.project_base).resolve()
    bible_path = base / "episode_prompts.json"
    config_path = base / "config"

    bible = _load_json(bible_path)
    config = {
        "character": _load_json(config_path / "character.json"),
        "style": _load_json(config_path / "style.json"),
        "palette": _load_json(config_path / "palette.json"),
    }

    issues = validate_bible(bible)
    if issues:
        print("Bible validation issues:")
        for i in issues:
            print(f"  - {i}")
        if args.validate:
            return 1
        print("Continuing with partial data; some derivations may be missing fields.")

    if args.validate:
        print(f"Bible validates. {len(bible['episodes'])} episodes.")
        return 0

    if args.episode is not None and not (1 <= args.episode <= len(bible["episodes"])):
        parser.error(
            f"--episode must be between 1 and {len(bible['episodes'])} (got {args.episode})"
        )

    print("=" * 60)
    print(f"  Season {bible.get('season')}: {bible.get('title')}")
    print(f"  Source: {bible_path.relative_to(base)}")
    print(f"  Target: {EPISODES_BASE.relative_to(base)}")
    print("=" * 60)

    targets = (
        [bible["episodes"][args.episode - 1]]
        if args.episode is not None
        else bible["episodes"]
    )

    for ep in targets:
        build_episode(ep, bible, config)

    print(f"\n{'=' * 60}")
    print(f"  Done. {len(targets)} episode(s) rebuilt.")
    print(f"{'=' * 60}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
