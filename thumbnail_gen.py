#!/usr/bin/env python3
"""
Thumbnail Generator — HEART Series (Ghost Protocol)
====================================================
Generates episode thumbnails from anime keyframes following the HEART
production bible (one character, one expression, one dominant color, minimal
text, maximum curiosity).

Pipeline:
  1. Pollinations.ai  → generated base image (free, no API key, FLUX)
                        or existing keyframe from episodes/EP00X/assets/
  2. Pillow + NumPy   → crop • tint • film grain • vignette • contrast
                        • brightness • Lanczos resize • text overlay
                        • JPEG encode

We use Pillow rather than ffmpeg's `drawtext`/`colorchannelmixer`/`vignette`
filter chain because the bundled ffmpeg on this image (johnvansickle
static 7.0.2) was built WITHOUT a working drawtext filter, and the Linux
fontconfig fallback would resolve bold requests to "Noto Sans" regular —
neither match ffmpeg's drawtext expectations. Pillow sidesteps both.

Source keyframes:  episodes/EP00X/assets/scene_NN.png   (project convention)
Output:            thumbnails/thumb_epNN_1280x720.jpg   (YouTube landscape)
                   thumbnails/thumb_epNN_1080x1920.jpg (Shorts vertical)
                   thumbnails/thumb_base_epNN.jpg      (only if --generate)

Usage:
    # Process existing keyframes into thumbnails
    python thumbnail_gen.py --episode 1

    # Generate new base images via Pollinations.ai (free, no API key)
    python thumbnail_gen.py --episode 1 --generate

    # All episodes
    python thumbnail_gen.py --episode all

    # Validate existing thumbnails
    python thumbnail_gen.py --validate

    # Different project base
    python thumbnail_gen.py --episode 1 --project-base /path/to/project
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
import urllib.parse
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

import numpy as np
from PIL import Image, ImageDraw, ImageEnhance, ImageFont, ImageOps


# ── Paths ────────────────────────────────────────────────────────────────────
PROJECT_BASE_DEFAULT = Path(__file__).resolve().parent


# ── Backend: Pollinations.ai (FLUX) ──────────────────────────────────────────
# Free, no API key. Their FLUX endpoint caps the longer side at ~1024px
# (a 9:16 portrait request comes back as 576x1024); downstream resize via
# LANCZOS takes care of upscaling. The pinned seed makes runs reproducible;
# the backoff tuple absorbs the occasional 5xx / cold-start a free service
# produces.
POLLINATIONS_BASE = "https://image.pollinations.ai/prompt"
POLLINATIONS_TIMEOUT = 120   # seconds per attempt (FLUX cold start)

# Backoffs BEFORE each attempt. Tuple length IS the retry budget (single
# source of truth). First element 0 means "no wait before the first try",
# so we still do exactly len(tuple) attempts in total.
POLLINATIONS_BACKOFFS = (0, 5, 15)


# ── Output sizes ────────────────────────────────────────────────────────────
# YouTube custom thumbnail (landscape)
THUMB_W, THUMB_H = 1280, 720
# Shorts thumbnail (vertical)
SHORTS_THUMB_W, SHORTS_THUMB_H = 1080, 1920


# ── Font (real TTF on disk — bypasses fontconfig oddities) ──────────────────
# This exact TTF is present on Debian/Ubuntu images. The fc-match fallback
# would otherwise resolve bold requests to Noto Sans regular weight.
FONT_REGULAR_PATH = "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"


# ── Thumbnail specification ─────────────────────────────────────────────────
@dataclass
class ThumbnailSpec:
    """Specification for a single episode thumbnail."""
    episode: int
    title: str
    dominant_color: str  # hex like "#0066CC"
    color_tint_strength: float = 0.3
    source_scene: int = 1
    crop_region: str = "center"  # center, top, bottom, face
    text_line1: str = ""
    text_line2: str = ""
    text_position: str = "bottom-left"  # bottom-left, bottom-right, top-left, center
    text_color: str = "#FFFFFF"
    text_shadow: bool = True
    vignette: float = 0.4
    film_grain: float = 0.15
    contrast_boost: float = 1.2
    brightness_adjust: float = 0.0
    cursor_moment: bool = False
    cursor_color: str = "#FFFFFF"  # override for episodes where white-on-tint would be invisible (e.g. EP07)
    gen_prompt: str = ""


# ══════════════════════════════════════════════════════════════════════════════
#  EPISODE THUMBNAIL SPECIFICATIONS — Season 1: Ghost Protocol
# ══════════════════════════════════════════════════════════════════════════════
EPISODE_THUMBNAILS = {
    1: ThumbnailSpec(
        episode=1, title="Ghost Protocol",
        dominant_color="#0066CC", color_tint_strength=0.25,
        source_scene=3, crop_region="face",
        text_line1="EP.01", text_line2="WHO IS LOGGING IN?",
        text_position="bottom-left",
        vignette=0.5, contrast_boost=1.3, cursor_moment=True,
        gen_prompt=(
            "Extreme close-up of a 36-year-old African-Arab Australian man's face, "
            "eyes wide with shock and recognition, one eye reflecting a terminal screen, "
            "neon blue and orange light split across face like glitch, rain in background bokeh, "
            "subtle facial scar along left jawline catching light, "
            "classic 1990s hand-painted anime style, Ghost in the Shell lighting, "
            "painterly cel shading, film grain, high contrast, cyberpunk noir, "
            "dramatic Dutch angle, dark moody atmosphere, "
            "feature-film anime quality, vertical 9:16"
        ),
    ),
    2: ThumbnailSpec(
        episode=2, title="Dead Drop",
        dominant_color="#CC6600", color_tint_strength=0.3,
        source_scene=3, crop_region="center",
        text_line1="EP.02", text_line2="HE KNOWS YOUR NAME",
        text_position="bottom-left",
        vignette=0.45, contrast_boost=1.25,
        gen_prompt=(
            "Low angle shot looking up at a hand emerging from darkness holding "
            "a dark semi-automatic pistol, only the hand and gun visible in a slice "
            "of orange streetlight, rain visible as streaks in the light, "
            "gun pointed at camera, anime speed lines converging on muzzle, "
            "high contrast orange and black, Dutch angle, "
            "classic 1990s anime cinematic moment, film grain, "
            "cyberpunk noir thriller atmosphere, vertical 9:16"
        ),
    ),
    3: ThumbnailSpec(
        episode=3, title="Echo Chamber",
        dominant_color="#00CCCC", color_tint_strength=0.2,
        source_scene=1, crop_region="center",
        text_line1="EP.03", text_line2="WHO WATCHES THE WATCHER?",
        text_position="top-left",
        text_color="#00FFCC",
        vignette=0.35, contrast_boost=1.15,
        gen_prompt=(
            "Grid composition of surveillance screens showing the same man "
            "from multiple angles, each feed labeled 'SUBJECT: UNKNOWN', "
            "one screen shows him looking directly into camera, "
            "CRT scan lines, green and cyan color palette, "
            "dark room reflected in screen glass, paranoia atmosphere, "
            "classic 1990s anime style, Ghost in the Shell aesthetic, "
            "film grain, vertical 9:16"
        ),
    ),
    4: ThumbnailSpec(
        episode=4, title="Blackout",
        dominant_color="#CC0000", color_tint_strength=0.35,
        source_scene=1, crop_region="center",
        text_line1="EP.04", text_line2="WHAT DID HE RUN?",
        text_position="bottom-left",
        text_color="#FF4444",
        vignette=0.6, contrast_boost=1.4,
        brightness_adjust=-0.1,
        gen_prompt=(
            "Data center interior, rows of server racks in darkness, "
            "emergency red lights creating harsh vertical lines, "
            "a silhouette at the far end of an aisle, completely still, "
            "dust particles visible in red light, deep black shadows, "
            "high contrast red and black, anime horror atmosphere, "
            "classic 1990s anime style, film grain, vertical 9:16"
        ),
    ),
    5: ThumbnailSpec(
        episode=5, title="Signal",
        dominant_color="#CC9900", color_tint_strength=0.25,
        source_scene=3, crop_region="face",
        text_line1="EP.05", text_line2="SIGNED WITH HER KEY",
        text_position="bottom-left",
        vignette=0.3, contrast_boost=1.1, cursor_moment=True,
        gen_prompt=(
            "Close-up of a 36-year-old African-Arab Australian man's face, "
            "tears visible but not falling, eyes fixed off-screen, "
            "expression of complex hope and pain, one hand pressed to mouth, "
            "warm gold phone screen light reflected in wet eyes, "
            "vulnerable emotional moment, guard completely down, "
            "painterly anime style, film grain, intimate lighting, "
            "vertical 9:16"
        ),
    ),
    6: ThumbnailSpec(
        episode=6, title="Burn Notice",
        dominant_color="#FF4400", color_tint_strength=0.4,
        source_scene=2, crop_region="center",
        text_line1="EP.06", text_line2="YOU WERE THE ASSET",
        text_position="bottom-right",
        vignette=0.5, contrast_boost=1.35,
        gen_prompt=(
            "Man descending fire escape in rain, above him a window glows orange "
            "with explosion, below him dark wet street, figure framed by metal "
            "fire escape grid creating cage composition, rain streaks diagonal, "
            "looking up at window with expression of betrayal not fear, "
            "anime dramatic angle, high contrast orange and dark blue, "
            "film grain, cyberpunk noir, vertical 9:16"
        ),
    ),
    7: ThumbnailSpec(
        episode=7, title="The File",
        dominant_color="#FFFFFF", color_tint_strength=0.15,
        source_scene=2, crop_region="face",
        text_line1="EP.07", text_line2="YOU BUILT IT",
        text_position="bottom-left",
        text_color="#AAAAAA",
        vignette=0.25, contrast_boost=1.5, cursor_moment=True, cursor_color="#222222",
        gen_prompt=(
            "Close-up of a 36-year-old African-Arab Australian man's face, "
            "lit by harsh white screen light, eyes scanning left to right, "
            "expression shifting to dawning horror, one hand rising to touch "
            "his own head, code reflected in eyes, quiet horror no screaming, "
            "high contrast white and black, anime psychological moment, "
            "clinical lighting, film grain, vertical 9:16"
        ),
    ),
    8: ThumbnailSpec(
        episode=8, title="Reset",
        dominant_color="#000033", color_tint_strength=0.2,
        source_scene=3, crop_region="face",
        text_line1="EP.08", text_line2="CHOOSE.",
        text_position="center",
        text_color="#FFFFFF",
        vignette=0.7, contrast_boost=1.2,
        brightness_adjust=-0.15, cursor_moment=True,
        gen_prompt=(
            "Extreme close-up of a single brown eye with amber flecks, "
            "a terminal reflection visible in the iris showing 'Y/N' prompt, "
            "a single tear forming at corner but not falling, "
            "two worlds in one eye — warm iris vs cold blue reflection, "
            "most intimate frame possible, anime micro-expression style, "
            "dark background, film grain, maximum emotional weight, "
            "vertical 9:16"
        ),
    ),
}


# ══════════════════════════════════════════════════════════════════════════════
#  PILLOW + NUMPY POST-PROCESSING HELPERS
# ══════════════════════════════════════════════════════════════════════════════

def _hex_to_rgb(hex_color: str) -> tuple[int, int, int]:
    h = hex_color.lstrip("#")
    return (int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16))


def _crop_for_aspect(img: Image.Image, crop_region: str) -> Image.Image:
    """Crop the source per the spec's region. All paths preserve full width
    so we don't lose half the frame on portrait Pollinations sources (the
    original 9:32+x offset in ffmpeg clamped to source bounds at 9:16 and
    discarded ~50% of the image's width).

      - "center": pass-through (no crop)
      - "face":   upper half (face / tight framing sits in the top of cinematic keyframes)
      - "top":    upper 70%
      - "bottom": lower 70%
    """
    w, h = img.size
    if crop_region == "face":
        return img.crop((0, 0, w, h // 2))
    if crop_region == "top":
        return img.crop((0, 0, w, int(h * 0.7)))
    if crop_region == "bottom":
        return img.crop((0, int(h * 0.3), w, h))
    # center: no crop
    return img


def _apply_tint(img: Image.Image, spec: ThumbnailSpec) -> Image.Image:
    """Elementwise per-channel mix toward the dominant color."""
    r, g, b = _hex_to_rgb(spec.dominant_color)
    t = spec.color_tint_strength
    r_mix = 1.0 - t + t * (r / 255)
    g_mix = 1.0 - t + t * (g / 255)
    b_mix = 1.0 - t + t * (b / 255)
    arr = np.array(img, dtype=np.float32)
    arr[:, :, 0] *= r_mix
    arr[:, :, 1] *= g_mix
    arr[:, :, 2] *= b_mix
    return Image.fromarray(np.clip(arr, 0, 255).astype(np.uint8), "RGB")


def _apply_grain(img: Image.Image, spec: ThumbnailSpec) -> Image.Image:
    """Gaussian noise equivalent to ffmpeg noise=alls=N:allf=t+u (per-pixel)."""
    if spec.film_grain <= 0:
        return img
    arr = np.array(img, dtype=np.float32)
    # ffmpeg's "alls" amplitude maps roughly to (N / 255) — at N=4-5 we get
    # visibly noticeable grain without overpowering the image.
    sigma = spec.film_grain * 30.0
    noise = np.random.normal(0.0, sigma, arr.shape).astype(np.float32)
    arr += noise
    return Image.fromarray(np.clip(arr, 0, 255).astype(np.uint8), "RGB")


def _apply_vignette(img: Image.Image, spec: ThumbnailSpec) -> Image.Image:
    """Radial darkening mask, corners darken most."""
    if spec.vignette <= 0:
        return img
    arr = np.array(img, dtype=np.float32) / 255.0
    h, w = arr.shape[:2]
    # Normalized coordinates [-1, 1] centered at (0, 0); distance from
    # center is 1.0 at corners (sqrt(2)max -> 1 normalized).
    y_idx, x_idx = np.indices((h, w), dtype=np.float32)
    y_n = (y_idx - h / 2.0) / (h / 2.0)
    x_n = (x_idx - w / 2.0) / (w / 2.0)
    distance = np.sqrt(x_n ** 2 + y_n ** 2) / np.sqrt(2.0)
    mask = 1.0 - distance * spec.vignette
    mask = np.clip(mask, 0.0, 1.0)
    arr *= mask[:, :, np.newaxis]
    return Image.fromarray(np.clip(arr * 255, 0, 255).astype(np.uint8), "RGB")


def _apply_eq(img: Image.Image, spec: ThumbnailSpec) -> Image.Image:
    """Contrast + brightness equivalent to ffmpeg eq filter."""
    img = ImageEnhance.Contrast(img).enhance(spec.contrast_boost)
    # ffmpeg brightness=0 means "no change" — Pillow's neutral is 1.0.
    img = ImageEnhance.Brightness(img).enhance(1.0 + spec.brightness_adjust)
    return img


def _load_font(size: int) -> ImageFont.ImageFont:
    """Load the bundled DejaVu Sans Bold TTF, falling back to Pillow's default."""
    try:
        return ImageFont.truetype(FONT_REGULAR_PATH, size)
    except OSError as exc:
        print(f"    WARN: could not load {FONT_REGULAR_PATH}: {exc}")
        return ImageFont.load_default()


def _text_bbox(font, text: str) -> tuple[int, int]:
    """Return (width, height) of the rendered text in pixels."""
    if not text:
        return (0, 0)
    bbox = font.getbbox(text)
    return (bbox[2] - bbox[0], bbox[3] - bbox[1])


def _compute_text_positions(
    spec: ThumbnailSpec, out_w: int, out_h: int, font_l1, font_l2,
) -> tuple[tuple[int, int], tuple[int, int]]:
    """Return ((x1, y1), (x2, y2)) for the two text lines at the spec'd position.
    Matches the prior ffmpeg drawtext y-math (bottom-left: y = h - th - margin)."""
    w_l1, h_l1 = _text_bbox(font_l1, spec.text_line1)
    w_l2, h_l2 = _text_bbox(font_l2, spec.text_line2)
    pad = 60

    if spec.text_position == "top-left":
        return ((pad, pad), (pad, pad + h_l1 + 14))
    if spec.text_position == "bottom-right":
        return ((out_w - w_l1 - pad, out_h - h_l1 - 120),
                (out_w - w_l2 - pad, out_h - h_l2 - 60))
    if spec.text_position == "center":
        # tight vertical stack centered on the frame, line2 below line1
        gap_above = max(0, (out_h - h_l1 - h_l2 - 24) // 2)
        return ((max(0, (out_w - w_l1) // 2), gap_above),
                (max(0, (out_w - w_l2) // 2), gap_above + h_l1 + 24))
    # default: bottom-left
    return ((pad, out_h - h_l1 - 120),
            (pad, out_h - h_l2 - 60))


def _draw_thumbnail_text(canvas: Image.Image, spec: ThumbnailSpec) -> None:
    """Compose text + drop shadow onto the canvas at the spec'd position.

    Glyphs are rendered on a transparent RGBA overlay at 2× the canvas size,
    then downsampled to canvas size with LANCZOS. The LANCZOS blend gives
    noticeably crisper edges than drawing antialiased text directly at the
    target pixel size — each output pixel gets a 4×4 weighted window over
    the 2× glyph grid, smoothing sub-pixel transitions.

    The 1× font is still used for `_compute_text_positions()` so the same
    position math (bottom-left, bottom-right, top-left, center) keeps
    working unchanged; positions are simply multiplied by the supersample
    factor when drawing onto the 2× overlay.
    """
    if not spec.text_line1 and not spec.text_line2 and not spec.cursor_moment:
        return
    # Larger font on the 1080x1920 vertical to keep visual weight parity
    # with the landscape 1280x720 at the same screen real-estate.
    is_vertical = canvas.size[0] >= canvas.size[1]
    size_l1 = 96 if is_vertical else 56
    size_l2 = 72 if is_vertical else 40

    # Use 1× fonts ONLY for position math (cheap, one-off).
    font_l1_pos = _load_font(size_l1)
    font_l2_pos = _load_font(size_l2)
    (x1, y1), (x2, y2) = _compute_text_positions(
        spec, canvas.size[0], canvas.size[1], font_l1_pos, font_l2_pos,
    )

    # 2× supersample overlay
    W, H = canvas.size
    SS = 2
    SS_W, SS_H = W * SS, H * SS
    overlay = Image.new("RGBA", (SS_W, SS_H), (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)

    font_l1_ss = _load_font(size_l1 * SS)
    font_l2_ss = _load_font(size_l2 * SS)

    fill_rgb = _hex_to_rgb(spec.text_color)
    fill_rgba = fill_rgb + (255,)
    # 200/255 alpha for shadow — semi-translucent matches ffmpeg drawtext's
    # black@0.7 but stays slightly softer so the downsample blend reads cleanly.
    shadow_rgba = (0, 0, 0, 200) if spec.text_shadow else None
    # 3 logical-pixel drop-shadow offset = 6 rendered pixels at 2×.
    SHADOW_OFF = 3 * SS

    def _paint(text: str, font, x: int, y: int) -> None:
        sx, sy = x * SS, y * SS
        if shadow_rgba is not None:
            draw.text((sx + SHADOW_OFF, sy + SHADOW_OFF), text, font=font, fill=shadow_rgba)
        draw.text((sx, sy), text, font=font, fill=fill_rgba)

    if spec.text_line1:
        _paint(spec.text_line1, font_l1_ss, x1, y1)
    if spec.text_line2:
        _paint(spec.text_line2, font_l2_ss, x2, y2)

    # Cursor motif ("blinking cursor" — visual heartbeat meaning
    # "someone is still there"). ~40px tall caret at lower-right of
    # the frame. The 0.5s on/off blink is IMPLIED in the static
    # thumbnail — we render the "on" half-cycle at full opacity so
    # viewers immediately recognize it as a live terminal cursor.
    # Rendered inside the same 2× overlay path so it composites with
    # the text in one alpha_composite call.
    if spec.cursor_moment:
        # Caret dimensions: ~5% of frame height tall, ~45% of that wide.
        # min 40px tall on landscape keeps it readable on a small preview.
        curs_h = max(40, int(0.05 * H))
        curs_w = int(curs_h * 0.45)
        # Position: 6% inset from right edge, 5% inset from bottom.
        cx_max = W - int(0.06 * W)
        cy_max = H - int(0.05 * H)
        cx1 = cx_max - curs_w
        cy1 = cy_max - curs_h
        cx2 = cx_max
        cy2 = cy_max
        cursor_rgba = tuple(_hex_to_rgb(spec.cursor_color)) + (240,)
        draw.rectangle(
            [cx1 * SS, cy1 * SS, cx2 * SS, cy2 * SS],
            fill=cursor_rgba,
        )

    # LANCZOS downsample to canvas size
    overlay_ds = overlay.resize((W, H), Image.LANCZOS)

    # Composite onto the canvas — handle the RGB→RGBA mode mismatch inline.
    if canvas.mode == "RGBA":
        canvas.alpha_composite(overlay_ds)
    else:
        work = canvas.convert("RGBA")
        work.alpha_composite(overlay_ds)
        canvas.paste(work.convert("RGB"))


def _grade_base(img: Image.Image, spec: ThumbnailSpec) -> Image.Image:
    """Apply the per-spec grade once: crop • tint • eq • grain • vignette.

    Filter ordering matches the original ffmpeg chain: tint first, then
    contrast/brightness (on a clean tinted image), then grain (placed at
    *nominal* brightness), then vignette darkens a frame whose grain is
    already established. Putting `eq` AFTER grain/vignette as in the prior
    PIL attempt amplified noise by 1.3x — wrong.
    """
    img = _crop_for_aspect(img.convert("RGB"), spec.crop_region)
    img = _apply_tint(img, spec)
    img = _apply_eq(img, spec)
    img = _apply_grain(img, spec)
    img = _apply_vignette(img, spec)
    return img


def _save_jpg(img: Image.Image, path: Path, quality: int = 92) -> bool:
    """Save image as JPG, converting from RGB if needed."""
    try:
        if img.mode != "RGB":
            img = img.convert("RGB")
        path.parent.mkdir(parents=True, exist_ok=True)
        img.save(path, "JPEG", quality=quality, optimize=True)
        return True
    except Exception as e:
        print(f"  save failed for {path}: {e}")
        return False


def process_thumbnail(
    spec: ThumbnailSpec,
    source_path: Path,
    output_1280: Path,
    output_shorts: Path,
) -> bool:
    """Render both 1280x720 and 1080x1920 thumbnails from one source image."""
    try:
        with Image.open(source_path) as src_img:
            graded = _grade_base(src_img, spec)
    except Exception as e:
        print(f"  failed to load source: {source_path} ({e})")
        return False

    # 1280x720 — YouTube landscape thumbnail
    out1 = ImageOps.fit(graded, (THUMB_W, THUMB_H), method=Image.LANCZOS)
    _draw_thumbnail_text(out1, spec)
    if not _save_jpg(out1, output_1280):
        return False
    print(f"  OK {output_1280.name} ({output_1280.stat().st_size // 1024}KB)")

    # 1080x1920 — Shorts vertical
    out2 = ImageOps.fit(graded, (SHORTS_THUMB_W, SHORTS_THUMB_H), method=Image.LANCZOS)
    _draw_thumbnail_text(out2, spec)
    if not _save_jpg(out2, output_shorts):
        return False
    print(f"  OK {output_shorts.name} ({output_shorts.stat().st_size // 1024}KB)")

    return True


# ══════════════════════════════════════════════════════════════════════════════
#  BASE IMAGE GENERATION (Pollinations.ai, free, no API key)
# ══════════════════════════════════════════════════════════════════════════════

def generate_base_image(spec: ThumbnailSpec, thumbnails_dir: Path) -> Optional[Path]:
    """Generate a new base image via Pollinations.ai.

    URL pattern:
        https://image.pollinations.ai/prompt/{url_encoded_prompt}
            ?width=W&height=H&seed=N&nologo=true&model=flux

    The response body is the image itself (JPEG by default). The pinned
    seed gives deterministic re-runs; the retry loop absorbs the
    occasional 5xx or "still loading" payload a free service can produce.
    """
    output_path = thumbnails_dir / f"thumb_base_ep{spec.episode:02d}.jpg"
    if output_path.exists():
        print(f"  Base image exists: {output_path.name}")
        return output_path

    if not spec.gen_prompt:
        print("  No gen_prompt on spec — cannot generate base image")
        return None

    seed = spec.episode * 1000 + 42  # deterministic per episode
    encoded = urllib.parse.quote(spec.gen_prompt, safe="")
    url = (
        f"{POLLINATIONS_BASE}/{encoded}"
        f"?width={SHORTS_THUMB_W}"
        f"&height={SHORTS_THUMB_H}"
        f"&seed={seed}"
        f"&nologo=true"
        f"&model=flux"
    )

    attempts = len(POLLINATIONS_BACKOFFS)
    print(f"  Generating base image via Pollinations.ai (seed={seed})...")
    for attempt, wait in enumerate(POLLINATIONS_BACKOFFS):
        if wait > 0:
            print(f"    backoff {wait}s before retry {attempt + 1}/{attempts} ...")
            time.sleep(wait)
        try:
            req = urllib.request.Request(
                url,
                headers={"User-Agent": "anime-shorts-pipeline/1.0"},
            )
            with urllib.request.urlopen(req, timeout=POLLINATIONS_TIMEOUT) as resp:
                data = resp.read()
            # A "still loading" Pollinations response can be a tiny HTML
            # page; treat suspiciously small payloads as a retry-worthy
            # failure.
            if len(data) < 1024:
                print(f"    attempt {attempt + 1}: payload too small "
                      f"({len(data)}B) — retrying")
                continue
            output_path.parent.mkdir(parents=True, exist_ok=True)
            output_path.write_bytes(data)
            size_kb = output_path.stat().st_size // 1024
            print(f"  Generated: {output_path.name} ({size_kb}KB)")
            return output_path
        except Exception as e:
            print(f"    attempt {attempt + 1} failed: {e}")
            continue

    print(f"  Pollinations generation failed after {attempts} attempts")
    return None


def get_source_image(spec: ThumbnailSpec, project_base: Path) -> Optional[Path]:
    """Locate a usable source image for the episode."""
    thumbnails_dir = project_base / "thumbnails"
    candidates: list[Path] = []

    # 1. Generated base (if --generate was run previously). Pollinations
    #    writes .jpg; any older FAL run would have left .png behind.
    for ext in ("jpg", "png"):
        base_path = thumbnails_dir / f"thumb_base_ep{spec.episode:02d}.{ext}"
        if base_path.exists():
            candidates.append(base_path)
            break

    # 2. Episode-scoped keyframes (project convention)
    ep_assets = project_base / "episodes" / f"EP{spec.episode:03d}" / "assets"
    preferred = ep_assets / f"scene_{spec.source_scene:02d}.png"
    if preferred.exists():
        candidates.append(preferred)

    # 3. Any other scene from the same episode
    if ep_assets.exists():
        for alt in sorted(ep_assets.glob("scene_*.png")):
            if alt not in candidates:
                candidates.append(alt)

    # 4. Season-wide fallback (EP001 assets, if not the target episode)
    if spec.episode != 1:
        ep1_assets = project_base / "episodes" / "EP001" / "assets"
        if ep1_assets.exists():
            for alt in sorted(ep1_assets.glob("scene_*.png")):
                if alt not in candidates:
                    candidates.append(alt)

    if not candidates:
        return None

    chosen = candidates[0]
    try:
        rel = chosen.relative_to(project_base)
    except ValueError:
        rel = chosen
    print(f"  Using source: {rel}")
    return chosen


# ══════════════════════════════════════════════════════════════════════════════
#  ORCHESTRATION + CLI
# ══════════════════════════════════════════════════════════════════════════════

def _ffprobe_dims(path: Path) -> Optional[tuple[int, int]]:
    """Return (width, height) of a video/image file via ffprobe, or None."""
    try:
        cmd = [
            "ffprobe", "-v", "quiet",
            "-print_format", "json",
            "-show_streams", str(path),
        ]
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=10)
        if result.returncode != 0:
            return None
        data = json.loads(result.stdout)
    except Exception:
        return None
    for stream in data.get("streams", []):
        if stream.get("codec_type") == "video":
            w = stream.get("width")
            h = stream.get("height")
            if w and h:
                return (w, h)
    return None


def generate_episode_thumbnail(
    episode: int,
    project_base: Path,
    generate: bool = False,
) -> Optional[Path]:
    """Generate thumbnail for a single episode."""
    spec = EPISODE_THUMBNAILS.get(episode)
    if not spec:
        print(f"  No thumbnail spec for episode {episode}")
        return None

    thumbnails_dir = project_base / "thumbnails"
    thumbnails_dir.mkdir(parents=True, exist_ok=True)

    print(f"\n[EP{episode:02d}] {spec.title}")
    print(f"  Dominant color: {spec.dominant_color}")

    if generate:
        source = generate_base_image(spec, thumbnails_dir) or get_source_image(spec, project_base)
    else:
        source = get_source_image(spec, project_base)

    if not source:
        print(f"  No source image available — run --generate or place keyframes first")
        return None

    output_1280 = thumbnails_dir / f"thumb_ep{episode:02d}_1280x720.jpg"
    output_shorts = thumbnails_dir / f"thumb_ep{episode:02d}_1080x1920.jpg"

    if process_thumbnail(spec, source, output_1280, output_shorts):
        return output_1280
    return None


def generate_all_thumbnails(project_base: Path, generate: bool = False) -> dict:
    """Generate thumbnails for all 8 episodes."""
    print("=" * 60)
    print("  HEART Thumbnail Generator")
    print("  Philosophy: One character, one expression, one color,")
    print("              minimal text, maximum curiosity")
    print("=" * 60)
    results = {}
    for ep in sorted(EPISODE_THUMBNAILS.keys()):
        result = generate_episode_thumbnail(ep, project_base, generate=generate)
        results[ep] = result is not None
    print(f"\n{'=' * 60}")
    print("  Summary:")
    for ep, success in results.items():
        mark = "✓" if success else "✗"
        print(f"    {mark} EP{ep:02d} — {EPISODE_THUMBNAILS[ep].title}")
    print("=" * 60)
    return results


def validate_thumbnails(project_base: Path) -> None:
    """Check existing thumbnail files meet the expected dimensions."""
    thumbnails_dir = project_base / "thumbnails"
    print(f"\n  Validating {thumbnails_dir}...")
    expected = [
        ("_1280x720.jpg", THUMB_W, THUMB_H),
        ("_1080x1920.jpg", SHORTS_THUMB_W, SHORTS_THUMB_H),
    ]
    for ep in sorted(EPISODE_THUMBNAILS.keys()):
        for suffix, expected_w, expected_h in expected:
            path = thumbnails_dir / f"thumb_ep{ep:02d}{suffix}"
            if not path.exists():
                print(f"    ✗ EP{ep:02d}{suffix}: MISSING")
                continue
            dims = _ffprobe_dims(path)
            if dims is None:
                print(f"    ✗ EP{ep:02d}{suffix}: ffprobe failed")
                continue
            w, h = dims
            size_kb = path.stat().st_size // 1024
            ok = (w == expected_w and h == expected_h and size_kb >= 5)
            mark = "✓" if ok else "✗"
            print(f"    {mark} EP{ep:02d}{suffix}: {w}x{h} ({size_kb}KB)")


def main() -> int:
    parser = argparse.ArgumentParser(description="HEART Thumbnail Generator")
    parser.add_argument("--episode", default="all",
                        help="Episode number (1-8) or 'all' (default)")
    parser.add_argument("--generate", action="store_true",
                        help="Generate new base images via Pollinations.ai "
                             "(free, no API key)")
    parser.add_argument("--validate", action="store_true",
                        help="Validate existing thumbnails")
    parser.add_argument("--project-base", default=str(PROJECT_BASE_DEFAULT),
                        help="Project base directory (default: parent of this script)")
    args = parser.parse_args()

    project_base = Path(args.project_base).resolve()

    if args.validate:
        validate_thumbnails(project_base)
        return 0

    if args.episode.lower() == "all":
        generate_all_thumbnails(project_base, generate=args.generate)
    else:
        try:
            ep_num = int(args.episode)
            if ep_num not in EPISODE_THUMBNAILS:
                raise ValueError(f"Episode {ep_num} not in {list(EPISODE_THUMBNAILS.keys())}")
            generate_episode_thumbnail(ep_num, project_base, generate=args.generate)
        except ValueError as e:
            print(f"Invalid episode: {e}")
            return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
