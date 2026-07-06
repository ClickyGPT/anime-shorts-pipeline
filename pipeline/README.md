# GREY//GHOST Production Pipeline

Complete automated production pipeline for generating cyberpunk anime YouTube Shorts episodes.

## Pipeline Architecture

```
Episode Script JSON
        ↓
Scene Generator (scene_generator.py)
        ↓
Enhanced Scene Data JSON
        ↓
Prompt Builder (prompt_builder.py)
        ↓
AI Image Prompts JSON
        ↓
Image Pipeline (image_pipeline.py)
        ↓
Scene Images (PNG)
        ↓
Audio Pipeline (audio_pipeline.py)
        ↓
Narration + Audio Layers
        ↓
Compositor (compositor.py)
        ↓
Final Episode Video (MP4)
```

## Components

### 1. Scene Generator (`scene_generator.py`)
- Parses episode script JSON
- Generates enhanced scene data with transitions, audio layers, color grading
- Creates scene-level metadata for production

### 2. Prompt Builder (`prompt_builder.py`)
- Constructs AI image prompts with character identity consistency
- Applies 1990s anime style templates
- Ensures visual consistency across episodes

### 3. Image Pipeline (`image_pipeline.py`)
- Generates scene images using AI services (Pollinations.ai)
- Applies cyberpunk post-processing (film grain, color grading)
- Manages image assets and fallback placeholders

### 4. Audio Pipeline (`audio_pipeline.py`)
- Synthesizes narration using Edge-TTS
- Generates audio layers (ambience, tech, music, FX)
- Mixes final audio track with proper levels

### 5. Compositor (`compositor.py`)
- Builds frame sequences with transitions
- Applies cyberpunk effects (CRT, RGB split, scanlines)
- Color grading with neon noir palette
- Renders captions with styling
- Encodes final video with FFmpeg

### 6. Orchestrator (`orchestrator.py`)
- Master controller for complete production workflow
- Coordinates all pipeline stages
- Error handling and reporting
- Production manifest generation

## Usage

### Quick Start

```bash
# Produce complete episode from scratch
python pipeline/orchestrator.py --episode 001

# Use existing images, skip generation
python pipeline/orchestrator.py --episode 001 --skip-images

# Use existing audio, skip generation  
python pipeline/orchestrator.py --episode 001 --skip-audio

# Export production report
python pipeline/orchestrator.py --episode 001 --report production_report.json
```

### Individual Components

```bash
# Generate scene data from script
python pipeline/scene_generator.py --script episodes/EP001/script.json --output episodes/EP001/scenes_data.json

# Build image prompts from scenes
python pipeline/prompt_builder.py --scenes episodes/EP001/scenes_data.json --output episodes/EP001/enhanced_prompts.json

# Generate scene images
python pipeline/image_pipeline.py --prompts episodes/EP001/enhanced_prompts.json --episode-dir episodes/EP001

# Generate audio track
python pipeline/audio_pipeline.py --scenes episodes/EP001/scenes_data.json --output episodes/EP001/narration.mp3

# Compose final video
python pipeline/compositor.py --scenes episodes/EP001/scenes_data.json --episode-dir episodes/EP001 --audio episodes/EP001/narration.mp3 --output episodes/EP001/final.mp4
```

## Configuration

### Character Identity (`config/character.json`)
- Protagonist physical traits and personality
- Skills and affiliations
- Style consistency parameters

### Visual Style (`config/style.json`)
- Art style references (Evangelion, Akira, Ghost in the Shell)
- Camera movements and editing rhythm
- Signature motifs and transitions
- Environment and animation keywords

### Color Palette (`config/palette.json`)
- Neon noir color scheme
- Grading parameters
- Visual identity settings

## Episode Structure

### Script Format (`episodes/EP001/script.json`)
```json
{
  "episode": "001",
  "title": "Ghost Protocol",
  "duration": 45,
  "theme": "Identity",
  "beats": [
    {
      "scene": 1,
      "time": "0-4",
      "camera": "slow push toward protagonist",
      "emotion": "curiosity",
      "voiceover": "They remembered me.",
      "visual": "Neon reflections, dark warehouse...",
      "sound": "rain ambience, phone vibration",
      "transition": "CRT flicker → frame corruption → hard cut",
      "caption": "WAKE UP.",
      "image_prompt": "36-year-old African-Arab Australian male..."
    }
  ]
}
```

## Dependencies

- Python 3.8+
- Pillow (PIL)
- edge-tts
- FFmpeg
- NumPy (for image processing)

## Output Structure

```
episodes/EP001/
├── script.json                 # Original episode script
├── scenes_data.json            # Generated scene data
├── enhanced_prompts.json       # AI image prompts
├── voice.txt                   # Narration text
├── storyboard.json             # Storyboard data
├── prompts.json                # Visual prompts
├── assets/
│   ├── scene_01.png
│   ├── scene_02.png
│   └── ...
├── narration.mp3               # Generated audio
├── final.mp4                   # Final episode video
├── image_manifest.json         # Image tracking
├── audio_manifest.json         # Audio tracking
└── composition_manifest.json   # Composition tracking
```

## Pipeline Features

### Visual Effects
- CRT roll and scanline transitions
- RGB split and chromatic aberration
- Pixel fragmentation and glitch effects
- Film grain and bloom
- Cyberpunk color grading

### Audio Features
- Edge-TTS narration synthesis
- Multi-layer audio composition
- Ambient, technical, musical layers
- Proper mixing levels

### Style Consistency
- Character identity locking
- 1990s anime aesthetic
- Neon noir color palette
- Signature motif integration

## Troubleshooting

### Image Generation Issues
- Check internet connection for Pollinations.ai
- Use `--skip-images` with existing assets
- Verify prompt quality and character consistency

### Audio Generation Issues
- Ensure edge-tts is installed: `pip install edge-tts`
- Check FFmpeg availability for audio mixing
- Use `--skip-audio` with existing narration

### Composition Issues
- Verify all scene images exist
- Check audio file format and compatibility
- Ensure sufficient disk space for frames

## Production Workflow

1. **Script Writing**: Create episode script in JSON format
2. **Scene Generation**: Parse script into production-ready scenes
3. **Prompt Building**: Construct AI image prompts with style consistency
4. **Image Generation**: Generate scene images using AI services
5. **Audio Generation**: Synthesize narration and create audio layers
6. **Composition**: Assemble final video with effects and grading
7. **Quality Control**: Review output and iterate as needed

## Advanced Usage

### Custom Voice Selection
```bash
python pipeline/orchestrator.py --episode 001 --voice en-GB-SoniaNeural
```

### Alternative Image Services
```bash
python pipeline/orchestrator.py --episode 001 --image-service stable-diffusion
```

### Production Reporting
```bash
python pipeline/orchestrator.py --episode 001 --report reports/EP001_production.json
```

## License

This pipeline is designed for the GREY//GHOST cyberpunk anime series production.