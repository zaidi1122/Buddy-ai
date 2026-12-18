"""Phase 5 Natural AI Voice Output and Speech Generation package."""

from .audio_output import AudioClipRecord, AudioOutputError, AudioOutputManager
from .azure_provider import AzureTTSProvider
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
from .elevenlabs_provider import ElevenLabsTTSProvider
from .manager import SpeechOutputManager
from .text_normalizer import (
    chunk_speech_text,
    infer_speech_tone,
    normalize_for_tts,
)

__all__ = [
    "AudioClipRecord",
    "AudioOutputError",
    "AudioOutputManager",
    "AzureTTSProvider",
    "BaseTTSProvider",
    "ElevenLabsTTSProvider",
    "SpeechOutputManager",
    "SpeechToneStyle",
    "TTSError",
    "TTSErrorCategory",
    "TTSGenerationResult",
    "TTSModelInfo",
    "TTSTestResult",
    "TTSVoiceInfo",
    "chunk_speech_text",
    "infer_speech_tone",
    "normalize_for_tts",
]
