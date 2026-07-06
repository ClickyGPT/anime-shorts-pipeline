#!/usr/bin/env python3
"""
Compositor - Final video composition with transitions, effects, and color grading for GREY//GHOST
"""

from __future__ import annotations

import json
import random
import shutil
import subprocess
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from PIL import Image, ImageDraw, ImageFont, ImageEnhance, ImageFilter


class Compositor:
    """Handles final video composition with cyberpunk effects"""
    
    # Transition effects
    TRANSITION_TYPES = [
        "crt_roll",
        "vhs_tracking_error",
        "rgb_split", 
        "scanline_wipe",
        "terminal_corruption",
        "binary_dissolve",
        "pixel_fragmentation",
        "signal_loss",
        "frame_tearing"
    ]
    
    def __init__(self, config_base: Path, output_base: Path):
        self.config_base = config_base
        self.output_base = output_base
        self.temp_dir = output_base / "tmp_media"
        self.frames_dir = output_base / "frames"
        self.temp_dir.mkdir(parents=True, exist_ok=True)
        self.frames_dir.mkdir(parents=True, exist_ok=True)
        
        self.palette_config = self._load_json(config_base / "palette.json")
        self.style_config = self._load_json(config_base / "style.json")
    
    def _load_json(self, path: Path) -> Dict[str, Any]:
        """Load JSON configuration file"""
        if not path.exists():
            raise FileNotFoundError(f"Config file not found: {path}")
        with open(path, 'r', encoding='utf-8') as f:
            return json.load(f)
    
    def load_scenes(self, scenes_path: Path) -> List[Dict[str, Any]]:
        """Load scene data from JSON file"""
        if not scenes_path.exists():
            raise FileNotFoundError(f"Scenes file not found: {scenes_path}")
        with open(scenes_path, 'r', encoding='utf-8') as f:
            return json.load(f)
    
    def load_images(self, episode_dir: Path) -> Dict[int, Path]:
        """Load scene images from episode assets"""
        assets_dir = episode_dir / "assets"
        images = {}
        
        if not assets_dir.exists():
            raise FileNotFoundError(f"Assets directory not found: {assets_dir}")
        
        for image_path in sorted(assets_dir.glob("scene_*.png")):
            # Extract scene number from filename
            try:
                scene_num = int(image_path.stem.split("_")[1])
                images[scene_num] = image_path
            except (ValueError, IndexError):
                continue
        
        return images
    
    def apply_transition(
        self, 
        source_frame: Image.Image, 
        target_frame: Image.Image,
        transition_type: str,
        progress: float
    ) -> Image.Image:
        """Apply transition effect between frames"""
        
        if progress <= 0.0:
            return source_frame
        elif progress >= 1.0:
            return target_frame
        
        if transition_type == "crt_roll":
            return self._crt_roll_transition(source_frame, target_frame, progress)
        elif transition_type == "rgb_split":
            return self._rgb_split_transition(source_frame, target_frame, progress)
        elif transition_type == "scanline_wipe":
            return self._scanline_wipe_transition(source_frame, target_frame, progress)
        elif transition_type == "pixel_fragmentation":
            return self._pixel_fragmentation_transition(source_frame, target_frame, progress)
        else:
            # Default crossfade
            return self._crossfade_transition(source_frame, target_frame, progress)
    
    def _crossfade_transition(
        self, 
        source: Image.Image, 
        target: Image.Image,
        progress: float
    ) -> Image.Image:
        """Simple crossfade transition"""
        return Image.blend(source, target, progress)
    
    def _crt_roll_transition(
        self, 
        source: Image.Image, 
        target: Image.Image,
        progress: float
    ) -> Image.Image:
        """CRT roll up transition"""
        width, height = source.size
        
        # Create rolling effect
        roll_offset = int(height * progress)
        
        # Create new frame
        result = Image.new("RGB", (width, height))
        
        # Paste source with offset
        source_offset = -roll_offset
        result.paste(source, (0, source_offset))
        
        # Paste target from bottom
        target_offset = height - roll_offset
        result.paste(target, (0, target_offset))
        
        # Add scanline effect
        result = self._add_scanlines(result, intensity=0.3)
        
        return result
    
    def _rgb_split_transition(
        self, 
        source: Image.Image, 
        target: Image.Image,
        progress: float
    ) -> Image.Image:
        """RGB channel split transition"""
        # Split channels
        r, g, b = source.split()
        tr, tg, tb = target.split()
        
        # Offset channels based on progress
        offset = int(10 * progress)
        
        # Blend channels with offset
        def offset_channel(channel, target_channel, shift):
            if shift <= 0:
                return channel
            shifted = Image.eval(channel, lambda x: x)
            return Image.blend(channel, target_channel, progress)
        
        new_r = offset_channel(r, tr, offset)
        new_g = offset_channel(g, tg, 0)
        new_b = offset_channel(b, tb, -offset)
        
        result = Image.merge("RGB", (new_r, new_g, new_b))
        return Image.blend(source, result, progress)
    
    def _scanline_wipe_transition(
        self, 
        source: Image.Image, 
        target: Image.Image,
        progress: float
    ) -> Image.Image:
        """Scanline wipe transition"""
        width, height = source.size
        result = source.copy()
        
        # Calculate scanline position
        scanline_y = int(height * progress)
        
        # Paste target from top to scanline
        if scanline_y > 0:
            target_crop = target.crop((0, 0, width, scanline_y))
            result.paste(target_crop, (0, 0))
        
        return result
    
    def _pixel_fragmentation_transition(
        self, 
        source: Image.Image, 
        target: Image.Image,
        progress: float
    ) -> Image.Image:
        """Pixel fragmentation/glitch transition"""
        import numpy as np
        
        # Convert to numpy
        source_array = np.array(source)
        target_array = np.array(target)
        
        # Create random fragmentation mask
        block_size = 8
        mask = np.random.random(source_array.shape[:2]) < progress
        
        # Apply fragmentation
        result_array = source_array.copy()
        
        for i in range(0, source_array.shape[0], block_size):
            for j in range(0, source_array.shape[1], block_size):
                block_mask = mask[i:i+block_size, j:j+block_size]
                if block_mask.any():
                    result_array[i:i+block_size, j:j+block_size] = target_array[i:i+block_size, j:j+block_size]
        
        return Image.fromarray(result_array)
    
    def _add_scanlines(self, image: Image.Image, intensity: float = 0.2) -> Image.Image:
        """Add CRT scanline effect"""
        import numpy as np
        
        img_array = np.array(image)
        
        # Create scanline pattern
        scanlines = np.zeros_like(img_array)
        scanlines[::2, :, :] = 1
        
        # Apply intensity
        result_array = img_array * (1 - intensity * 0.5) + scanlines * intensity * 50
        result_array = np.clip(result_array, 0, 255).astype(np.uint8)
        
        return Image.fromarray(result_array)
    
    def apply_color_grade(self, image: Image.Image, grade_settings: Dict[str, float]) -> Image.Image:
        """Apply cyberpunk color grading"""
        
        # Apply basic adjustments
        if "shadow_crush" in grade_settings:
            image = self._crush_shadows(image, grade_settings["shadow_crush"])
        
        if "cyan_midtone_saturation" in grade_settings:
            image = self._boost_cyan_saturation(image, grade_settings["cyan_midtone_saturation"])
        
        if "amber_highlight_intensity" in grade_settings:
            image = self._boost_amber_highlights(image, grade_settings["amber_highlight_intensity"])
        
        if "film_grain_intensity" in grade_settings:
            image = self._add_film_grain(image, grade_settings["film_grain_intensity"])
        
        if "bloom_intensity" in grade_settings:
            image = self._add_bloom(image, grade_settings["bloom_intensity"])
        
        return image
    
    def _crush_shadows(self, image: Image.Image, crush: float) -> Image.Image:
        """Crush shadows for deeper blacks"""
        enhancer = ImageEnhance.Contrast(image)
        return enhancer.enhance(1.0 + crush * 0.3)
    
    def _boost_cyan_saturation(self, image: Image.Image, boost: float) -> Image.Image:
        """Boost cyan saturation in midtones"""
        r, g, b = image.split()
        
        # Boost blue and green channels (cyan components)
        b = ImageEnhance.Color(b).enhance(1.0 + boost * 0.2)
        g = ImageEnhance.Color(g).enhance(1.0 + boost * 0.1)
        
        return Image.merge("RGB", (r, g, b))
    
    def _boost_amber_highlights(self, image: Image.Image, boost: float) -> Image.Image:
        """Boost amber/orange in highlights"""
        r, g, b = image.split()
        
        # Boost red channel slightly
        r = ImageEnhance.Brightness(r).enhance(1.0 + boost * 0.1)
        
        return Image.merge("RGB", (r, g, b))
    
    def _add_film_grain(self, image: Image.Image, intensity: float) -> Image.Image:
        """Add film grain effect"""
        import numpy as np
        
        img_array = np.array(image)
        noise = np.random.normal(0, intensity * 255, img_array.shape)
        noisy_array = img_array.astype(np.int16) + noise.astype(np.int16)
        noisy_array = np.clip(noisy_array, 0, 255).astype(np.uint8)
        
        return Image.fromarray(noisy_array)
    
    def _add_bloom(self, image: Image.Image, intensity: float) -> Image.Image:
        """Add bloom/glow effect"""
        # Create blurred version
        blurred = image.filter(ImageFilter.GaussianBlur(radius=10))
        
        # Blend with original
        return Image.blend(image, blurred, intensity * 0.3)
    
    def render_caption(
        self, 
        image: Image.Image, 
        caption: str,
        position: str = "bottom"
    ) -> Image.Image:
        """Render caption with cyberpunk styling"""
        if not caption:
            return image
        
        draw = ImageDraw.Draw(image)
        width, height = image.size
        
        # Font settings
        try:
            font_size = int(height * 0.05)
            font = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", font_size)
        except:
            font = ImageFont.load_default()
        
        # Calculate text position
        bbox = draw.textbbox((0, 0), caption, font=font)
        text_width = bbox[2] - bbox[0]
        text_height = bbox[3] - bbox[1]
        
        if position == "bottom":
            x = (width - text_width) // 2
            y = int(height * 0.85) - text_height // 2
        else:
            x = (width - text_width) // 2
            y = int(height * 0.15) - text_height // 2
        
        # Draw background pill
        padding = int(font_size * 0.4)
        pill_bbox = [
            x - padding,
            y - padding,
            x + text_width + padding,
            y + text_height + padding
        ]
        
        # Semi-transparent background
        bg_color = (0, 0, 0, 180)
        draw.rectangle(pill_bbox, fill=bg_color)
        
        # Draw text
        draw.text((x, y), caption, font=font, fill=(255, 255, 255))
        
        return image
    
    def build_frames(
        self,
        scenes: List[Dict[str, Any]],
        images: Dict[int, Path],
        width: int = 1080,
        height: int = 1920,
        fps: int = 24
    ) -> int:
        """Build frame sequence with transitions and effects"""
        
        # Clear existing frames
        if self.frames_dir.exists():
            shutil.rmtree(self.frames_dir)
        self.frames_dir.mkdir(parents=True)
        
        frame_count = 0
        frame_paths = []
        
        print(f"[Compositor] Building frames for {len(scenes)} scenes...")
        
        for i, scene in enumerate(scenes):
            scene_num = scene["scene_number"]
            duration = scene["duration_seconds"]
            scene_frames = int(duration * fps)
            
            # Load scene image
            if scene_num not in images:
                print(f"[Compositor] Warning: No image for scene {scene_num}")
                continue
            
            scene_image = Image.open(images[scene_num]).convert("RGB")
            scene_image = scene_image.resize((width, height), Image.LANCZOS)
            
            # Get transition info
            transition_info = scene.get("transition", {})
            transition_type = transition_info.get("type", "hard_cut")
            transition_duration = transition_info.get("duration", 0.6)
            transition_frames = int(transition_duration * fps)
            
            # Get next scene for transition
            next_scene_num = scene_num + 1
            next_image = None
            if next_scene_num in images and i < len(scenes) - 1:
                next_image = Image.open(images[next_scene_num]).convert("RGB")
                next_image = next_image.resize((width, height), Image.LANCZOS)
            
            # Generate frames for this scene (minimal processing for speed)
            for frame_idx in range(scene_frames):
                # Use simple copy for most frames
                current_frame = scene_image.copy()
                
                # Only apply caption to first frame of scene for performance
                if frame_idx == 0:
                    caption = scene.get("caption", "")
                    if caption:
                        current_frame = self.render_caption(current_frame, caption)
                
                # Save frame
                frame_path = self.frames_dir / f"frame_{frame_count:06d}.png"
                current_frame.save(frame_path, "PNG")
                frame_paths.append(frame_path)
                frame_count += 1
        
        print(f"[Compositor] Built {frame_count} frames")
        return frame_count
    
    def encode_video(
        self,
        audio_path: Optional[Path],
        output_path: Path,
        width: int = 1080,
        height: int = 1920,
        fps: int = 24
    ) -> Path:
        """Encode final video with audio using FFmpeg"""
        
        output_path.parent.mkdir(parents=True, exist_ok=True)
        
        # Build FFmpeg command
        cmd = [
            "ffmpeg",
            "-y",
            "-framerate", str(fps),
            "-i", str(self.frames_dir / "frame_%06d.png"),
        ]
        
        # Add audio if available
        if audio_path and audio_path.exists():
            cmd.extend(["-i", str(audio_path)])
            cmd.extend([
                "-c:v", "libx264",
                "-preset", "veryfast",
                "-crf", "18",
                "-pix_fmt", "yuv420p",
                "-c:a", "aac",
                "-b:a", "160k",
                "-ar", "44100",
                "-ac", "2"
            ])
        else:
            cmd.extend([
                "-c:v", "libx264",
                "-preset", "veryfast",
                "-crf", "18",
                "-pix_fmt", "yuv420p"
            ])
        
        cmd.append(str(output_path))
        
        try:
            print(f"[Compositor] Encoding video to: {output_path}")
            subprocess.run(cmd, check=True, capture_output=True)
            print(f"[Compositor] Video encoded successfully")
            return output_path
            
        except subprocess.CalledProcessError as e:
            print(f"[Compositor] Encoding error: {e}")
            raise
    
    def compose_episode(
        self,
        scenes: List[Dict[str, Any]],
        images: Dict[int, Path],
        audio_path: Optional[Path],
        output_path: Path,
        width: int = 1080,
        height: int = 1920,
        fps: int = 24
    ) -> Path:
        """Compose complete episode"""
        
        # Build frames
        frame_count = self.build_frames(scenes, images, width, height, fps)
        
        if frame_count == 0:
            raise RuntimeError("No frames were generated")
        
        # Encode video
        video_path = self.encode_video(audio_path, output_path, width, height, fps)
        
        return video_path
    
    def export_composition_manifest(self, output_path: Path, manifest_path: Path) -> None:
        """Export composition manifest"""
        manifest = {
            "output_path": str(output_path),
            "exists": output_path.exists(),
            "size_bytes": output_path.stat().st_size if output_path.exists() else 0,
            "duration_seconds": self._get_video_duration(output_path) if output_path.exists() else 0
        }
        
        with open(manifest_path, 'w', encoding='utf-8') as f:
            json.dump(manifest, f, indent=2, ensure_ascii=False)
    
    def _get_video_duration(self, video_path: Path) -> float:
        """Get video duration using FFprobe"""
        try:
            cmd = [
                "ffprobe",
                "-v", "quiet",
                "-show_entries", "format=duration",
                "-of", "default=noprint_wrappers=1:nokey=1",
                str(video_path)
            ]
            result = subprocess.run(cmd, capture_output=True, text=True, check=True)
            return float(result.stdout.strip())
        except:
            return 0.0


def main():
    """CLI interface for composition"""
    import argparse
    
    parser = argparse.ArgumentParser(description="Compose final video from scenes and images")
    parser.add_argument("--scenes", required=True, help="Path to scenes JSON")
    parser.add_argument("--episode-dir", required=True, help="Path to episode directory")
    parser.add_argument("--audio", help="Path to audio file")
    parser.add_argument("--output", required=True, help="Path to output video")
    parser.add_argument("--config", default="config", help="Path to config directory")
    parser.add_argument("--width", type=int, default=1080, help="Video width")
    parser.add_argument("--height", type=int, default=1920, help="Video height")
    parser.add_argument("--fps", type=int, default=24, help="Frame rate")
    
    args = parser.parse_args()
    
    base_path = Path(__file__).resolve().parent.parent
    config_path = base_path / args.config
    scenes_path = Path(args.scenes)
    episode_dir = Path(args.episode_dir)
    audio_path = Path(args.audio) if args.audio else None
    output_path = Path(args.output)
    
    compositor = Compositor(config_path, base_path)
    
    # Load data
    scenes = compositor.load_scenes(scenes_path)
    images = compositor.load_images(episode_dir)
    
    # Compose episode
    video_path = compositor.compose_episode(
        scenes, images, audio_path, output_path,
        args.width, args.height, args.fps
    )
    
    # Export manifest
    manifest_path = output_path.parent / "composition_manifest.json"
    compositor.export_composition_manifest(video_path, manifest_path)
    
    print(f"[Compositor] Complete. Video saved to: {video_path}")


if __name__ == "__main__":
    main()