#!/usr/bin/env python3
"""
i2v Builder — Render cinematic image-to-video prompts from scene data.

Loads ``prompts/i2v-cinematic.yaml`` (or any compatible template via
``--template``), then for each scene in ``scenes_data.json`` produces a
fully-formed i2v prompt covering ``Scene``, ``Camera``, ``Motion``,
``Lighting``, ``Audio``, and ``Quality`` blocks. The output manifest
(``i2v_prompts.json``) pairs each prompt with its source image path so
a downstream renderer (Runway, Veo, Kling, Hailuo, etc.) can ingest
image + text together.

CLI::

    python i2v_builder.py render \\
        --scenes episodes/EP008/scenes_data.json \\
        --output /tmp/EP008_i2v_prompts.json \\
        --episode 008 \\
        --style anime_2d --motion moderate --camera dolly_forward

Subcommands::

    example   Print the canonical example prompt rendered from the YAML
              ``example:`` block. Useful for README copy and smoke tests.
    validate  Smoke-test the YAML template; render the bundled example and
              a single synthetic scene to confirm all six required blocks
              are produced.

This module depends on ``PyYAML`` (``pip install pyyaml``). The template
uses plain ``{name}`` braces; no literal braces appear in the prose,
so ``str.format_map`` is enough for rendering.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional


# Default locations relative to the project root.
DEFAULT_TEMPLATE = Path("prompts/i2v-cinematic.yaml")
DEFAULT_STYLE = "anime_2d"
DEFAULT_MOTION = "moderate"
DEFAULT_CAMERA = "dolly_forward"

# Hoisted so per-project overrides are obvious. The phrase is concatenated
# with each scene's visual description to remind i2v models to treat the
# source image as the source of identity truth.
DEFAULT_IDENTITY_LOCK = (
    "Preserve the subject's facial identity, hairstyle, clothing, body "
    "proportions, and the original environment."
)


# -----------------------------------------------------------------------------
# Errors
# -----------------------------------------------------------------------------
class I2VBuilderError(Exception):
    """Raised when the template or scene data cannot be rendered."""


# -----------------------------------------------------------------------------
# Configuration
# -----------------------------------------------------------------------------
@dataclass
class BuildConfig:
    """User-supplied build parameters that override scene-derived defaults."""

    style: str = DEFAULT_STYLE
    motion: str = DEFAULT_MOTION
    camera: str = DEFAULT_CAMERA
    negative_passthrough: bool = True
    extra_audio_keywords: List[str] = field(default_factory=list)
    identity_lock_phrase: str = DEFAULT_IDENTITY_LOCK
    preset_overrides: Dict[str, Dict[str, str]] = field(default_factory=dict)


# -----------------------------------------------------------------------------
# YAML loader (PyYAML)
# -----------------------------------------------------------------------------
def load_template(path: Path) -> Dict[str, Any]:
    """Load the YAML template using ``yaml.safe_load``.

    Requires the ``PyYAML`` package (``pip install pyyaml``). The template
    authors the ``9:16`` aspect ratio and the ``"yes/no"`` style choices as
    quoted strings to avoid the YAML 1.1 boolean-coercion footgun.
    """
    try:
        import yaml  # type: ignore[import-not-found]
    except ImportError as exc:  # pragma: no cover - import guard
        raise I2VBuilderError(
            "PyYAML is required by i2v_builder. Install with "
            "`pip install pyyaml`."
        ) from exc
    with open(path, "r", encoding="utf-8") as fh:
        data = yaml.safe_load(fh)
    if not isinstance(data, dict):
        raise I2VBuilderError(
            f"Template {path} did not parse as a mapping at the top level"
        )
    return data


# -----------------------------------------------------------------------------
# Renderer
# -----------------------------------------------------------------------------
@dataclass
class SceneContext:
    """Fields pulled out of one scene record from ``scenes_data.json``."""

    scene_number: int
    duration_seconds: float = 4.0
    visual: str = ""
    camera: str = ""
    emotion: str = ""
    sound: str = ""
    image_prompt: str = ""
    audio_layers: Dict[str, List[str]] = field(default_factory=dict)
    color_grade: Dict[str, float] = field(default_factory=dict)
    image_path: Optional[str] = None  # filled in by caller


# Validation regex for ``--override bucket.key="value"`` items.
_OVERRIDE_RE = re.compile(r"^[A-Za-z_][\w-]*\.[A-Za-z_][\w-]*=.+$")


class I2VBuilder:
    """Render cinematic i2v prompts from a loaded YAML template."""

    # Order matters: first match wins. Camera keywords are matched against the
    # ``camera`` field in scenes_data to pick a preset per scene.
    _CAMERA_KEYWORD_MAP: List[tuple] = [
        (re.compile(r"\b(push[\s-]?in|zoom[\s-]?in)\b", re.I), "push_in"),
        (re.compile(r"\b(pull[\s-]?out|zoom[\s-]?out)\b", re.I), "pull_out"),
        (re.compile(r"\b(orbit|lateral)\b", re.I), "dolly_orbit"),
        (re.compile(r"\b(pan|track(ing)?|dolly|forward|toward)\b", re.I), "dolly_forward"),
        (re.compile(r"\b(static|locked|fixed|wide shot|establishing)\b", re.I), "static"),
    ]

    def __init__(self, template: Dict[str, Any]):
        if "template" not in template:
            raise I2VBuilderError(
                "Template is missing required top-level `template:` block"
            )
        self.template = template
        self._template_str: str = template["template"]
        self._styles: Dict[str, str] = dict(template.get("styles") or {})
        self._motion: Dict[str, str] = dict(template.get("motion") or {})
        self._camera: Dict[str, str] = dict(template.get("camera") or {})
        self._negative: str = template.get("negative", "") or ""
        self._example: Dict[str, Any] = dict(template.get("example") or {})

    # -- preset accessors (so callers can introspect / warn) --------------------
    @property
    def style_keys(self) -> List[str]:
        return list(self._styles.keys())

    @property
    def motion_keys(self) -> List[str]:
        return list(self._motion.keys())

    @property
    def camera_keys(self) -> List[str]:
        return list(self._camera.keys())

    def resolve_preset(self, cfg_field: str, configured: str) -> str:
        """Return the first available preset key matching ``configured`` or a sane fallback."""
        candidates: List[str]
        if cfg_field == "style":
            candidates = self.style_keys
        elif cfg_field == "motion":
            candidates = self.motion_keys
        elif cfg_field == "camera":
            candidates = self.camera_keys
        else:
            return configured
        if configured in candidates:
            return configured
        # Soft preference: prefer a "default" / known fallback by name.
        for pref in ("moderate", "dolly_forward", "anime_2d", "static", "subtle"):
            if pref in candidates:
                if configured != pref:
                    print(
                        f"[i2v_builder] warning: {cfg_field} preset "
                        f"{configured!r} not found in template; "
                        f"falling back to {pref!r}",
                        file=sys.stderr,
                    )
                return pref
        if candidates:
            print(
                f"[i2v_builder] warning: {cfg_field} preset "
                f"{configured!r} not found in template; "
                f"using first available key {candidates[0]!r}",
                file=sys.stderr,
            )
            return candidates[0]
        return configured

    # -- public render API -----------------------------------------------------
    def render_example(self) -> str:
        """Render the canonical example bundled in the YAML."""
        if not self._example:
            raise I2VBuilderError(
                "Template has no `example:` block — nothing to render"
            )
        return self._render(self._example)

    def render_scene(
        self,
        scene: SceneContext,
        cfg: BuildConfig,
    ) -> Dict[str, Any]:
        """Build a complete i2v prompt manifest entry for one scene."""
        configured_style = self.resolve_preset("style", cfg.style)
        configured_motion = self.resolve_preset("motion", cfg.motion)
        configured_camera = self.resolve_preset("camera", cfg.camera)

        camera_preset_used = self._select_camera_preset(scene.camera, configured_camera)
        motion_preset_used = self._select_motion_preset(
            scene.duration_seconds, configured_motion
        )

        blocks = self._build_blocks(
            scene,
            cfg,
            style_preset=configured_style,
            camera_preset=camera_preset_used,
            motion_preset=motion_preset_used,
        )
        prompt_text = self._render(blocks)

        return {
            "scene_number": scene.scene_number,
            "duration_seconds": scene.duration_seconds,
            "source_image": scene.image_path,
            "negative_prompt": (
                self._negative if cfg.negative_passthrough else ""
            ),
            "presets_used": {
                "style": configured_style,
                "motion": motion_preset_used,
                "camera": camera_preset_used,
                "configured_motion": cfg.motion,
                "auto_tone_down": motion_preset_used != configured_motion,
            },
            "blocks": blocks,
            "prompt": prompt_text,
        }

    def render_episode(
        self,
        scenes: List[SceneContext],
        cfg: BuildConfig,
        episode_id: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Render every scene into a single JSON manifest."""
        meta = self.template.get("meta") or {}
        manifest: Dict[str, Any] = {
            "episode_id": episode_id,
            "template": meta.get("name", "unknown"),
            "template_meta": meta,
            "config": {
                "style": cfg.style,
                "motion_default": cfg.motion,
                "camera_default": cfg.camera,
                "negative_passthrough": cfg.negative_passthrough,
                "identity_lock_phrase": cfg.identity_lock_phrase,
                "extra_audio_keywords": list(cfg.extra_audio_keywords),
            },
            "scenes": [self.render_scene(s, cfg) for s in scenes],
        }
        if cfg.style in self._styles:
            manifest["config"]["style_description"] = self._styles[cfg.style]
        return manifest

    # -- helpers --------------------------------------------------------------
    def _build_blocks(
        self,
        scene: SceneContext,
        cfg: BuildConfig,
        style_preset: str,
        camera_preset: str,
        motion_preset: str,
    ) -> Dict[str, str]:
        style_text = _preset_text(
            cfg.preset_overrides, "styles", style_preset, self._styles
        )
        camera_text = _preset_text(
            cfg.preset_overrides, "camera", camera_preset, self._camera
        )
        motion_text = _preset_text(
            cfg.preset_overrides, "motion", motion_preset, self._motion
        )

        return {
            "scene_block": self._scene_block(scene, cfg),
            "camera_block": camera_text,
            "motion_block": self._motion_block(scene, motion_text),
            "lighting_block": self._lighting_block(scene),
            "audio_block": self._audio_block(scene, cfg),
            "quality_block": self._quality_block(style_text),
        }

    def _scene_block(self, scene: SceneContext, cfg: BuildConfig) -> str:
        identity_lock = cfg.identity_lock_phrase or DEFAULT_IDENTITY_LOCK
        visual = (scene.visual or scene.image_prompt or "").strip()
        return (
            f"{identity_lock} {visual}".strip()
            + f" Scene duration ≈ {scene.duration_seconds:g}s."
        ).strip()

    def _motion_block(self, scene: SceneContext, preset_text: str) -> str:
        return (
            f"{preset_text} Hold motion temporally consistent for the "
            f"~{scene.duration_seconds:g}s shot."
        )

    def _lighting_block(self, scene: SceneContext) -> str:
        emotion = (scene.emotion or "").strip().lower()
        grade = scene.color_grade or {}
        notes: List[str] = []
        if "shadow_crush" in grade:
            notes.append("deep crushed shadows")
        if "bloom_intensity" in grade or "bloom_threshold" in grade:
            notes.append("controlled bloom on highlights")
        if "chromatic_aberration" in grade:
            notes.append("subtle chromatic aberration")
        if "film_grain_intensity" in grade:
            notes.append("filmic grain")
        if emotion and emotion not in ("neutral", ""):
            notes.append(f"mood accents for {emotion}")

        qualifier = (
            "Maintain the original lighting direction while introducing "
            "subtle dynamic changes caused by movement. Soft shadows "
            "remain stable and physically accurate. High dynamic range, "
            "natural skin tones, realistic reflections, cinematic contrast, "
            "and fine surface detail create a premium feature-film aesthetic."
        )
        if notes:
            return f"{qualifier} {'; '.join(notes).rstrip(';')}."
        return qualifier

    def _audio_block(self, scene: SceneContext, cfg: BuildConfig) -> str:
        sound = (scene.sound or "").strip()
        layers = scene.audio_layers or {}
        parts: List[str] = []
        if sound:
            parts.append(sound)
        for category in ("ambience", "tech", "music", "fx"):
            tokens = layers.get(category) or []
            if tokens:
                parts.append(" / ".join(tokens))
        if cfg.extra_audio_keywords:
            parts.append(" / ".join(cfg.extra_audio_keywords))
        if not parts:
            parts.append("Natural synchronized environmental sound for the setting")
        joined = ", ".join(parts)
        return (
            f"Audio design: {joined}. Clean, immersive, and synchronized "
            "with visible action. No background music unless implied."
        )

    def _quality_block(self, style_text: str) -> str:
        return (
            "Render quality: ultra-realistic cinematic rendering with the "
            f"following style — {style_text} Stable facial identity, "
            "anatomically correct proportions, consistent clothing details, "
            "coherent temporal motion, realistic physics, smooth frame "
            "interpolation, high micro-detail, filmic color grading, sharp "
            "focus on the subject, natural motion blur, artifact-free "
            "rendering, seamless continuity with no flicker, warping, "
            "ghosting, jitter, or identity drift."
        )

    def _select_camera_preset(self, scene_camera: str, default: str) -> str:
        text = (scene_camera or "").lower()
        for pat, key in self._CAMERA_KEYWORD_MAP:
            if pat.search(text) and key in self._camera:
                return key
        # Fall back to the resolved default (already whitelisted against self._camera
        # by resolve_preset).
        return default

    def _select_motion_preset(
        self, duration_seconds: float, configured: str
    ) -> str:
        # Auto-tone-down: a 4s or shorter shot cannot absorb dynamic motion.
        if duration_seconds <= 4 and configured == "dramatic" and "moderate" in self._motion:
            return "moderate"
        return configured

    def _render(self, mapping: Dict[str, Any]) -> str:
        return self._template_str.format_map(
            _SafeDict({k: str(v) for k, v in mapping.items()})
        )


# -----------------------------------------------------------------------------
# Helpers
# -----------------------------------------------------------------------------
class _SafeDict(dict):
    """Mapping that returns the empty string for missing keys."""

    def __missing__(self, key: str) -> str:  # type: ignore[override]
        return ""


def _preset_text(
    overrides: Dict[str, Dict[str, str]],
    bucket: str,
    key: str,
    source: Dict[str, str],
) -> str:
    """Resolve a preset text, preferring user overrides over YAML defaults."""
    if key and key in overrides.get(bucket, {}):
        return overrides[bucket][key]
    if key in source:
        return source[key]
    return ""


# -----------------------------------------------------------------------------
# Scene-data → SceneContext adapter
# -----------------------------------------------------------------------------
def scenes_data_to_contexts(
    scenes_data: List[Dict[str, Any]],
    image_dir: Optional[Path] = None,
) -> List[SceneContext]:
    """Convert raw JSON scene records to ``SceneContext`` objects.

    ``image_dir`` (if provided) is used to resolve ``scene_NN.png`` style
    filenames if the scene record itself does not include ``image_path``.
    """
    contexts: List[SceneContext] = []
    for s in scenes_data:
        image_path = s.get("image_path") or s.get("filename")
        if not image_path and image_dir:
            image_path = str(image_dir / f"scene_{int(s.get('scene_number', 0)):02d}.png")
        ctx = SceneContext(
            scene_number=int(s.get("scene_number", 0)),
            duration_seconds=float(s.get("duration_seconds", 4.0)),
            visual=str(s.get("visual", "")),
            camera=str(s.get("camera", "")),
            emotion=str(s.get("emotion", "")),
            sound=str(s.get("sound", "")),
            image_prompt=str(s.get("image_prompt", "")),
            audio_layers=dict(s.get("audio_layers", {})),
            color_grade=dict(s.get("color_grade", {})),
            image_path=image_path,
        )
        contexts.append(ctx)
    return contexts


# -----------------------------------------------------------------------------
# CLI
# -----------------------------------------------------------------------------
def _warn_overrides_skipped(raw_items: List[str]) -> List[str]:
    """Filter and warn about malformed ``--override`` items.

    Accepted form: ``--override bucket.key="value"`` where ``bucket`` and
    ``key`` start with an ASCII letter or underscore and contain only
    word characters or hyphens.
    """
    kept: List[str] = []
    for item in raw_items or []:
        if _OVERRIDE_RE.match(item):
            kept.append(item)
        else:
            print(
                f"[i2v_builder] warning: ignoring malformed override: {item!r} "
                "(expected `--override bucket.key=\"value\"`)",
                file=sys.stderr,
            )
    return kept


def _parse_overrides(items: List[str]) -> Dict[str, Dict[str, str]]:
    """Parse ``--override bucket.key=\"value\"`` items into a nested dict."""
    out: Dict[str, Dict[str, str]] = {}
    for item in items:
        path, _, value = item.partition("=")
        bucket, _, key = path.partition(".")
        if not bucket.strip() or not key.strip():
            continue
        out.setdefault(bucket.strip(), {})[key.strip()] = value.strip()
    return out


def _add_render_args(parser: argparse.ArgumentParser) -> None:
    """Attach the ``render`` subcommand arguments.

    Choices are *not* enforced by argparse because the user can supply
    ``--template`` pointing at a different YAML whose preset keys differ.
    The renderer performs runtime validation via ``resolve_preset``.
    """
    parser.add_argument("--scenes", required=True,
                        help="Path to scenes_data.json")
    parser.add_argument("--image-dir", default=None,
                        help="Directory of source images (scene_NN.png)")
    parser.add_argument("--episode", default=None,
                        help="Episode ID for the manifest header")
    parser.add_argument("--output", required=True,
                        help="Output path for i2v_prompts.json")
    parser.add_argument("--style", default=DEFAULT_STYLE,
                        help=f"Style preset (default: {DEFAULT_STYLE})")
    parser.add_argument("--motion", default=DEFAULT_MOTION,
                        help=f"Default motion intensity (default: {DEFAULT_MOTION})")
    parser.add_argument("--camera", default=DEFAULT_CAMERA,
                        help=f"Default camera movement (default: {DEFAULT_CAMERA})")
    parser.add_argument("--extra-audio", default="",
                        help="Comma-separated extra audio keywords")
    parser.add_argument("--identity-lock", default=None,
                        help="Override the identity-lock opening phrase")
    parser.add_argument("--no-negative", action="store_true",
                        help="Skip emitting the negative_prompt field")
    parser.add_argument("--override", action="append", default=[],
                        help='Block override: --override styles.anime_2d="... "')


def cmd_render(args: argparse.Namespace, template_path: Path) -> int:
    template = load_template(template_path)
    builder = I2VBuilder(template)

    scenes_data = json.loads(Path(args.scenes).read_text(encoding="utf-8"))
    image_dir = Path(args.image_dir).resolve() if args.image_dir else None
    contexts = scenes_data_to_contexts(scenes_data, image_dir=image_dir)

    overrides = _parse_overrides(_warn_overrides_skipped(args.override))
    cfg = BuildConfig(
        style=args.style,
        motion=args.motion,
        camera=args.camera,
        negative_passthrough=not args.no_negative,
        extra_audio_keywords=[
            x.strip() for x in (args.extra_audio or "").split(",") if x.strip()
        ],
        identity_lock_phrase=args.identity_lock or DEFAULT_IDENTITY_LOCK,
        preset_overrides=overrides,
    )

    manifest = builder.render_episode(contexts, cfg, episode_id=args.episode)

    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(
        json.dumps(manifest, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )
    print(
        f"[i2v_builder] Rendered {len(contexts)} scene prompts → {output}",
        file=sys.stderr,
    )
    return 0


def cmd_example(args: argparse.Namespace, template_path: Path) -> int:
    template = load_template(template_path)
    builder = I2VBuilder(template)
    sys.stdout.write(builder.render_example())
    sys.stdout.write("\n")
    return 0


def cmd_validate(args: argparse.Namespace, template_path: Path) -> int:
    """Smoke-test: load template, render ``example``, render a fake scene."""
    template = load_template(template_path)
    builder = I2VBuilder(template)

    example_prompt = builder.render_example()
    for required_section in (
        "### Scene", "### Camera", "### Motion",
        "### Lighting", "### Audio", "### Quality Requirements",
    ):
        if required_section not in example_prompt:
            print(
                f"[i2v_builder] FAIL: example missing section {required_section!r}",
                file=sys.stderr,
            )
            return 1

    fake_scene = SceneContext(
        scene_number=1,
        duration_seconds=4.0,
        visual="Test scene: a single neon sign flickers above an alley.",
        camera="slow forward dolly, eye-level",
        emotion="suspense",
        sound="rain, distant traffic",
        image_prompt="",
        audio_layers={"ambience": ["rain"], "tech": ["crt_hum"]},
        color_grade={"shadow_crush": 0.9, "bloom_intensity": 0.6},
        image_path="/tmp/example.png",
    )
    cfg = BuildConfig()
    rendered = builder.render_scene(fake_scene, cfg)
    for required_key in (
        "scene_block", "camera_block", "motion_block",
        "lighting_block", "audio_block", "quality_block",
    ):
        if required_key not in rendered["blocks"]:
            print(
                f"[i2v_builder] FAIL: missing block {required_key}",
                file=sys.stderr,
            )
            return 1
    if "presets_used" not in rendered:
        print("[i2v_builder] FAIL: manifest missing presets_used", file=sys.stderr)
        return 1
    if "auto_tone_down" not in rendered["presets_used"]:
        print(
            "[i2v_builder] FAIL: presets_used missing auto_tone_down flag",
            file=sys.stderr,
        )
        return 1

    # Confirm override validation rejects malformed items without crashing.
    bad = _warn_overrides_skipped(["bad_item_no_equals_or_dot"])
    if bad:
        print(
            "[i2v_builder] FAIL: malformed override was not flagged",
            file=sys.stderr,
        )
        return 1

    print("[i2v_builder] validate OK", file=sys.stderr)
    return 0


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        prog="i2v_builder",
        description=(
            "Render cinematic image-to-video prompts from scene data using "
            "the prompts/i2v-cinematic.yaml template."
        ),
    )
    parser.add_argument(
        "--template",
        default=str(DEFAULT_TEMPLATE),
        help="Path to YAML template (default: %(default)s)",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_render = sub.add_parser("render", help="Build i2v_prompts.json from scene data")
    _add_render_args(p_render)
    p_render.set_defaults(func=cmd_render)

    p_example = sub.add_parser("example", help="Print the canonical example prompt")
    p_example.set_defaults(func=cmd_example)

    p_validate = sub.add_parser("validate", help="Smoke-test the YAML template")
    p_validate.set_defaults(func=cmd_validate)

    args = parser.parse_args(argv)
    template_path = Path(args.template)
    return args.func(args, template_path)


if __name__ == "__main__":
    sys.exit(main())
