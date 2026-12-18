from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from enum import Enum
from typing import Literal, Optional

from ..database import redact_secrets


class TTSErrorCategory(str, Enum):
    MISSING_CREDENTIALS = "missing_credentials"
    INVALID_API_KEY = "invalid_api_key"
    INVALID_CONFIG = "invalid_config"
    VOICE_NOT_FOUND = "voice_not_found"
    UNSUPPORTED_STYLE = "unsupported_style"
    UNSUPPORTED_OUTPUT_FORMAT = "unsupported_output_format"
    QUOTA_EXCEEDED = "quota_exceeded"
    RATE_LIMIT = "rate_limit"
    TIMEOUT = "timeout"
    NETWORK_ERROR = "network_error"
    PROVIDER_UNAVAILABLE = "provider_unavailable"
    AUDIO_PLAYBACK_FAILED = "audio_playback_failed"
    EMPTY_AUDIO = "empty_audio"
    CANCELLED = "cancelled"


class SpeechToneStyle(str, Enum):
    AUTO = "auto"
    NEUTRAL = "neutral"
    FRIENDLY = "friendly"
    CALM = "calm"
    EXCITED = "excited"
    SERIOUS = "serious"
    APOLOGETIC = "apologetic"
    REASSURING = "reassuring"
    CASUAL = "casual"
    PROFESSIONAL = "professional"


class TTSError(RuntimeError):
    def __init__(
        self,
        *,
        category: TTSErrorCategory,
        user_message: str,
        technical_detail: Optional[str] = None,
        retryable: bool = False,
        http_status: Optional[int] = None,
    ) -> None:
        safe_msg = redact_secrets(user_message) or user_message
        super().__init__(safe_msg)
        self.category = category
        self.user_message = safe_msg
        self.technical_detail = redact_secrets(technical_detail)
        self.retryable = retryable
        self.http_status = http_status


@dataclass(frozen=True)
class TTSVoiceInfo:
    voice_id: str
    display_name: str
    provider: Literal["azure", "elevenlabs"]
    locale: str = ""
    gender: Optional[str] = None
    styles: list[str] = field(default_factory=list)
    supports_styles: bool = False
    multilingual_note: Optional[str] = None
    verified_languages: list[str] = field(default_factory=list)
    is_preset: bool = False


@dataclass(frozen=True)
class TTSModelInfo:
    model_id: str
    name: str
    can_do_text_to_speech: bool = True
    languages: list[str] = field(default_factory=list)
    supports_multilingual: bool = True
    supports_style: bool = False
    supports_speaker_boost: bool = True


@dataclass(frozen=True)
class TTSGenerationResult:
    audio_bytes: bytes
    mime_type: str  # "audio/wav" | "audio/mpeg"
    audio_format: str  # "wav" | "mp3"
    provider: Literal["azure", "elevenlabs"]
    voice_id: str
    model: Optional[str]
    latency_ms: int
    applied_style: Optional[str] = None
    style_supported: bool = False
    compatibility_warning: Optional[str] = None


@dataclass(frozen=True)
class TTSTestResult:
    connected: bool
    status: str
    model: Optional[str]
    latency_ms: Optional[int]
    error_category: Optional[str]
    message: str
    detail: Optional[str] = None
    voice_count: int = 0
    selected_voice_verified: Optional[bool] = None
    supported_styles: list[str] = field(default_factory=list)
    compatibility_warning: Optional[str] = None


class BaseTTSProvider(ABC):
    provider_id: Literal["azure", "elevenlabs"]

    @abstractmethod
    async def test_connection(self) -> TTSTestResult:
        raise NotImplementedError

    @abstractmethod
    async def list_voices(self) -> list[TTSVoiceInfo]:
        raise NotImplementedError

    @abstractmethod
    async def synthesize(
        self,
        *,
        text: str,
        tone_style: SpeechToneStyle = SpeechToneStyle.NEUTRAL,
        language_hint: Optional[str] = None,
        prefer_wav: bool = True,
    ) -> TTSGenerationResult:
        raise NotImplementedError
