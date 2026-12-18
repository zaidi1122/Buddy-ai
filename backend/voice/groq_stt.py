from __future__ import annotations

import io
import time
import wave
from dataclasses import dataclass
from typing import Any, Optional

import httpx

from ..database import redact_secrets
from .vad import SAMPLE_RATE_HZ, compute_pcm_duration_seconds

GROQ_MODELS_URL = "https://api.groq.com/openai/v1/models"
GROQ_TRANSCRIPTIONS_URL = "https://api.groq.com/openai/v1/audio/transcriptions"
SUPPORTED_AUDIO_FORMATS = {"flac", "mp3", "m4a", "mpeg", "mpga", "ogg", "wav", "webm"}
MAX_UPLOAD_BYTES = 24 * 1024 * 1024  # Safe cap under Groq's 25 MB / chunk ceiling

# Common Whisper phantom hallucinations produced on pure silence or mic clicks
_PHANTOM_SILENCE_TEXTS = {
    "thank you",
    "thank you.",
    "thanks for watching",
    "thanks for watching.",
    "you",
    "...",
    ".",
    "bye",
    "bye.",
}


class GroqSTTError(RuntimeError):
    def __init__(
        self,
        *,
        code: str,
        user_message: str,
        technical_detail: Optional[str] = None,
        retryable: bool = False,
    ) -> None:
        super().__init__(user_message)
        self.code = code
        self.user_message = redact_secrets(user_message) or user_message
        self.technical_detail = redact_secrets(technical_detail)
        self.retryable = retryable


@dataclass(frozen=True)
class GroqTranscriptionResult:
    text: str
    detected_language: Optional[str]
    duration_seconds: float
    model: str
    latency_ms: int


@dataclass(frozen=True)
class GroqTestResult:
    connected: bool
    status: str
    model: str
    latency_ms: Optional[int]
    error_category: Optional[str]
    message: str
    detail: Optional[str] = None


def encode_pcm16_to_wav(pcm_bytes: bytes, sample_rate: int = SAMPLE_RATE_HZ) -> bytes:
    """Wrap raw 16-bit mono little-endian PCM bytes in a standard RIFF WAV container."""
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(pcm_bytes)
    return buf.getvalue()


class GroqSTTProvider:
    """Async Groq Whisper Large V3 speech recognition client."""

    def __init__(
        self,
        *,
        api_key: Optional[str],
        model: str = "whisper-large-v3",
        timeout_seconds: int = 30,
        transport: Optional[httpx.AsyncBaseTransport] = None,
    ) -> None:
        self.api_key = (api_key or "").strip()
        self.model = (model or "whisper-large-v3").strip()
        self.timeout_seconds = max(5, min(timeout_seconds, 120))
        self._transport = transport

    def _build_client(self) -> httpx.AsyncClient:
        kwargs: dict[str, Any] = {
            "timeout": httpx.Timeout(float(self.timeout_seconds), connect=8.0),
            "follow_redirects": False,
        }
        if self._transport is not None:
            kwargs["transport"] = self._transport
        return httpx.AsyncClient(**kwargs)

    async def test_connection(self) -> GroqTestResult:
        if not self.api_key:
            return GroqTestResult(
                connected=False,
                status="missing_credentials",
                model=self.model,
                latency_ms=None,
                error_category="missing_credentials",
                message="Groq API key is missing. Add and save your Groq key in Settings -> Speech-to-Text.",
            )

        started = time.monotonic()
        try:
            async with self._build_client() as client:
                resp = await client.get(
                    GROQ_MODELS_URL,
                    headers={"Authorization": f"Bearer {self.api_key}"},
                )
        except httpx.TimeoutException as exc:
            return GroqTestResult(
                connected=False,
                status="timeout",
                model=self.model,
                latency_ms=int((time.monotonic() - started) * 1000),
                error_category="timeout",
                message=f"Groq API connection timed out after {self.timeout_seconds}s.",
                detail=str(exc),
            )
        except httpx.RequestError as exc:
            return GroqTestResult(
                connected=False,
                status="network_error",
                model=self.model,
                latency_ms=int((time.monotonic() - started) * 1000),
                error_category="network_error",
                message="Network error while connecting to Groq API. Check internet connectivity.",
                detail=str(exc),
            )

        latency_ms = int((time.monotonic() - started) * 1000)
        if resp.status_code in (401, 403):
            return GroqTestResult(
                connected=False,
                status="invalid_api_key",
                model=self.model,
                latency_ms=latency_ms,
                error_category="invalid_api_key",
                message="Groq rejected the stored API key (HTTP 401/403). Verify your key in Speech-to-Text Settings.",
            )
        if resp.status_code == 429:
            return GroqTestResult(
                connected=False,
                status="rate_limit",
                model=self.model,
                latency_ms=latency_ms,
                error_category="rate_limit",
                message="Groq API rate limit exceeded while testing connection.",
            )
        if resp.status_code >= 400:
            return GroqTestResult(
                connected=False,
                status="http_error",
                model=self.model,
                latency_ms=latency_ms,
                error_category="http_error",
                message=f"Groq API returned HTTP {resp.status_code}.",
                detail=redact_secrets(resp.text[:300]),
            )

        try:
            body = resp.json()
            model_ids = {str(item.get("id")) for item in body.get("data", []) if isinstance(item, dict)}
        except Exception:
            model_ids = set()

        if model_ids and self.model not in model_ids:
            return GroqTestResult(
                connected=False,
                status="invalid_model",
                model=self.model,
                latency_ms=latency_ms,
                error_category="invalid_model",
                message=f"Groq key verified, but Whisper model '{self.model}' was not found in available Groq models.",
            )

        return GroqTestResult(
            connected=True,
            status="connected",
            model=self.model,
            latency_ms=latency_ms,
            error_category=None,
            message=f"Connected to Groq Whisper ({self.model}) in {latency_ms} ms.",
        )

    async def transcribe_pcm16(
        self,
        pcm_bytes: bytes,
        *,
        language_mode: str = "auto",
        sample_rate: int = SAMPLE_RATE_HZ,
    ) -> GroqTranscriptionResult:
        if not pcm_bytes:
            raise GroqSTTError(
                code="empty_audio",
                user_message="No speech audio was captured for transcription.",
            )

        duration = compute_pcm_duration_seconds(pcm_bytes, sample_rate)
        if duration < 0.2:
            raise GroqSTTError(
                code="empty_audio",
                user_message="Speech segment was too short to transcribe.",
            )

        wav_bytes = encode_pcm16_to_wav(pcm_bytes, sample_rate=sample_rate)
        return await self.transcribe_audio_file(
            audio_bytes=wav_bytes,
            filename="buddy_utterance.wav",
            content_type="audio/wav",
            language_mode=language_mode,
            duration_hint=duration,
        )

    async def transcribe_audio_file(
        self,
        *,
        audio_bytes: bytes,
        filename: str = "audio.wav",
        content_type: str = "audio/wav",
        language_mode: str = "auto",
        duration_hint: Optional[float] = None,
    ) -> GroqTranscriptionResult:
        if not self.api_key:
            raise GroqSTTError(
                code="missing_credentials",
                user_message="Groq API key is missing. Add your key in Settings -> Speech-to-Text.",
            )

        ext = filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
        if ext not in SUPPORTED_AUDIO_FORMATS:
            raise GroqSTTError(
                code="unsupported_audio_format",
                user_message=f"Unsupported audio format '.{ext or 'unknown'}' for Groq Whisper.",
            )

        if not audio_bytes:
            raise GroqSTTError(
                code="empty_audio",
                user_message="Audio upload is empty.",
            )

        if len(audio_bytes) > MAX_UPLOAD_BYTES:
            raise GroqSTTError(
                code="oversized_audio",
                user_message="Audio segment exceeds the 24 MB upload safety limit.",
            )

        # Prompt nudges Whisper cleanly toward bilingual Pakistani Urdu, Roman Urdu, English & Buddy commands
        # without forcing formal script or translating away meaning.
        form_data: dict[str, str] = {
            "model": self.model,
            "response_format": "verbose_json",
            "temperature": "0",
            "prompt": (
                "Hey Buddy, Hello Buddy, Buddy Stop, Buddy Pause, Buddy Resume, "
                "Buddy Standby, Buddy ruk jao, Buddy band ho jao, Buddy dobara shuru karo, "
                "Buddy so jao, Roman Urdu, Urdu aur English conversation."
            ),
        }
        if language_mode in ("ur", "en"):
            form_data["language"] = language_mode

        started = time.monotonic()
        try:
            async with self._build_client() as client:
                resp = await client.post(
                    GROQ_TRANSCRIPTIONS_URL,
                    headers={"Authorization": f"Bearer {self.api_key}"},
                    data=form_data,
                    files={"file": (filename, audio_bytes, content_type)},
                )
        except httpx.TimeoutException as exc:
            raise GroqSTTError(
                code="timeout",
                user_message=f"Groq speech recognition timed out after {self.timeout_seconds}s.",
                technical_detail=str(exc),
                retryable=True,
            ) from exc
        except httpx.RequestError as exc:
            raise GroqSTTError(
                code="network_error",
                user_message="Network error while reaching Groq Whisper API.",
                technical_detail=str(exc),
                retryable=True,
            ) from exc

        latency_ms = int((time.monotonic() - started) * 1000)

        if resp.status_code in (401, 403):
            raise GroqSTTError(
                code="invalid_api_key",
                user_message="Groq rejected your API key (HTTP 401/403). Update it in Settings -> Speech-to-Text.",
            )
        if resp.status_code == 413:
            raise GroqSTTError(
                code="oversized_audio",
                user_message="Audio file exceeded Groq upload size limit.",
            )
        if resp.status_code == 415:
            raise GroqSTTError(
                code="unsupported_audio_format",
                user_message="Groq rejected the audio format.",
            )
        if resp.status_code == 429:
            body_lower = resp.text.lower()
            is_quota = "quota" in body_lower or "billing" in body_lower or "limit reached" in body_lower
            raise GroqSTTError(
                code="quota_exceeded" if is_quota else "rate_limit",
                user_message=(
                    "Groq account quota exceeded."
                    if is_quota
                    else "Groq speech recognition rate limit reached. Please wait a moment and try again."
                ),
                technical_detail=redact_secrets(resp.text[:300]),
                retryable=not is_quota,
            )
        if resp.status_code >= 500:
            raise GroqSTTError(
                code="provider_unavailable",
                user_message=f"Groq speech recognition service returned HTTP {resp.status_code}.",
                technical_detail=redact_secrets(resp.text[:300]),
                retryable=True,
            )
        if resp.status_code >= 400:
            raise GroqSTTError(
                code="bad_request",
                user_message=f"Groq speech recognition error (HTTP {resp.status_code}).",
                technical_detail=redact_secrets(resp.text[:300]),
            )

        try:
            payload = resp.json()
        except Exception as exc:
            raise GroqSTTError(
                code="unexpected_response",
                user_message="Groq returned an unreadable transcription response.",
                technical_detail=str(exc),
            ) from exc

        if not isinstance(payload, dict):
            raise GroqSTTError(
                code="unexpected_response",
                user_message="Groq returned an unexpected JSON shape.",
            )

        text = str(payload.get("text") or "").strip()
        detected_lang = payload.get("language")
        duration = float(payload.get("duration") or duration_hint or 0.0)
        segments = payload.get("segments")

        # Validate against Whisper high-no-speech-prob phantom hallucinations
        if text and isinstance(segments, list) and segments:
            probs = [
                float(seg.get("no_speech_prob", 0.0))
                for seg in segments
                if isinstance(seg, dict) and seg.get("no_speech_prob") is not None
            ]
            if probs and min(probs) > 0.88 and text.lower() in _PHANTOM_SILENCE_TEXTS:
                text = ""

        if not text:
            raise GroqSTTError(
                code="empty_transcription",
                user_message="No clear speech was detected in the audio.",
            )

        return GroqTranscriptionResult(
            text=text,
            detected_language=str(detected_lang) if detected_lang else None,
            duration_seconds=duration,
            model=self.model,
            latency_ms=latency_ms,
        )
