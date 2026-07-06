# Voicebox Integration (anime-shorts-pipeline)

`jamiepine/voicebox` is integrated into the anime-shorts-pipeline as an
**opt-in TTS backend** that runs as a separate local microservice. It is
not a Python package and is not a Stable Diffusion / ComfyUI plugin —
it is a cross-platform desktop application built with Tauri (Rust) plus
a Python FastAPI backend (`backend/`).

This document covers:

- Why we don't pip-install voicebox
- Recommended Linux build-from-source setup
- Engine selection guide (Kokoro vs Qwen3-TTS vs Chatterbox, etc.)
- Voice cloning workflow
- How the `pipeline/voicebox_client.py` wrapper works
- How the existing `AudioPipeline` falls back to `edge-tts`

## Architecture overview

```
                                ┌──────────────────────────────┐
                                │  anime-shorts-pipeline (Py)  │
                                │                              │
   per-episode voiceover        │  pipeline/audio_pipeline.py  │
   lines from EP*/voice.txt ───►│      │                      │
                                │      ├─► edge-tts  (default) │
                                │      │                      │
                                │      └─► voicebox_client.py │
                                └───────────────┬──────────────┘
                                                │ HTTP POST /speak
                                                ▼
                                ┌──────────────────────────────┐
                                │ voicebox FastAPI server  ◄── run separately:
                                │  127.0.0.1:17493           │    python -m backend.main
                                │  /speak, /health,           │    --port 17493
                                │  /generate, /profiles …     │
                                └──────────────────────────────┘
                                                │
                                                ▼
                                ┌──────────────────────────────┐
                                │ TTS engines (local):        │
                                │  Kokoro (82M, CPU)          │
                                │  LuxTTS (~1GB VRAM)         │
                                │  Qwen3-TTS (0.6B/1.7B)      │
                                │  Chatterbox / TADA …        │
                                └──────────────────────────────┘
```

**Key idea**: voicebox runs in another terminal (or under tmux/systemd).
The pipeline never imports or `pip install`s voicebox. It opens a HTTP
connection on demand and falls back silently to `edge-tts` when the
voicebox server can't be reached.

## Why not pip-install voicebox

Voicebox's backend uses Tauri's parent-PID watchdog and ships with
multi-engine TTS weight downloads (150 MB – 4 GB depending on which
engine you pick). It is engineered to run as a standalone desktop app
plus sidecar FastAPI server, not as an embedded library. Bundling it
inside our venv would:

- Conflict with the existing PyTorch / MLX / ROCm stack on the host.
- Force a 2 GB+ download every fresh install of the pipeline.
- Add a long-lived model server to every CLI run.

Treating it as opt-in sidecar is the integration that costs the least
when you don't need it and the most when you do.

## Install voicebox on Linux (build-from-source)

There are no prebuilt Linux binaries. The build is Bun + Rust + Node.

### Prerequisites

```bash
# Bun (Tauri uses Bun as JS runtime / package manager)
curl -fsSL https://bun.sh/install | bash
export PATH="$HOME/.bun/bin:$PATH"

# Rust toolchain (Tauri)
curl --proto '=https' --tlsv1.2 -sSf https://sh.rustup.rs | sh -s -- -y
source "$HOME/.cargo/env"

# Linux build deps for Tauri / WebKitGTK
sudo apt-get update
sudo apt-get install -y \
  libwebkit2gtk-4.1-dev libgtk-3-dev libayatana-appindicator3-dev \
  librsvg2-dev build-essential pkg-config python3.11 python3.11-venv
```

### Clone + run the backend

```bash
git clone https://github.com/jamiepine/voicebox.git
cd voicebox
just setup-python                 # creates .venv, installs ruff/pytest
python -m venv .venv-voicebox && . .venv-voicebox/bin/activate
pip install -r requirements.txt
pip install -r requirements-mlx.txt     # macOS only; skip on Linux
# Run the FastAPI backend on its own (no Tauri shell)
python -m backend.main --host 127.0.0.1 --port 17493 --data-dir ~/.voicebox
```

CORS is preconfigured for `http://127.0.0.1:17493`, so the pipeline can
call it without auth. First generation will pull a model from
HuggingFace (subject to your engine choice — see below).

### First-run health check

```bash
curl -s http://127.0.0.1:17493/health | jq
```

Expected: `{"status": "ok", "model_loaded": ..., "gpu_available": ..., ...}`.

## Engine selection

| Engine | Languages | VRAM | Best for |
|---|---|---|---|
| `kokoro` | 8 | very low (82M, CPU) | fast iteration, no GPU, 50 preset voices |
| `luxtts` | English | ~1 GB | high quality English, 48 kHz output |
| `chatterbox` | 23 | medium | multilingual EN↔ES↔DE↔ZH↔AR↔JA… |
| `chatterbox_turbo` | English | low | paralinguistic tags `[laugh]` `[sigh]` |
| `qwen` | 10 | heavy (1.7B = ~6 GB) | highest quality, instruction control |
| `qwen_custom_voice` | 10 | heavy | preset voices without reference audio |
| `tada` | 10 | massive (3B) | HumeAI speech-language model |

**Recommendation for this pipeline**:

- **MacBook / no GPU → use `kokoro`.** The longest voiceover line in
  `episode_prompts.json` is ~32 words; `kokoro` is plenty.
- **NVIDIA / AMD GPU present → use `qwen` with a 0.6B variant** for the
  full quality uplift and instruct control (`"speak slowly, whisper"`).
- **Multilingual content → `chatterbox`** is the broadest.

Override per-run with `--voicebox-engine`.

## Voice cloning (optional)

1. Drop a ~10–30 second `.wav` reference into
   `episodes/_reference_samples/<name>.wav`. Don't commit voice samples — they
   belong in `assets/voice_refs/` which is gitignored.
2. In the voicebox desktop app, create a profile and add the sample with
   its transcript.
3. Note the profile id (visible in `GET /profiles`).
4. Tell the pipeline: `--voicebox-profile <id>`.

## Pipeline configuration

### Environment variables

Read by `AudioPipeline.__init__` from `os.environ`:

```
VOICEBOX_URL=http://127.0.0.1:17493
VOICEBOX_PROFILE=                  # profile name or id; leave empty for server default
VOICEBOX_ENGINE=kokoro
VOICEBOX_LANGUAGE=en
```

### CLI flags on `pipeline/orchestrator.py`

```
--tts-engine {edge,voicebox,auto}    # auto -> voicebox if /health is 2xx
--voice VOICE                        # edge-tts voice name
--edge-rate RATE                     # edge-tts rate adjustment (e.g. '-10%')
--edge-pitch PITCH                   # edge-tts pitch adjustment (e.g. '-5Hz')
--voicebox-url URL
--voicebox-profile PROFILE
--voicebox-engine {kokoro,qwen,...}
--voicebox-language {en,ja,...}
```

### CLI flags on `shorts_runner.py`

```
--tts-engine {edge,voicebox,auto}
--voicebox-url URL
--voicebox-profile PROFILE
--voicebox-engine {kokoro,qwen,...}
--voicebox-language {en,ja,...}
--no-voicebox-fallback
```

### Env-driven for `pipeline/openmontage_ep001.py`

Same five variables (`VOICEBOX_URL`, `VOICEBOX_PROFILE`,
`VOICEBOX_ENGINE`, `VOICEBOX_LANGUAGE`) — read once at module import.
Uses `rate="-10%"` and `pitch="-5Hz"` for a slower, deeper noir narration
cadence by default.

## Behaviour summary

- `tts-engine=edge` — original behavior. `edge-tts` only. No voicebox
  traffic.
- `tts-engine=voicebox` — always voicebox. If the server is unreachable OR
  the call fails for any reason, falls back to edge-tts and logs a
  warning. The downstream ffmpeg concat does not care which backend
  produced the chunks because `voicebox_client.speak_to_mp3()` writes
  44.1 kHz stereo 128 kbps mp3 — the same format `edge-tts` produces.
- `tts-engine=auto` — voicebox if `GET /health` succeeds, else edge-tts.

### Edge-tts rate / pitch tuning

The `--edge-rate` and `--edge-pitch` flags (and equivalent kwargs on
`AudioPipeline.synth_voice()` / `generate_episode_audio()`) adjust the
edge-tts speech synthesis. They are silently ignored by the voicebox
backend.

- `--edge-rate '-10%'` — slows narration by 10% (useful for noir
cadence).
- `--edge-pitch '-5Hz'` — deepens the voice by 5 Hz.
- Omit both for edge-tts defaults (normal speed and pitch).

The `openmontage_ep001.py` standalone pipeline uses `rate="-10%"` and
`pitch="-5Hz"` by default to match the GREY//GHOST noir atmosphere.

## Troubleshooting

| Symptom | Likely cause | Fix |
|---|---|---|
| `VoiceboxUnavailable` at first call | server not started | run `python -m backend.main --port 17493` |
| `unknown profile` from voicebox | profile id typo | `curl localhost:17493/profiles` |
| `cuMemAlloc: out of memory` | engine VRAM too large | switch to `kokoro` or `luxtts` |
| First call is slow | model download from HuggingFace | wait; cache lives under `~/.cache/huggingface` |
| Concat error after switching engines | format mismatch | confirm ffmpeg is on `$PATH` (used by `speak_to_mp3`) |

## Ambient audio integration

Beyond TTS narration, `AudioPipeline` generates real ambient audio
layers (rain, CRT hum, synth drones, heartbeats, etc.) by delegating
to the ffmpeg lavfi generators in `pipeline/ambient_audio.py`.

The wiring works as follows:

1. `generate_audio_layers()` calls `_load_ambient_generators()` which
   lazily imports the 9 generator functions from `ambient_audio.py`.
2. `_find_layer_name()` resolves which generator to use per layer type
   (`ambience`, `tech`, `music`, `fx`) by checking
   `scene["ambient_layers"]` first (set by `scene_generator.py`), then
   falling back to keyword-matching against `scene["sound"]`.
3. `_get_total_duration()` computes the total episode length from scene
   metadata (`duration` → `time` range → 6 s default per scene).
4. Each layer generator produces a stereo WAV at 44.1 kHz.
5. `mix_audio_layers()` combines all layers using ffmpeg `amix` with
   per-layer dB gain adjustment (narration -3 dB, ambience -12 dB,
   tech -15 dB, music -18 dB, fx -6 dB). Falls back to narration-only
   copy if mixing fails.

The ambient layers are skipped silently when no scene requests them
(no `ambient_layers` dict and no matching `sound` keywords), so this
adds zero overhead for runs that don't use ambient audio.

## Where to read the code

- `pipeline/voicebox_client.py` — the HTTP client.
- `pipeline/audio_pipeline.py` — `AudioPipeline.synth_voice` chooses
  the backend; `tts_engine="voicebox"` path is `_synth_via_voicebox`.
  Ambient layer generation and mixing live here too.
- `pipeline/ambient_audio.py` — ffmpeg lavfi generators for rain, CRT
  hum, synth drones, heartbeats, and other cyberpunk atmosphere layers.
- `pipeline/orchestrator.py` — CLI flags.
- `shorts_runner.py` and `pipeline/openmontage_ep001.py` — alternate TTS
  call sites, same pattern.
- `tests/test_voicebox_client.py` — mocked unit tests.

## Removing the integration

If you decide voicebox isn't for you, just don't set `--tts-engine` or
`VOICEBOX_*` env vars and nothing changes — the pipeline stays on
`edge-tts`. No code removal required.
