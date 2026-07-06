#!/usr/bin/env python3
"""
Orchestrator - Master pipeline controller for GREY//GHOST episode production
"""

from __future__ import annotations

import argparse
import json
import sys
import traceback
from pathlib import Path
from typing import Any, Dict, List, Optional

# Import pipeline components
sys.path.insert(0, str(Path(__file__).parent))

from scene_generator import SceneGenerator
from prompt_builder import PromptBuilder
from image_pipeline import ImagePipeline
from audio_pipeline import AudioPipeline
from compositor import Compositor

try:
    from i2v_builder import I2VBuilder, BuildConfig, scenes_data_to_contexts, load_template
    I2V_BUILDER_AVAILABLE = True
except ImportError:  # pragma: no cover - the module is optional
    I2V_BUILDER_AVAILABLE = False


class EpisodeOrchestrator:
    """Master controller for episode production pipeline"""

    def __init__(
        self,
        project_base: Path,
        *,
        tts_engine: str = "edge",
        voicebox_url: Optional[str] = None,
        voicebox_profile: Optional[str] = None,
        voicebox_engine: Optional[str] = None,
        voicebox_language: Optional[str] = None,
        voicebox_fallback: bool = True,
    ):
        self.project_base = project_base
        self.config_base = project_base / "config"
        self.episodes_base = project_base / "episodes"
        self.pipeline_base = project_base / "pipeline"

        # Initialize pipeline components
        self.scene_generator = SceneGenerator(self.config_base)
        self.prompt_builder = PromptBuilder(self.config_base)
        self.image_pipeline = ImagePipeline(self.config_base, project_base)
        self.audio_pipeline = AudioPipeline(
            self.config_base,
            project_base,
            tts_engine=tts_engine,
            voicebox_url=voicebox_url,
            voicebox_profile=voicebox_profile,
            voicebox_engine=voicebox_engine,
            voicebox_language=voicebox_language,
            voicebox_fallback=voicebox_fallback,
        )
        self.compositor = Compositor(self.config_base, project_base)

    def produce_episode(
        self,
        episode_id: str,
        skip_image_generation: bool = False,
        skip_audio_generation: bool = False,
        enable_i2v_prompts: bool = False,
        i2v_template_path: Optional[Path] = None,
        i2v_style: str = "anime_2d",
        i2v_motion: str = "moderate",
        i2v_camera: str = "dolly_forward",
        voice: str = AudioPipeline.DEFAULT_VOICE,
        edge_rate: Optional[str] = None,
        edge_pitch: Optional[str] = None,
        image_service: str = ImagePipeline.DEFAULT_IMAGE_SERVICE,
    ) -> dict:
        """Execute complete episode production pipeline"""

        print(f"[Orchestrator] Starting production for Episode {episode_id}")
        print("=" * 60)

        episode_dir = self.episodes_base / f"EP{episode_id}"
        script_path = episode_dir / "script.json"

        if not script_path.exists():
            raise FileNotFoundError(f"Episode script not found: {script_path}")

        results: Dict[str, Any] = {
            "episode_id": episode_id,
            "episode_dir": str(episode_dir),
            "stages": {},
        }

        # Stage 1: Scene Generation
        print(f"\n[Stage 1/5] Scene Generation")
        print("-" * 60)
        try:
            episode_script = self.scene_generator.load_episode_script(script_path)
            scenes = self.scene_generator.generate_scenes(episode_script)

            scenes_output = episode_dir / "scenes_data.json"
            self.scene_generator.export_scene_data(scenes, scenes_output)

            summary = self.scene_generator.generate_summary(episode_script)
            results["stages"]["scene_generation"] = {
                "status": "success",
                "scenes_count": len(scenes),
                "total_duration": summary["total_duration"],
                "scenes_data": str(scenes_output),
            }

            print(f"✓ Generated {len(scenes)} scenes")
            print(f"✓ Total duration: {summary['total_duration']} seconds")

        except Exception as e:
            print(f"✗ Scene generation failed: {e}")
            results["stages"]["scene_generation"] = {"status": "failed", "error": str(e)}
            return results

        # Stage 2: Prompt Building
        print(f"\n[Stage 2/5] Prompt Building")
        print("-" * 60)
        try:
            prompts = self.prompt_builder.build_prompts_for_episode(scenes)

            prompts_output = episode_dir / "enhanced_prompts.json"
            self.prompt_builder.export_prompts(prompts, prompts_output)

            results["stages"]["prompt_building"] = {
                "status": "success",
                "prompts_count": len(prompts),
                "prompts_file": str(prompts_output),
            }

            print(f"✓ Built {len(prompts)} enhanced prompts")

        except Exception as e:
            print(f"✗ Prompt building failed: {e}")
            results["stages"]["prompt_building"] = {"status": "failed", "error": str(e)}
            return results

        # Stage 3: Image Generation
        print(f"\n[Stage 3/5] Image Generation")
        print("-" * 60)

        if skip_image_generation:
            print("⊘ Skipping image generation (as requested)")
            try:
                images = self.compositor.load_images(episode_dir)
                results["stages"]["image_generation"] = {
                    "status": "skipped",
                    "existing_images": len(images),
                    "message": "Using existing images",
                }
                print(f"✓ Found {len(images)} existing images")
            except Exception as e:
                print(f"✗ No existing images found: {e}")
                results["stages"]["image_generation"] = {
                    "status": "failed",
                    "error": f"No existing images and generation skipped: {e}",
                }
                return results
        else:
            try:
                image_paths = self.image_pipeline.generate_episode_images(
                    prompts,
                    service=image_service,
                    width=1080,
                    height=1920,
                )

                final_image_paths = self.image_pipeline.copy_images_to_assets(image_paths, episode_dir)

                manifest_path = episode_dir / "image_manifest.json"
                self.image_pipeline.export_image_manifest(final_image_paths, manifest_path)

                results["stages"]["image_generation"] = {
                    "status": "success",
                    "images_generated": len(final_image_paths),
                    "manifest": str(manifest_path),
                }

                print(f"✓ Generated {len(final_image_paths)} scene images")

            except Exception as e:
                print(f"✗ Image generation failed: {e}")
                results["stages"]["image_generation"] = {"status": "failed", "error": str(e)}
                return results

        # Load images for downstream stages
        try:
            images = self.compositor.load_images(episode_dir)
        except Exception as e:
            print(f"✗ Failed to load images: {e}")
            results["stages"]["image_generation"] = {"status": "failed", "error": f"Image load failed: {e}"}
            return results

        # Stage 4: Audio Generation
        print(f"\n[Stage 4/5] Audio Generation")
        print("-" * 60)

        audio_path: Optional[Path] = None
        if skip_audio_generation:
            print("⊘ Skipping audio generation (as requested)")
            results["stages"]["audio_generation"] = {
                "status": "skipped",
                "message": "Audio generation skipped",
            }
        else:
            try:
                audio_output = episode_dir / "narration.mp3"
                audio_path = self.audio_pipeline.generate_episode_audio(
                    scenes,
                    audio_output,
                    voice=voice,
                    rate=edge_rate,
                    pitch=edge_pitch,
                )

                manifest_path = episode_dir / "audio_manifest.json"
                self.audio_pipeline.export_audio_manifest(audio_path, manifest_path)

                results["stages"]["audio_generation"] = {
                    "status": "success",
                    "audio_path": str(audio_path),
                    "manifest": str(manifest_path),
                }

                print(f"✓ Generated audio track")

            except Exception as e:
                print(f"✗ Audio generation failed: {e}")
                results["stages"]["audio_generation"] = {
                    "status": "failed",
                    "error": str(e),
                    "message": "Continuing without audio",
                }
                print("⊘ Continuing without audio")

        # Stage 3.5 (optional): cinematic i2v prompts
        # Backwards-compat: passing --image-service i2v:<something> also enables this stage.
        if image_service and image_service.startswith("i2v:"):
            enable_i2v_prompts = True
        if enable_i2v_prompts:
            print(f"\n[Stage 3.5/5] Cinematic i2v Prompts")
            print("-" * 60)
            i2v_result = self._build_i2v_prompts(
                scenes=scenes,
                episode_dir=episode_dir,
                episode_id=episode_id,
                template_path=i2v_template_path,
                style=i2v_style,
                motion=i2v_motion,
                camera=i2v_camera,
            )
            results["stages"]["i2v_prompts"] = i2v_result
            if i2v_result["status"] == "success":
                print(f"✓ Wrote {i2v_result['prompt_count']} i2v prompts → {i2v_result['manifest']}")
            elif i2v_result["status"] == "skipped":
                print(f"⊘ Skipped ({i2v_result.get('reason', 'n/a')})")
            else:
                print(f"✗ Failed: {i2v_result.get('error', 'unknown')}")

        # Stage 5: Composition
        print(f"\n[Stage 5/5] Video Composition")
        print("-" * 60)
        try:
            video_output = episode_dir / "final.mp4"
            video_path = self.compositor.compose_episode(
                scenes,
                images,
                audio_path,
                video_output,
                width=1080,
                height=1920,
                fps=24,
            )

            manifest_path = episode_dir / "composition_manifest.json"
            self.compositor.export_composition_manifest(video_path, manifest_path)

            results["stages"]["composition"] = {
                "status": "success",
                "video_path": str(video_path),
                "manifest": str(manifest_path),
            }

            print(f"✓ Composed final video")
            print(f"✓ Output: {video_path}")

        except Exception as e:
            print(f"✗ Composition failed: {e}")
            results["stages"]["composition"] = {"status": "failed", "error": str(e)}
            return results

        # Final summary
        print(f"\n[Orchestrator] Episode {episode_id} Production Complete")
        print("=" * 60)
        print(f"✓ Video: {video_path}")
        print(f"✓ Duration: {results['stages']['scene_generation']['total_duration']} seconds")
        print(f"✓ Scenes: {results['stages']['scene_generation']['scenes_count']}")

        results["overall_status"] = "success"
        results["final_video"] = str(video_path)

        return results

    def _build_i2v_prompts(
        self,
        scenes: List[Dict[str, Any]],
        episode_dir: Path,
        episode_id: str,
        template_path: Optional[Path] = None,
        style: str = "anime_2d",
        motion: str = "moderate",
        camera: str = "dolly_forward",
    ) -> Dict[str, Any]:
        """Build a cinematic i2v prompt manifest alongside the episode.

        Uses ``prompts/i2v-cinematic.yaml`` (overridable via ``template_path``).
        Produces ``<episode>/i2v_prompts.json`` for downstream i2v model clients
        (Runway, Veo, Kling, Hailuo, etc.).
        """
        if not I2V_BUILDER_AVAILABLE:
            return {"status": "skipped", "reason": "i2v_builder module unavailable"}
        try:
            resolved_template = (
                template_path
                if template_path is not None
                else (self.project_base / "prompts" / "i2v-cinematic.yaml")
            )
            template = load_template(resolved_template)
            builder = I2VBuilder(template)
            config = BuildConfig(style=style, motion=motion, camera=camera)
            image_dir = episode_dir / "assets"
            contexts = scenes_data_to_contexts(scenes, image_dir=image_dir)
            manifest = builder.render_episode(contexts, config, episode_id=episode_id)
            output = episode_dir / "i2v_prompts.json"
            output.write_text(
                json.dumps(manifest, indent=2, ensure_ascii=False),
                encoding="utf-8",
            )
            return {
                "status": "success",
                "prompt_count": len(manifest["scenes"]),
                "manifest": str(output),
                "template": str(resolved_template),
            }
        except Exception as e:
            traceback.print_exc(file=sys.stderr)
            return {"status": "failed", "error": str(e), "error_type": type(e).__name__}

    def export_production_report(self, results: dict, output_path: Path) -> None:
        """Export production report to JSON"""
        output_path.parent.mkdir(parents=True, exist_ok=True)
        with open(output_path, 'w', encoding='utf-8') as f:
            json.dump(results, f, indent=2, ensure_ascii=False)
        print(f"\n[Orchestrator] Production report saved to: {output_path}")


def main():
    """CLI interface for episode production"""
    parser = argparse.ArgumentParser(
        description="GREY//GHOST Episode Production Orchestrator",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  # Produce complete episode
  python orchestrator.py --episode 001

  # Produce with existing images, skip generation
  python orchestrator.py --episode 001 --skip-images

  # Produce with existing audio, skip generation
  python orchestrator.py --episode 001 --skip-audio

  # Use specific TTS voice
  python orchestrator.py --episode 001 --voice en-GB-SoniaNeural

  # Also render cinematic i2v prompts alongside the episode
  python orchestrator.py --episode 001 --skip-images --enable-i2v-prompts

  # Custom i2v presets
  python orchestrator.py --episode 008 --skip-images \\
      --enable-i2v-prompts --i2v-style anime_2d \\
      --i2v-motion subtle --i2v-camera static
        """,
    )

    parser.add_argument(
        "--episode",
        required=True,
        help="Episode ID (e.g., '001' for EP001)",
    )
    parser.add_argument(
        "--project-base",
        default=".",
        help="Project base directory (default: current directory)",
    )
    parser.add_argument(
        "--skip-images",
        action="store_true",
        help="Skip image generation, use existing images",
    )
    parser.add_argument(
        "--skip-audio",
        action="store_true",
        help="Skip audio generation, use existing audio",
    )
    parser.add_argument(
        "--voice",
        default=AudioPipeline.DEFAULT_VOICE,
        help=f"TTS voice for edge-tts (default: {AudioPipeline.DEFAULT_VOICE}); ignored when --tts-engine=voicebox",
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
    parser.add_argument(
        "--tts-engine",
        default="edge",
        choices=list(AudioPipeline.VALID_TTS_ENGINES),
        help="TTS backend: edge (default), voicebox (local FastAPI), or auto.",
    )
    parser.add_argument("--voicebox-url", default=None, help="Override VOICEBOX_URL (default: http://127.0.0.1:17493)")
    parser.add_argument("--voicebox-profile", default=None, help="Voicebox profile name or id")
    parser.add_argument("--voicebox-engine", default=None, help="Voicebox engine: kokoro|qwen|chatterbox|... (default: kokoro)")
    parser.add_argument("--voicebox-language", default=None, help="Voicebox language code (default: en)")
    parser.add_argument(
        "--no-voicebox-fallback",
        action="store_true",
        help="Disable silent fallback to edge-tts when voicebox is unreachable or fails.",
    )
    parser.add_argument(
        "--image-service",
        default=ImagePipeline.DEFAULT_IMAGE_SERVICE,
        help=f"Image generation service (default: {ImagePipeline.DEFAULT_IMAGE_SERVICE})",
    )
    parser.add_argument(
        "--enable-i2v-prompts",
        action="store_true",
        help="Render cinematic i2v_prompts.json alongside the episode "
             "using prompts/i2v-cinematic.yaml",
    )
    parser.add_argument(
        "--i2v-style",
        default="anime_2d",
        help="i2v style preset (default: anime_2d). Allowed values come from "
             "the YAML's `styles:` block; the CLI does not enforce them.",
    )
    parser.add_argument(
        "--i2v-motion",
        default="moderate",
        help="i2v default motion intensity (default: moderate). Per-scene "
             "auto selection may override when the clip is very short.",
    )
    parser.add_argument(
        "--i2v-camera",
        default="dolly_forward",
        help="i2v default camera movement (default: dolly_forward). Per-scene "
             "keyword detection may pick a more specific preset.",
    )
    parser.add_argument(
        "--i2v-template",
        default=None,
        help="Optional override path to the i2v YAML template "
             "(defaults to prompts/i2v-cinematic.yaml)",
    )
    parser.add_argument(
        "--report",
        help="Path to export production report JSON",
    )

    args = parser.parse_args()

    # Initialize orchestrator
    project_base = Path(args.project_base).resolve()
    orchestrator = EpisodeOrchestrator(
        project_base,
        tts_engine=args.tts_engine,
        voicebox_url=args.voicebox_url,
        voicebox_profile=args.voicebox_profile,
        voicebox_engine=args.voicebox_engine,
        voicebox_language=args.voicebox_language,
        voicebox_fallback=not args.no_voicebox_fallback,
    )

    # Produce episode
    try:
        results = orchestrator.produce_episode(
            episode_id=args.episode,
            skip_image_generation=args.skip_images,
            skip_audio_generation=args.skip_audio,
            enable_i2v_prompts=args.enable_i2v_prompts,
            i2v_template_path=Path(args.i2v_template).resolve() if args.i2v_template else None,
            i2v_style=args.i2v_style,
            i2v_motion=args.i2v_motion,
            i2v_camera=args.i2v_camera,
            voice=args.voice,
            edge_rate=args.edge_rate,
            edge_pitch=args.edge_pitch,
            image_service=args.image_service,
        )

        if args.report:
            report_path = Path(args.report)
            orchestrator.export_production_report(results, report_path)

        if results["overall_status"] == "success":
            print(f"\n✓ Episode EP{args.episode} production completed successfully!")
            sys.exit(0)
        else:
            print(f"\n✗ Episode EP{args.episode} production failed")
            sys.exit(1)

    except KeyboardInterrupt:
        print("\n\n[Orchestrator] Production interrupted by user")
        sys.exit(130)
    except Exception as e:
        print(f"\n[Orchestrator] Fatal error: {e}")
        import traceback
        traceback.print_exc()
        sys.exit(1)


if __name__ == "__main__":
    main()
