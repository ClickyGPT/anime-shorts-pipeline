"""Voicebox REST client for the anime-shorts-pipeline.

jamiepine/voicebox is shipped as a Tauri desktop application (Tauri/Rust
+ Python FastAPI backend). It is NOT a pip-installable Python package
and NOT a Stable Diffusion / ComfyUI plugin — see
``docs/VOICEBOX_INTEGRATION.md`` for the full architecture rationale.

This module is a thin HTTP client that talks to the local voicebox
FastAPI server and exposes the same per-call contract as the existing
``edge-tts`` integration, so the rest of the pipeline does not need to
know which backend produced the audio.

API contract (verified against
``raw.githubusercontent.com/jamiepine/voicebox/main/backend`` on the
master branch):

* ``POST /speak``              — kicks off a generation. Returns a
  ``GenerationResponse`` JSON with ``id`` and ``status`` (``"generating"``
  on cold start; ``"completed"`` if the engine already had the model
  cached; ``"failed"`` if the worker bailed).
* ``GET  /generate/{id}/status`` — Server-Sent Events stream.
  Emits ``"data: {json}"`` lines; payload grows progress updates until
  ``status`` becomes ``"completed"`` or ``"failed"``.
* ``GET  /audio/{id}``         — final audio bytes. The server sniffs
  the format from the saved file's extension.
* ``POST /generate/{id}/cancel`` — best-effort cancel.

Because ``/speak`` is asynchronous and the server's task queue executes
requests serially (see ``backend/services/task_queue.py``), the per-call
HTTP timeout is small but the overall poll budget for a single line of
narration can be large (default 600 s). For first-time model downloads
the practical ceiling is ~5 minutes per line on a typical connection.
"""
from __future__ import annotations

import json
import logging
import subprocess
import time
from pathlib import Path
from typing import Iterator, Optional

import requests

logger = logging.getLogger(__name__)


# Defaults that match upstream ``backend/main.py`` defaults.
# Port 17493 is the Tauri-managed sidecar port used when Voicebox is launched
# via the desktop app (``bun run dev:server``). If you run the server standalone
# (``python -m backend.main``), it defaults to port 8000 — pass
# ``--port 17493`` or set ``VOICEBOX_URL`` in that case.
DEFAULT_BASE_URL = "http://127.0.0.1:17493"
DEFAULT_HTTP_TIMEOUT = 30  # Per HTTP request — protects POST + chunk reads.
DEFAULT_POLL_TIMEOUT_SECONDS = 600  # Wall-clock budget for async generation.


# Mirrors the ``pattern=`` constraints on upstream voicebox SpeakRequest.
VALID_ENGINES: frozenset[str] = frozenset({
    "qwen",
    "qwen_custom_voice",
    "luxtts",
    "chatterbox",
    "chatterbox_turbo",
    "tada",
    "kokoro",
})

VALID_LANGUAGES: frozenset[str] = frozenset({
    "zh", "en", "ja", "ko", "de", "fr", "ru", "pt", "es", "it",
    "he", "ar", "da", "el", "fi", "hi", "ms", "nl", "no", "pl",
    "sv", "sw", "tr",
})


# Status terminal values surfaced by the SSE stream. Mirror ``models.GenerationResponse.status``.
TERMINAL_STATUS = frozenset({"completed", "failed"})


class VoiceboxError(RuntimeError):
    """Raised on any voicebox client-side or HTTP-level failure."""


class VoiceboxUnavailable(VoiceboxError):
    """Server not reachable (connection refused, DNS, etc.)."""


class VoiceboxClient:
    """Synchronous HTTP client for the local voicebox FastAPI server.

    Designed to be cheap to instantiate (one ``requests.Session()``) and
    safe to share across calls in a single pipeline run. The async
    ``/speak`` endpoint is hidden behind the sync ``speak()`` and
    ``speak_to_mp3()`` methods so callers don't need asyncio.
    """

    def __init__(
        self,
        base_url: str = DEFAULT_BASE_URL,
        timeout: float = DEFAULT_HTTP_TIMEOUT,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self._session = requests.Session()

    # ------------------------------------------------------------------ #
    # Health / introspection
    # ------------------------------------------------------------------ #
    def health(self) -> dict:
        """Return the JSON body of ``GET /health``.

        Raises:
            VoiceboxUnavailable: server is unreachable.
            VoiceboxError: server returned an unexpected response.
        """
        try:
            response = self._session.get(
                f"{self.base_url}/health",
                timeout=self.timeout,
            )
            response.raise_for_status()
            return response.json()
        except requests.exceptions.ConnectionError as exc:
            raise VoiceboxUnavailable(
                f"voicebox unreachable at {self.base_url}: {exc}"
            ) from exc
        except requests.exceptions.HTTPError as exc:
            raise VoiceboxError(
                f"voicebox /health returned {response.status_code}: {exc}"
            ) from exc
        except requests.exceptions.RequestException as exc:
            raise VoiceboxError(f"voicebox /health request failed: {exc}") from exc
        except ValueError as exc:
            raise VoiceboxError(
                f"voicebox /health returned non-JSON: {exc}"
            ) from exc

    def is_available(self) -> bool:
        """Liveness check — never raises, returns True only on 2xx /health."""
        try:
            self.health()
            return True
        except VoiceboxError as exc:
            logger.debug("[voicebox] unavailable: %s", exc)
            return False

    # ------------------------------------------------------------------ #
    # Synthesis
    # ------------------------------------------------------------------ #
    def _build_speak_payload(
        self,
        text: str,
        *,
        profile: Optional[str],
        engine: Optional[str],
        language: Optional[str],
        personality: Optional[bool],
    ) -> dict:
        """Validate args + assemble the ``POST /speak`` body."""
        if not text or not text.strip():
            raise VoiceboxError("speak() requires non-empty text")
        if engine is not None and engine not in VALID_ENGINES:
            raise VoiceboxError(
                f"unknown engine {engine!r}; allowed: {sorted(VALID_ENGINES)}"
            )
        if language is not None and language not in VALID_LANGUAGES:
            raise VoiceboxError(
                f"unknown language {language!r}; allowed: {sorted(VALID_LANGUAGES)}"
            )

        payload: dict = {"text": text}
        if profile is not None:
            payload["profile"] = profile
        if engine is not None:
            payload["engine"] = engine
        if language is not None:
            payload["language"] = language
        if personality is not None:
            payload["personality"] = personality
        return payload

    def _kickoff_generation(self, payload: dict) -> dict:
        """``POST /speak``. Returns the parsed ``GenerationResponse`` JSON.

        Raises:
            VoiceboxUnavailable: connection-level failure.
            VoiceboxError: HTTP error or non-JSON response.
        """
        try:
            response = self._session.post(
                f"{self.base_url}/speak",
                json=payload,
                timeout=self.timeout,
            )
        except requests.exceptions.ConnectionError as exc:
            raise VoiceboxUnavailable(
                f"voicebox unreachable at {self.base_url}; is the server running?"
            ) from exc
        except requests.exceptions.RequestException as exc:
            raise VoiceboxError(f"voicebox /speak request failed: {exc}") from exc

        if response.status_code >= 400:
            try:
                detail = response.json().get("detail") or response.text
            except ValueError:
                detail = response.text
            raise VoiceboxError(
                f"voicebox /speak HTTP {response.status_code}: {detail}"
            )

        try:
            return response.json()
        except ValueError as exc:
            raise VoiceboxError(
                f"voicebox /speak returned non-JSON ({response.headers.get('Content-Type', '?')})"
            ) from exc

    def _iter_sse_events(self, gen_id: str) -> Iterator[dict]:
        """Yield parsed SSE payloads from ``GET /generate/{id}/status``.

        Raises:
            VoiceboxError: HTTP error, stream read error, or non-SSE response.
        """
        url = f"{self.base_url}/generate/{gen_id}/status"
        try:
            # ``stream=True`` so iter_lines pulls from the network as the
            # server emits — we never buffer the full stream.
            response = self._session.get(url, stream=True, timeout=self.timeout)
            response.raise_for_status()
        except requests.exceptions.RequestException as exc:
            raise VoiceboxError(
                f"voicebox /generate/{gen_id}/status stream failed: {exc}"
            ) from exc

        try:
            # iter_lines enforces per-chunk deadlines relative to its own
            # timeout; we keep the same per-call timeout.
            for raw in response.iter_lines(decode_unicode=True):
                if not raw:
                    continue
                if not raw.startswith("data: "):
                    # Comment line or event type line — skip.
                    continue
                try:
                    yield json.loads(raw[6:])
                except ValueError:
                    continue
        except requests.exceptions.RequestException as exc:
            # Covers ConnectionError / ReadTimeout / ChunkedEncodingError /
            # any other mid-flight read failure. Surface uniformly.
            raise VoiceboxError(
                f"voicebox SSE stream for {gen_id} broke mid-flight: {exc}"
            ) from exc
        finally:
            try:
                response.close()
            except Exception:  # noqa: BLE001
                pass

    def _poll_until_done(self, gen_id: str, poll_timeout: float) -> dict:
        """Stream SSE until ``status`` is ``"completed"`` or ``"failed"``.

        Raises:
            VoiceboxError: ``poll_timeout`` exceeded without a terminal
                status (a best-effort cancel is sent to /generate/{id}/cancel
                before raising); SSE stream broke; or server-emitted
                ``status="failed"``.
        """
        deadline = time.monotonic() + poll_timeout
        for payload in self._iter_sse_events(gen_id):
            if time.monotonic() > deadline:
                self._best_effort_cancel(gen_id)
                raise VoiceboxError(
                    f"voicebox generation {gen_id} timed out after {poll_timeout:.0f}s"
                )
            status = payload.get("status")
            if status == "failed":
                raise VoiceboxError(
                    f"voicebox generation {gen_id} failed: "
                    f"{payload.get('error', 'no error detail')}"
                )
            if status == "completed":
                return payload
        # Stream closed without a terminal status (server didn't emit "completed"
        # or "failed" before disconnect). If the deadline also passed, surface
        # it as a timeout; otherwise the stream itself was incomplete.
        if time.monotonic() > deadline:
            self._best_effort_cancel(gen_id)
            raise VoiceboxError(
                f"voicebox generation {gen_id} timed out after {poll_timeout:.0f}s "
                f"(stream ended without terminal status)"
            )
        raise VoiceboxError(
            f"voicebox SSE stream for {gen_id} ended without a terminal status"
        )

    def _best_effort_cancel(self, gen_id: str) -> None:
        """POST /generate/{id}/cancel. Never raises."""
        try:
            self._session.post(
                f"{self.base_url}/generate/{gen_id}/cancel", timeout=5
            )
        except Exception as exc:  # noqa: BLE001 — best-effort
            logger.debug("[voicebox] cancel attempt for %s failed: %s", gen_id, exc)

    def _fetch_audio(self, gen_id: str) -> bytes:
        """``GET /audio/{id}``. Returns the raw audio bytes."""
        try:
            response = self._session.get(
                f"{self.base_url}/audio/{gen_id}",
                timeout=self.timeout,
            )
        except requests.exceptions.ConnectionError as exc:
            raise VoiceboxUnavailable(
                f"voicebox unreachable at {self.base_url} during /audio fetch"
            ) from exc
        except requests.exceptions.RequestException as exc:
            raise VoiceboxError(f"voicebox /audio/{gen_id} failed: {exc}") from exc
        if response.status_code >= 400:
            raise VoiceboxError(
                f"voicebox /audio/{gen_id} HTTP {response.status_code}: {response.text[:200]}"
            )
        return response.content

    def speak(
        self,
        text: str,
        *,
        profile: Optional[str] = None,
        engine: Optional[str] = None,
        language: Optional[str] = None,
        personality: Optional[bool] = None,
        poll_timeout: float = DEFAULT_POLL_TIMEOUT_SECONDS,
    ) -> bytes:
        """Synthesize ``text`` via voicebox and return the raw audio bytes.

        Args:
            text: The line to synthesize.
            profile: Voice profile name or id.
            engine: One of ``VALID_ENGINES``; e.g. ``"kokoro"``.
            language: One of ``VALID_LANGUAGES``; e.g. ``"en"``.
            personality: ``True`` to rewrite the text through the profile's
                personality prompt before synthesis.
            poll_timeout: Total wall-clock seconds to wait for the
                background worker to finish. Default 600 s. Set higher
                when this is the first call against a freshly-installed
                TTS engine (model download + load).

        Returns:
            Raw audio bytes (typically WAV — format depends on engine).
            Use :meth:`speak_to_mp3` if you need it on disk as an mp3.
        """
        payload = self._build_speak_payload(
            text,
            profile=profile,
            engine=engine,
            language=language,
            personality=personality,
        )
        gen_data = self._kickoff_generation(payload)
        gen_id = gen_data.get("id")
        if not gen_id:
            raise VoiceboxError(
                f"voicebox /speak returned no id: {json.dumps(gen_data)[:200]}"
            )
        status = gen_data.get("status")
        if status not in TERMINAL_STATUS:
            gen_data = self._poll_until_done(gen_id, poll_timeout)
        elif status == "failed":
            raise VoiceboxError(
                f"voicebox generation {gen_id} failed: "
                f"{gen_data.get('error', 'no detail')}"
            )
        return self._fetch_audio(gen_id)

    def speak_to_mp3(
        self,
        text: str,
        output_path: "Path | str",
        *,
        profile: Optional[str] = None,
        engine: Optional[str] = None,
        language: Optional[str] = None,
        personality: Optional[bool] = None,
        poll_timeout: float = DEFAULT_POLL_TIMEOUT_SECONDS,
    ) -> Path:
        """Synthesize ``text`` via voicebox and write an mp3 file.

        The returned mp3 is encoded as 44.1 kHz stereo 128 kbps constant —
        identical to the edge-tts pipeline's output — so the existing
        ``AudioPipeline._concatenate_audio`` ffmpeg concat (``-c copy``)
        works unchanged whether the chunks came from voicebox or edge-tts.

        Returns:
            The Path of the written mp3 file (same as ``output_path``).
        """
        output_path = Path(output_path)
        output_path.parent.mkdir(parents=True, exist_ok=True)

        raw_bytes = self.speak(
            text=text,
            profile=profile,
            engine=engine,
            language=language,
            personality=personality,
            poll_timeout=poll_timeout,
        )

        # Write raw audio to a sibling temp file, then transcode to mp3.
        # ffmpeg probes the input format from its content, so we don't
        # need to sniff the WAV/MP3 magic ourselves — the upstream server
        # may evolve the response shape.
        raw_path = output_path.with_suffix(output_path.suffix + ".raw")
        try:
            raw_path.write_bytes(raw_bytes)
            cmd = [
                "ffmpeg",
                "-y",
                "-loglevel", "error",
                "-i", str(raw_path),
                "-c:a", "libmp3lame",
                "-b:a", "128k",
                "-ar", "44100",
                "-ac", "2",
                str(output_path),
            ]
            subprocess.run(cmd, check=True, capture_output=True)
        finally:
            if raw_path.exists():
                try:
                    raw_path.unlink()
                except OSError:
                    pass

        return output_path


__all__ = [
    "DEFAULT_BASE_URL",
    "DEFAULT_HTTP_TIMEOUT",
    "DEFAULT_POLL_TIMEOUT_SECONDS",
    "VALID_ENGINES",
    "VALID_LANGUAGES",
    "VoiceboxClient",
    "VoiceboxError",
    "VoiceboxUnavailable",
]
