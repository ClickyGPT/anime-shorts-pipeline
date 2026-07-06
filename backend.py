#!/usr/bin/env python3
"""
anime-shorts-pipeline backend abstraction

Modes:
    auto        - only comfyui if reachable; otherwise fail fast with instructions
    comfyui     - require local ComfyUI server reachable at COMFYUI_URL
    placeholder - create solid-color panels (always succeeds)
    folder      - reuse first 3 images from COMFYUI_DIR/output|inputs|assets|assets/
    clipboard   - try to paste images from clipboard
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

BASE = Path(__file__).resolve().parent
ASSETS = BASE / "assets"
WORKFLOW = BASE / "workflows" / "comfyui-anime-panels.json"
DEFAULT_PANELS = ["panelA", "panelB", "panelC"]
COMFY_URL = os.environ.get("COMFYUI_URL", "http://127.0.0.1:8188")
COMFY_DIR = Path(os.environ.get("COMFYUI_DIR", Path.home() / "ComfyUI"))


def comfyui_available() -> bool:
    try:
        import requests as req

        r = req.get(f"{COMFY_URL}/system_stats", timeout=3)
        return r.ok
    except Exception:
        return False


def folder_available() -> bool:
    patterns = [
        COMFY_DIR / "output",
        COMFY_DIR / "inputs",
        COMFY_DIR / "assets",
        ASSETS,
    ]
    for base in patterns:
        if base.exists():
            if base.is_dir() and not (base / "assets").is_dir():
                pass
            elif (base / "assets").is_dir():
                base = base / "assets"
            candidates = sorted(base.rglob("*.png")) + sorted(base.rglob("*.jpg")) + sorted(base.rglob("*.jpeg"))
            if candidates:
                return True
    return False


def clipboard_available() -> bool:
    return any(shutil.which(cmd) for cmd in (["wl-paste", "xclip", "xsel"]) or [])


def _hex_to_rgb(hex_color: str) -> tuple[int, int, int]:
    hex_color = hex_color.lstrip('#')
    return tuple(int(hex_color[i:i+2], 16) for i in (0, 2, 4))


def _scale_copy(src: Path, dst: Path, width: int = 1080, height: int = 1920) -> None:
    try:
        from PIL import Image

        img = Image.open(src).convert("RGB")
        img = img.resize((width, height), Image.LANCZOS)
        img.save(dst)
    except Exception:
        shutil.copy2(src, dst)


def _candidate_images() -> list[Path]:
    patterns = [
        COMFY_DIR / "assets",
        COMFY_DIR / "output",
        COMFY_DIR / "inputs",
        COMFY_DIR / "assets",
        ASSETS,
    ]
    out: list[Path] = []
    seen: set[Path] = set()
    for base in patterns:
        if not base.exists():
            continue
        if (base / "assets").is_dir():
            base = base / "assets"
        for p in sorted(base.rglob("*.png")) + sorted(base.rglob("*.jpg")) + sorted(base.rglob("*.jpeg")):
            try:
                resolved = p.resolve()
            except Exception:
                continue
            if resolved in seen:
                continue
            seen.add(resolved)
            out.append(resolved)
    return out


def resolve_n_candidates(count: int = 5) -> list[Path]:
    candidates = _candidate_images()
    if not candidates:
        print("[backend] folder mode: no source images found")
        return []
    if len(candidates) < count:
        print(f"[backend] folder mode: not enough pictures found (count={len(candidates)}). Use what is available.")
    return candidates[:count]


def generate_panel_from_folder(panel_name: str) -> Path | None:
    candidates = _candidate_images()
    if not candidates:
        print("[backend] folder mode: no source images found")
        return None
    idx = DEFAULT_PANELS.index(panel_name) if panel_name in DEFAULT_PANELS else DEFAULT_PANELS.index(panel_name)
    if idx >= len(candidates):
        print(f"[backend] folder mode: not enough images for {panel_name}")
        return None
    src = candidates[idx]
    dst = ASSETS / f"{panel_name}.png"
    _scale_copy(src, dst)
    print(f"[backend] folder -> {dst}  (from {src})")
    return dst


def generate_panel_from_clipboard(panel_name: str) -> Path | None:
    dst = ASSETS / f"{panel_name}.png"
    try:
        from PIL import ImageGrab

        img = ImageGrab.grabclipboard()
        if img is None:
            print(f"[backend] clipboard: no image on clipboard for {panel_name}")
            return None
        img = img.convert("RGB").resize((1080, 1920), Image.LANCZOS)
        img.save(dst)
        print(f"[backend] clipboard -> {dst}")
        return dst
    except Exception as exc:
        print(f"[backend] clipboard failed: {exc}")
        return None


def generate_panel(panel_name: str, mode: str) -> Path | None:
    if mode == "comfyui":
        return None
    if mode == "placeholder":
        color = {"panelA": "#0f172a", "panelB": "#1e293b", "panelC": "#0b1a2e"}.get(panel_name, "#111111")
        try:
            from PIL import Image, ImageDraw
        except Exception as exc:
            print(f"[backend] Pillow missing: {exc}")
            return None
        out = ASSETS / f"{panel_name}.png"
        img = Image.new("RGB", (1080, 1920), _hex_to_rgb(color))
        d = ImageDraw.Draw(img)
        d.text((80, 180), panel_name, fill=(255, 255, 255))
        img.save(out)
        print(f"[backend] placeholder -> {out}")
        return out
    if mode == "folder":
        return generate_panel_from_folder(panel_name)
    if mode == "clipboard":
        return generate_panel_from_clipboard(panel_name)
    return None


def resolve_backend(requested: str | None, strict: bool = True) -> tuple[str, bool]:
    if requested in {"comfyui", "placeholder", "folder", "clipboard"}:
        return requested, True
    if requested == "auto":
        if comfyui_available():
            return "comfyui", True
        if folder_available():
            return "folder", True
        if clipboard_available():
            return "clipboard", True
        if strict:
            return "comfyui", False
        return "placeholder", True
    return "placeholder", True


def comfyui_instructions() -> str:
    return "\n".join(
        [
            "[FIX] Local ComfyUI is not reachable. Fastest path on this machine:",
            f"  1) export COMFYUI_DIR={COMFY_DIR}  # set to your real client state folder",
            f"  2) cd {COMFY_DIR}",
            "  3) python3 main.py --client-watch",
            f"  4) export COMFYUI_URL='{COMFY_URL}'",
            "  5) rerun: python3 assemble.py --backend comfyui",
        ]
    )

