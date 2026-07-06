#!/usr/bin/env python3
import os, json, time, requests

BASE = os.environ.get("ANIME_PIPELINE_DIR", os.path.expanduser("~/anime-shorts-pipeline"))
ASSETS = os.path.join(BASE, "assets")
WORKFLOW = os.path.join(BASE, "workflows", "comfyui-anime-panels.json")

def load_workflow():
    with open(WORKFLOW, "r", encoding="utf-8") as f:
        return json.load(f)

def ensure_dirs():
    os.makedirs(ASSETS, exist_ok=True)

def queue_workflow(wf):
    # This uploads the single scaffold JSON and then you can clone NLE per panel manually
    # For real automation the scaffold would encode all 3 panels; this script is a manual bridge
    payload = {"prompt": wf}
    r = requests.post("http://127.0.0.1:8188/prompt", json=payload, timeout=20)
    r.raise_for_status()
    print("[OK] Queued workflow in ComfyUI.")

if __name__ == "__main__":
    ensure_dirs()
    wf = load_workflow()
    queue_workflow(wf)
    print("[INFO] Now duplicate the branch 3x in ComfyUI and rename SaveImage to panelA, panelB, panelC.")
