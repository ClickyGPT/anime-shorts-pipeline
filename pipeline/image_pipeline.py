#!/usr/bin/env python3
"""
Image Pipeline - Handles AI image generation and processing for GREY//GHOST episodes
"""

from __future__ import annotations

import asyncio
import json
import random
import time
import urllib.request
import urllib.parse
from pathlib import Path
from typing import Any, Dict, List, Optional
from PIL import Image, ImageDraw, ImageFont


class ImagePipeline:
    """Manages image generation and processing for anime scenes"""
    
    # Default image generation service (can be extended)
    DEFAULT_IMAGE_SERVICE = "aihorde"
    
    # AI Horde configuration
    AIHORDE_API_BASE = "https://stablehorde.net/api/v2"
    AIHORDE_API_KEY = "0000000000"  # Anonymous key
    AIHORDE_POLL_INTERVAL = 12  # seconds between polls
    AIHORDE_TIMEOUT = 900  # 15 minutes max per image
    # SDXL-optimized portrait resolution (then upscale to 1080x1920)
    AIHORDE_WIDTH = 832
    AIHORDE_HEIGHT = 1216
    AIHORDE_MODELS = ["Animagine XL 3.1", "AlbedoBase XL (SDXL)", "SDXL 1.0"]
    
    def __init__(self, config_base: Path, output_base: Path):
        self.config_base = config_base
        self.output_base = output_base
        self.temp_dir = output_base / "tmp_media"
        self.temp_dir.mkdir(parents=True, exist_ok=True)
        
        self.style_config = self._load_json(config_base / "style.json")
        self.palette_config = self._load_json(config_base / "palette.json")
    
    def _load_json(self, path: Path) -> Dict[str, Any]:
        """Load JSON configuration file"""
        if not path.exists():
            raise FileNotFoundError(f"Config file not found: {path}")
        with open(path, 'r', encoding='utf-8') as f:
            return json.load(f)
    
    def load_prompts(self, prompts_path: Path) -> List[Dict[str, str]]:
        """Load image prompts from JSON file"""
        if not prompts_path.exists():
            raise FileNotFoundError(f"Prompts file not found: {prompts_path}")
        with open(prompts_path, 'r', encoding='utf-8') as f:
            return json.load(f)
    
    def generate_scene_image(
        self, 
        prompt_data: Dict[str, str], 
        scene_number: int,
        service: str = DEFAULT_IMAGE_SERVICE,
        width: int = 1080,
        height: int = 1920
    ) -> Path:
        """Generate a single scene image using specified service"""
        
        if service == "aihorde":
            return self._generate_aihorde_image(prompt_data, scene_number, width, height)
        elif service == "pollinations":
            return self._generate_pollinations_image(prompt_data, scene_number, width, height)
        else:
            raise ValueError(f"Unsupported image service: {service}")
    
    def _generate_aihorde_image(
        self,
        prompt_data: Dict[str, str],
        scene_number: int,
        target_width: int = 1080,
        target_height: int = 1920
    ) -> Path:
        """Generate image using AI Horde distributed GPU network"""
        positive_prompt = prompt_data["positive_prompt"]
        negative_prompt = prompt_data.get("negative_prompt", "")
        models = prompt_data.get("models", self.AIHORDE_MODELS)
        
        print(f"[AI Horde] Submitting scene {scene_number} to the horde...")
        
        try:
            image_path = asyncio.run(self._aihorde_generate_async(
                positive_prompt, negative_prompt, scene_number, models
            ))
            
            # Resize to target dimensions
            img = Image.open(image_path).convert("RGB")
            img = img.resize((target_width, target_height), Image.LANCZOS)
            resized_path = self.temp_dir / f"scene_{scene_number:02d}_resized.png"
            img.save(resized_path, "PNG")
            
            # Apply post-processing
            processed_path = self._post_process_image(resized_path, scene_number)
            print(f"[AI Horde] Scene {scene_number} complete!")
            return processed_path
            
        except Exception as e:
            print(f"[AI Horde] Error generating scene {scene_number}: {e}")
            return self._generate_placeholder(scene_number, target_width, target_height)
    
    async def _aihorde_generate_async(
        self,
        positive_prompt: str,
        negative_prompt: str,
        scene_number: int,
        models: list
    ) -> Path:
        """Async AI Horde generation: submit, poll, download"""
        import aiohttp
        
        headers = {
            "apikey": self.AIHORDE_API_KEY,
            "Content-Type": "application/json",
            "Client-Agent": "anime-shorts-pipeline:1.0:chairmanmalware"
        }
        
        payload = {
            "prompt": positive_prompt,
            "params": {
                "sampler_name": "k_euler_a",
                "cfg_scale": 7,
                "height": self.AIHORDE_HEIGHT,
                "width": self.AIHORDE_WIDTH,
                "steps": 30,
                "n": 1,
                "post_processing": []
            },
            "nsfw": False,
            "trusted_workers": False,
            "slow_workers": True,
            "censor_nsfw": True,
            "models": models,  # Let the horde pick the first available model
            "r2": True,
            "shared": False
        }
        
        if negative_prompt:
            payload["params"]["hires_fix"] = False
            # AI Horde uses ### to separate negative prompt
            payload["prompt"] = f"{positive_prompt} ### {negative_prompt}"
        
        output_path = self.temp_dir / f"scene_{scene_number:02d}_raw.png"
        
        async with aiohttp.ClientSession() as session:
            # Step 1: Submit generation request
            print(f"[AI Horde] Scene {scene_number}: submitting request...")
            async with session.post(
                f"{self.AIHORDE_API_BASE}/generate/async",
                json=payload,
                headers=headers,
                timeout=aiohttp.ClientTimeout(total=30)
            ) as resp:
                if resp.status != 202:
                    body = await resp.text()
                    raise RuntimeError(f"AI Horde submit failed ({resp.status}): {body}")
                data = await resp.json()
                request_id = data["id"]
                print(f"[AI Horde] Scene {scene_number}: queued as {request_id}")
            
            # Step 2: Poll until done
            start_time = time.time()
            while True:
                elapsed = time.time() - start_time
                if elapsed > self.AIHORDE_TIMEOUT:
                    raise TimeoutError(f"AI Horde timeout after {elapsed:.0f}s for scene {scene_number}")
                
                await asyncio.sleep(self.AIHORDE_POLL_INTERVAL)
                
                async with session.get(
                    f"{self.AIHORDE_API_BASE}/generate/check/{request_id}",
                    timeout=aiohttp.ClientTimeout(total=15)
                ) as resp:
                    check = await resp.json()
                    
                if check.get("faulted"):
                    raise RuntimeError(f"AI Horde faulted for scene {scene_number}")
                
                queue_pos = check.get("queue_position", "?")
                wait_time = check.get("wait_time", "?")
                done = check.get("done", False)
                
                print(f"[AI Horde] Scene {scene_number}: queue_position={queue_pos}, wait_time={wait_time}s, elapsed={elapsed:.0f}s")
                
                if done:
                    break
            
            # Step 3: Get status and download
            print(f"[AI Horde] Scene {scene_number}: downloading result...")
            async with session.get(
                f"{self.AIHORDE_API_BASE}/generate/status/{request_id}",
                timeout=aiohttp.ClientTimeout(total=30)
            ) as resp:
                status = await resp.json()
                
            generations = status.get("generations", [])
            if not generations:
                raise RuntimeError(f"AI Horde returned no generations for scene {scene_number}")
            
            image_url = generations[0].get("img")
            if not image_url:
                raise RuntimeError(f"AI Horde returned no image URL for scene {scene_number}")
            
            # Download the image
            print(f"[AI Horde] Scene {scene_number}: downloading from {image_url[:80]}...")
            async with session.get(
                image_url,
                timeout=aiohttp.ClientTimeout(total=60)
            ) as resp:
                if resp.status != 200:
                    raise RuntimeError(f"Image download failed ({resp.status})")
                image_data = await resp.read()
                with open(output_path, "wb") as f:
                    f.write(image_data)
            
            return output_path
    
    def _generate_pollinations_image(
        self, 
        prompt_data: Dict[str, str], 
        scene_number: int,
        width: int, 
        height: int
    ) -> Path:
        """Generate image using Pollinations.ai service"""
        
        positive_prompt = prompt_data["positive_prompt"]
        negative_prompt = prompt_data.get("negative_prompt", "")
        
        # Build URL for Pollinations.ai
        encoded_prompt = urllib.parse.quote(positive_prompt)
        encoded_negative = urllib.parse.quote(negative_prompt)
        
        url = f"https://image.pollinations.ai/prompt/{encoded_prompt}?width={width}&height={height}&nologo=true&negative={encoded_negative}"
        
        # Generate output filename
        output_path = self.temp_dir / f"scene_{scene_number:02d}_raw.png"
        
        # Download image
        try:
            print(f"[Image Pipeline] Generating scene {scene_number} using Pollinations.ai...")
            self._download_image(url, output_path)
            print(f"[Image Pipeline] Scene {scene_number} generated successfully")
            
            # Apply post-processing
            processed_path = self._post_process_image(output_path, scene_number)
            return processed_path
            
        except Exception as e:
            print(f"[Image Pipeline] Error generating scene {scene_number}: {e}")
            # Fallback to placeholder
            return self._generate_placeholder(scene_number, width, height)
    
    def _download_image(self, url: str, output_path: Path) -> None:
        """Download image from URL"""
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        
        with urllib.request.urlopen(req, timeout=120) as response:
            with open(output_path, 'wb') as f:
                f.write(response.read())
    
    def _post_process_image(self, input_path: Path, scene_number: int) -> Path:
        """Apply cyberpunk post-processing to generated image"""
        try:
            img = Image.open(input_path).convert("RGB")
            
            # Apply subtle film grain
            img = self._add_film_grain(img, intensity=0.1)
            
            # Apply color grading
            img = self._apply_color_grade(img)
            
            # Save processed image
            output_path = self.temp_dir / f"scene_{scene_number:02d}.png"
            img.save(output_path, "PNG")
            
            return output_path
            
        except Exception as e:
            print(f"[Image Pipeline] Post-processing error: {e}")
            return input_path
    
    def _add_film_grain(self, img: Image.Image, intensity: float = 0.1) -> Image.Image:
        """Add subtle film grain effect"""
        import numpy as np
        
        # Convert to numpy array
        img_array = np.array(img)
        
        # Generate noise
        noise = np.random.normal(0, intensity * 255, img_array.shape)
        noise = noise.astype(np.int16)
        
        # Add noise and clip
        noisy_array = img_array.astype(np.int16) + noise
        noisy_array = np.clip(noisy_array, 0, 255).astype(np.uint8)
        
        # Convert back to PIL
        return Image.fromarray(noisy_array)
    
    def _apply_color_grade(self, img: Image.Image) -> Image.Image:
        """Apply cyberpunk color grading"""
        from PIL import ImageEnhance, ImageOps
        
        # Slight contrast boost
        enhancer = ImageEnhance.Contrast(img)
        img = enhancer.enhance(1.1)
        
        # Slight color saturation boost
        enhancer = ImageEnhance.Color(img)
        img = enhancer.enhance(1.1)
        
        # subtle blue tint for shadows
        r, g, b = img.split()
        b = ImageEnhance.Brightness(b).enhance(1.05)
        img = Image.merge("RGB", (r, g, b))
        
        return img
    
    def _generate_placeholder(self, scene_number: int, width: int, height: int) -> Path:
        """Generate fallback placeholder image"""
        output_path = self.temp_dir / f"scene_{scene_number:02d}_placeholder.png"
        
        # Create cyberpunk-style placeholder
        colors = ["#0A0A0A", "#1A1A2E", "#0F0F1A"]
        bg_color = random.choice(colors)
        
        img = Image.new("RGB", (width, height), bg_color)
        draw = ImageDraw.Draw(img)
        
        # Add grid pattern
        for i in range(0, width, 40):
            draw.line([(i, 0), (i, height)], fill="#00FF00", width=1)
        for i in range(0, height, 40):
            draw.line([(0, i), (width, i)], fill="#00FF00", width=1)
        
        # Add text
        try:
            font = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", 48)
        except:
            font = ImageFont.load_default()
        
        text = f"SCENE {scene_number:02d}"
        bbox = draw.textbbox((0, 0), text, font=font)
        text_width = bbox[2] - bbox[0]
        text_height = bbox[3] - bbox[1]
        
        x = (width - text_width) // 2
        y = (height - text_height) // 2
        
        draw.text((x, y), text, fill="#00FFFF", font=font)
        
        img.save(output_path, "PNG")
        print(f"[Image Pipeline] Generated placeholder for scene {scene_number}")
        
        return output_path
    
    def generate_episode_images(
        self, 
        prompts: List[Dict[str, str]], 
        service: str = DEFAULT_IMAGE_SERVICE,
        width: int = 1080,
        height: int = 1920
    ) -> List[Path]:
        """Generate all images for an episode"""
        image_paths = []
        
        print(f"[Image Pipeline] Generating {len(prompts)} scene images via {service}...")
        
        for i, prompt_data in enumerate(prompts, start=1):
            try:
                image_path = self.generate_scene_image(prompt_data, i, service, width, height)
                image_paths.append(image_path)
                
                # Small delay to avoid rate limiting
                time.sleep(1)
                
            except Exception as e:
                print(f"[Image Pipeline] Failed to generate scene {i}: {e}")
                # Add placeholder as fallback
                placeholder = self._generate_placeholder(i, width, height)
                image_paths.append(placeholder)
        
        print(f"[Image Pipeline] Generated {len(image_paths)} images total")
        return image_paths
    
    def copy_images_to_assets(self, image_paths: List[Path], episode_dir: Path) -> List[Path]:
        """Copy generated images to episode assets directory"""
        assets_dir = episode_dir / "assets"
        assets_dir.mkdir(parents=True, exist_ok=True)
        
        copied_paths = []
        for i, image_path in enumerate(image_paths, start=1):
            dest_path = assets_dir / f"scene_{i:02d}.png"
            
            try:
                import shutil
                shutil.copy2(image_path, dest_path)
                copied_paths.append(dest_path)
                print(f"[Image Pipeline] Copied scene {i} to {dest_path}")
            except Exception as e:
                print(f"[Image Pipeline] Error copying scene {i}: {e}")
        
        return copied_paths
    
    def export_image_manifest(self, image_paths: List[Path], output_path: Path) -> None:
        """Export image manifest for tracking"""
        manifest = []
        for i, path in enumerate(image_paths, start=1):
            manifest.append({
                "scene_number": i,
                "path": str(path),
                "exists": path.exists(),
                "size_bytes": path.stat().st_size if path.exists() else 0
            })
        
        with open(output_path, 'w', encoding='utf-8') as f:
            json.dump(manifest, f, indent=2, ensure_ascii=False)


def main():
    """CLI interface for image generation"""
    import argparse
    
    parser = argparse.ArgumentParser(description="Generate scene images from prompts")
    parser.add_argument("--prompts", required=True, help="Path to prompts JSON")
    parser.add_argument("--episode-dir", required=True, help="Path to episode directory")
    parser.add_argument("--config", default="config", help="Path to config directory")
    parser.add_argument("--service", default="pollinations", help="Image generation service")
    parser.add_argument("--width", type=int, default=1080, help="Image width")
    parser.add_argument("--height", type=int, default=1920, help="Image height")
    
    args = parser.parse_args()
    
    base_path = Path(__file__).resolve().parent.parent
    config_path = base_path / args.config
    prompts_path = Path(args.prompts)
    episode_dir = Path(args.episode_dir)
    
    pipeline = ImagePipeline(config_path, base_path)
    
    # Load prompts
    prompts = pipeline.load_prompts(prompts_path)
    
    # Generate images
    image_paths = pipeline.generate_episode_images(
        prompts, 
        service=args.service,
        width=args.width,
        height=args.height
    )
    
    # Copy to episode assets
    final_paths = pipeline.copy_images_to_assets(image_paths, episode_dir)
    
    # Export manifest
    manifest_path = episode_dir / "image_manifest.json"
    pipeline.export_image_manifest(final_paths, manifest_path)
    
    print(f"[Image Pipeline] Complete. Generated {len(final_paths)} images.")
    print(f"[Image Pipeline] Manifest saved to: {manifest_path}")


if __name__ == "__main__":
    main()