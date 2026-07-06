#!/usr/bin/env python3
"""
Audio Pipeline - Handles TTS narration and audio layer composition for GREY//GHOST episodes.

TTS backend is pluggable via ``tts_engine`` (``edge`` | ``voicebox`` | ``auto``).
``voicebox`` runs the local jamiepine/voicebox FastAPI server as a sidecar
microservice — see ``docs/VOICEBOX_INTEGRATION.md`` and the wrapper in
``pipeline/voicebox_client.py``. When the server is unreachable or returns
an error, the pipeline silently falls back to ``edge-tts`` unless
``voicebox_fallback=False``.
"""

from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional


class AudioPipeline:
    """Manages audio generation and processing for cyberpunk atmosphere"""

    # Default TTS voice options
    DEFAULT_VOICE = "en-US-JennyNeural"
    ALTERNATIVE_VOICES = [
        "en-US-GuyNeural",
        "en-GB-SoniaNeural",
        "en-AU-NatashaNeural",
    ]

    # Voicebox defaults — match upstream voicebox FastAPI defaults.
    DEFAULT_VOICEBOX_URL = "http://127.0.0.1:17493"
    DEFAULT_VOICEBOX_ENGINE = "kokoro"  # 82M params; runs on CPU, no GPU required.
    DEFAULT_VOICEBOX_LANGUAGE = "en"
    VALID_TTS_ENGINES = ("edge", "voicebox", "auto")

    def __init__(
        self,
        config_base: Path,
        output_base: Path,
        *,
        tts_engine: str = "edge",
        voicebox_url: Optional[str] = None,
        voicebox_profile: Optional[str] = None,
        voicebox_engine: Optional[str] = None,
        voicebox_language: Optional[str] = None,
        voicebox_fallback: bool = True,
    ):
        if tts_engine not in self.VALID_TTS_ENGINES:
            raise ValueError(
                f"unknown tts_engine {tts_engine!r}; "
                f"allowed: {list(self.VALID_TTS_ENGINES)}"
            )

        self.config_base = config_base
        self.output_base = output_base
        self.temp_dir = output_base / "tmp_media"
        self.temp_dir.mkdir(parents=True, exist_ok=True)

        self.tts_engine = tts_engine
        # Environment variables act as a last-resort override so deployments
        # can flip the backend without touching code or CLI flags.
        self.voicebox_url = (
            voicebox_url
            or os.environ.get("VOICEBOX_URL")
            or self.DEFAULT_VOICEBOX_URL
        )
        self.voicebox_profile = (
            voicebox_profile or os.environ.get("VOICEBOX_PROFILE")
        )
        self.voicebox_engine = (
            voicebox_engine
            or os.environ.get("VOICEBOX_ENGINE")
            or self.DEFAULT_VOICEBOX_ENGINE
        )
        self.voicebox_language = (
            voicebox_language
            or os.environ.get("VOICEBOX_LANGUAGE")
            or self.DEFAULT_VOICEBOX_LANGUAGE
        )
        self.voicebox_fallback = voicebox_fallback
        self._voicebox_client: Optional[Any] = None  # lazy

        # Check for edge-tts availability
        try:
            import edge_tts  # noqa: F401
            self.edge_tts_available = True
        except ImportError:
            self.edge_tts_available = False
            print("[Audio Pipeline] edge-tts not available, audio features limited")

    # ------------------------------------------------------------------ #
    # Backend resolution + lazy voicebox client loader
    # ------------------------------------------------------------------ #
    def _get_voicebox_client(self):
        """Instantiate the voicebox client once per ``AudioPipeline``.

        Imported lazily so calling code that never picks the voicebox
        backend doesn't pay the requests import cost on platforms that
        haven't installed it. ``pipeline/`` is a flat directory in this
        project (see orchestrator.py ``sys.path.insert``); we support
        both the flat ``voicebox_client`` import and the package-style
        ``pipeline.voicebox_client`` import for callers that treat it as
        a namespace package.
        """
        if self._voicebox_client is None:
            try:
                sys.path.insert(0, str(Path(__file__).resolve().parent))
                from voicebox_client import VoiceboxClient  # type: ignore
            except ImportError:
                from pipeline.voicebox_client import (  # type: ignore
                    VoiceboxClient,
                )
            self._voicebox_client = VoiceboxClient(base_url=self.voicebox_url)
        return self._voicebox_client

    def _resolve_tts_engine(self) -> str:
        """For ``tts_engine='auto'``, pick voicebox iff reachable on /health."""
        if self.tts_engine != "auto":
            return self.tts_engine
        try:
            client = self._get_voicebox_client()
        except Exception as exc:  # noqa: BLE001
            print(
                f"[Audio Pipeline] tts-engine=auto; voicebox client init failed "
                f"({exc}); using edge-tts"
            )
            return "edge"
        if client.is_available():
            print("[Audio Pipeline] tts-engine=auto; voicebox reachable, using voicebox")
            return "voicebox"
        print(
            f"[Audio Pipeline] tts-engine=auto; voicebox not reachable at "
            f"{self.voicebox_url}; using edge-tts"
        )
        return "edge"

    def load_scenes(self, scenes_path: Path) -> List[Dict[str, Any]]:
        """Load scene data from JSON file"""
        if not scenes_path.exists():
            raise FileNotFoundError(f"Scenes file not found: {scenes_path}")
        with open(scenes_path, 'r', encoding='utf-8') as f:
            return json.load(f)

    def extract_voiceover_lines(self, scenes: List[Dict[str, Any]]) -> List[str]:
        """Extract voiceover lines from scene data"""
        lines = []
        for scene in scenes:
            voiceover = scene.get("voiceover", "").strip()
            if voiceover:
                lines.append(voiceover)
        return lines

    async def synth_voice(
        self,
        lines: List[str],
        output_mp3: Path,
        voice: str = DEFAULT_VOICE,
        *,
        rate: Optional[str] = None,
        pitch: Optional[str] = None,
    ) -> Path:
        """Synthesize narration. Dispatches to ``self.tts_engine``.

        For ``tts_engine='auto'`` the voicebox backend is preferred when
        its /health probe succeeds; otherwise edge-tts is used.

        Voicebox failures transparently fall back to edge-tts unless
        ``voicebox_fallback=False`` was set on the constructor.

        Args:
            rate: edge-tts speech rate adjustment (e.g. ``"-10%"``).
                Ignored by the voicebox backend.
            pitch: edge-tts pitch adjustment (e.g. ``"-5Hz"``).
                Ignored by the voicebox backend.
        """
        resolved = self._resolve_tts_engine()
        if resolved == "voicebox":
            try:
                return await self._synth_via_voicebox(lines, output_mp3)
            except Exception as exc:  # noqa: BLE001  -- fallback boundary
                if not self.voicebox_fallback:
                    raise
                print(
                    f"[Audio Pipeline] voicebox synthesis failed ({exc}); "
                    f"falling back to edge-tts"
                )
                return await self._synth_via_edge_tts(
                    lines, output_mp3, voice=voice, rate=rate, pitch=pitch
                )
        return await self._synth_via_edge_tts(
            lines, output_mp3, voice=voice, rate=rate, pitch=pitch
        )

    async def _synth_via_edge_tts(
        self,
        lines: List[str],
        output_mp3: Path,
        voice: str = DEFAULT_VOICE,
        *,
        rate: Optional[str] = None,
        pitch: Optional[str] = None,
    ) -> Path:
        """Synthesize the lines using Microsoft Edge's TTS via ``edge-tts``."""
        if not self.edge_tts_available:
            raise RuntimeError("edge-tts not available for TTS synthesis")

        import edge_tts

        chunk_paths: List[Path] = []
        rate_label = f", rate={rate}" if rate else ""
        pitch_label = f", pitch={pitch}" if pitch else ""
        print(
            f"[Audio Pipeline] Synthesizing {len(lines)} voiceover lines "
            f"(edge-tts, voice={voice}{rate_label}{pitch_label})..."
        )

        for i, line in enumerate(lines, start=1):
            chunk_path = self.temp_dir / f"tts_{i:02d}.mp3"
            try:
                kwargs: Dict[str, str] = {}
                if rate is not None:
                    kwargs["rate"] = rate
                if pitch is not None:
                    kwargs["pitch"] = pitch
                communicate = edge_tts.Communicate(line, voice, **kwargs)
                await communicate.save(str(chunk_path))
                chunk_paths.append(chunk_path)
                print(f"[Audio Pipeline] Synthesized line {i}: '{line[:30]}...'")
            except Exception as e:
                print(f"[Audio Pipeline] Error synthesizing line {i}: {e}")

        if chunk_paths:
            return self._concatenate_audio(chunk_paths, output_mp3)
        raise RuntimeError("No audio chunks were synthesized")

    async def _synth_via_voicebox(
        self,
        lines: List[str],
        output_mp3: Path,
    ) -> Path:
        """Synthesize the lines using the local voicebox FastAPI server."""
        client = self._get_voicebox_client()
        chunk_paths: List[Path] = []
        print(
            f"[Audio Pipeline] Synthesizing {len(lines)} voiceover lines via voicebox "
            f"(engine={self.voicebox_engine!r}, profile={self.voicebox_profile!r}, "
            f"language={self.voicebox_language!r}, url={self.voicebox_url})..."
        )

        for i, line in enumerate(lines, start=1):
            chunk_path = self.temp_dir / f"tts_voicebox_{i:02d}.mp3"
            # speak_to_mp3 produces an mp3 in exactly the same shape the
            # edge-tts path writes (44.1 kHz stereo 128 kbps) so the
            # existing ffmpeg concat does not need a format-aware branch.
            client.speak_to_mp3(
                line,
                chunk_path,
                profile=self.voicebox_profile,
                engine=self.voicebox_engine,
                language=self.voicebox_language,
            )
            chunk_paths.append(chunk_path)
            print(f"[Audio Pipeline] (voicebox) Synthesized line {i}: '{line[:30]}...'")

        if not chunk_paths:
            raise RuntimeError("voicebox produced no audio chunks")
        return self._concatenate_audio(chunk_paths, output_mp3)

    def _concatenate_audio(self, chunk_paths: List[Path], output_mp3: Path) -> Path:
        """Concatenate audio chunks using FFmpeg"""

        # Create concat list file
        list_file = self.temp_dir / "concat.txt"
        with open(list_file, 'w', encoding='utf-8') as f:
            for chunk_path in chunk_paths:
                f.write(f"file '{chunk_path.as_posix()}'\n")

        # FFmpeg concat command
        cmd = [
            "ffmpeg",
            "-y",
            "-f", "concat",
            "-safe", "0",
            "-i", str(list_file),
            "-c", "copy",
            str(output_mp3)
        ]

        try:
            print(f"[Audio Pipeline] Concatenating {len(chunk_paths)} audio chunks...")
            subprocess.run(cmd, check=True, capture_output=True)
            print(f"[Audio Pipeline] Narration saved to: {output_mp3}")
            return output_mp3

        except subprocess.CalledProcessError as e:
            print(f"[Audio Pipeline] FFmpeg concatenation error: {e}")
            raise

    # ── Ambient layer generators ──────────────────────────────────────────
    #
    # Maps ``ambient_layers`` key names (as stored in scenes_data.json by
    # scene_generator.py) to the ffmpeg lavfi generator functions defined
    # in ``pipeline/ambient_audio.py``.  Each generator takes
    # ``(output_path: Path, duration: float)`` and writes a stereo WAV
    # at 44 100 Hz.
    #
    # Ambience (background atmosphere)
    _AMBIENCE_GENERATORS: Dict[str, Any] = {}  # populated lazily
    # Tech (CRT hum, keyboard, static)
    _TECH_GENERATORS: Dict[str, Any] = {}
    # Music (synth drones, bass)
    _MUSIC_GENERATORS: Dict[str, Any] = {}
    # FX (heartbeat, glitch stings)
    _FX_GENERATORS: Dict[str, Any] = {}

    @classmethod
    def _load_ambient_generators(cls) -> None:
        """Import generators from ``ambient_audio.py"` on first use.

        The import is deferred so callers that never request ambient
        layers (e.g. ``--skip-audio``) don't pay the cost.
        """
        if cls._AMBIENCE_GENERATORS:
            return  # already loaded
        try:
            from .ambient_audio import (
                generate_rain_ambience,
                generate_heavy_rain,
                generate_wind,
                generate_crt_hum,
                generate_static,
                generate_synth_drone,
                generate_deep_bass_impact,
                generate_low_drone,
                generate_heartbeat,
            )
        except ImportError:
            # Flat-import fallback (same pattern as voicebox_client)
            sys.path.insert(0, str(Path(__file__).resolve().parent))
            from ambient_audio import (  # type: ignore[no-redef]
                generate_rain_ambience,
                generate_heavy_rain,
                generate_wind,
                generate_crt_hum,
                generate_static,
                generate_synth_drone,
                generate_deep_bass_impact,
                generate_low_drone,
                generate_heartbeat,
            )

        cls._AMBIENCE_GENERATORS = {
            "rain": generate_rain_ambience,
            "heavy_rain": generate_heavy_rain,
            "wind": generate_wind,
        }
        cls._TECH_GENERATORS = {
            "crt_hum": generate_crt_hum,
            "static": generate_static,
        }
        cls._MUSIC_GENERATORS = {
            "synth_drone": generate_synth_drone,
            "deep_bass": generate_deep_bass_impact,
            "low_drone": generate_low_drone,
        }
        cls._FX_GENERATORS = {
            "heartbeat": generate_heartbeat,
            "static": generate_static,
        }

    # ── Duration helpers ───────────────────────────────────────────────────
    @staticmethod
    def _get_total_duration(scenes: List[Dict[str, Any]]) -> float:
        """Derive total episode duration from scene metadata.

        Checks ``duration`` (seconds) first, then ``time`` (``"0-8"``
        range format used by script.json beats), and falls back to
        45 s if neither is available.
        """
        total = 0.0
        for scene in scenes:
            dur = scene.get("duration")
            if dur is not None:
                total += float(dur)
                continue
            time_str = scene.get("time", "")
            if "-" in time_str:
                parts = time_str.split("-", 1)
                try:
                    total += float(parts[1]) - float(parts[0])
                    continue
                except (ValueError, IndexError):
                    pass
            total += 6.0  # conservative default per scene
        return total if total > 0 else 45.0

    @staticmethod
    def _find_layer_name(
        scenes: List[Dict[str, Any]],
        layer_type: str,
    ) -> Optional[str]:
        """Return the first non-None generator name for *layer_type*.

        Looks for ``scene["ambient_layers"][layer_type]`` first (set by
        scene_generator.py / season_adapter.py), then falls back to
        keyword-matching against the ``scene["sound"]`` field.
        """
        # Direct lookup from ambient_layers dict
        for scene in scenes:
            name = (scene.get("ambient_layers") or {}).get(layer_type)
            if name:
                return name

        # Keyword fallback (matches the original stub logic)
        keyword_map: Dict[str, str] = {
            "ambience": {
                "rain": "rain", "heavy": "heavy_rain", "wind": "wind",
            },
            "tech": {
                "crt": "crt_hum", "static": "static", "keyboard": "crt_hum",
            },
            "music": {
                "synth": "synth_drone", "bass": "deep_bass",
                "drone": "low_drone",
            },
            "fx": {
                "heartbeat": "heartbeat", "glitch": "static",
            },
        }
        kw_map = keyword_map.get(layer_type, {})
        for scene in scenes:
            sound = scene.get("sound", "").lower()
            for keyword, gen_name in kw_map.items():
                if keyword in sound:
                    return gen_name
        return None

    # ── Layer generation (delegates to ambient_audio.py generators) ────────
    def generate_ambient_layers(
        self,
        scenes: List[Dict[str, Any]],
    ) -> Dict[str, Path]:
        """Generate all available ambient layers (ambience, tech, music, fx).

        Returns only layers that were successfully generated. Callers
        that want an ambient-only mix (without narration) can pass the
        result directly to ``mix_audio_layers()``.
        """
        self._load_ambient_generators()
        duration = self._get_total_duration(scenes)

        raw: Dict[str, Optional[Path]] = {
            "ambience": self._generate_ambience_layer(scenes, duration),
            "tech": self._generate_tech_layer(scenes, duration),
            "music": self._generate_music_layer(scenes, duration),
            "fx": self._generate_fx_layer(scenes, duration),
        }
        return {k: v for k, v in raw.items() if v is not None}

    def generate_audio_layers(
        self,
        scenes: List[Dict[str, Any]],
        narration_path: Path
    ) -> Dict[str, Path]:
        """Generate and mix audio layers for full cyberpunk atmosphere"""

        self._load_ambient_generators()
        duration = self._get_total_duration(scenes)

        audio_layers: Dict[str, Optional[Path]] = {
            "narration": narration_path,
            "ambience": self._generate_ambience_layer(scenes, duration),
            "tech": self._generate_tech_layer(scenes, duration),
            "music": self._generate_music_layer(scenes, duration),
            "fx": self._generate_fx_layer(scenes, duration),
        }

        return {k: v for k, v in audio_layers.items() if v is not None}

    def _generate_ambience_layer(
        self, scenes: List[Dict[str, Any]], duration: float
    ) -> Optional[Path]:
        """Generate ambient sound layer (rain, wind, traffic)"""
        layer_name = self._find_layer_name(scenes, "ambience")
        if not layer_name:
            # Keyword fallback: check if any scene mentions ambience sounds
            keywords = {"rain", "wind", "traffic"}
            for scene in scenes:
                sound = scene.get("sound", "").lower()
                if any(k in sound for k in keywords):
                    layer_name = "rain"  # safe default
                    break
        if not layer_name:
            return None

        generator = self._AMBIENCE_GENERATORS.get(layer_name)
        if not generator:
            print(f"[Audio Pipeline] Unknown ambience generator: {layer_name}")
            return None

        out_path = self.temp_dir / f"ambience_{layer_name}.wav"
        try:
            generator(out_path, duration)
            print(f"[Audio Pipeline] Ambience layer ({layer_name}): {out_path}")
            return out_path
        except Exception as exc:
            print(f"[Audio Pipeline] Ambience generation failed ({layer_name}): {exc}")
            return None

    def _generate_tech_layer(
        self, scenes: List[Dict[str, Any]], duration: float
    ) -> Optional[Path]:
        """Generate technical sound layer (CRT, keyboard, static)"""
        layer_name = self._find_layer_name(scenes, "tech")
        if not layer_name:
            keywords = {"crt", "keyboard", "static"}
            for scene in scenes:
                sound = scene.get("sound", "").lower()
                if any(k in sound for k in keywords):
                    layer_name = "crt_hum"
                    break
        if not layer_name:
            return None

        generator = self._TECH_GENERATORS.get(layer_name)
        if not generator:
            print(f"[Audio Pipeline] Unknown tech generator: {layer_name}")
            return None

        out_path = self.temp_dir / f"tech_{layer_name}.wav"
        try:
            generator(out_path, duration)
            print(f"[Audio Pipeline] Tech layer ({layer_name}): {out_path}")
            return out_path
        except Exception as exc:
            print(f"[Audio Pipeline] Tech generation failed ({layer_name}): {exc}")
            return None

    def _generate_music_layer(
        self, scenes: List[Dict[str, Any]], duration: float
    ) -> Optional[Path]:
        """Generate music layer (synth drone, bass)"""
        layer_name = self._find_layer_name(scenes, "music")
        if not layer_name:
            keywords = {"synth", "bass", "drone"}
            for scene in scenes:
                sound = scene.get("sound", "").lower()
                if any(k in sound for k in keywords):
                    layer_name = "synth_drone"
                    break
        if not layer_name:
            return None

        generator = self._MUSIC_GENERATORS.get(layer_name)
        if not generator:
            print(f"[Audio Pipeline] Unknown music generator: {layer_name}")
            return None

        out_path = self.temp_dir / f"music_{layer_name}.wav"
        try:
            generator(out_path, duration)
            print(f"[Audio Pipeline] Music layer ({layer_name}): {out_path}")
            return out_path
        except Exception as exc:
            print(f"[Audio Pipeline] Music generation failed ({layer_name}): {exc}")
            return None

    def _generate_fx_layer(
        self, scenes: List[Dict[str, Any]], duration: float
    ) -> Optional[Path]:
        """Generate effects layer (glitch, heartbeat)"""
        layer_name = self._find_layer_name(scenes, "fx")
        if not layer_name:
            keywords = {"glitch", "heartbeat"}
            for scene in scenes:
                sound = scene.get("sound", "").lower()
                if any(k in sound for k in keywords):
                    layer_name = "heartbeat"
                    break
        if not layer_name:
            return None

        generator = self._FX_GENERATORS.get(layer_name)
        if not generator:
            print(f"[Audio Pipeline] Unknown FX generator: {layer_name}")
            return None

        out_path = self.temp_dir / f"fx_{layer_name}.wav"
        try:
            generator(out_path, duration)
            print(f"[Audio Pipeline] FX layer ({layer_name}): {out_path}")
            return out_path
        except Exception as exc:
            print(f"[Audio Pipeline] FX generation failed ({layer_name}): {exc}")
            return None

    def _create_silent_audio(self, output_path: Path, duration: float = 30.0) -> None:
        """Create silent audio placeholder using FFmpeg"""
        cmd = [
            "ffmpeg",
            "-y",
            "-f", "lavfi",
            "-i", f"anullsrc=r=44100:cl=stereo",
            "-t", str(duration),
            "-c:a", "libmp3lame",
            "-q:a", "2",
            str(output_path)
        ]

        try:
            subprocess.run(cmd, check=True, capture_output=True)
        except subprocess.CalledProcessError as e:
            print(f"[Audio Pipeline] Error creating silent audio: {e}")

    def mix_audio_layers(
        self,
        audio_layers: Dict[str, Optional[Path]],
        output_path: Path,
        mixing_levels: Optional[Dict[str, float]] = None,
    ) -> Path:
        """Mix audio layers with appropriate levels using ffmpeg amix.

        Each layer is gain-adjusted to its target dB level, then all
        layers are combined with ``amix``.  The narration track is the
        primary signal; ambient/tech/music/fx are mixed underneath.

        Falls back to a plain copy of the narration track when no
        auxiliary layers are present.
        """
        if mixing_levels is None:
            mixing_levels = {
                "narration": -3.0,
                "ambience": -12.0,
                "tech": -15.0,
                "music": -18.0,
                "fx": -6.0,
            }

        available = {
            name: path
            for name, path in audio_layers.items()
            if path is not None and path.exists()
        }

        if not available:
            raise RuntimeError("No audio layers available for mixing")

        # Fast path: only narration — no mixing needed.
        if len(available) == 1 and "narration" in available:
            import shutil
            shutil.copy2(available["narration"], output_path)
            print("[Audio Pipeline] Only narration available, skipping mix")
            return output_path

        # Build ffmpeg amix filter graph.
        inputs: List[str] = []
        filter_parts: List[str] = []
        mix_labels: List[str] = []

        for idx, (name, path) in enumerate(available.items()):
            inputs.extend(["-i", str(path)])
            db = mixing_levels.get(name, -10.0)
            gain = 10 ** (db / 20)
            filter_parts.append(
                f"[{idx}:a]aresample=44100,volume={gain:.4f}[a{idx}]"
            )
            mix_labels.append(f"[a{idx}]")

        n = len(available)
        filter_str = (
            ";".join(filter_parts)
            + ";"
            + "".join(mix_labels)
            + f"amix=inputs={n}:duration=longest:dropout_transition=0[out]"
        )

        cmd = (
            ["ffmpeg", "-y"]
            + inputs
            + [
                "-filter_complex", filter_str,
                "-map", "[out]",
                "-c:a", "libmp3lame",
                "-q:a", "2",
                str(output_path),
            ]
        )

        try:
            print(
                f"[Audio Pipeline] Mixing {n} layers: "
                f"{', '.join(available.keys())}"
            )
            subprocess.run(cmd, check=True, capture_output=True)
            print(f"[Audio Pipeline] Mixed audio: {output_path}")
            return output_path
        except subprocess.CalledProcessError as exc:
            print(f"[Audio Pipeline] FFmpeg mix failed: {exc}")
            # Fallback: copy narration if available.
            if "narration" in available:
                import shutil
                shutil.copy2(available["narration"], output_path)
                print("[Audio Pipeline] Fell back to narration-only copy")
                return output_path
            raise

    def generate_episode_audio(
        self,
        scenes: List[Dict[str, Any]],
        output_path: Path,
        voice: str = DEFAULT_VOICE,
        *,
        rate: Optional[str] = None,
        pitch: Optional[str] = None,
    ) -> Path:
        """Generate complete audio track for episode.

        ``voice`` is only consumed by the ``edge-tts`` backend. The
        voicebox backend uses ``self.voicebox_profile`` / ``self.voicebox_engine``
        / ``self.voicebox_language`` configured at construction time.

        Args:
            rate: edge-tts speech rate adjustment (e.g. ``"-10%"``).
            pitch: edge-tts pitch adjustment (e.g. ``"-5Hz"``).
        """

        # Extract and synthesize narration
        voiceover_lines = self.extract_voiceover_lines(scenes)

        if not voiceover_lines:
            print("[Audio Pipeline] No voiceover lines found, generating silent audio")
            self._create_silent_audio(output_path, duration=45)
            return output_path

        # Synthesize narration. Backend chosen by ``self.tts_engine``.
        narration_path = self.temp_dir / "narration.mp3"
        resolved = self._resolve_tts_engine()
        if resolved == "voicebox" or self.edge_tts_available:
            asyncio.run(self.synth_voice(
                voiceover_lines, narration_path, voice, rate=rate, pitch=pitch
            ))
        else:
            print("[Audio Pipeline] No TTS backend available, using silent placeholder")
            self._create_silent_audio(narration_path, duration=30)

        # Generate audio layers
        audio_layers = self.generate_audio_layers(scenes, narration_path)

        # Mix layers
        mixed_audio = self.mix_audio_layers(audio_layers, output_path)

        return mixed_audio

    def export_audio_manifest(self, audio_path: Path, output_path: Path) -> None:
        """Export audio manifest for tracking"""
        manifest = {
            "path": str(audio_path),
            "exists": audio_path.exists(),
            "size_bytes": audio_path.stat().st_size if audio_path.exists() else 0,
            "duration_seconds": self._get_audio_duration(audio_path) if audio_path.exists() else 0
        }

        with open(output_path, 'w', encoding='utf-8') as f:
            json.dump(manifest, f, indent=2, ensure_ascii=False)

    def _get_audio_duration(self, audio_path: Path) -> float:
        """Get audio duration using FFprobe"""
        try:
            cmd = [
                "ffprobe",
                "-v", "quiet",
                "-show_entries", "format=duration",
                "-of", "default=noprint_wrappers=1:nokey=1",
                str(audio_path)
            ]
            result = subprocess.run(cmd, capture_output=True, text=True, check=True)
            return float(result.stdout.strip())
        except:
            return 0.0


def main():
    """CLI interface for audio generation"""
    import argparse

    parser = argparse.ArgumentParser(description="Generate audio for episode")
    parser.add_argument("--scenes", required=True, help="Path to scenes JSON")
    parser.add_argument("--output", required=True, help="Path to output audio file")
    parser.add_argument("--config", default="config", help="Path to config directory")
    parser.add_argument(
        "--voice",
        default=AudioPipeline.DEFAULT_VOICE,
        help="TTS voice (edge-tts only)",
    )
    parser.add_argument(
        "--tts-engine",
        default="edge",
        choices=list(AudioPipeline.VALID_TTS_ENGINES),
        help="TTS backend: 'edge' (default), 'voicebox' (local server), "
             "or 'auto' (voicebox if /health is reachable, else edge). "
             "VOICEBOX_* env vars act as defaults.",
    )
    parser.add_argument("--voicebox-url", default=None, help="Override VOICEBOX_URL")
    parser.add_argument(
        "--voicebox-profile", default=None, help="Override VOICEBOX_PROFILE"
    )
    parser.add_argument(
        "--voicebox-engine", default=None, help="Override VOICEBOX_ENGINE"
    )
    parser.add_argument(
        "--voicebox-language", default=None, help="Override VOICEBOX_LANGUAGE"
    )
    parser.add_argument(
        "--no-voicebox-fallback",
        action="store_true",
        help="Disable silent fallback to edge-tts when voicebox is unreachable or fails.",
    )
    parser.add_argument(
        "--edge-rate",
        default=None,
        help="edge-tts speech rate adjustment (e.g. '-10%%'). Ignored by voicebox.",
    )
    parser.add_argument(
        "--edge-pitch",
        default=None,
        help="edge-tts pitch adjustment (e.g. '-5Hz'). Ignored by voicebox.",
    )

    args = parser.parse_args()

    base_path = Path(__file__).resolve().parent.parent
    config_path = base_path / args.config
    scenes_path = Path(args.scenes)
    output_path = Path(args.output)

    pipeline = AudioPipeline(
        config_path,
        base_path,
        tts_engine=args.tts_engine,
        voicebox_url=args.voicebox_url,
        voicebox_profile=args.voicebox_profile,
        voicebox_engine=args.voicebox_engine,
        voicebox_language=args.voicebox_language,
        voicebox_fallback=not args.no_voicebox_fallback,
    )

    # Load scenes
    scenes = pipeline.load_scenes(scenes_path)

    # Generate audio
    audio_path = pipeline.generate_episode_audio(
        scenes, output_path, voice=args.voice,
        rate=args.edge_rate, pitch=args.edge_pitch,
    )

    # Export manifest
    manifest_path = output_path.parent / "audio_manifest.json"
    pipeline.export_audio_manifest(audio_path, manifest_path)

    print(f"[Audio Pipeline] Complete. Audio saved to: {audio_path}")


if __name__ == "__main__":
    main()
