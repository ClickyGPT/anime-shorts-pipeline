#!/usr/bin/env python3
"""
HEART Thumbnail Publisher — End-to-End Live Test
=================================================

Creates a temporary UNLISTED test video on the user's YouTube channel,
invokes publish_thumbnails.py to upload a HEART thumbnail to it,
verifies the thumbnail actually attached (via videos.list + URL fetch),
and cleans up.

SAFETY:
  - Test video is created with privacyStatus=unlisted (never public)
  - Title is "HEART E2E TEST — DELETE MANUALLY IF ORPHANED" so any
    orphan is easy to find and delete via Studio
  - Cleanup runs in a finally block even if any step fails
  - Quota cost is ~1700 units/run (videos.insert=1600, thumbnails.set=50,
    videos.list=1, videos.delete=50); the script prints this estimate
    up front so you don't blow your daily budget
  - Phone verification required: the script detects the specific 403
    "thumbnail not allowed" error and points the user to YouTube's
    phone-verification flow

USAGE:
  # Full live test (creates test video, publishes, verifies, cleans up)
  python3 test_publish_e2e.py

  # Preflight + plan only, no network calls
  python3 test_publish_e2e.py --dry-run

  # Keep the test video for manual inspection
  python3 test_publish_e2e.py --keep-video

  # Use a different thumbnail
  python3 test_publish_e2e.py --thumbnail thumbnails/thumb_ep05_1280x720.jpg

  # Use a specific local video file as the test source
  python3 test_publish_e2e.py --video-file /path/to/video.mp4

  # Default on failure: KEEP the test video for debugging.
  # Add this flag to delete it even on failure.
  python3 test_publish_e2e.py --cleanup-on-failure
"""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
import urllib.request
from pathlib import Path
from typing import Optional


# ── Paths ────────────────────────────────────────────────────────────────────
PROJECT_ROOT = Path(__file__).resolve().parent
THUMBNAILS_DIR = PROJECT_ROOT / "thumbnails"
EPISODES_DIR = PROJECT_ROOT / "episodes"
EP001_DIR = EPISODES_DIR / "EP001"
CREDENTIALS_PATH = PROJECT_ROOT / "youtube_client_secrets.json"
TOKEN_PATH = Path.home() / ".cache" / "anime-shorts-pipeline" / "youtube_token.json"

# Reuse the same scope as publish_thumbnails.py — the full `youtube` scope
# already covers videos.insert / videos.delete / thumbnails.set, so the
# cached token from a prior `publish_thumbnails.py` run can be reused as-is.
SCOPES = ["https://www.googleapis.com/auth/youtube"]

# YouTube Data API v3 quota costs (units per call)
QUOTA_VIDEO_INSERT = 1600
QUOTA_THUMBNAILS_SET = 50
QUOTA_VIDEOS_LIST = 1
QUOTA_VIDEOS_DELETE = 50
QUOTA_COST_ESTIMATE = (
    QUOTA_VIDEO_INSERT + QUOTA_THUMBNAILS_SET + QUOTA_VIDEOS_LIST + QUOTA_VIDEOS_DELETE
)
DAILY_QUOTA_DEFAULT = 10000

# Test video safety metadata
TEST_VIDEO_TITLE = "HEART E2E TEST — DELETE MANUALLY IF ORPHANED"
TEST_VIDEO_DESCRIPTION = (
    "Auto-created by test_publish_e2e.py for HEART thumbnail publisher "
    "testing. Should be auto-deleted within seconds. If you see this, "
    "cleanup failed — delete the video manually at https://studio.youtube.com/."
)


# ══════════════════════════════════════════════════════════════════════════════
#  TEST VIDEO SOURCE
# ══════════════════════════════════════════════════════════════════════════════

def _generate_test_video(output_path: Path) -> tuple[bool, str]:
    """Generate a 5-second color-bar test pattern via ffmpeg lavfi.
    Returns (ok, stderr_tail). stderr_tail is the last 200 bytes of
    ffmpeg's stderr (empty on success) so the caller can surface
    generation failures with a useful hint."""
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        return False, "ffmpeg not found on PATH"
    cmd = [
        ffmpeg, "-y",
        "-f", "lavfi",
        "-i", "testsrc=duration=5:size=320x240:rate=15",
        "-f", "lavfi",
        "-i", "sine=frequency=440:duration=5",
        "-c:v", "libx264", "-c:a", "aac",
        "-pix_fmt", "yuv420p",
        "-shortest",
        str(output_path),
    ]
    try:
        result = subprocess.run(cmd, capture_output=True, timeout=30)
    except Exception as exc:
        return False, f"ffmpeg invocation raised: {exc}"
    stderr_tail = (result.stderr or b"").decode("utf-8", errors="replace")[-200:]
    ok = result.returncode == 0 and output_path.exists() and output_path.stat().st_size > 0
    return ok, stderr_tail


def _find_existing_test_video() -> Optional[Path]:
    """Fall back to any small MP4 in exports/ if ffmpeg is missing."""
    exports = PROJECT_ROOT / "exports"
    if not exports.exists():
        return None
    preferred = exports / "test_encode.mp4"
    if preferred.exists() and preferred.stat().st_size < 5 * 1024 * 1024:
        return preferred
    candidates = sorted(exports.glob("*.mp4"), key=lambda p: p.stat().st_size)
    for c in candidates:
        if c.stat().st_size < 5 * 1024 * 1024:
            return c
    return None


# ══════════════════════════════════════════════════════════════════════════════
#  YOUTUBE DATA API CALLS
# ══════════════════════════════════════════════════════════════════════════════

def _authenticate():
    """Authenticate with the YouTube Data API, reusing the cached token
    from publish_thumbnails.py if present. Mirrors the auth logic in
    publish_thumbnails._authenticate() so the two scripts share a token."""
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
            "  See README.md 'Publish to YouTube (one-time setup)' for setup.\n"
        )

    creds: Optional[object] = None
    if TOKEN_PATH.exists():
        creds = Credentials.from_authorized_user_file(str(TOKEN_PATH), SCOPES)

    if not creds or not getattr(creds, "valid", False):
        if creds and getattr(creds, "expired", False) and getattr(creds, "refresh_token", None):
            try:
                creds.refresh(Request())
            except Exception as exc:
                print(f"    WARN: token refresh failed ({exc}); re-authenticating")
                creds = None
        if not creds or not getattr(creds, "valid", False):
            flow = InstalledAppFlow.from_client_secrets_file(
                str(CREDENTIALS_PATH), SCOPES,
            )
            creds = flow.run_local_server(port=0)
            TOKEN_PATH.parent.mkdir(parents=True, exist_ok=True)
            TOKEN_PATH.write_text(creds.to_json())
            TOKEN_PATH.chmod(0o600)

    return build("youtube", "v3", credentials=creds)


def _create_test_video(youtube, video_file: Path) -> str:
    """Upload `video_file` as an UNLISTED test video. Returns the new video_id."""
    from googleapiclient.http import MediaFileUpload

    body = {
        "snippet": {
            "title": TEST_VIDEO_TITLE,
            "description": TEST_VIDEO_DESCRIPTION,
            "categoryId": "22",  # People & Blogs (safe default)
        },
        "status": {
            "privacyStatus": "unlisted",
            "selfDeclaredMadeForKids": False,
        },
    }
    # videos.insert requires resumable upload per the YouTube Data API
    # v3 docs — the server needs the file size up front to schedule
    # processing. The google-api-python-client handles the chunked
    # upload + retries internally; .execute() blocks until done.
    media = MediaFileUpload(str(video_file), mimetype="video/mp4", resumable=True)
    print(f"  uploading test video: {video_file.name} "
          f"({video_file.stat().st_size // 1024}KB, unlisted) ...")
    response = youtube.videos().insert(
        part="snippet,status",
        body=body,
        media_body=media,
    ).execute()
    return response["id"]


def _upload_thumbnail(youtube, video_id: str, image_path: Path) -> dict:
    """Upload `image_path` as the test video's custom thumbnail."""
    from googleapiclient.http import MediaFileUpload
    media = MediaFileUpload(str(image_path), mimetype="image/jpeg", resumable=False)
    return youtube.thumbnails().set(
        videoId=video_id,
        media_body=media,
    ).execute()


def _verify_thumbnail(youtube, video_id: str) -> tuple[bool, str]:
    """Confirm the custom thumbnail is attached to `video_id`. We check
    videos.list for a non-default thumbnail URL, then fetch that URL
    to confirm it returns 200 + image/* content-type. We do NOT
    byte-compare the file (YouTube re-encodes), and we do NOT
    size-compare (YouTube's compression is aggressive and unpredictable)."""
    response = youtube.videos().list(part="snippet", id=video_id).execute()
    items = response.get("items", [])
    if not items:
        return False, f"videos.list returned no items for {video_id}"
    thumbs = items[0].get("snippet", {}).get("thumbnails", {})

    # YouTube returns a hierarchy: default, medium, high, standard, maxres.
    # A custom-uploaded thumbnail appears as standard/maxres depending on
    # the source resolution. A 1280x720 source produces a "standard" or
    # "maxres" variant. The "default" one is always the platform-default
    # frame, so skip that.
    found_variant: Optional[str] = None
    for variant in ("maxres", "standard", "high"):
        url = thumbs.get(variant, {}).get("url")
        if url:
            found_variant = variant
            try:
                req = urllib.request.Request(
                    url, headers={"User-Agent": "anime-shorts-pipeline/1.0"},
                )
                with urllib.request.urlopen(req, timeout=15) as resp:
                    ct = resp.headers.get("Content-Type", "")
                    status = resp.status
                if status == 200 and ct.startswith("image/"):
                    return True, f"verified via {variant} variant ({ct}, HTTP {status})"
                return False, (
                    f"thumbnail URL {variant} responded HTTP {status} "
                    f"content-type={ct!r}"
                )
            except Exception as exc:
                return False, f"thumbnail URL {variant} fetch failed: {exc}"

    if not found_variant:
        return False, "no maxres/standard/high thumbnail URL in videos.list response"
    return False, f"thumbnail variant {found_variant} present but fetch failed"


def _delete_test_video(youtube, video_id: str) -> bool:
    """Delete the test video. Returns True on success."""
    try:
        youtube.videos().delete(id=video_id).execute()
        return True
    except Exception:
        return False


# ══════════════════════════════════════════════════════════════════════════════
#  SUBPROCESS INVOCATION OF THE PUBLISHER (true E2E)
# ══════════════════════════════════════════════════════════════════════════════

def _run_publisher(video_id: str) -> tuple[int, str]:
    """Invoke publish_thumbnails.py as a subprocess. Backs up the
    existing EP001 manifest, writes a temp one pointing at the test
    video, runs the publisher, and restores the original manifest in
    the calling finally block. Returns (returncode, combined output)."""
    manifest_path = EP001_DIR / "publish_manifest.json"
    original_content = manifest_path.read_text() if manifest_path.exists() else None
    try:
        manifest_path.write_text(json.dumps(
            {"video_id": video_id, "shorts_id": ""}, indent=2,
        ))
        cmd = [
            sys.executable, "publish_thumbnails.py",
            "--episode", "1",
            "--thumbnails-dir", str(THUMBNAILS_DIR),
        ]
        result = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=60,
            cwd=str(PROJECT_ROOT),
        )
        return result.returncode, (result.stdout or "") + (result.stderr or "")
    finally:
        # Always restore the original manifest so we don't leave a stale
        # test video_id in the user's example manifest.
        if original_content is not None:
            manifest_path.write_text(original_content)
        elif manifest_path.exists():
            manifest_path.unlink()


def _check_phone_verification_error(output: str) -> Optional[str]:
    """If the publisher's output indicates a 403 due to phone verification
    not being done, return a tailored error message; else None."""
    indicators = (
        "thumbnail not allowed",
        "thumbnailsnotallowed",
        "custom thumbnail",
        "forbidden",
    )
    lowered = output.lower()
    if any(s in lowered for s in indicators):
        return (
            "  The YouTube channel may NOT be phone-verified, which is required\n"
            "  for custom thumbnails. Verify at: https://www.youtube.com/verify\n"
        )
    return None


# ══════════════════════════════════════════════════════════════════════════════
#  CLI
# ══════════════════════════════════════════════════════════════════════════════

def main() -> int:
    parser = argparse.ArgumentParser(
        description="HEART thumbnail publisher — end-to-end live test",
    )
    parser.add_argument(
        "--thumbnail", type=Path,
        default=THUMBNAILS_DIR / "thumb_ep01_1280x720.jpg",
        help=f"Thumbnail to upload (default: {THUMBNAILS_DIR / 'thumb_ep01_1280x720.jpg'})",
    )
    parser.add_argument(
        "--video-file", type=Path,
        help="Path to a local video file to use as the test source "
             "(default: ffmpeg-generated test pattern, then any small exports/*.mp4)",
    )
    parser.add_argument(
        "--keep-video", action="store_true",
        help="Don't delete the test video at the end (for manual inspection)",
    )
    parser.add_argument(
        "--cleanup-on-failure", action="store_true",
        help="Delete the test video even on test failure. "
             "Default (no flag) is to KEEP the video on failure for debugging",
    )
    parser.add_argument(
        "--dry-run", action="store_true",
        help="Preflight + plan only, no network calls, no video creation",
    )
    args = parser.parse_args()

    print("=" * 64)
    print("  HEART Thumbnail Publisher — End-to-End Live Test")
    print("=" * 64)
    print(f"  Estimated quota cost: ~{QUOTA_COST_ESTIMATE} units "
          f"of {DAILY_QUOTA_DEFAULT} daily default")
    print()

    # ── 1. Pre-flight checks ──────────────────────────────────────────────
    print("[1/5] Pre-flight checks")
    if not CREDENTIALS_PATH.exists():
        print(f"  ✗ youtube_client_secrets.json not found: {CREDENTIALS_PATH}")
        print("    See README.md 'Publish to YouTube (one-time setup)'.")
        return 1
    print(f"  ✓ {CREDENTIALS_PATH.name}")
    if not args.thumbnail.exists():
        print(f"  ✗ Thumbnail not found: {args.thumbnail}")
        print("    Run `python3 thumbnail_gen.py --episode 1` first.")
        return 1
    print(f"  ✓ thumbnail: {args.thumbnail.relative_to(PROJECT_ROOT)}")

    # ── 2. Test video source ──────────────────────────────────────────────
    print("\n[2/5] Locating test video source")
    video_file = args.video_file
    if not video_file:
        synth_path = Path("/tmp/heart_e2e_test_video.mp4")
        ok, stderr_tail = _generate_test_video(synth_path)
        if ok:
            video_file = synth_path
            print(f"  ✓ generated via ffmpeg: {video_file}")
        else:
            # Surface ffmpeg's error so the user knows why generation
            # failed (wrong lavfi syntax, missing codec, etc.) before
            # we silently fall back to exports/*.mp4.
            if stderr_tail:
                print(f"  ⚠ ffmpeg generation failed; tail of stderr:")
                for line in stderr_tail.strip().splitlines()[-3:]:
                    print(f"      {line}")
            video_file = _find_existing_test_video()
            if video_file:
                print(f"  ✓ using existing: {video_file.relative_to(PROJECT_ROOT)}")
            else:
                print("  ✗ No test video source found.")
                print("    Provide --video-file PATH or fix ffmpeg.")
                return 1

    if args.dry_run:
        print(f"\n  --dry-run: skipping all network calls.")
        print(f"  Plan: would create UNLISTED test video, run publisher with")
        print(f"    --episode 1 --thumbnails-dir {THUMBNAILS_DIR.relative_to(PROJECT_ROOT)},")
        print(f"  verify via videos.list, delete the test video.")
        print("=" * 64)
        print("  Result: DRY-RUN OK (preflight passed)")
        print("=" * 64)
        return 0

    # ── 3. Authenticate ───────────────────────────────────────────────────
    print("\n[3/5] Authenticating")
    youtube = _authenticate()
    print(f"  ✓ token: {TOKEN_PATH}")

    video_id: Optional[str] = None
    test_passed = False
    keep_video_for_failure = False

    try:
        # ── 4. Create test video, publish, verify ────────────────────────
        print("\n[4/5] Live publish + verify")
        video_id = _create_test_video(youtube, video_file)
        print(f"  ✓ test video created: {video_id}")

        # Run the publisher as a subprocess (true E2E, exercises CLI + manifest parsing)
        rc, output = _run_publisher(video_id)
        print(f"  publisher exit code: {rc}")
        for line in output.splitlines():
            stripped = line.strip()
            if any(tag in stripped for tag in
                   ("landscape", "vertical", "OK", "ERROR", "→", "✓", "✗", "EP00", "Plan", "Result")):
                print(f"    {stripped}")

        if rc != 0:
            phone_msg = _check_phone_verification_error(output)
            if phone_msg:
                print(phone_msg)
            keep_video_for_failure = True
            return 1

        # Verify
        ok, msg = _verify_thumbnail(youtube, video_id)
        print(f"  verify: {msg}")
        if not ok:
            keep_video_for_failure = True
            return 1

        test_passed = True
        print("  ✓ THUMBNAIL VERIFIED ON THE TEST VIDEO")
        return 0

    finally:
        # ── 5. Cleanup ────────────────────────────────────────────────────
        print("\n[5/5] Cleanup")
        should_keep = (
            args.keep_video
            or (keep_video_for_failure and not args.cleanup_on_failure)
        )
        if video_id and should_keep:
            print(f"  ⊘ keeping test video: {video_id}")
            print(f"    Watch:    https://youtu.be/{video_id}")
            print(f"    Manual delete: https://studio.youtube.com/")
        elif video_id:
            ok = _delete_test_video(youtube, video_id)
            if ok:
                print(f"  ✓ deleted test video: {video_id}")
            else:
                print(f"  ✗ FAILED to delete test video: {video_id}")
                print(f"    Manual delete: https://studio.youtube.com/")
        else:
            print("  ⊘ no test video to clean up")
        print("=" * 64)
        print(f"  Result: {'PASS' if test_passed else 'FAIL'}")
        print("=" * 64)


if __name__ == "__main__":
    sys.exit(main())
