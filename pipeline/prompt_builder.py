#!/usr/bin/env python3
"""
Prompt Builder - Constructs enhanced image prompts for AI generation using character identity and scene data
"""

from __future__ import annotations

import json
import random
from pathlib import Path
from typing import Any, Dict, List, Optional


class PromptBuilder:
    """Builds enhanced image prompts for anime-style generation"""
    
    # Cyberpunk environment keywords
    ENVIRONMENT_KEYWORDS = [
        "rain", "night city", "industrial interior", "data center", 
        "warehouse", "subway", "container docks", "tokyo-inspired megacity",
        "server rooms", "apartment safehouse", "abandoned factory"
    ]
    
    # Animation style keywords
    ANIMATION_KEYWORDS = [
        "2D anime", "hand-painted", "24fps look", "limited animation",
        "dynamic smear frames", "impact frames", "anime lighting",
        "volumetric fog", "film grain", "bloom"
    ]
    
    # Visual style references
    STYLE_REFERENCES = [
        "Neon Genesis Evangelion",
        "Akira", 
        "Ghost in the Shell",
        "Psycho Pass",
        "Ergo Proxy",
        "Cowboy Bebop"
    ]
    
    def __init__(self, config_base: Path, portrait_dir: Optional[Path] = None):
        self.config_base = config_base
        self.portrait_dir = portrait_dir
        self.character_config = self._load_json(config_base / "character.json")
        self.style_config = self._load_json(config_base / "style.json")
        self.palette_config = self._load_json(config_base / "palette.json")
        
        # Extract character identity traits
        self.character_identity = self._extract_character_identity()
    
    def _load_json(self, path: Path) -> Dict[str, Any]:
        """Load JSON configuration file"""
        if not path.exists():
            raise FileNotFoundError(f"Config file not found: {path}")
        with open(path, 'r', encoding='utf-8') as f:
            return json.load(f)
    
    def _extract_character_identity(self) -> Dict[str, str]:
        """Extract key character identity traits for consistent prompting"""
        protagonist = self.character_config["protagonist"]
        physical = protagonist["physical_traits"]
        
        return {
            "base_description": f"{protagonist['age']}-year-old {protagonist['nationality']} male",
            "hair": physical["hair"],
            "eyes": physical["eyes"],
            "build": physical["build"],
            "distinguishing_features": physical["distinguishing_features"],
            "style_reference": ", ".join(protagonist["style_consistency"]["key_visual_references"])
        }
    
    def build_base_style_prompt(self) -> str:
        """Build the base style prompt that ensures consistency across all images"""
        style_refs = self.character_identity["style_reference"]
        palette = self.palette_config["colors"]["primary"]
        
        base_prompt = f"""Reference character from portrait directory while preserving facial identity and silhouette. 
Transform into a classic 1990s hand-painted anime aesthetic inspired by {style_refs}; 
featuring expressive linework, painterly cel shading, cinematic neon lighting, 
rain-soaked streets, wet asphalt reflections, volumetric fog, subtle film grain, 
dynamic perspective, dramatic composition, and vertical 9:16 framing.

Color palette: {palette['deep_blacks']}, {palette['cold_cyan']}, {palette['magenta']}, {palette['amber_highlights']}.
Mood: psychological cyber-thriller.
No photorealism. Feature-film quality. Consistent character design."""
        
        return base_prompt
    
    def build_character_prompt(self, include_full_description: bool = True) -> str:
        """Build character-specific prompt portion"""
        if include_full_description:
            return f"""{self.character_identity['base_description']} with {self.character_identity['hair']}, 
{self.character_identity['eyes']}, {self.character_identity['build']}, 
{self.character_identity['distinguishing_features']}."""
        else:
            # Minimal character reference for scenes where face might not be visible
            return f"{self.character_identity['base_description']}, distinctive silhouette"
    
    def build_scene_prompt(self, scene_data: Dict[str, Any]) -> str:
        """Build enhanced prompt for a specific scene"""
        # Start with character description
        character_portion = self.build_character_prompt()
        
        # Add scene-specific visual elements
        visual_elements = scene_data.get("image_prompt", "")
        camera_direction = scene_data.get("camera", "")
        emotion = scene_data.get("emotion", "")
        
        # Add environment keywords based on visual description
        environment = self._detect_environment(visual_elements)
        
        # Add animation style keywords
        animation_style = random.sample(self.ANIMATION_KEYWORDS, min(5, len(self.ANIMATION_KEYWORDS)))
        
        # Construct full prompt
        scene_prompt = f"""{character_portion}
{visual_elements}
Camera: {camera_direction}
Emotion: {emotion}
Environment: {', '.join(environment)}
Animation style: {', '.join(animation_style)}
{self.build_base_style_prompt()}"""
        
        return scene_prompt
    
    def _detect_environment(self, visual_description: str) -> List[str]:
        """Detect environment type from visual description"""
        detected = []
        visual_lower = visual_description.lower()
        
        for keyword in self.ENVIRONMENT_KEYWORDS:
            if keyword in visual_lower:
                detected.append(keyword)
        
        # Default environment if none detected
        if not detected:
            detected = ["night city", "rain"]
        
        return detected
    
    def build_negative_prompt(self) -> str:
        """Build negative prompt to avoid unwanted styles"""
        return """photorealistic, 3D render, blurry, low quality, distorted, deformed, 
ugly, bad anatomy, extra limbs, missing limbs, floating limbs, disconnected limbs, 
mutation, mutated, disfigured, watermark, signature, text, logo, copyright, 
username, artist name, bright colors, oversaturated, cartoon, western animation style"""
    
    def build_prompts_for_episode(self, scenes: List[Dict[str, Any]]) -> List[Dict[str, str]]:
        """Build prompts for all scenes in an episode"""
        prompts = []
        negative = self.build_negative_prompt()
        
        for scene in scenes:
            scene_prompt = {
                "scene_number": scene["scene_number"],
                "positive_prompt": self.build_scene_prompt(scene),
                "negative_prompt": negative,
                "style_weight": 1.2,
                "character_weight": 1.5,
                "environment_weight": 1.0
            }
            prompts.append(scene_prompt)
        
        return prompts
    
    def export_prompts(self, prompts: List[Dict[str, str]], output_path: Path) -> None:
        """Export prompts to JSON file"""
        output_path.parent.mkdir(parents=True, exist_ok=True)
        with open(output_path, 'w', encoding='utf-8') as f:
            json.dump(prompts, f, indent=2, ensure_ascii=False)
    
    def load_existing_prompts(self, prompts_path: Path) -> List[Dict[str, str]]:
        """Load existing prompts from JSON file"""
        if not prompts_path.exists():
            raise FileNotFoundError(f"Prompts file not found: {prompts_path}")
        with open(prompts_path, 'r', encoding='utf-8') as f:
            return json.load(f)
    
    def enhance_prompt_with_portrait(self, prompt: str, portrait_path: Path) -> str:
        """Add portrait reference to prompt if available"""
        if portrait_path.exists():
            return f"Using portrait reference: {portrait_path.name}. {prompt}"
        return prompt


def main():
    """CLI interface for prompt building"""
    import argparse
    
    parser = argparse.ArgumentParser(description="Build image prompts from scene data")
    parser.add_argument("--scenes", required=True, help="Path to scene data JSON")
    parser.add_argument("--output", required=True, help="Path to output prompts JSON")
    parser.add_argument("--config", default="config", help="Path to config directory")
    parser.add_argument("--portraits", help="Path to portrait directory")
    
    args = parser.parse_args()
    
    base_path = Path(__file__).resolve().parent.parent
    config_path = base_path / args.config
    scenes_path = Path(args.scenes)
    output_path = Path(args.output)
    portrait_path = Path(args.portraits) if args.portraits else None
    
    builder = PromptBuilder(config_path, portrait_path)
    
    # Load scene data
    with open(scenes_path, 'r', encoding='utf-8') as f:
        scenes = json.load(f)
    
    # Build prompts
    prompts = builder.build_prompts_for_episode(scenes)
    
    # Export prompts
    builder.export_prompts(prompts, output_path)
    
    print(f"Generated {len(prompts)} prompts for {len(scenes)} scenes")
    print(f"Prompts exported to: {output_path}")


if __name__ == "__main__":
    main()