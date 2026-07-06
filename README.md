# Anime Shorts Pipeline

Local assembler and production toolkit for cozy-lofi vertical (1080×1920) anime shorts, plus the **GREY//GHOST** cyberpunk-noir series pipeline that produces fully-keyed episodes end-to-end.

The repo serves two parallel workflows:

- **Lean assembler** — `assemble.py` + `anime_panels.py` + `backend.py` build a single video from a handful of panels using Pillow + GStreamer's `x264enc`, with optional ComfyUI / folder / clipboard / placeholder backends.
- **Episode production pipeline** — `pipeline/orchestrator.py` runs the full script-to-video chain (scene generation → prompt building → image generation → TTS narration → composition) for the eight GREY//GHOST episodes, fed by `episode_prompts.json` and `pipeline/season_adapter.py`.

A separate **HEART-series tooling track** generates YouTube / Shorts thumbnails and publishes them via the YouTube Data API v3.

---

## Quick run

```bash
cd /home/chairmanmalware/anime-shorts-pipeline
python3 assemble.py
```

Output:

```
exports/midnight_shift_1080x1920.mp4
```

## Backends

```bash
python3 assemble.py --backend auto|comfyui|placeholder|folder|clipboard
```

## Skill

This pipeline is also wrapped as a Hermes skill:

```
anime-shorts-pipeline
```

If you're invoking from Hermes, use the skill instead of calling scripts directly.

## Source of truth

- **Driver**: `assemble.py`
- **Frames + encode**: `anime_panels.py`
- **Backends**: `backend.py`
- **Planning docs**: `scripts/*.txt`
- **Episode-series driver**: `pipeline/orchestrator.py`
- **Series source of truth**: `episode_prompts.json` — every per-episode JSON is derived from it by `pipeline/season_adapter.py`.

---

## Project structure

The repository is organised into seven concerns: a lean top-level assembler, a full per-episode production pipeline under `pipeline/`, configuration in `config/`, a per-episode workspace under `episodes/`, generated working media (`assets/`, `frames/`, `thumbnails/`, `tmp_media/`), pre-rendered deliverables in `exports/`, and one-time planning assets in `scripts/`.

```
anime-shorts-pipeline/
│
├── README.md                          # This file. Operational + structural reference.
├── requirements.txt                   # Python deps pinned by the i2v-cinematic refactor (PyYAML).
├── .gitignore                         # Excludes .env (secrets); .venv / __pycache__ are filtered by tooling.
├── .env                               # Local secrets (FAL_KEY, PEXELS_API_KEY, COMFYUI_URL …) — gitignored.
├── youtube_client_secrets.json        # OAuth client JSON for HEART publish — placed manually per setup; gitignored.
│
├── 🐍 Top-level entry scripts (lean assembler + HEART tooling)
│   ├── backend.py                     # Backend abstraction: auto | comfyui | placeholder | folder | clipboard.
│   ├── assemble.py                    # Lean driver — prints plans, builds frames via anime_panels, encodes MP4.
│   ├── anime_panels.py                # Solid-panel factory + composite frame builder + gst-launch H.264 encoder.
│   ├── shorts_runner.py               # Offscreen short renderer: Pillow frames, edge-tts VO, ffmpeg mux.
│   ├── thumbnail_gen.py               # HEART-series thumbnail generator (Pollinations.ai bases + Pillow grade).
│   ├── publish_thumbnails.py          # HEART-series publisher: uploads generated thumbs via YouTube Data API v3.
│   ├── test_publish_e2e.py            # End-to-end live test for publish_thumbnails.py (creates + deletes UNLISTED video).
│   ├── lean_execution_probe.py        # Smoke-test that GStreamer Python bindings (`gi.repository.Gst`) are usable.
│   └── episode_prompts.json           # GREY//GHOST season-bible; canonical source for every per-episode JSON.
│
├── 📁 pipeline/                       # Full GREY//GHOST episode production pipeline
│   ├── README.md                      # Architecture diagram + per-stage docs for `pipeline/`.
│   ├── orchestrator.py                # Master controller — runs the five stages end-to-end for one episode.
│   ├── scene_generator.py             # Parses script.json beats → enhanced scene data + audio_layers + color_grades.
│   ├── prompt_builder.py              # Builds per-scene positive/negative prompts with character identity + style locks.
│   ├── image_pipeline.py              # Generates scene_NN.png via Pollinations.ai (free) or AI Horde (free, anon key).
│   ├── audio_pipeline.py              # edge-tts narration synthesis + ffmpeg concatenation, plus layer-mix scratch.
│   ├── ambient_audio.py               # EP001 ambient bed generator: ffmpeg lavfi (rain/synth/CRT/heartbeat) → mixed WAV.
│   ├── compositor.py                  # Frame composition with transitions, cyberpunk color grading, ffmpeg encode.
│   ├── season_adapter.py              # Derives every per-episode JSON from `episode_prompts.json`; idempotent.
│   ├── i2v_builder.py                 # Renders cinematic image-to-video prompt manifests from scenes_data.json.
│   ├── openmontage_ep001.py           # EP001 standalone pipeline (FAL keyframes + Pexels stock + edge-tts + ffmpeg).
│   └── compose_ep008.py               # EP008 standalone compositor (baked Pillow captions + ffmpeg xfade chain).
│
├── 📁 scripts/                        # One-shot planning + lightweight operational scripts
│   ├── script.txt                     # Freeform midnight-shift short script (beats used by the lean assembler).
│   ├── storyboard.txt                 # Lean storyboard beats + framing notes.
│   ├── cover-plan.txt                 # Cover-art plan for the midnight-shift short.
│   ├── capcut-steps.txt               # Manual finishing steps for CapCut (post-export touch-ups).
│   ├── short_script.json              # Structured script used by `shorts_runner.py` (scene image_url / caption / narration).
│   └── run_comfyui.py                 # Convenience driver that fires the comfyui-anime-panels workflow.
│
├── 📁 prompts/                        # Prompt templates (drivers read from here at runtime)
│   ├── comfyui-anime.yaml             # YAML-form prompts for the three lean assembler panels (panelA/B/C).
│   └── i2v-cinematic.yaml             # Master cinematic i2v template (styles / motion / camera presets + example).
│
├── 📁 workflows/                      # n8n / ComfyUI workflow JSON
│   ├── agentic-video-automation.json  # Scene-planning + image-generation graph for agentic automation.
│   └── comfyui-anime-panels.json      # ComfyUI workflow definition that produces the three lean assembler panels.
│
├── 📁 docs/
│   └── i2v-cinematic.example.md       # Human-readable output of the i2v-cinematic template's `example:` block.
│
├── 📁 config/                         # Static JSON referenced by `pipeline/` and `season_adapter.py`
│   ├── character.json                 # Protagonist physical traits, nationality, style_consistency references.
│   ├── style.json                     # Visual identity: art references, camera moves, animation keywords.
│   ├── palette.json                   # Neon-noir color grading parameters (deep_blacks / cold_cyan / magenta / amber).
│   └── mcporter.json                  # MCP / agentic-tooling transport configuration.
│
├── 📁 episodes/                       # Per-episode workspace; EP001–EP008
│   ├── EP001/                         # Pilot: Ghost Protocol — common schema + publish_manifest.json
│   │   ├── prompts.json               # base_style + per-scene enhanced_prompts (season_adapter output).
│   │   ├── enhanced_prompts.json      # prompt_builder output: positive/negative prompts with style/char weights.
│   │   ├── script.json                # beats[] with scene/time/camera/emotion/voiceover/visual/transition.
│   │   ├── storyboard.json            # Per-scene storyboard metadata (key_frames count, action, voiceover, caption).
│   │   ├── scenes_data.json           # scene_generator output: scenes + audio_layers + color_grade per scene.
│   │   ├── image_manifest.json        # Pointers to scene_NN.png with exists / size_bytes tracking.
│   │   ├── audio_manifest.json        # Pointer to narration.mp3 with duration_seconds.
│   │   ├── voice.txt                  # One VO line per scene that has content (consumed by TTS).
│   │   └── publish_manifest.json      # HEART series — video_id (landscape) + optional shorts_id.
│   ├── EP002/EP003/EP004/EP005/EP006/EP007/
│   │   ├── prompts.json               # base_style + per-scene enhanced_prompts (season_adapter output).
│   │   ├── enhanced_prompts.json      # prompt_builder output: positive/negative prompts with style/char weights.
│   │   ├── script.json                # beats[] with scene/time/camera/emotion/voiceover/visual/transition.
│   │   ├── storyboard.json            # Per-scene storyboard metadata (key_frames count, action, voiceover, caption).
│   │   ├── scenes_data.json           # scene_generator output: scenes + audio_layers + color_grade per scene.
│   │   ├── image_manifest.json        # Pointers to scene_NN.png with exists / size_bytes tracking.
│   │   ├── audio_manifest.json        # Pointer to narration.mp3 with duration_seconds.
│   │   └── voice.txt                  # One VO line per scene that has content (consumed by TTS).
│   └── EP008/                         # Finale: Reset — common schema + composition_manifest.json
│       ├── prompts.json               # base_style + per-scene enhanced_prompts (season_adapter output).
│       ├── enhanced_prompts.json      # prompt_builder output: positive/negative prompts with style/char weights.
│       ├── script.json                # beats[] with scene/time/camera/emotion/voiceover/visual/transition.
│       ├── storyboard.json            # Per-scene storyboard metadata (key_frames count, action, voiceover, caption).
│       ├── scenes_data.json           # scene_generator output: scenes + audio_layers + color_grade per scene.
│       ├── image_manifest.json        # Pointers to scene_NN.png with exists / size_bytes tracking.
│       ├── audio_manifest.json        # Pointer to narration.mp3 with duration_seconds.
│       ├── voice.txt                  # One VO line per scene that has content (consumed by TTS).
│       └── composition_manifest.json  # EP008-only — final.mp4 provenance (output_path / size_bytes / duration).
│
├── 📁 assets/                         # Base media used by both lean assembler and pipeline (mostly shared)
│   ├── audio/                         # Ambient bed library
│   │   ├── ambience/                  # Room-tone / city-streets beds.
│   │   ├── crt/                       # CRT hum + scanline atmospheres.
│   │   ├── glitches/                  # Glitch-fx stings (digital corruption).
│   │   └── rain/                      # Rain beds (steady + heavy variants).
│   ├── fonts/                         # TTF fallbacks (Pillow rendering path).
│   ├── portraits/                     # Character identity references used by portrait-conditioned prompts.
│   ├── style/                         # Moodboard / style-bible reference frames.
│   ├── panelA.png                     # Lean-assembler solid placeholder panel A (fallback image).
│   ├── panelB.png                     # Lean-assembler solid placeholder panel B.
│   ├── panelC.png                     # Lean-assembler solid placeholder panel C.
│   ├── scene_01.png … scene_04.png    # EP001 rendered keyframes from OpenMontage pipeline.
│
├── 📁 frames/                         # Working frame sequence (PNG, frame_000000.png → …) before encoding.
│
├── 📁 thumbnails/                     # HEART-series thumbnail outputs (regenerated by thumbnail_gen.py)
│   ├── _contact_sheet.jpg             # 1024×6984 8×2 contact sheet of all HEART thumbnails (REGENERATED).
│   ├── thumb_base_ep01.jpg … ep08.jpg # Pollinations.ai bases (only when `--generate` was used).
│   ├── thumb_ep01_1280x720.jpg …      # Per-episode YouTube landscape thumbnails (HEART).
│   └── thumb_ep01_1080x1920.jpg …     # Per-episode Shorts vertical thumbnails (HEART).
│
├── 📁 tmp_media/                      # Throwaway working files for shorts_runner / pipeline (gitignored)
│   ├── concat.txt                     # ffmpeg concat list (TTS chunks or staged EP008 clips).
│   ├── silent.mp4                     # Silent-video stash used for alignment in `shorts_runner.py`.
│   ├── narration.mp3                  # Per-episode concatenated TTS output (working copy).
│   ├── tts_*.mp3                      # Shorts-runner per-line TTS chunks (one per scene).
│   ├── ep008_staged/                  # Pillow-caption-baked EP008 stills consumed by compose_ep008.py.
│   └── scene_*.png                    # Various placeholder / staged scene stills from prior runs.
│
└── 📁 exports/                        # Finalised deliverables + runbooks
    ├── video-runbook.md               # Operator runbook for producing a finished video.
    └── platform-copy.txt              # Platform-specific marketing copy (title / description / tags) for uploads.
```

### Per-file breakdown (annotated)

The categories above are intentionally thin — each entry below is a one-line description.

#### Root / entry scripts (lean assembler + HEART tooling)

| Path | Description |
| --- | --- |
| `README.md` | This file — operational reference plus full project structure. |
| `requirements.txt` | Python deps; pins PyYAML (`>=6.0`) used by the i2v-cinematic refactor. |
| `.gitignore` | Excludes `.env` (secrets); `.venv/` and `__pycache__/` are tooling-filtered. |
| `.env` | Local secrets (`FAL_KEY`, `PEXELS_API_KEY`, `COMFYUI_URL`, …) — not committed. |
| `youtube_client_secrets.json` | OAuth client JSON for HEART publish — **user-created** per setup; gitignored; do not commit. |
| `backend.py` | Backend abstraction; resolves a single mode from `auto`/`comfyui`/`placeholder`/`folder`/`clipboard`. |
| `assemble.py` | Lean driver — prints plans, derives frames via `anime_panels`, encodes MP4 with gst-launch. |
| `anime_panels.py` | Solid-panel generator + composite frame builder + gst-launch H.264 encoder. |
| `shorts_runner.py` | Offscreen short renderer: Pillow frames, edge-tts VO, ffmpeg encoding + mux. |
| `thumbnail_gen.py` | HEART-series thumbnail generator — Pollinations.ai bases, Pillow grade (tint/grain/vignette), text overlay. |
| `publish_thumbnails.py` | HEART-series publisher — uploads generated thumbnails via YouTube Data API v3 OAuth flow. |
| `test_publish_e2e.py` | End-to-end test for the publisher (creates UNLISTED video, uploads, verifies, deletes). |
| `lean_execution_probe.py` | Smoke-test that the local GStreamer Python bindings (`gi.repository.Gst`) are usable. |
| `episode_prompts.json` | GREY//GHOST season-bible — canonical source for every per-episode JSON (`season_adapter.py` regenerates from it). |

#### `pipeline/` — GREY//GHOST production stages

| Path | Description |
| --- | --- |
| `pipeline/README.md` | Architecture diagram + per-stage description for the production pipeline. |
| `pipeline/orchestrator.py` | Master controller — runs scene → prompt → image → audio → composition end-to-end for one episode. |
| `pipeline/scene_generator.py` | Parses `script.json` beats → enhanced scenes with `audio_layers` + emotion-keyed `color_grade`. |
| `pipeline/prompt_builder.py` | Builds positive/negative prompts with character identity + 1990s anime style templates. |
| `pipeline/image_pipeline.py` | Generates `scene_NN.png` via Pollinations.ai or AI Horde (anonymous key). |
| `pipeline/audio_pipeline.py` | edge-tts narration synthesis + ffmpeg concat plus narration/layer mix scratch. |
| `pipeline/ambient_audio.py` | EP001 ambient bed generator — lavfi rain/synth/CRT/heartbeat → per-scene mix → narration-aligned WAV. |
| `pipeline/compositor.py` | Frame composition: transitions (CRT roll / RGB split / scanline wipe / pixel frag), color grading, ffmpeg encode. |
| `pipeline/season_adapter.py` | Derives every per-episode JSON from `episode_prompts.json` — idempotent, regenerable. |
| `pipeline/i2v_builder.py` | Renders cinematic i2v_prompts.json manifests from `scenes_data.json` (Runway/Veo/Kling/Hailuo-ready). |
| `pipeline/openmontage_ep001.py` | EP001 standalone pipeline — FAL keyframes + Pexels stock + edge-tts + ffmpeg with Ken-Burns zooms. |
| `pipeline/compose_ep008.py` | EP008 standalone compositor — Pillow-baked captions into staged stills + ffmpeg xfade chain. |

#### `scripts/` — planning + lightweight operations

| Path | Description |
| --- | --- |
| `scripts/script.txt` | Freeform short script (beats) used by `assemble.py`'s plan printout. |
| `scripts/storyboard.txt` | Lean storyboard beats + framing notes for the midnight-shift short. |
| `scripts/cover-plan.txt` | Cover-art plan for the short — compass notes + composition directives. |
| `scripts/capcut-steps.txt` | Manual finishing steps performed in CapCut after the lean assembler export. |
| `scripts/short_script.json` | Structured script consumed by `shorts_runner.py` (image_url / caption / narration per scene). |
| `scripts/run_comfyui.py` | Convenience driver that fires the `comfyui-anime-panels` workflow against the local ComfyUI server. |

#### `prompts/`

| Path | Description |
| --- | --- |
| `prompts/comfyui-anime.yaml` | YAML prompts for the three lean assembler panels (`panelA` / `panelB` / `panelC`). |
| `prompts/i2v-cinematic.yaml` | Master cinematic i2v template (styles, motion, camera presets, negative prompt, canonical example). |

#### `workflows/`

| Path | Description |
| --- | --- |
| `workflows/agentic-video-automation.json` | Scene-planning + image-generation graph for agentic automation. |
| `workflows/comfyui-anime-panels.json` | ComfyUI workflow definition that produces the three lean-assembler panels. |

#### `docs/`

| Path | Description |
| --- | --- |
| `docs/i2v-cinematic.example.md` | Human-readable rendering of the `i2v-cinematic.yaml` `example:` block (six sections). |

#### `config/`

| Path | Description |
| --- | --- |
| `config/character.json` | Protagonist physical traits, nationality, skills, style-consistency references. |
| `config/style.json` | Visual identity: art references, camera moves, animation keywords, signature motifs. |
| `config/palette.json` | Neon-noir color grading parameters (deep_blacks, cold_cyan, magenta, amber_highlights). |
| `config/mcporter.json` | MCP / agentic-tooling transport configuration. |

#### `episodes/` (per-episode)

`EP001 … EP008` follow a common schema (six base JSON files + `voice.txt`). The three non-uniform cases are:

- **EP001** (pilot): adds `publish_manifest.json` (HEART-series publish example).
- **EP002–EP007**: common schema only, no extra manifests.
- **EP008** (finale): adds `composition_manifest.json` (final.mp4 provenance).

| Path | Description |
| --- | --- |
| `episodes/EP001/prompts.json` | `base_style` + `scene_prompts` (season_adapter output). |
| `episodes/EP001/enhanced_prompts.json` | `prompt_builder` output — positive/negative prompts with style/character/environment weights. |
| `episodes/EP001/script.json` | Beats array with `scene` / `time` / `camera` / `emotion` / `voiceover` / `visual` / `transition` / `caption` / `image_prompt`. |
| `episodes/EP001/storyboard.json` | Per-scene storyboard metadata — `key_frames` count derived from duration, plus action/voiceover/caption. |
| `episodes/EP001/scenes_data.json` | `scene_generator` output — scenes with parsed `audio_layers` + emotion-keyed `color_grade`; `image_path` is filled in at render time by `pipeline/i2v_builder.py`. |
| `episodes/EP001/image_manifest.json` | Pointers to `scene_NN.png` with `exists` and `size_bytes` tracking. |
| `episodes/EP001/audio_manifest.json` | Pointer to `narration.mp3` with `duration_seconds`. |
| `episodes/EP001/voice.txt` | Only VO lines that have content (consumed by TTS / voice-over pass). |
| `episodes/EP001/publish_manifest.json` | HEART-series publish example — `video_id` (landscape) and optional `shorts_id`. |
| `episodes/EP001` assets/ | EP001 only has rendered keyframes (`scene_01.png … scene_04.png`); other EPs only have manifests. |
| `episodes/EP008/composition_manifest.json` | EP008-only — `final.mp4` provenance (output_path / size_bytes / duration_seconds). |

#### `assets/` — base media

| Path | Description |
| --- | --- |
| `assets/audio/ambience/` | Room-tone / city-streets ambient beds. |
| `assets/audio/crt/` | CRT hum + scanline atmospheres. |
| `assets/audio/glitches/` | Glitch-fx stings (digital corruption). |
| `assets/audio/rain/` | Rain beds (steady + heavy variants). |
| `assets/fonts/` | TTF fallbacks used by Pillow for caption rendering. |
| `assets/portraits/` | Character identity references for portrait-conditioned prompts. |
| `assets/style/` | Moodboard / style-bible reference frames. |
| `assets/panelA.png` | Lean-assembler solid placeholder panel A (`#0f172a` fallback). |
| `assets/panelB.png` | Lean-assembler solid placeholder panel B (`#1e293b`). |
| `assets/panelC.png` | Lean-assembler solid placeholder panel C (`#0b1a2e`). |
| `assets/scene_01.png … scene_04.png` | EP001 rendered keyframes from the OpenMontage pipeline. |

#### `frames/`

Working frame sequence (PNG, named `frame_NNNNNN.png`) written by `anime_panels.build_composite_frames()` and by `pipeline/compositor.py` immediately before H.264 encoding. Re-generated on every render.

#### `thumbnails/`

| Path | Description |
| --- | --- |
| `thumbnails/_contact_sheet.jpg` | 1024×6984 8×2 contact sheet of all HEART thumbnails (regenerated). |
| `thumbnails/thumb_base_ep01.jpg … ep08.jpg` | Pollinations.ai base images (only when `--generate` was run). |
| `thumbnails/thumb_ep{NN}_1280x720.jpg` | Per-episode YouTube landscape thumbnails (HEART). |
| `thumbnails/thumb_ep{NN}_1080x1920.jpg` | Per-episode Shorts vertical thumbnails (HEART). |

#### `tmp_media/`

Throwaway working files used by `shorts_runner.py`, `pipeline`, and the stand-alone episode composers. Safe to delete per-run.

| Path | Description |
| --- | --- |
| `tmp_media/concat.txt` | ffmpeg concat list (TTS chunks or staged EP008 clips). |
| `tmp_media/silent.mp4` | Silent-video stash used for alignment in `shorts_runner.py`. |
| `tmp_media/narration.mp3` | Per-episode concatenated TTS output (working copy). |
| `tmp_media/tts_NN.mp3` | Shorts-runner per-line TTS chunks (one per scene). |
| `tmp_media/ep008_staged/scene_0N.png` | Pillow-caption-baked EP008 stills consumed by `compose_ep008.py`. |
| `tmp_media/scene_*.png` | Various placeholder / staged scene stills from prior runs (not tracked). |

#### `exports/`

| Path | Description |
| --- | --- |
| `exports/video-runbook.md` | Operator runbook for producing a finished video end-to-end. |
| `exports/platform-copy.txt` | Platform-specific marketing copy (title / description / tags) for uploads. |

---

## HEART series (Ghost Protocol)

The same repo also hosts a separate anime-series pipeline that produces
fully-keyed episode thumbnails, then (optionally) uploads them to
YouTube. Two scripts:

- `thumbnail_gen.py` — generates 16 thumbnails (8 episodes × {1280×720
  YouTube landscape, 1080×1920 Shorts vertical}). Uses Pollinations.ai
  (free, no API key) for base images and Pillow + NumPy for tint /
  grain / vignette / contrast / Lanczos resize / text overlay / JPEG
  encode.
- `publish_thumbnails.py` — uploads those thumbnails to YouTube via
  the Data API v3 `thumbnails.set` endpoint. OAuth 2.0 installed-app
  flow; cached refresh token at
  `~/.cache/anime-shorts-pipeline/youtube_token.json`.

### Generate

```bash
# Render all 8 episodes (Pollinations bases cached on disk):
python3 thumbnail_gen.py --episode all

# Generate new base images via Pollinations.ai (7 fresh calls,
# ~5 min total, free):
python3 thumbnail_gen.py --episode all --generate

# Validate dimensions and file sizes:
python3 thumbnail_gen.py --validate

# Browse all 16 thumbnails in one image:
$EDITOR thumbnails/_contact_sheet.jpg    # 1024×6984, 8 rows × 2 cols
```

### Publish to YouTube (one-time setup)

1. **Create an OAuth client** at
   <https://console.cloud.google.com/> (APIs & Services → Credentials
   → Create Credentials → OAuth client ID → Application type: Desktop
   app). While your app is in "unverified" mode, add your YouTube
   channel email as a test user under the OAuth consent screen.
2. **Download the JSON** and save it to the project root as
   `youtube_client_secrets.json`. **Do NOT commit this file** — it
   grants access to your Google Cloud project. Add it to `.gitignore`.
3. **Phone-verify the YouTube channel** that will own the videos.
   Unverified channels get a 403 from `thumbnails.set` and custom
   thumbnails will not appear.
4. **Upload the landscape and (optionally) Shorts videos** to YouTube
   via Studio (web UI). Capture each video's ID from the URL (the
   11-character code after `youtu.be/` or `v=`).
5. **Create a per-episode manifest** at
   `episodes/EP<NNN>/publish_manifest.json`:
   ```json
   {
     "video_id":  "dQw4w9WgXcQ",
     "shorts_id": "abc123XYZ45"
   }
   ```
   `video_id` is required (landscape thumbnail). `shorts_id` is
   optional (vertical Shorts thumbnail).

### Publish (each run)

```bash
# Preview what would happen (no network, no OAuth):
python3 publish_thumbnails.py --dry-run

# Publish all episodes with a manifest (first run opens a browser
# to authorize; subsequent runs reuse the cached token):
python3 publish_thumbnails.py

# Publish a single episode:
python3 publish_thumbnails.py --episode 001
```

### Test the publisher end-to-end

A live e2e test script validates the full flow against your real
YouTube channel: it creates a temporary UNLISTED test video, invokes
`publish_thumbnails.py` as a subprocess (true E2E, not an import),
verifies the thumbnail actually attached by fetching the resulting
thumbnail URL, then deletes the test video. Cleanup runs in a
`finally` block even on test failure.

```bash
# Full live test (creates test video, publishes, verifies, cleans up)
python3 test_publish_e2e.py

# Preflight + plan only, no network calls
python3 test_publish_e2e.py --dry-run

# Keep the test video for manual inspection
python3 test_publish_e2e.py --keep-video

# Delete the test video even on test failure
# (default is to KEEP it for debugging)
python3 test_publish_e2e.py --cleanup-on-failure

# Use a specific thumbnail or test video file
python3 test_publish_e2e.py --thumbnail thumbnails/thumb_ep05_1280x720.jpg
python3 test_publish_e2e.py --video-file /path/to/video.mp4
```

Safety properties:

- The test video is created with `privacyStatus=unlisted` (never
  public) and titled "HEART E2E TEST — DELETE MANUALLY IF ORPHANED"
  so any orphan is easy to find at <https://studio.youtube.com/>.
- Estimated quota cost is ~1700 units/run (videos.insert=1600,
  thumbnails.set=50, videos.list=1, videos.delete=50) of your
  10,000/day default budget.
- Requires the YouTube channel to be phone-verified; the script
  detects the specific 403 "thumbnail not allowed" error and
  points you to <https://www.youtube.com/verify>.
- Requires the same `youtube_client_secrets.json` as the publisher
  (reuses the cached token at
  `~/.cache/anime-shorts-pipeline/youtube_token.json`).

### Known platform limitation

Custom thumbnails uploaded to **Shorts** via the API attach
successfully and appear in the desktop player, but **YouTube's mobile
Shorts feed ignores them** — the feed always uses an auto-generated
frame. The vertical 1080×1920 upload is still recommended for desktop
visibility; just don't expect it to surface in mobile discovery.

---

## Install

For the i2v-cinematic refactor:

```bash
pip install pyyaml>=6.0
```

For HEART-series live publish (optional, only needed when uploading):

```bash
pip install --break-system-packages \
    google-api-python-client google-auth-oauthlib
```

`--dry-run` for the publisher works without these installed.
