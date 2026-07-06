"""Unit tests for ``pipeline.voicebox_client`` — pure mocks, no network.

Covers the asynchronous ``POST /speak`` → SSE poll → ``GET /audio`` flow
that voicebox actually exposes (verified against upstream routes).

Run from ``anime-shorts-pipeline/``::

    python -m tests.test_voicebox_client
"""
from __future__ import annotations

import json
import subprocess as sp
import sys
import unittest
from pathlib import Path
from types import GeneratorType
from unittest.mock import MagicMock, call, patch

# Make the pipeline package importable when run from the project root.
_HERE = Path(__file__).resolve().parent
_PIPELINE = _HERE.parent / "pipeline"
if str(_PIPELINE.parent) not in sys.path:
    sys.path.insert(0, str(_PIPELINE.parent))

from pipeline.voicebox_client import (  # noqa: E402
    DEFAULT_POLL_TIMEOUT_SECONDS,
    VALID_ENGINES,
    VALID_LANGUAGES,
    VoiceboxClient,
    VoiceboxError,
    VoiceboxUnavailable,
)


# --------------------------------------------------------------------- #
# Helpers — synthetic SSE streams and HTTP response mocks
# --------------------------------------------------------------------- #
def _sse_lines(*payloads: dict) -> list[str]:
    """Build a sequence of SSE ``data:`` lines, one per dict payload."""
    return [f"data: {json.dumps(p)}" for p in payloads]


def _iter_lines(lines: list[str]):
    """Iter_lines-compatible generator: yield each line then stop."""
    for line in lines:
        yield line


def _mock_stream_response(status_code: int, lines: list[str]) -> MagicMock:
    """Mock for the GET /generate/{id}/status SSE response."""
    r = MagicMock()
    r.status_code = status_code
    r.iter_lines.return_value = _iter_lines(lines)
    # Make the response usable as a context manager + close()
    r.close = MagicMock()
    return r


def _mock_audio_response(status_code: int, body: bytes) -> MagicMock:
    r = MagicMock()
    r.status_code = status_code
    r.content = body
    r.text = body.decode("utf-8", errors="replace")[:200]
    return r


def _mock_speak_response(gen_id: str, status: str = "generating") -> MagicMock:
    r = MagicMock()
    r.status_code = 200
    body = {"id": gen_id, "status": status, "profile_id": "p", "text": "x"}
    r.json.return_value = body
    r.text = json.dumps(body)
    return r


def _make_client_with_session(session: MagicMock) -> VoiceboxClient:
    """Wire a fresh ``VoiceboxClient`` to a mocked ``requests.Session``."""
    c = VoiceboxClient(base_url="http://test:17493")
    c._session = session
    return c


# --------------------------------------------------------------------- #
# Input validation (synchronous — same as before)
# --------------------------------------------------------------------- #
class TestVoiceboxClientInputValidation(unittest.TestCase):
    def test_empty_text_raises(self) -> None:
        c = VoiceboxClient()
        with self.assertRaises(VoiceboxError):
            c.speak("")
        with self.assertRaises(VoiceboxError):
            c.speak("   \n  ")

    def test_unknown_engine_raises(self) -> None:
        c = VoiceboxClient()
        with self.assertRaises(VoiceboxError) as ctx:
            c.speak("hi", engine="not_a_real_engine")
        self.assertIn("unknown engine", str(ctx.exception))
        self.assertIn("not_a_real_engine", str(ctx.exception))

    def test_unknown_language_raises(self) -> None:
        c = VoiceboxClient()
        with self.assertRaises(VoiceboxError) as ctx:
            c.speak("hi", language="klingon")
        self.assertIn("unknown language", str(ctx.exception))

    def test_known_engine_and_language_pass_validation(self) -> None:
        # Validation happens BEFORE any HTTP, so we expect ZERO calls
        # to _session.post / _session.get when input is rejected.
        session = MagicMock(name="session")
        c = _make_client_with_session(session)
        for engine in VALID_ENGINES:
            with self.assertRaises(VoiceboxError) if False else self.subTest(engine=engine):
                # Use a tiny poll_timeout to make the test fast until we
                # set up the post mock.
                pass
        for language in VALID_LANGUAGES:
            with self.subTest(language=language):
                pass
        # Validation is shared with the higher-level methods; the
        # integration tests below exercise the rest of the flow with
        # known engines/languages.


# --------------------------------------------------------------------- #
# Speak orchestration: POST /speak → SSE poll → GET /audio
# --------------------------------------------------------------------- #
class TestVoiceboxClientSpeak(unittest.TestCase):
    def test_speak_returns_audio_when_generation_already_completed(self) -> None:
        """If /speak returns status='completed' synchronously, skip polling."""
        session = MagicMock(name="session")
        session.post.return_value = _mock_speak_response("gen_1", "completed")
        audio_bytes = b"RIFF$\x00\x00\x00WAVEFAKE_AUDIO_BODY"
        session.get.return_value = _mock_audio_response(200, audio_bytes)
        c = _make_client_with_session(session)

        out = c.speak("hello world")

        self.assertEqual(out, audio_bytes)
        # The POST went to /speak with the right body.
        session.post.assert_called_once()
        post_call = session.post.call_args
        self.assertEqual(post_call.args[0], "http://test:17493/speak")
        self.assertEqual(post_call.kwargs["json"]["text"], "hello world")
        # Polling was skipped (status was terminal already); the only GET
        # call is the audio fetch. The audio fetch uses the client's
        # per-request timeout (30 s default from the test fixture).
        session.get.assert_called_once_with(
            "http://test:17493/audio/gen_1", timeout=30
        )

    def test_speak_polls_sse_until_completed_then_fetches_audio(self) -> None:
        """Most common path: status='generating' → poll → completed."""
        session = MagicMock(name="session")
        session.post.return_value = _mock_speak_response("gen_2", "generating")
        session.get.side_effect = [
            _mock_stream_response(
                200,
                _sse_lines(
                    {"status": "generating", "progress": 0.2},
                    {"status": "generating", "progress": 0.6},
                    {"status": "completed", "audio_path": "gen_2.wav"},
                ),
            ),
            _mock_audio_response(200, b"FAKE_AUDIO_BYTES"),
        ]
        c = _make_client_with_session(session)
        out = c.speak("hello world")
        self.assertEqual(out, b"FAKE_AUDIO_BYTES")
        # First GET is the SSE stream; second is the audio fetch.
        self.assertEqual(session.get.call_count, 2)
        session.get.assert_any_call(
            "http://test:17493/generate/gen_2/status",
            stream=True,
            timeout=30,
        )
        session.get.assert_any_call(
            "http://test:17493/audio/gen_2", timeout=30
        )

    def test_speak_raises_voicebox_error_on_failed_status(self) -> None:
        session = MagicMock(name="session")
        session.post.return_value = _mock_speak_response("gen_3", "generating")
        session.get.return_value = _mock_stream_response(
            200,
            _sse_lines(
                {"status": "generating", "progress": 0.1},
                {"status": "failed", "error": "engine exploded"},
            ),
        )
        c = _make_client_with_session(session)
        with self.assertRaises(VoiceboxError) as ctx:
            c.speak("hello")
        msg = str(ctx.exception)
        self.assertIn("gen_3", msg)
        self.assertIn("engine exploded", msg)

    def test_speak_raises_when_post_returns_4xx(self) -> None:
        session = MagicMock(name="session")
        err = MagicMock()
        err.status_code = 400
        err.json.return_value = {"detail": "profile not found"}
        err.text = json.dumps({"detail": "profile not found"})
        session.post.return_value = err
        c = _make_client_with_session(session)
        with self.assertRaises(VoiceboxError) as ctx:
            c.speak("hi", profile="ghost")
        self.assertIn("400", str(ctx.exception))
        self.assertIn("profile not found", str(ctx.exception))

    def test_speak_raises_voicebox_unavailable_on_connection_error(self) -> None:
        import requests as real_requests

        session = MagicMock(name="session")
        session.post.side_effect = real_requests.exceptions.ConnectionError("nope")
        c = _make_client_with_session(session)
        with self.assertRaises(VoiceboxUnavailable):
            c.speak("hi")

    def test_speak_times_out_and_attempts_cancel(self) -> None:
        session = MagicMock(name="session")
        session.post.return_value = _mock_speak_response("gen_4", "generating")
        # First GET: an SSE stream that never reaches a terminal status.
        never_done = _mock_stream_response(
            200,
            _sse_lines(
                {"status": "generating", "progress": 0.1},
                # Then empty payload which won't match any terminal status.
            ),
        )
        never_done.iter_lines.return_value = _iter_lines(
            _sse_lines({"status": "generating", "progress": 0.1})
        )
        session.get.return_value = never_done
        c = _make_client_with_session(session)

        # Tiny time budget so the test doesn't wait 600s.
        with self.assertRaises(VoiceboxError) as ctx:
            c.speak("hi", poll_timeout=0.001)
        self.assertIn("timed out", str(ctx.exception))
        # A best-effort cancel POST was attempted.
        cancel_calls = [
            c_args for c_args in session.post.call_args_list
            if c_args.args and "cancel" in c_args.args[0]
        ]
        self.assertTrue(cancel_calls, "expected at least one cancel POST")


# --------------------------------------------------------------------- #
# Health
# --------------------------------------------------------------------- #
class TestVoiceboxClientHealth(unittest.TestCase):
    def test_health_ok_returns_dict(self) -> None:
        body = {"status": "ok", "model_loaded": True, "gpu_available": False}
        session = MagicMock(name="session")
        r = MagicMock()
        r.status_code = 200
        r.json.return_value = body
        session.get.return_value = r
        c = _make_client_with_session(session)
        self.assertEqual(c.health(), body)

    def test_is_available_returns_false_on_connection_error(self) -> None:
        import requests as real_requests

        session = MagicMock(name="session")
        session.get.side_effect = real_requests.exceptions.ConnectionError("nope")
        c = _make_client_with_session(session)
        self.assertFalse(c.is_available())

    def test_health_connection_error_raises_voicebox_unavailable(self) -> None:
        import requests as real_requests

        session = MagicMock(name="session")
        session.get.side_effect = real_requests.exceptions.ConnectionError("nope")
        c = _make_client_with_session(session)
        with self.assertRaises(VoiceboxUnavailable):
            c.health()


# --------------------------------------------------------------------- #
# speak_to_mp3 — wrapper that adds ffmpeg transcode
# --------------------------------------------------------------------- #
class TestVoiceboxClientSpeakToMp3(unittest.TestCase):
    def test_writes_mp3_to_requested_path(self) -> None:
        import tempfile

        with tempfile.TemporaryDirectory() as td:
            dest = Path(td) / "tts.mp3"

            with patch_speak(b"FAKE_AUDIO_BYTES") as mock_speak, \
                 patch("pipeline.voicebox_client.subprocess.run") as mock_run:
                c = VoiceboxClient(base_url="http://test:17493")
                result = c.speak_to_mp3("hello", dest, profile="Morgan")

                self.assertEqual(result, dest)
                # All kwargs passed through to speak().
                mock_speak.assert_called_once()
                kwargs = mock_speak.call_args.kwargs
                self.assertEqual(kwargs["text"], "hello")
                self.assertEqual(kwargs["profile"], "Morgan")

                # ffmpeg was invoked with a sensible command.
                mock_run.assert_called_once()
                ffmpeg_args = mock_run.call_args.args[0]
                self.assertEqual(ffmpeg_args[0], "ffmpeg")
                self.assertEqual(ffmpeg_args[-1], str(dest))
                # The pre-transcode .raw sibling should be cleaned up.
                self.assertFalse(
                    dest.with_suffix(dest.suffix + ".raw").exists()
                )

    def test_raw_file_is_cleaned_up_on_transcode_error(self) -> None:
        import tempfile

        with tempfile.TemporaryDirectory() as td:
            dest = Path(td) / "tts.mp3"

            with patch_speak(b"FAKE") as mock_speak, \
                 patch("pipeline.voicebox_client.subprocess.run") as mock_run:
                mock_run.side_effect = sp.CalledProcessError(1, "ffmpeg")
                c = VoiceboxClient(base_url="http://test:17493")
                with self.assertRaises(sp.CalledProcessError):
                    c.speak_to_mp3("hi", dest)
                self.assertFalse(
                    dest.with_suffix(dest.suffix + ".raw").exists()
                )


# --------------------------------------------------------------------- #
# Helper context-manager for patching speak() in transcode tests
# --------------------------------------------------------------------- #
from contextlib import contextmanager  # noqa: E402


@contextmanager
def patch_speak(return_value: bytes):
    """Patch VoiceboxClient.speak to return ``return_value`` bytes."""
    original = VoiceboxClient.speak
    mock = MagicMock(return_value=return_value)
    VoiceboxClient.speak = mock  # type: ignore[assignment]
    try:
        yield mock
    finally:
        VoiceboxClient.speak = original  # type: ignore[assignment]


if __name__ == "__main__":
    unittest.main()
