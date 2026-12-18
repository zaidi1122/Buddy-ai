from __future__ import annotations

import re
import time
from typing import Any, Optional
from xml.sax.saxutils import escape as xml_escape

import httpx

from ..database import redact_secrets
from .base import (
    BaseTTSProvider,
    SpeechToneStyle,
    TTSError,
    TTSErrorCategory,
    TTSGenerationResult,
    TTSTestResult,
    TTSVoiceInfo,
)

AZURE_REGION_RE = re.compile(r"^[a-z0-9-]{2,40}$")
AZURE_VOICE_NAME_RE = re.compile(r"^[a-z]{2,3}-[A-Z]{2}-[A-Za-z0-9]+$")

# Baseline verified neural voices exposed before live /voices/list refresh;
# note that Pakistani Urdu voices (ur-PK-AsadNeural / ur-PK-UzmaNeural) support rate/pitch
# prosody while English neural voices like en-US-JennyNeural support mstts:express-as styles.
DEFAULT_AZURE_VOICES: list[TTSVoiceInfo] = [
    TTSVoiceInfo(
        voice_id="ur-PK-AsadNeural",
        display_name="Asad — Pakistani Urdu (Male)",
        provider="azure",
        locale="ur-PK",
        gender="Male",
        styles=[],
        supports_styles=False,
        multilingual_note="Pakistani Urdu neural voice (supports rate & pitch prosody).",
        verified_languages=["ur-PK"],
        is_preset=True,
    ),
    TTSVoiceInfo(
        voice_id="ur-PK-UzmaNeural",
        display_name="Uzma — Pakistani Urdu (Female)",
        provider="azure",
        locale="ur-PK",
        gender="Female",
        styles=[],
        supports_styles=False,
        multilingual_note="Pakistani Urdu neural voice (supports rate & pitch prosody).",
        verified_languages=["ur-PK"],
        is_preset=True,
    ),
    TTSVoiceInfo(
        voice_id="en-US-JennyNeural",
        display_name="Jenny — English US (Female)",
        provider="azure",
        locale="en-US",
        gender="Female",
        styles=["friendly", "cheerful", "empathetic", "sad", "angry", "whispering", "assistant", "chat"],
        supports_styles=True,
        multilingual_note="English neural voice with expressive speaking styles.",
        verified_languages=["en-US"],
        is_preset=True,
    ),
    TTSVoiceInfo(
        voice_id="en-US-GuyNeural",
        display_name="Guy — English US (Male)",
        provider="azure",
        locale="en-US",
        gender="Male",
        styles=["newscast", "angry", "cheerful", "sad", "excited", "friendly", "terrified", "shouting", "whispering", "hopeful"],
        supports_styles=True,
        multilingual_note="English neural voice with expressive speaking styles.",
        verified_languages=["en-US"],
        is_preset=True,
    ),
    TTSVoiceInfo(
        voice_id="en-US-AriaNeural",
        display_name="Aria — English US (Female)",
        provider="azure",
        locale="en-US",
        gender="Female",
        styles=["chat", "customerservice", "empathetic", "cheerful", "excited", "friendly", "hopeful", "sad", "shouting", "terrified", "unfriendly", "whispering"],
        supports_styles=True,
        multilingual_note="English neural voice with expressive speaking styles.",
        verified_languages=["en-US"],
        is_preset=True,
    ),
    TTSVoiceInfo(
        voice_id="en-GB-SoniaNeural",
        display_name="Sonia — English UK (Female)",
        provider="azure",
        locale="en-GB",
        gender="Female",
        styles=["cheerful", "sad"],
        supports_styles=True,
        multilingual_note="British English neural voice.",
        verified_languages=["en-GB"],
        is_preset=True,
    ),
]

# Map Buddy's abstract context styles to Azure mstts:express-as style names in preference order
_TONE_TO_AZURE_STYLES: dict[SpeechToneStyle, list[str]] = {
    SpeechToneStyle.FRIENDLY: ["friendly", "chat", "cheerful", "assistant"],
    SpeechToneStyle.CALM: ["empathetic", "gentle", "calm", "assistant"],
    SpeechToneStyle.EXCITED: ["excited", "cheerful", "hopeful"],
    SpeechToneStyle.SERIOUS: ["newscast", "newscast-formal", "serious"],
    SpeechToneStyle.APOLOGETIC: ["empathetic", "sad", "friendly"],
    SpeechToneStyle.REASSURING: ["empathetic", "hopeful", "friendly"],
    SpeechToneStyle.CASUAL: ["chat", "friendly"],
    SpeechToneStyle.PROFESSIONAL: ["customerservice", "assistant", "newscast-formal"],
    SpeechToneStyle.NEUTRAL: [],
}


def validate_azure_region(region: str) -> str:
    cleaned = (region or "").strip().lower()
    if not cleaned or not AZURE_REGION_RE.match(cleaned):
        raise TTSError(
            category=TTSErrorCategory.INVALID_CONFIG,
            user_message=(
                f"Invalid Azure Speech region '{region}'. "
                "Use an official Azure region identifier such as eastus, uksouth, or uaenorth."
            ),
        )
    return cleaned


def _format_rate_pct(speaking_rate: float) -> str:
    clamped = max(0.5, min(2.0, float(speaking_rate)))
    delta = round((clamped - 1.0) * 100)
    if delta == 0:
        return "0%"
    return f"+{delta}%" if delta > 0 else f"{delta}%"


def _format_pitch_pct(pitch_percent: int) -> str:
    clamped = max(-30, min(30, int(pitch_percent)))
    if clamped == 0:
        return "0%"
    return f"+{clamped}%" if clamped > 0 else f"{clamped}%"


def _resolve_voice_locale(voice_name: str, fallback: str = "en-US") -> str:
    parts = (voice_name or "").split("-")
    if len(parts) >= 2 and len(parts[0]) in (2, 3) and len(parts[1]) == 2:
        return f"{parts[0].lower()}-{parts[1].upper()}"
    return fallback


class AzureTTSProvider(BaseTTSProvider):
    """Official Microsoft Azure AI Speech REST SSML client."""

    provider_id = "azure"

    def __init__(
        self,
        *,
        api_key: Optional[str],
        region: str = "eastus",
        voice: str = "ur-PK-AsadNeural",
        speaking_rate: float = 1.0,
        pitch_percent: int = 0,
        style_degree: float = 1.0,
        timeout_seconds: int = 25,
        transport: Optional[httpx.AsyncBaseTransport] = None,
    ) -> None:
        self.api_key = (api_key or "").strip()
        self.region = (region or "").strip().lower()
        self.voice = (voice or "ur-PK-AsadNeural").strip()
        self.speaking_rate = max(0.5, min(2.0, float(speaking_rate)))
        self.pitch_percent = max(-30, min(30, int(pitch_percent)))
        self.style_degree = max(0.5, min(2.0, float(style_degree)))
        self.timeout_seconds = max(5, min(timeout_seconds, 90))
        self._transport = transport
        self._cached_voices: Optional[list[TTSVoiceInfo]] = None

    def _build_client(self) -> httpx.AsyncClient:
        kwargs: dict[str, Any] = {
            "timeout": httpx.Timeout(float(self.timeout_seconds), connect=8.0),
            "follow_redirects": False,
        }
        if self._transport is not None:
            kwargs["transport"] = self._transport
        return httpx.AsyncClient(**kwargs)

    def _voices_url(self, region: str) -> str:
        return f"https://{region}.tts.speech.microsoft.com/cognitiveservices/voices/list"

    def _tts_url(self, region: str) -> str:
        return f"https://{region}.tts.speech.microsoft.com/cognitiveservices/v1"

    def _map_http_error(self, resp: httpx.Response, *, context: str) -> TTSError:
        status = resp.status_code
        raw_snippet = resp.text[:300] if resp.text else ""
        if self.api_key and len(self.api_key) >= 6:
            raw_snippet = raw_snippet.replace(self.api_key, "[REDACTED_CREDENTIAL]")
        body_preview = redact_secrets(raw_snippet) or ""
        if status in (401, 403):
            return TTSError(
                category=TTSErrorCategory.INVALID_API_KEY,
                user_message=(
                    "Microsoft Azure Speech rejected your API key or region (HTTP 401/403). "
                    "Verify both your Subscription Key and Azure Region in Text-to-Speech Settings."
                ),
                technical_detail=f"{context} HTTP {status}: {body_preview}",
                http_status=status,
            )
        if status == 429:
            return TTSError(
                category=TTSErrorCategory.RATE_LIMIT,
                user_message="Azure Speech rate or quota limit reached (HTTP 429). Wait briefly or switch provider.",
                technical_detail=f"{context} HTTP 429: {body_preview}",
                retryable=True,
                http_status=status,
            )
        if status in (400, 404):
            if "voice" in (body_preview or "").lower() or status == 404:
                return TTSError(
                    category=TTSErrorCategory.VOICE_NOT_FOUND,
                    user_message=f"Selected Azure voice '{self.voice}' is unsupported or unavailable in region '{self.region}'.",
                    technical_detail=f"{context} HTTP {status}: {body_preview}",
                    http_status=status,
                )
            return TTSError(
                category=TTSErrorCategory.INVALID_CONFIG,
                user_message=f"Azure Speech rejected the synthesis request (HTTP {status}). Verify voice and SSML settings.",
                technical_detail=f"{context} HTTP {status}: {body_preview}",
                http_status=status,
            )
        return TTSError(
            category=TTSErrorCategory.PROVIDER_UNAVAILABLE,
            user_message=f"Azure Speech service error (HTTP {status}).",
            technical_detail=f"{context} HTTP {status}: {body_preview}",
            retryable=status >= 500,
            http_status=status,
        )

    async def list_voices(self) -> list[TTSVoiceInfo]:
        if not self.api_key:
            return list(DEFAULT_AZURE_VOICES)
        region = validate_azure_region(self.region)

        try:
            async with self._build_client() as client:
                resp = await client.get(
                    self._voices_url(region),
                    headers={"Ocp-Apim-Subscription-Key": self.api_key},
                )
        except httpx.TimeoutException as exc:
            raise TTSError(
                category=TTSErrorCategory.TIMEOUT,
                user_message=f"Azure Speech voice lookup timed out after {self.timeout_seconds}s.",
                technical_detail=str(exc),
                retryable=True,
            ) from exc
        except httpx.RequestError as exc:
            raise TTSError(
                category=TTSErrorCategory.NETWORK_ERROR,
                user_message="Network error while connecting to Microsoft Azure Speech.",
                technical_detail=str(exc),
                retryable=True,
            ) from exc

        if resp.status_code != 200:
            raise self._map_http_error(resp, context="Azure voices/list")

        try:
            raw_list = resp.json()
        except Exception as exc:
            raise TTSError(
                category=TTSErrorCategory.PROVIDER_UNAVAILABLE,
                user_message="Azure Speech returned malformed voice list metadata.",
                technical_detail=str(exc),
            ) from exc

        if not isinstance(raw_list, list):
            raise TTSError(
                category=TTSErrorCategory.PROVIDER_UNAVAILABLE,
                user_message="Azure Speech returned an unexpected voice list payload.",
            )

        parsed: list[TTSVoiceInfo] = []
        for item in raw_list:
            if not isinstance(item, dict):
                continue
            short_name = str(item.get("ShortName") or "").strip()
            locale = str(item.get("Locale") or "").strip()
            if not short_name:
                continue
            styles = [
                str(s).strip()
                for s in (item.get("StyleList") or [])
                if isinstance(s, str) and s.strip()
            ]
            local_name = str(item.get("LocalName") or item.get("DisplayName") or short_name).strip()
            gender = str(item.get("Gender") or "").strip() or None
            parsed.append(
                TTSVoiceInfo(
                    voice_id=short_name,
                    display_name=f"{local_name} — {locale}" if locale else local_name,
                    provider="azure",
                    locale=locale,
                    gender=gender,
                    styles=styles,
                    supports_styles=bool(styles),
                    verified_languages=[locale] if locale else [],
                    is_preset=short_name in {v.voice_id for v in DEFAULT_AZURE_VOICES},
                )
            )
        self._cached_voices = parsed
        return parsed

    def _lookup_cached_or_default_voice(self, voice_id: str) -> Optional[TTSVoiceInfo]:
        pool = self._cached_voices or DEFAULT_AZURE_VOICES
        for v in pool:
            if v.voice_id == voice_id:
                return v
        return None

    def resolve_supported_style(
        self,
        *,
        requested_tone: SpeechToneStyle,
        supported_styles: list[str],
    ) -> Optional[str]:
        if requested_tone == SpeechToneStyle.NEUTRAL or not supported_styles:
            return None
        lower_map = {s.lower(): s for s in supported_styles}
        if requested_tone.value.lower() in lower_map:
            return lower_map[requested_tone.value.lower()]
        for candidate in _TONE_TO_AZURE_STYLES.get(requested_tone, []):
            if candidate.lower() in lower_map:
                return lower_map[candidate.lower()]
        return None

    def build_ssml(
        self,
        *,
        text: str,
        tone_style: SpeechToneStyle,
        supported_styles: Optional[list[str]] = None,
    ) -> tuple[str, Optional[str]]:
        voice_id = self.voice
        locale = _resolve_voice_locale(voice_id)
        escaped_text = xml_escape(text)
        rate_str = _format_rate_pct(self.speaking_rate)
        pitch_str = _format_pitch_pct(self.pitch_percent)

        resolved_style: Optional[str] = None
        if supported_styles is None:
            known = self._lookup_cached_or_default_voice(voice_id)
            supported_styles = known.styles if known else []
        if supported_styles:
            resolved_style = self.resolve_supported_style(
                requested_tone=tone_style,
                supported_styles=supported_styles,
            )

        inner = escaped_text
        if rate_str != "0%" or pitch_str != "0%":
            inner = f"<prosody rate='{rate_str}' pitch='{pitch_str}'>{inner}</prosody>"

        if resolved_style:
            deg = f"{self.style_degree:.2f}".rstrip("0").rstrip(".")
            inner = (
                f"<mstts:express-as style='{xml_escape(resolved_style)}' styledegree='{deg}'>"
                f"{inner}"
                f"</mstts:express-as>"
            )

        ssml = (
            f"<speak version='1.0' xml:lang='{xml_escape(locale)}' "
            "xmlns='http://www.w3.org/2001/10/synthesis' "
            "xmlns:mstts='https://www.w3.org/2001/mstts'>"
            f"<voice name='{xml_escape(voice_id)}'>{inner}</voice>"
            "</speak>"
        )
        return ssml, resolved_style

    async def test_connection(self) -> TTSTestResult:
        if not self.api_key:
            return TTSTestResult(
                connected=False,
                status="missing_credentials",
                model=self.voice,
                latency_ms=None,
                error_category=TTSErrorCategory.MISSING_CREDENTIALS.value,
                message="Azure Speech API key is missing. Add and save it in Text-to-Speech Settings.",
            )
        try:
            region = validate_azure_region(self.region)
        except TTSError as exc:
            return TTSTestResult(
                connected=False,
                status="invalid_config",
                model=self.voice,
                latency_ms=None,
                error_category=exc.category.value,
                message=exc.user_message,
            )

        started = time.monotonic()
        try:
            voices = await self.list_voices()
        except TTSError as exc:
            return TTSTestResult(
                connected=False,
                status=exc.category.value,
                model=self.voice,
                latency_ms=int((time.monotonic() - started) * 1000),
                error_category=exc.category.value,
                message=exc.user_message,
                detail=exc.technical_detail,
            )

        latency_ms = int((time.monotonic() - started) * 1000)
        matched = next((v for v in voices if v.voice_id == self.voice), None)
        if matched is None:
            return TTSTestResult(
                connected=True,
                status="voice_unverified",
                model=self.voice,
                latency_ms=latency_ms,
                error_category=TTSErrorCategory.VOICE_NOT_FOUND.value,
                message=(
                    f"Connected to Azure Speech ({region}), but voice '{self.voice}' "
                    f"was not found among {len(voices)} available voices."
                ),
                voice_count=len(voices),
                selected_voice_verified=False,
            )

        style_note = (
            f" · expressive styles: {', '.join(matched.styles[:4])}"
            if matched.styles
            else " · prosody rate/pitch supported"
        )
        return TTSTestResult(
            connected=True,
            status="connected",
            model=self.voice,
            latency_ms=latency_ms,
            error_category=None,
            message=(
                f"Connected to Microsoft Azure Speech ({region}) · Voice '{matched.voice_id}' verified"
                f"{style_note} ({len(voices)} voices available)."
            ),
            voice_count=len(voices),
            selected_voice_verified=True,
            supported_styles=matched.styles,
        )

    async def synthesize(
        self,
        *,
        text: str,
        tone_style: SpeechToneStyle = SpeechToneStyle.NEUTRAL,
        language_hint: Optional[str] = None,
        prefer_wav: bool = True,
    ) -> TTSGenerationResult:
        if not self.api_key:
            raise TTSError(
                category=TTSErrorCategory.MISSING_CREDENTIALS,
                user_message="Azure Speech API key is not configured.",
            )
        if not self.voice:
            raise TTSError(
                category=TTSErrorCategory.INVALID_CONFIG,
                user_message="No Azure Speech voice is selected.",
            )
        region = validate_azure_region(self.region)

        cleaned = (text or "").strip()
        if not cleaned:
            raise TTSError(
                category=TTSErrorCategory.INVALID_CONFIG,
                user_message="Cannot synthesize empty text.",
            )

        known = self._lookup_cached_or_default_voice(self.voice)
        supported_styles = known.styles if known else []
        ssml, applied_style = self.build_ssml(
            text=cleaned,
            tone_style=tone_style,
            supported_styles=supported_styles,
        )

        output_format = "riff-24khz-16bit-mono-pcm" if prefer_wav else "audio-24khz-48kbitrate-mono-mp3"
        mime_type = "audio/wav" if prefer_wav else "audio/mpeg"
        audio_format = "wav" if prefer_wav else "mp3"

        started = time.monotonic()
        try:
            async with self._build_client() as client:
                resp = await client.post(
                    self._tts_url(region),
                    headers={
                        "Ocp-Apim-Subscription-Key": self.api_key,
                        "Content-Type": "application/ssml+xml",
                        "X-Microsoft-OutputFormat": output_format,
                        "User-Agent": "BuddyAI-Desktop/5.0",
                    },
                    content=ssml.encode("utf-8"),
                )
        except httpx.TimeoutException as exc:
            raise TTSError(
                category=TTSErrorCategory.TIMEOUT,
                user_message=f"Azure Speech synthesis timed out after {self.timeout_seconds}s.",
                technical_detail=str(exc),
                retryable=True,
            ) from exc
        except httpx.RequestError as exc:
            raise TTSError(
                category=TTSErrorCategory.NETWORK_ERROR,
                user_message="Network error while reaching Microsoft Azure Speech.",
                technical_detail=str(exc),
                retryable=True,
            ) from exc

        latency_ms = int((time.monotonic() - started) * 1000)
        if resp.status_code != 200:
            raise self._map_http_error(resp, context="Azure TTS synthesis")

        audio_bytes = resp.content
        if not audio_bytes or len(audio_bytes) < 64:
            raise TTSError(
                category=TTSErrorCategory.EMPTY_AUDIO,
                user_message="Azure Speech returned empty audio data.",
            )

        return TTSGenerationResult(
            audio_bytes=audio_bytes,
            mime_type=mime_type,
            audio_format=audio_format,
            provider="azure",
            voice_id=self.voice,
            model=self.voice,
            latency_ms=latency_ms,
            applied_style=applied_style,
            style_supported=bool(supported_styles),
        )
