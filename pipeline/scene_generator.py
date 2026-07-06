#!/usr/bin/env python3
"""
Scene Generator - Parses episode JSON and generates scene data for the GREY//GHOST pipeline
"""

from __future__ import annotations

import json
import random
from pathlib import Path
from typing import Any, Dict, List


class SceneGenerator:
    """Generates scene data from episode script JSON"""
    
    TRANSITION_STYLES = [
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
    
    def __init__(self, config_base: Path):
        self.config_base = config_base
        self.character_config = self._load_json(config_base / "character.json")
        self.style_config = self._load_json(config_base / "style.json")
        self.palette_config = self._load_json(config_base / "palette.json")
    
    def _load_json(self, path: Path) -> Dict[str, Any]:
        """Load JSON configuration file"""
        if not path.exists():
            raise FileNotFoundError(f"Config file not found: {path}")
        with open(path, 'r', encoding='utf-8') as f:
            return json.load(f)
    
    def load_episode_script(self, episode_path: Path) -> Dict[str, Any]:
        """Load episode script JSON"""
        if not episode_path.exists():
            raise FileNotFoundError(f"Episode script not found: {episode_path}")
        with open(episode_path, 'r', encoding='utf-8') as f:
            return json.load(f)
    
    def generate_scenes(self, episode_script: Dict[str, Any]) -> List[Dict[str, Any]]:
        """Generate enhanced scene data from episode script"""
        scenes = []
        beats = episode_script.get("beats", [])
        
        for beat in beats:
            scene_data = {
                "scene_number": beat["scene"],
                "time_range": beat["time"],
                "duration_seconds": self._parse_duration(beat["time"]),
                "camera": beat["camera"],
                "emotion": beat["emotion"],
                "dialogue": beat.get("dialogue", ""),
                "voiceover": beat.get("voiceover", ""),
                "visual": beat["visual"],
                "sound": beat["sound"],
                "transition": self._enhance_transition(beat.get("transition", "hard_cut")),
                "caption": beat.get("caption", ""),
                "image_prompt": beat.get("image_prompt", ""),
                "audio_layers": self._generate_audio_layers(beat.get("sound", "")),
                "color_grade": self._generate_color_grade(beat["emotion"])
            }
            scenes.append(scene_data)
        
        return scenes
    
    def _parse_duration(self, time_range: str) -> float:
        """Parse time range string (e.g., '0-4') to duration in seconds"""
        try:
            start, end = time_range.split('-')
            return float(end) - float(start)
        except (ValueError, AttributeError):
            return 4.0  # default duration
    
    def _enhance_transition(self, transition: str) -> Dict[str, Any]:
        """Enhance transition with random style selection if needed"""
        if "→" in transition:
            # Complex transition already specified
            return {
                "type": "complex",
                "sequence": [t.strip() for t in transition.split("→")],
                "duration": 0.5
            }
        elif transition.lower() == "hard_cut":
            return {
                "type": "hard_cut",
                "duration": 0.0
            }
        else:
            # Random transition style
            random_style = random.choice(self.TRANSITION_STYLES)
            return {
                "type": random_style,
                "duration": 0.6
            }
    
    def _generate_audio_layers(self, sound_description: str) -> Dict[str, List[str]]:
        """Generate audio layer configuration from sound description"""
        base_layers = {
            "ambience": [],
            "tech": [],
            "music": [],
            "fx": []
        }
        
        # Parse sound description for keywords
        sound_lower = sound_description.lower()
        
        if "rain" in sound_lower:
            base_layers["ambience"].append("rain")
        if "wind" in sound_lower:
            base_layers["ambience"].append("wind")
        if "traffic" in sound_lower:
            base_layers["ambience"].append("distant_traffic")
        if "crt" in sound_lower:
            base_layers["tech"].append("crt_hum")
        if "keyboard" in sound_lower:
            base_layers["tech"].append("keyboard_clicks")
        if "static" in sound_lower:
            base_layers["tech"].append("radio_static")
        if "glitch" in sound_lower:
            base_layers["fx"].append("glitch_fx")
        if "heartbeat" in sound_lower:
            base_layers["fx"].append("heartbeat")
        if "bass" in sound_lower:
            base_layers["music"].append("deep_bass_impact")
        if "synth" in sound_lower:
            base_layers["music"].append("low_synth_drone")
        
        return base_layers
    
    def _generate_color_grade(self, emotion: str) -> Dict[str, float]:
        """Generate color grading settings based on emotion"""
        base_grade = self.palette_config["colors"]["grading"].copy()
        
        # Emotion-based adjustments
        emotion_modifiers = {
            "curiosity": {"cyan_midtone_saturation": 1.4, "bloom_intensity": 0.6},
            "suspense": {"magenta_bloom_strength": 1.0, "shadow_crush": 0.9},
            "danger": {"emergency_red": 0.3, "chromatic_aberration": 0.4},
            "shock": {"rgb_split": 0.5, "film_grain_intensity": 0.2},
            "question": {"cyan_midtone_saturation": 1.2, "bloom_threshold": 0.8}
        }
        
        if emotion in emotion_modifiers:
            base_grade.update(emotion_modifiers[emotion])
        
        return base_grade
    
    def export_scene_data(self, scenes: List[Dict[str, Any]], output_path: Path) -> None:
        """Export generated scene data to JSON file"""
        output_path.parent.mkdir(parents=True, exist_ok=True)
        with open(output_path, 'w', encoding='utf-8') as f:
            json.dump(scenes, f, indent=2, ensure_ascii=False)
    
    def generate_summary(self, episode_script: Dict[str, Any]) -> Dict[str, Any]:
        """Generate episode summary for pipeline validation"""
        beats = episode_script.get("beats", [])
        total_duration = sum(self._parse_duration(beat["time"]) for beat in beats)
        
        return {
            "episode": episode_script.get("episode"),
            "title": episode_script.get("title"),
            "theme": episode_script.get("theme"),
            "total_scenes": len(beats),
            "total_duration": total_duration,
            "emotional_arc": episode_script.get("emotional_curve", []),
            "technical_specs": episode_script.get("technical_specs", {})
        }


def main():
    """CLI interface for scene generation"""
    import argparse
    
    parser = argparse.ArgumentParser(description="Generate scene data from episode script")
    parser.add_argument("--script", required=True, help="Path to episode script JSON")
    parser.add_argument("--output", required=True, help="Path to output scene data JSON")
    parser.add_argument("--config", default="config", help="Path to config directory")
    
    args = parser.parse_args()
    
    base_path = Path(__file__).resolve().parent.parent
    config_path = base_path / args.config
    script_path = Path(args.script)
    output_path = Path(args.output)
    
    generator = SceneGenerator(config_path)
    episode_script = generator.load_episode_script(script_path)
    scenes = generator.generate_scenes(episode_script)
    
    generator.export_scene_data(scenes, output_path)
    
    summary = generator.generate_summary(episode_script)
    print(f"Generated {len(scenes)} scenes for {summary['title']}")
    print(f"Total duration: {summary['total_duration']} seconds")
    print(f"Scene data exported to: {output_path}")


if __name__ == "__main__":
    main()