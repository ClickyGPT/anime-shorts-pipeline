#!/usr/bin/env python3
"""
Execution probe for the lean GStreamer path.
Depends on gi.repository.Gst being importable.
"""
from __future__ import annotations

import sys

try:
    import gi
    gi.require_version('Gst', '1.0')
    from gi.repository import Gst
except Exception as exc:
    raise SystemExit(f"GStreamer Python bindings unavailable: {exc}")

Gst.init(None)

print(f"[ok] Gst version: {Gst.version_string()}")
print("[ok] probe complete: GStreamer environment is initialized")
