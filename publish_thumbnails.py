#!/usr/bin/env python3
"""
HEART Thumbnail Publisher — uploads generated thumbnails to YouTube.

Uses YouTube Data API v3:
  - thumbnails.set endpoint (landscape 1280x720 → video thumbnail)
  - thumbnails.set endpoint (vertical 1080x1920 → Shorts video)

Auth: OAuth 2.0 installed-app flow. First run opens browser for consent;
subsequent runs reuse the cached refresh token at:
  ~/.cache/anime-shorts-pipeline/youtube_token.json

KNOWN PLATFORM LIMITATION (as of 2025):
  Custom thumbnails uploaded to Shorts videos via the API ATTACH
  successfully and appear when the Short is viewed in the desktop
  player, but YouTube's mobile Shorts feed IGNORES them — the feed
  always uses an auto-generated frame. We still upload the vertical
  1080x1920 to the Shorts video so the desktop view is on-spec; just
  don't expect it to surface in mobile discovery.

CONVENTIONS:
  - Per-episode manifest lives at episodes/EP00N/publish_manifest.json
    (matches the project's per-episode pattern: image_manifest.json,
    audio_manifest.json, composition_manifest.json are all in episode
    dirs)
  - Thumbnail outputs from thumbnail_gen.py live at thumbnails/
  - OAuth client secrets live at project root as
    youtube_client_secrets.json (NOT committed)

MANIFEST SCHEMA:
  {
    "video_id": "abc123...",     // regular landscape YouTube video
    "shorts_id": "def456..."     // optional, Shorts vertical video
  }

SETUP:
  1. Create an OAuth client at https://console.cloud.google.com/
     (Application type: Desktop app; add the YouTube Data API v3 scope;
     while in unverified mode, add your YouTube channel email as a
     test user under the OAuth consent screen).
  2. Download the JSON → project root as `youtube_client_secrets.json`.
  3. Phone-verify the YouTube channel (required for custom thumbnails;
     unverified channels get a 403 from thumbnails.set).
  4. Upload the landscape and (optionally) Shorts videos via the
     YouTube Studio web UI; capture their video IDs.
  5. Create `episodes/EP001/publish_manifest.json` with the video IDs.
  6. Run `python3 publish_thumbnails.py --dry-run` to preview.
  7. Run `python3 publish_thumbnails.py` to publish. First run opens
     a browser to authorize.

Usage:
    python3 publish_thumbnails.py                  # publish all episodes with a manifest
    python3 publish_thumbnails.py --episode 001    # publish a single episode
    python3 publish_thumbnails.py --dry-run        # local-only preview, no network
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path
from typing import Optional


# ── Paths ────────────────────────────────────────────────────────────────────
PROJECT_ROOT = Path(__file__).resolve().parent
THUMBNAILS_DIR = PROJECT_ROOT / "thumbnails"
EPISODES_DIR = PROJECT_ROOT / "episodes"
CREDENTIALS_PATH = PROJECT_ROOT / "youtube_client_secrets.json"
TOKEN_DIR = Path.home() / ".cache" / "anime-shorts-pipeline"
TOKEN_PATH = TOKEN_DIR / "youtube_token.json"

# YouTube Data API v3 thumbnail upload limits
YOUTUBE_THUMBNAIL_MAX_BYTES = 2 * 1024 * 1024  # 2 MB (inclusive boundary — files AT 2 MB pass)
# OAuth scope — full YouTube account access. `thumbnails.set` is NOT
# available with the readonly scope, and YouTube does not offer a
# narrower "thumbnails only" scope, so the full `youtube` scope is the
# only option. The cached token therefore grants full read/write access
# to your YouTube account — treat it like an SSH private key.
SCOPES = ["https://www.googleapis.com/auth/youtube"]
# Pause between uploads to avoid undocumented burst-rate 429s. The
# API itself is not formally rate-limited per-second, but in practice
# a few uploads in flight can trigger 429 throttling.
UPLOAD_PAUSE_SECONDS = 1.0
# Retry tuple for transient 5xx. Length IS the retry budget (matches
# the POLLINATIONS_BACKOFFS pattern in thumbnail_gen.py). YouTube's
# Data API is more reliable than the free Pollinations service, so a
# single 3s retry is enough.
UPLOAD_BACKOFFS = (0, 3)


# ══════════════════════════════════════════════════════════════════════════════
#  MANIFEST LOADING
# ══════════════════════════════════════════════════════════════════════════════

def _load_episode_manifest(ep_id: str) -> Optional[dict]:
    """Load `episodes/EP<ep_id>/publish_manifest.json` and return the dict,
    or None if the file doesn't exist."""
    # ep_id can be "1" or "001"; normalize to 3-digit.
    try:
        ep_num = int(ep_id)
    except ValueError:
        return None
    ep_dir_name = f"EP{ep_num:03d}"
    manifest_path = EPISODES_DIR / ep_dir_name / "publish_manifest.json"
    if not manifest_path.exists():
        return None
    try:
        with open(manifest_path) as f:
            data = json.load(f)
        if not isinstance(data, dict):
            print(f"    WARN: {manifest_path} is not a JSON object — skipping EP{ep_num:03d}")
            return None
        return data
    except (OSError, json.JSONDecodeError) as exc:
        print(f"    WARN: failed to read {manifest_path}: {exc} — skipping EP{ep_num:03d}")
        return None


# ══════════════════════════════════════════════════════════════════════════════
#  OAUTH 2.0 INSTALLED-APP FLOW
# ══════════════════════════════════════════════════════════════════════════════

def _authenticate():
    """Run OAuth 2.0 installed-app flow, returning an authorized YouTube
    API v3 Resource. Imports the Google libraries lazily so `--dry-run`
    works without them installed."""
    try:
        from google_auth_oauthlib.flow import InstalledAppFlow
        from google.auth.transport.requests import Request
        from google.oauth2.credentials import Credentials
        from googleapiclient.discovery import build
    except ImportError as exc:
        sys.exit(
            f"\n  ERROR: missing dependency {exc.name}\n"
            "  Install: pip install --break-system-packages "
            "google-api-python-client google-auth-oauthlib\n"
        )

    if not CREDENTIALS_PATH.exists():
        sys.exit(
            f"\n  ERROR: OAuth client secrets not found: {CREDENTIALS_PATH}\n"
            "  Download from Google Cloud Console → APIs & Services → "
            "Credentials → OAuth 2.0 Client IDs → Desktop app,\n"
            "  then save the JSON as youtube_client_secrets.json in the project root.\n"
        )

    creds: Optional[object] = None
    if TOKEN_PATH.exists():
        try:
            creds = Credentials.from_authorized_user_file(str(TOKEN_PATH), SCOPES)
        except (OSError, ValueError) as exc:
            print(f"    WARN: cached token at {TOKEN_PATH} unreadable ({exc}); re-authenticating")
            creds = None

    if not creds or not getattr(creds, "valid", False):
        refresh_failed = False
        if creds and getattr(creds, "expired", False) and getattr(creds, "refresh_token", None):
            try:
                creds.refresh(Request())
            except Exception as exc:
                # Stale refresh token (revoked, expired, or unverified-app
                # consent withdrawn). Fall through to the full browser flow
                # so the user can re-consent rather than getting a hard
                # traceback.
                print(f"    WARN: token refresh failed ({exc}); re-authenticating")
                refresh_failed = True
        if refresh_failed or not creds or not getattr(creds, "valid", False):
            flow = InstalledAppFlow.from_client_secrets_file(
                str(CREDENTIALS_PATH), SCOPES,
            )
            # run_local_server opens a browser tab on the user's
            # machine; the redirect URI doesn't need to be pre-registered
            # for a Desktop-app OAuth client.
            creds = flow.run_local_server(port=0)
        TOKEN_DIR.mkdir(parents=True, exist_ok=True)
        TOKEN_PATH.write_text(creds.to_json())
        # 0o600 = owner read/write only. The cached token holds full
        # YouTube account scope, so it should not be world-readable.
        TOKEN_PATH.chmod(0o600)
        print(f"  Cached token: {TOKEN_PATH} (mode 0o600)")

    return build("youtube", "v3", credentials=creds)


# ══════════════════════════════════════════════════════════════════════════════
#  UPLOAD
# ══════════════════════════════════════════════════════════════════════════════

def _upload_thumbnail(youtube, video_id: str, image_path: Path) -> dict:
    """Upload `image_path` (JPG/PNG, ≤ 2 MB) as the custom thumbnail for
    `video_id`. Returns the API response dict (or raises on error)."""
    from googleapiclient.http import MediaFileUpload
    media = MediaFileUpload(
        str(image_path),
        mimetype="image/jpeg",
        resumable=False,
    )
    return youtube.thumbnails().set(
        videoId=video_id,
        media_body=media,
    ).execute()


def _upload_with_retry(youtube, video_id: str, image_path: Path) -> dict:
    """Wrap `_upload_thumbnail` with a small retry loop for transient
    5xx. Length of UPLOAD_BACKOFFS is the total attempt count."""
    from googleapiclient.errors import HttpError
    attempts = len(UPLOAD_BACKOFFS)
    last_exc: Optional[Exception] = None
    for attempt, wait in enumerate(UPLOAD_BACKOFFS):
        if wait > 0:
            print(f"    backoff {wait}s before retry {attempt + 1}/{attempts} ...")
            time.sleep(wait)
        try:
            return _upload_thumbnail(youtube, video_id, image_path)
        except HttpError as exc:
            # Only retry on transient server errors. 4xx (auth, not-found,
            # quota-exceeded) is a hard fail — retrying won't help.
            status = getattr(getattr(exc, "resp", None), "status", None)
            if status is None or status < 500:
                raise
            last_exc = exc
            print(f"    attempt {attempt + 1}/{attempts} got {status}, will retry")
    # All retries exhausted.
    assert last_exc is not None
    raise last_exc


def _check_file_eligible(path: Path) -> Optional[str]:
    """Return None if `path` is eligible for upload, else an error string."""
    if not path.exists():
        return "file not found"
    size = path.stat().st_size
    if size == 0:
        return "file is empty"
    if size > YOUTUBE_THUMBNAIL_MAX_BYTES:
        return f"file is {size / (1024 * 1024):.2f} MB — exceeds YouTube's 2 MB limit"
    return None


# ══════════════════════════════════════════════════════════════════════════════
#  PER-EPISODE PUBLISH
# ══════════════════════════════════════════════════════════════════════════════

def _publish_episode(
    youtube,
    ep_num: int,
    manifest: dict,
    thumbnails_dir: Path,
    dry_run: bool,
) -> dict:
    """Publish one episode's thumbnails. Returns a per-episode results dict."""
    video_id = manifest.get("video_id")
    shorts_id = manifest.get("shorts_id")
    landscape = thumbnails_dir / f"thumb_ep{ep_num:02d}_1280x720.jpg"
    vertical = thumbnails_dir / f"thumb_ep{ep_num:02d}_1080x1920.jpg"

    result = {
        "episode": ep_num,
        "video_id": video_id,
        "shorts_id": shorts_id,
        "uploads": [],
    }

    if not video_id:
        result["uploads"].append({
            "label": "landscape",
            "skipped": "no video_id in manifest",
        })
    else:
        result["uploads"].append(_attempt_upload(
            youtube, video_id, landscape, "landscape", dry_run,
        ))

    if shorts_id:
        result["uploads"].append(_attempt_upload(
            youtube, shorts_id, vertical, "vertical (Shorts)", dry_run,
        ))
    elif vertical.exists():
        # The vertical thumbnail was rendered but the manifest has no
        # shorts_id — surface this so the user doesn't forget about it.
        # (The Shorts platform note in the docstring explains that the
        # mobile Shorts feed ignores custom thumbnails; the user may
        # still want the upload for desktop-player visibility.)
        result["uploads"].append({
            "label": "vertical (Shorts)",
            "status": "skipped",
            "reason": "shorts_id missing from manifest; vertical thumbnail NOT uploaded "
                      "(add shorts_id to episodes/EP<NNN>/publish_manifest.json)",
            "path": str(vertical),
        })
    return result


def _attempt_upload(
    youtube,
    video_id: str,
    image_path: Path,
    label: str,
    dry_run: bool,
) -> dict:
    """Wrap a single thumbnail upload with pre-checks. The result dict
    captures the outcome in a uniform shape."""
    outcome: dict = {
        "label": label,
        "target_video": video_id,
        "path": str(image_path),
    }

    err = _check_file_eligible(image_path)
    if err is not None:
        outcome["status"] = "skipped"
        outcome["reason"] = err
        return outcome

    if dry_run:
        outcome["status"] = "dry-run"
        return outcome

    try:
        resp = _upload_with_retry(youtube, video_id, image_path)
        outcome["status"] = "ok"
        # Response shape: {"items": [{"default": {...}, ...}], "kind": "..."}
        # Trim the kind field; keep thumbnail variant URLs.
        items = resp.get("items", [{}])[0]
        outcome["thumbnails_set"] = {
            k: v for k, v in items.items() if k != "kind"
        }
    except Exception as exc:
        outcome["status"] = "error"
        outcome["error"] = str(exc)
    return outcome


# ══════════════════════════════════════════════════════════════════════════════
#  PRETTY-PRINT PLAN / RESULTS
# ══════════════════════════════════════════════════════════════════════════════

def _print_results(all_results: list[dict], dry_run: bool) -> None:
    print("\n" + "=" * 64)
    label = "DRY-RUN PLAN" if dry_run else "PUBLISH RESULTS"
    print(f"  HEART Thumbnail Publisher — {label}")
    print("=" * 64)

    for ep_result in all_results:
        ep = ep_result["episode"]
        print(f"\n  EP{ep:03d}")
        if ep_result.get("video_id"):
            print(f"    landscape → {ep_result['video_id']}")
        if ep_result.get("shorts_id"):
            print(f"    shorts    → {ep_result['shorts_id']}")
        for upload in ep_result["uploads"]:
            label = upload["label"]
            status = upload.get("status", "—")
            if status == "ok":
                variants = upload.get("thumbnails_set", {})
                n_variants = len([k for k in variants if k in ("default", "high", "medium", "standard", "maxres")])
                print(f"      ✓ {label}: uploaded (API returned {n_variants} thumbnail variants)")
            elif status == "dry-run":
                print(f"      → {label}: would upload {upload['path']}")
            elif status == "skipped":
                print(f"      ⊘ {label}: SKIPPED — {upload.get('reason', upload.get('skipped', '?'))}")
            elif status == "error":
                print(f"      ✗ {label}: ERROR — {upload.get('error', '?')}")

    ok = sum(1 for r in all_results for u in r["uploads"] if u.get("status") == "ok")
    dry = sum(1 for r in all_results for u in r["uploads"] if u.get("status") == "dry-run")
    err = sum(1 for r in all_results for u in r["uploads"] if u.get("status") == "error")
    skp = sum(1 for r in all_results for u in r["uploads"] if u.get("status") == "skipped")

    print("\n  " + "-" * 60)
    if dry_run:
        print(f"  Plan: {dry} uploads, {skp} skipped (missing files / data)")
    else:
        print(f"  Result: {ok} uploaded, {err} errors, {skp} skipped")
    print("=" * 64)


# ══════════════════════════════════════════════════════════════════════════════
#  DISCOVERY + CLI
# ══════════════════════════════════════════════════════════════════════════════

def _discover_episodes() -> list[int]:
    """Walk `episodes/EP*/` and return the list of episode numbers that
    have a publish_manifest.json. Sorted ascending."""
    eps = []
    if not EPISODES_DIR.exists():
        return eps
    for d in sorted(EPISODES_DIR.iterdir()):
        if not d.is_dir() or not d.name.startswith("EP"):
            continue
        try:
            ep_num = int(d.name[2:])
        except ValueError:
            continue
        if (d / "publish_manifest.json").exists():
            eps.append(ep_num)
    return eps


def main() -> int:
    parser = argparse.ArgumentParser(description="HEART Thumbnail Publisher")
    parser.add_argument(
        "--episode", type=str,
        help="Publish only this episode (e.g. '1' or '001')",
    )
    parser.add_argument(
        "--dry-run", action="store_true",
        help="Local-only preview: print what would be uploaded, no network calls",
    )
    parser.add_argument(
        "--thumbnails-dir", type=Path, default=THUMBNAILS_DIR,
        help=f"Directory holding the rendered thumbnails (default: {THUMBNAILS_DIR})",
    )
    args = parser.parse_args()

    # 1. Discover which episodes have a manifest.
    if args.episode:
        try:
            ep_num = int(args.episode)
        except ValueError:
            print(f"  ERROR: --episode expects a number, got {args.episode!r}")
            return 1
        ep_list = [ep_num]
    else:
        ep_list = _discover_episodes()

    if not ep_list:
        print(
            "  No publish_manifest.json files found in episodes/EP*.\n"
            "  Create one (see header docs) and re-run."
        )
        return 1

    # 2. Authenticate (skipped in dry-run).
    youtube = None
    if not args.dry_run:
        youtube = _authenticate()

    # 3. Process each episode.
    all_results: list[dict] = []
    for i, ep_num in enumerate(ep_list):
        manifest = _load_episode_manifest(str(ep_num))
        if manifest is None:
            print(f"  EP{ep_num:03d}: no manifest — skipping")
            continue
        result = _publish_episode(youtube, ep_num, manifest, args.thumbnails_dir, args.dry_run)
        all_results.append(result)
        # Sequential uploads with a small pause to avoid 429s.
        if not args.dry_run and i < len(ep_list) - 1:
            time.sleep(UPLOAD_PAUSE_SECONDS)

    _print_results(all_results, args.dry_run)
    return 0


if __name__ == "__main__":
    sys.exit(main())
