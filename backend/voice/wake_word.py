from __future__ import annotations

import json
import os
import threading
import time
from dataclasses import dataclass
from typing import Literal, Optional

from .vad import SAMPLE_RATE_HZ, pcm16_rms

WAKE_GRAMMAR = [
    "hey buddy",
    "hello buddy",
    "buddy stop",
    "stop buddy",
    "buddy pause",
    "pause buddy",
    "buddy resume",
    "resume buddy",
    "buddy go to standby",
    "buddy standby",
    "[unk]",
]

WAKE_PHRASES_PRIMARY = ("hey buddy", "hello buddy")
WAKE_PHRASES_HIGH_SENSITIVITY = ("hey buddy", "hello buddy", "a buddy", "hey body", "hello body")


@dataclass(frozen=True)
class WakeWordDetection:
    kind: Literal["wake", "command"]
    phrase: str
    raw_text: str
    rms: float
    detected_at: float


class WakeWordDetector:
    """
    Offline, zero-cloud wake-word & standby command detector powered by Vosk
    grammar recognition gated by RMS energy VAD so standby listening keeps CPU low.
    """

    def __init__(
        self,
        *,
        model_name: str = "vosk-model-small-en-us-0.15",
        model_path: Optional[str] = None,
        sensitivity: Literal["low", "balanced", "high"] = "balanced",
        cooldown_seconds: float = 2.6,
        recognizer_factory: Optional[object] = None,
    ) -> None:
        self.model_name = model_name
        self.model_path = model_path or os.environ.get("BUDDY_VOSK_MODEL_DIR")
        self.sensitivity = sensitivity
        self.cooldown_seconds = cooldown_seconds
        self._recognizer_factory = recognizer_factory

        self._lock = threading.Lock()
        self._model: Optional[object] = None
        self._recognizer: Optional[object] = None
        self._available: bool = False
        self._init_error: Optional[str] = None
        self._last_trigger_at: float = 0.0
        self._hangover_frames: int = 0
        self._active_rms_sum: float = 0.0
        self._active_rms_count: int = 0

    @property
    def available(self) -> bool:
        return self._available

    @property
    def init_error(self) -> Optional[str]:
        return self._init_error

    def set_sensitivity(self, sensitivity: Literal["low", "balanced", "high"]) -> None:
        self.sensitivity = sensitivity

    def initialize(self) -> tuple[bool, Optional[str]]:
        with self._lock:
            if self._recognizer is not None and self._available:
                return True, None
            try:
                if self._recognizer_factory is not None:
                    self._recognizer = self._recognizer_factory()  # type: ignore[operator]
                    self._available = True
                    self._init_error = None
                    return True, None

                import vosk  # type: ignore

                vosk.SetLogLevel(-1)
                if self.model_path and os.path.isdir(self.model_path):
                    self._model = vosk.Model(model_path=self.model_path)
                else:
                    self._model = vosk.Model(model_name=self.model_name)

                grammar_json = json.dumps(WAKE_GRAMMAR)
                self._recognizer = vosk.KaldiRecognizer(self._model, SAMPLE_RATE_HZ, grammar_json)
                self._available = True
                self._init_error = None
                return True, None
            except Exception as exc:
                self._available = False
                self._recognizer = None
                self._init_error = f"Wake-word engine initialization failed: {exc}"
                return False, self._init_error

    def reset_stream(self) -> None:
        with self._lock:
            self._hangover_frames = 0
            self._active_rms_sum = 0.0
            self._active_rms_count = 0
            if self._recognizer is not None and hasattr(self._recognizer, "Reset"):
                try:
                    self._recognizer.Reset()  # type: ignore[attr-defined]
                except Exception:
                    pass

    def _rms_gate_threshold(self) -> float:
        if self.sensitivity == "low":
            return 0.018
        if self.sensitivity == "high":
            return 0.008
        return 0.012

    def _match_text(self, raw_text: str, avg_rms: float) -> Optional[WakeWordDetection]:
        cleaned = " ".join((raw_text or "").lower().split())
        if not cleaned or cleaned == "[unk]":
            return None

        now = time.monotonic()
        if (now - self._last_trigger_at) < self.cooldown_seconds:
            return None

        # Check explicit control commands first (priority over wake phrase)
        control_phrases = (
            "buddy stop",
            "stop buddy",
            "bas buddy",
            "buddy band ho jao",
            "buddy pause",
            "pause buddy",
            "buddy ruk jao",
            "thori der ruko",
            "buddy resume",
            "resume buddy",
            "buddy dobara shuru karo",
            "buddy wapas chalo",
            "buddy go to standby",
            "buddy standby",
            "buddy so jao",
        )
        for cmd in control_phrases:
            if cmd in cleaned:
                self._last_trigger_at = now
                self._active_rms_sum = 0.0
                self._active_rms_count = 0
                return WakeWordDetection(
                    kind="command",
                    phrase=cmd,
                    raw_text=cleaned,
                    rms=avg_rms,
                    detected_at=now,
                )

        # Wake phrases ("Hey Buddy", "Hello Buddy")
        wake_candidates = (
            WAKE_PHRASES_HIGH_SENSITIVITY
            if self.sensitivity == "high"
            else WAKE_PHRASES_PRIMARY
        )
        for wake in wake_candidates:
            if wake in cleaned:
                # Reject ultra-faint background noise on low sensitivity
                if self.sensitivity == "low" and avg_rms < 0.015:
                    return None
                canon = "hello buddy" if wake.startswith("hello") else "hey buddy"
                self._last_trigger_at = now
                self._active_rms_sum = 0.0
                self._active_rms_count = 0
                return WakeWordDetection(
                    kind="wake",
                    phrase=canon,
                    raw_text=cleaned,
                    rms=avg_rms,
                    detected_at=now,
                )

        return None

    def process_audio(self, pcm_bytes: bytes, *, vad_active: bool = True) -> Optional[WakeWordDetection]:
        """
        Feed 16 kHz Int16 PCM audio into the local wake-word recognizer.
        Skips recognizer CPU work during sustained silence unless hangover tail is finishing.
        """
        if not pcm_bytes:
            return None

        with self._lock:
            if not self._available or self._recognizer is None:
                return None

            rms = pcm16_rms(pcm_bytes)
            gate = self._rms_gate_threshold()
            if vad_active or rms >= gate:
                self._hangover_frames = 12  # ~240-600ms tail to finalize utterance cleanly
                self._active_rms_sum += rms
                self._active_rms_count += 1
            elif self._hangover_frames > 0:
                self._hangover_frames -= 1
            else:
                return None

            try:
                completed = self._recognizer.AcceptWaveform(pcm_bytes)  # type: ignore[attr-defined]
                avg_rms = self._active_rms_sum / max(1, self._active_rms_count)

                if completed:
                    res = json.loads(self._recognizer.Result())  # type: ignore[attr-defined]
                    text = str(res.get("text") or "")
                    det = self._match_text(text, avg_rms)
                    self._active_rms_sum = 0.0
                    self._active_rms_count = 0
                    return det

                # Fast partial match on wake phrase so user doesn't wait for full silence timeout
                partial_res = json.loads(self._recognizer.PartialResult())  # type: ignore[attr-defined]
                partial_text = str(partial_res.get("partial") or "")
                det = self._match_text(partial_text, avg_rms)
                if det is not None and hasattr(self._recognizer, "Reset"):
                    self._recognizer.Reset()  # type: ignore[attr-defined]
                return det
            except Exception as exc:
                self._init_error = f"Wake-word processing failure: {exc}"
                return None
