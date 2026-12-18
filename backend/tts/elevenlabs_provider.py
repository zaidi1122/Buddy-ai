from __future__ import annotations

import re
import time
from typing import Any, Optional

import httpx

from ..database import redact_secrets
from ..voice.groq_stt import encode_pcm16_to_wav
from .base import (
    BaseTTSProvider,
    SpeechToneStyle,
    TTSError,
    TTSErrorCategory,
    TTSGenerationResult,
    TTSModelInfo,
    TTSTestResult,
    TTSVoiceInfo,
)
from .text_normalizer import contains_urdu_script

ELEVENLABS_BASE_URL = "https://api.elevenlabs.io/v1"
VOICE_ID_RE = re.compile(r"^[A-Za-z0-9_-]{3,80}$")

# Well-known built-in ElevenLabs preset voice IDs mapped cleanly by name;
# also resolved dynamically via GET /v1/voices when connected.
ELEVENLABS_PRESET_VOICES: list[TTSVoiceInfo] = [
    TTSVoiceInfo(
        voice_id="21m00Tcm4TlvDq8ikWAM",
        display_name="Rachel (Calm, conversational)",
        provider="elevenlabs",
        locale="multilingual",
        gender="Female",
        supports_styles=True,
        multilingual_note="Supports Urdu/multilingual when paired with eleven_multilingual_v2.",
        is_preset=True,
    ),
    TTSVoiceInfo(
        voice_id="pNInz6obpgDQGcFmaJgB",
        display_name="Adam (Deep, narrative)",
        provider="elevenlabs",
        locale="multilingual",
        gender="Male",
        supports_styles=True,
        multilingual_note="Supports Urdu/multilingual when paired with eleven_multilingual_v2.",
        is_preset=True,
    ),
    TTSVoiceInfo(
        voice_id="EXAVITQu4vr4xnSDxMaL",
        display_name="Bella / Sarah (Warm, clear)",
        provider="elevenlabs",
        locale="multilingual",
        gender="Female",
        supports_styles=True,
        multilingual_note="Supports Urdu/multilingual when paired with eleven_multilingual_v2.",
        is_preset=True,
    ),
    TTSVoiceInfo(
        voice_id="ErXwobaYiN019PkySvjV",
        display_name="Antoni (Balanced, articulate)",
        provider="elevenlabs",
        locale="multilingual",
        gender="Male",
        supports_styles=True,
        multilingual_note="Supports Urdu/multilingual when paired with eleven_multilingual_v2.",
        is_preset=True,
    ),
    TTSVoiceInfo(
        voice_id="TxGEqnHWrfWFTfGW9XjX",
        display_name="Josh (Crisp, direct)",
        provider="elevenlabs",
        locale="multilingual",
        gender="Male",
        supports_styles=True,
        multilingual_note="Supports Urdu/multilingual when paired with eleven_multilingual_v2.",
        is_preset=True,
    ),
]

_PRESET_NAME_TO_ID: dict[str, str] = {
    "rachel": "21m00Tcm4TlvDq8ikWAM",
    "adam": "pNInz6obpgDQGcFmaJgB",
    "bella": "EXAVITQu4vr4xnSDxMaL",
    "sarah": "EXAVITQu4vr4xnSDxMaL",
    "antoni": "ErXwobaYiN019PkySvjV",
    "josh": "TxGEqnHWrfWFTfGW9XjX",
}

ELEVENLABS_MODELS: dict[str, TTSModelInfo] = {
    "eleven_multilingual_v2": TTSModelInfo(
        model_id="eleven_multilingual_v2",
        name="Eleven Multilingual v2",
        supports_multilingual=True,
        supports_style=True,
        supports_speaker_boost=True,
    ),
    "eleven_turbo_v2_5": TTSModelInfo(
        model_id="eleven_turbo_v2_5",
        name="Eleven Turbo v2.5",
        supports_multilingual=True,
        supports_style=False,
        supports_speaker_boost=True,
    ),
    "eleven_flash_v2_5": TTSModelInfo(
        model_id="eleven_flash_v2_5",
        name="Eleven Flash v2.5",
        supports_multilingual=True,
        supports_style=False,
        supports_speaker_boost=True,
    ),
    "eleven_monolingual_v1": TTSModelInfo(
        model_id="eleven_monolingual_v1",
        name="Eleven English v1",
        supports_multilingual=False,
        supports_style=False,
        supports_speaker_boost=False,
    ),
}


class ElevenLabsTTSProvider(BaseTTSProvider):
    """Official ElevenLabs Text-to-Speech REST v1 client."""

    provider_id = "elevenlabs"

    def __init__(
        self,
        *,
        api_key: Optional[str],
        voice: str = "Rachel",
        model: str = "eleven_multilingual_v2",
        stability: float = 0.5,
        similarity_boost: float = 0.75,
        style: float = 0.0,
        use_speaker_boost: bool = True,
        speed: float = 1.0,
        timeout_seconds: int = 30,
        transport: Optional[httpx.AsyncBaseTransport] = None,
    ) -> None:
        self.api_key = (api_key or "").strip()
        self.voice = (voice or "Rachel").strip()
        self.model = (model or "eleven_multilingual_v2").strip()
        self.stability = max(0.0, min(1.0, float(stability)))
        self.similarity_boost = max(0.0, min(1.0, float(similarity_boost)))
        self.style = max(0.0, min(1.0, float(style)))
        self.use_speaker_boost = bool(use_speaker_boost)
        self.speed = max(0.7, min(1.2, float(speed)))
        self.timeout_seconds = max(5, min(timeout_seconds, 90))
        self._transport = transport
        self._cached_voices: Optional[list[TTSVoiceInfo]] = None
        self._cached_models: Optional[list[TTSModelInfo]] = None

    def _build_client(self) -> httpx.AsyncClient:
        kwargs: dict[str, Any] = {
            "timeout": httpx.Timeout(float(self.timeout_seconds), connect=8.0),
            "follow_redirects": False,
        }
        if self._transport is not None:
            kwargs["transport"] = self._transport
        return httpx.AsyncClient(**kwargs)

    def _resolve_voice_id(self, voices_pool: Optional[list[TTSVoiceInfo]] = None) -> str:
        raw = self.voice.strip()
        if not raw:
            raise TTSError(
                category=TTSErrorCategory.INVALID_CONFIG,
                user_message="Select a preset voice or enter an ElevenLabs Voice ID.",
            )
        lowered = raw.lower()
        if lowered in _PRESET_NAME_TO_ID:
            return _PRESET_NAME_TO_ID[lowered]

        pool = voices_pool or self._cached_voices or ELEVENLABS_PRESET_VOICES
        for v in pool:
            if v.voice_id == raw:
                return v.voice_id
            base_name = v.display_name.split(" (")[0].strip().lower()
            if base_name == lowered or v.display_name.lower() == lowered:
                return v.voice_id

        if not VOICE_ID_RE.match(raw):
            raise TTSError(
                category=TTSErrorCategory.INVALID_CONFIG,
                user_message=(
                    f"Invalid ElevenLabs voice identifier '{raw}'. "
                    "Enter a valid ElevenLabs Voice ID (letters/digits) or pick a preset."
                ),
            )
        return raw

    def _map_http_error(self, resp: httpx.Response, *, context: str) -> TTSError:
        status = resp.status_code
        raw_snippet = resp.text[:350] if resp.text else ""
        if self.api_key and len(self.api_key) >= 6:
            raw_snippet = raw_snippet.replace(self.api_key, "[REDACTED_CREDENTIAL]")
        body_preview = redact_secrets(raw_snippet) or ""
        lower_body = body_preview.lower()

        if status == 401:
            return TTSError(
                category=TTSErrorCategory.INVALID_API_KEY,
                user_message="ElevenLabs rejected your API key (HTTP 401). Verify your key in Text-to-Speech Settings.",
                technical_detail=f"{context} HTTP 401: {body_preview}",
                http_status=status,
            )
        if status == 403:
            if "output_format" in lower_body:
                return TTSError(
                    category=TTSErrorCategory.UNSUPPORTED_OUTPUT_FORMAT,
                    user_message="ElevenLabs plan restricts the requested raw PCM format.",
                    technical_detail=f"{context} HTTP 403: {body_preview}",
                    http_status=status,
                )
            return TTSError(
                category=TTSErrorCategory.INVALID_API_KEY,
                user_message="ElevenLabs denied access (HTTP 403). Check API key permissions or subscription quota.",
                technical_detail=f"{context} HTTP 403: {body_preview}",
                http_status=status,
            )
        if status == 429 or "quota" in lower_body or "credit" in lower_body:
            return TTSError(
                category=TTSErrorCategory.QUOTA_EXCEEDED if "quota" in lower_body or "credit" in lower_body else TTSErrorCategory.RATE_LIMIT,
                user_message="ElevenLabs quota or rate limit reached (HTTP 429). Check your ElevenLabs characters/credits.",
                technical_detail=f"{context} HTTP {status}: {body_preview}",
                retryable=status == 429,
                http_status=status,
            )
        if status in (400, 404, 422):
            if "voice" in lower_body or status == 404:
                return TTSError(
                    category=TTSErrorCategory.VOICE_NOT_FOUND,
                    user_message=f"ElevenLabs voice '{self.voice}' was not found or is unavailable for your account.",
                    technical_detail=f"{context} HTTP {status}: {body_preview}",
                    http_status=status,
                )
            return TTSError(
                category=TTSErrorCategory.INVALID_CONFIG,
                user_message=f"ElevenLabs rejected the synthesis parameters (HTTP {status}). Check voice and model.",
                technical_detail=f"{context} HTTP {status}: {body_preview}",
                http_status=status,
            )
        return TTSError(
            category=TTSErrorCategory.PROVIDER_UNAVAILABLE,
            user_message=f"ElevenLabs API error (HTTP {status}).",
            technical_detail=f"{context} HTTP {status}: {body_preview}",
            retryable=status >= 500,
            http_status=status,
        )

    async def list_voices(self) -> list[TTSVoiceInfo]:
        if not self.api_key:
            return list(ELEVENLABS_PRESET_VOICES)

        try:
            async with self._build_client() as client:
                resp = await client.get(
                    f"{ELEVENLABS_BASE_URL}/voices",
                    headers={"xi-api-key": self.api_key},
                )
        except httpx.TimeoutException as exc:
            raise TTSError(
                category=TTSErrorCategory.TIMEOUT,
                user_message=f"ElevenLabs voice lookup timed out after {self.timeout_seconds}s.",
                technical_detail=str(exc),
                retryable=True,
            ) from exc
        except httpx.RequestError as exc:
            raise TTSError(
                category=TTSErrorCategory.NETWORK_ERROR,
                user_message="Network error while connecting to ElevenLabs.",
                technical_detail=str(exc),
                retryable=True,
            ) from exc

        if resp.status_code != 200:
            raise self._map_http_error(resp, context="ElevenLabs /voices")

        try:
            data = resp.json()
        except Exception as exc:
            raise TTSError(
                category=TTSErrorCategory.PROVIDER_UNAVAILABLE,
                user_message="ElevenLabs returned malformed voice metadata.",
                technical_detail=str(exc),
            ) from exc

        raw_voices = data.get("voices") if isinstance(data, dict) else None
        if not isinstance(raw_voices, list):
            return list(ELEVENLABS_PRESET_VOICES)

        parsed: list[TTSVoiceInfo] = []
        preset_ids = {v.voice_id for v in ELEVENLABS_PRESET_VOICES}
        for v in raw_voices:
            if not isinstance(v, dict):
                continue
            vid = str(v.get("voice_id") or "").strip()
            name = str(v.get("name") or vid).strip()
            if not vid:
                continue
            labels = v.get("labels") if isinstance(v.get("labels"), dict) else {}
            verified_langs: list[str] = []
            for vl in v.get("verified_languages") or []:
                if isinstance(vl, dict) and vl.get("language"):
                    verified_langs.append(str(vl["language"]))
            category = str(v.get("category") or "").strip()
            accent = str(labels.get("accent") or "").strip()
            lang_label = str(labels.get("language") or "").strip()
            desc_parts = [p for p in (accent, category) if p]
            display = f"{name} ({', '.join(desc_parts)})" if desc_parts else name
            parsed.append(
                TTSVoiceInfo(
                    voice_id=vid,
                    display_name=display,
                    provider="elevenlabs",
                    locale=lang_label or (verified_langs[0] if verified_langs else "en"),
                    gender=str(labels.get("gender") or "").strip() or None,
                    supports_styles=True,
                    verified_languages=verified_langs,
                    multilingual_note=(
                        None
                        if verified_langs
                        else "Voice language support depends on selected multilingual model."
                    ),
                    is_preset=vid in preset_ids,
                )
            )
        self._cached_voices = parsed
        return parsed

    async def list_models(self) -> list[TTSModelInfo]:
        if not self.api_key:
            return list(ELEVENLABS_MODELS.values())

        try:
            async with self._build_client() as client:
                resp = await client.get(
                    f"{ELEVENLABS_BASE_URL}/models",
                    headers={"xi-api-key": self.api_key},
                )
        except (httpx.TimeoutException, httpx.RequestError):
            return list(ELEVENLABS_MODELS.values())

        if resp.status_code != 200:
            return list(ELEVENLABS_MODELS.values())

        try:
            raw_models = resp.json()
        except Exception:
            return list(ELEVENLABS_MODELS.values())

        if not isinstance(raw_models, list):
            return list(ELEVENLABS_MODELS.values())

        parsed: list[TTSModelInfo] = []
        for m in raw_models:
            if not isinstance(m, dict):
                continue
            mid = str(m.get("model_id") or "").strip()
            if not mid or not m.get("can_do_text_to_speech", True):
                continue
            langs = [
                str(l.get("language_id") or l.get("name") or "")
                for l in (m.get("languages") or [])
                if isinstance(l, dict)
            ]
            parsed.append(
                TTSModelInfo(
                    model_id=mid,
                    name=str(m.get("name") or mid),
                    can_do_text_to_speech=True,
                    languages=[x for x in langs if x],
                    supports_multilingual=len(langs) > 1 or "multilingual" in mid or "v2_5" in mid,
                    supports_style=bool(m.get("can_use_style", "multilingual_v2" in mid)),
                    supports_speaker_boost=bool(m.get("can_use_speaker_boost", True)),
                )
            )
        self._cached_models = parsed
        return parsed

    def check_language_compatibility_warning(
        self,
        *,
        text: str,
        language_hint: Optional[str] = None,
        voice_info: Optional[TTSVoiceInfo] = None,
    ) -> Optional[str]:
        needs_urdu = contains_urdu_script(text) or (
            language_hint is not None and language_hint.lower().startswith("ur")
        )
        model_meta = ELEVENLABS_MODELS.get(self.model)
        if needs_urdu and model_meta and not model_meta.supports_multilingual:
            return (
                f"Model '{self.model}' is English-only; switch to 'eleven_multilingual_v2' "
                "or Microsoft Azure Speech (ur-PK-AsadNeural) for Urdu."
            )
        if (
            needs_urdu
            and voice_info is not None
            and voice_info.verified_languages
            and not any(l.lower().startswith("ur") for l in voice_info.verified_languages)
        ):
            return (
                f"Voice '{voice_info.display_name}' does not list Urdu in its verified languages; "
                "pronunciation may be accented."
            )
        return None

    async def test_connection(self) -> TTSTestResult:
        if not self.api_key:
            return TTSTestResult(
                connected=False,
                status="missing_credentials",
                model=self.model,
                latency_ms=None,
                error_category=TTSErrorCategory.MISSING_CREDENTIALS.value,
                message="ElevenLabs API key is missing. Add and save it in Text-to-Speech Settings.",
            )

        started = time.monotonic()
        try:
            voices = await self.list_voices()
        except TTSError as exc:
            return TTSTestResult(
                connected=False,
                status=exc.category.value,
                model=self.model,
                latency_ms=int((time.monotonic() - started) * 1000),
                error_category=exc.category.value,
                message=exc.user_message,
                detail=exc.technical_detail,
            )

        models = await self.list_models()
        latency_ms = int((time.monotonic() - started) * 1000)

        try:
            resolved_id = self._resolve_voice_id(voices)
        except TTSError as exc:
            return TTSTestResult(
                connected=True,
                status=exc.category.value,
                model=self.model,
                latency_ms=latency_ms,
                error_category=exc.category.value,
                message=exc.user_message,
                voice_count=len(voices),
                selected_voice_verified=False,
            )

        matched_voice = next((v for v in voices if v.voice_id == resolved_id), None)
        matched_model = next((m for m in models if m.model_id == self.model), None)
        if matched_voice is None:
            return TTSTestResult(
                connected=True,
                status="voice_unverified",
                model=self.model,
                latency_ms=latency_ms,
                error_category=TTSErrorCategory.VOICE_NOT_FOUND.value,
                message=(
                    f"Connected to ElevenLabs, but Voice ID '{self.voice}' "
                    "was not found in your account voices."
                ),
                voice_count=len(voices),
                selected_voice_verified=False,
            )

        warning = None
        if matched_model and not matched_model.supports_multilingual:
            warning = f"Model '{self.model}' is English-only (switch to eleven_multilingual_v2 for multilingual text)."

        return TTSTestResult(
            connected=True,
            status="connected",
            model=self.model,
            latency_ms=latency_ms,
            error_category=None,
            message=(
                f"Connected to ElevenLabs · Voice '{matched_voice.display_name}' verified "
                f"with model '{self.model}' ({len(voices)} voices)."
            ),
            voice_count=len(voices),
            selected_voice_verified=True,
            compatibility_warning=warning,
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
                user_message="ElevenLabs API key is not configured.",
            )

        cleaned = (text or "").strip()
        if not cleaned:
            raise TTSError(
                category=TTSErrorCategory.INVALID_CONFIG,
                user_message="Cannot synthesize empty text.",
            )

        voice_id = self._resolve_voice_id()
        known_voice = next(
            (v for v in (self._cached_voices or ELEVENLABS_PRESET_VOICES) if v.voice_id == voice_id),
            None,
        )
        compat_warning = self.check_language_compatibility_warning(
            text=cleaned,
            language_hint=language_hint,
            voice_info=known_voice,
        )

        # Tune subtle expressiveness only when style setting is active or tone warrants it
        effective_style = self.style
        if effective_style == 0.0 and tone_style in (
            SpeechToneStyle.EXCITED,
            SpeechToneStyle.FRIENDLY,
            SpeechToneStyle.REASSURING,
        ):
            effective_style = 0.25 if tone_style == SpeechToneStyle.EXCITED else 0.12

        model_info = ELEVENLABS_MODELS.get(self.model)
        voice_settings: dict[str, Any] = {
            "stability": round(self.stability, 3),
            "similarity_boost": round(self.similarity_boost, 3),
        }
        if model_info is None or model_info.supports_style:
            voice_settings["style"] = round(effective_style, 3)
        if model_info is None or model_info.supports_speaker_boost:
            voice_settings["use_speaker_boost"] = self.use_speaker_boost
        if self.speed != 1.0:
            voice_settings["speed"] = round(self.speed, 2)

        body = {
            "text": cleaned,
            "model_id": self.model,
            "voice_settings": voice_settings,
        }

        formats_to_try = ["pcm_24000", "mp3_44100_128"] if prefer_wav else ["mp3_44100_128"]
        started = time.monotonic()
        last_resp: Optional[httpx.Response] = None
        chosen_fmt = formats_to_try[-1]

        for fmt in formats_to_try:
            try:
                async with self._build_client() as client:
                    resp = await client.post(
                        f"{ELEVENLABS_BASE_URL}/text-to-speech/{voice_id}",
                        params={"output_format": fmt},
                        headers={
                            "xi-api-key": self.api_key,
                            "Content-Type": "application/json",
                            "Accept": "audio/mpeg" if fmt.startswith("mp3") else "audio/pcm",
                        },
                        json=body,
                    )
            except httpx.TimeoutException as exc:
                raise TTSError(
                    category=TTSErrorCategory.TIMEOUT,
                    user_message=f"ElevenLabs synthesis timed out after {self.timeout_seconds}s.",
                    technical_detail=str(exc),
                    retryable=True,
                ) from exc
            except httpx.RequestError as exc:
                raise TTSError(
                    category=TTSErrorCategory.NETWORK_ERROR,
                    user_message="Network error while reaching ElevenLabs.",
                    technical_detail=str(exc),
                    retryable=True,
                ) from exc

            last_resp = resp
            chosen_fmt = fmt
            if resp.status_code == 200:
                break
            err = self._map_http_error(resp, context=f"ElevenLabs TTS ({fmt})")
            if err.category == TTSErrorCategory.UNSUPPORTED_OUTPUT_FORMAT and fmt != formats_to_try[-1]:
                continue
            raise err

        assert last_resp is not None
        latency_ms = int((time.monotonic() - started) * 1000)
        raw_bytes = last_resp.content
        if not raw_bytes or len(raw_bytes) < 64:
            raise TTSError(
                category=TTSErrorCategory.EMPTY_AUDIO,
                user_message="ElevenLabs returned empty audio data.",
            )

        if chosen_fmt.startswith("pcm_"):
            wav_bytes = encode_pcm16_to_wav(raw_bytes, sample_rate=24000)
            return TTSGenerationResult(
                audio_bytes=wav_bytes,
                mime_type="audio/wav",
                audio_format="wav",
                provider="elevenlabs",
                voice_id=voice_id,
                model=self.model,
                latency_ms=latency_ms,
                applied_style=tone_style.value if effective_style > 0 else None,
                style_supported=model_info.supports_style if model_info else True,
                compatibility_warning=compat_warning,
            )

        return TTSGenerationResult(
            audio_bytes=raw_bytes,
            mime_type="audio/mpeg",
            audio_format="mp3",
            provider="elevenlabs",
            voice_id=voice_id,
            model=self.model,
            latency_ms=latency_ms,
            applied_style=tone_style.value if effective_style > 0 else None,
            style_supported=model_info.supports_style if model_info else True,
            compatibility_warning=compat_warning,
        )
