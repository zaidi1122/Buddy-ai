from __future__ import annotations

import math
from collections import deque
from dataclasses import dataclass
from typing import Optional

import numpy as np

SAMPLE_RATE_HZ = 16000
BYTES_PER_SAMPLE = 2  # 16-bit PCM
FRAME_DURATION_MS = 20
FRAME_SAMPLES = int(SAMPLE_RATE_HZ * FRAME_DURATION_MS / 1000)  # 320
FRAME_BYTES = FRAME_SAMPLES * BYTES_PER_SAMPLE  # 640


def pcm16_rms(pcm_bytes: bytes) -> float:
    """Normalized RMS energy in [0.0, 1.0] for 16-bit little-endian PCM audio."""
    if not pcm_bytes or len(pcm_bytes) < 2:
        return 0.0
    usable = len(pcm_bytes) - (len(pcm_bytes) % 2)
    if usable <= 0:
        return 0.0
    samples = np.frombuffer(pcm_bytes[:usable], dtype="<i2").astype(np.float64)
    if samples.size == 0:
        return 0.0
    rms = float(np.sqrt(np.mean(samples * samples)))
    return min(1.0, rms / 32768.0)


@dataclass(frozen=True)
class VadFrameResult:
    rms: float
    noise_floor: float
    is_speech: bool
    segment_completed: Optional[bytes] = None
    timed_out: bool = False
    discarded_short_noise: bool = False


class SpeechSegmenter:
    """
    Adaptive noise-floor Voice Activity Detector (VAD) and bounded utterance segmenter
    for 16 kHz, 16-bit mono PCM streams.
    """

    def __init__(
        self,
        *,
        silence_duration_ms: int = 1200,
        listening_timeout_seconds: int = 12,
        max_segment_seconds: float = 28.0,
        min_speech_ms: int = 240,
        pre_roll_ms: int = 320,
        base_speech_threshold: float = 0.014,
    ) -> None:
        self.silence_duration_ms = max(400, min(silence_duration_ms, 4000))
        self.listening_timeout_seconds = max(3, min(listening_timeout_seconds, 45))
        self.max_segment_ms = int(max(3.0, max_segment_seconds) * 1000)
        self.min_speech_ms = max(120, min_speech_ms)
        self.base_speech_threshold = base_speech_threshold

        pre_roll_frames = max(1, pre_roll_ms // FRAME_DURATION_MS)
        self._pre_roll: deque[bytes] = deque(maxlen=pre_roll_frames)
        self._active_frames: list[bytes] = []
        self._pending_tail = bytearray()

        self._noise_floor: float = 0.005
        self._speech_started: bool = False
        self._voiced_ms: int = 0
        self._silence_ms: int = 0
        self._elapsed_listen_ms: int = 0
        self._total_segment_ms: int = 0

    def update_timing(
        self,
        *,
        silence_duration_ms: Optional[int] = None,
        listening_timeout_seconds: Optional[int] = None,
    ) -> None:
        if silence_duration_ms is not None:
            self.silence_duration_ms = max(400, min(silence_duration_ms, 4000))
        if listening_timeout_seconds is not None:
            self.listening_timeout_seconds = max(3, min(listening_timeout_seconds, 45))

    def reset(self, *, reset_noise_floor: bool = False) -> None:
        self._pre_roll.clear()
        self._active_frames.clear()
        self._pending_tail.clear()
        self._speech_started = False
        self._voiced_ms = 0
        self._silence_ms = 0
        self._elapsed_listen_ms = 0
        self._total_segment_ms = 0
        if reset_noise_floor:
            self._noise_floor = 0.005

    @property
    def is_speaking(self) -> bool:
        return self._speech_started

    @property
    def noise_floor(self) -> float:
        return self._noise_floor

    def _speech_threshold(self) -> float:
        # Dynamic floor prevents false triggers in noisy rooms while remaining sensitive in quiet rooms
        return max(self.base_speech_threshold, self._noise_floor * 2.6 + 0.004)

    def _classify_frame(self, frame: bytes) -> tuple[float, bool]:
        rms = pcm16_rms(frame)
        threshold = self._speech_threshold()
        is_speech = rms >= threshold
        if not is_speech:
            # Smooth exponential moving average of quiet frames
            alpha = 0.08 if not self._speech_started else 0.02
            self._noise_floor = (1.0 - alpha) * self._noise_floor + alpha * min(rms, 0.08)
        elif not self._speech_started:
            # Slow upward adaptation during steady fan noise
            self._noise_floor = 0.995 * self._noise_floor + 0.005 * min(rms, 0.05)
        return rms, is_speech

    def check_standby_speech(self, pcm_chunk: bytes) -> tuple[float, bool]:
        """Lightweight VAD check used in standby to gate local wake-word processing."""
        rms = pcm16_rms(pcm_chunk)
        threshold = self._speech_threshold()
        is_speech = rms >= threshold
        if not is_speech:
            self._noise_floor = 0.92 * self._noise_floor + 0.08 * min(rms, 0.08)
        return rms, is_speech

    def push_listening_audio(self, pcm_chunk: bytes) -> VadFrameResult:
        """
        Feed 16 kHz mono Int16 PCM audio during active LISTENING state.
        Returns a completed utterance segment when trailing silence or max length is reached,
        or timed_out=True when listening window expires before meaningful speech.
        """
        if not pcm_chunk:
            return VadFrameResult(rms=0.0, noise_floor=self._noise_floor, is_speech=self._speech_started)

        self._pending_tail.extend(pcm_chunk)
        latest_rms = 0.0
        any_speech = False
        completed_segment: Optional[bytes] = None
        timed_out = False
        discarded_noise = False

        while len(self._pending_tail) >= FRAME_BYTES:
            frame = bytes(self._pending_tail[:FRAME_BYTES])
            del self._pending_tail[:FRAME_BYTES]

            latest_rms, frame_speech = self._classify_frame(frame)
            any_speech = any_speech or frame_speech
            self._elapsed_listen_ms += FRAME_DURATION_MS

            if not self._speech_started:
                self._pre_roll.append(frame)
                if frame_speech:
                    self._voiced_ms += FRAME_DURATION_MS
                    if self._voiced_ms >= 60:
                        self._speech_started = True
                        self._active_frames.extend(self._pre_roll)
                        self._pre_roll.clear()
                        self._silence_ms = 0
                        self._total_segment_ms = len(self._active_frames) * FRAME_DURATION_MS
                else:
                    self._voiced_ms = max(0, self._voiced_ms - FRAME_DURATION_MS)
                    if self._elapsed_listen_ms >= self.listening_timeout_seconds * 1000:
                        self.reset()
                        timed_out = True
                        break
            else:
                self._active_frames.append(frame)
                self._total_segment_ms += FRAME_DURATION_MS
                if frame_speech:
                    self._voiced_ms += FRAME_DURATION_MS
                    self._silence_ms = 0
                else:
                    self._silence_ms += FRAME_DURATION_MS

                reached_silence_end = self._silence_ms >= self.silence_duration_ms
                reached_max_duration = self._total_segment_ms >= self.max_segment_ms
                if reached_silence_end or reached_max_duration:
                    if self._voiced_ms >= self.min_speech_ms:
                        completed_segment = b"".join(self._active_frames)
                        self.reset()
                        break
                    # Short transient click / cough — discard and keep listening
                    self._active_frames.clear()
                    self._speech_started = False
                    self._voiced_ms = 0
                    self._silence_ms = 0
                    self._total_segment_ms = 0
                    discarded_noise = True

        return VadFrameResult(
            rms=latest_rms,
            noise_floor=self._noise_floor,
            is_speech=self._speech_started or any_speech,
            segment_completed=completed_segment,
            timed_out=timed_out,
            discarded_short_noise=discarded_noise,
        )

    def force_finalize(self) -> Optional[bytes]:
        """Finalize buffered speech early (e.g., when user clicks Send/Stop Listening manually)."""
        if not self._active_frames or self._voiced_ms < self.min_speech_ms:
            self.reset()
            return None
        segment = b"".join(self._active_frames)
        self.reset()
        return segment


def compute_pcm_duration_seconds(pcm_bytes: bytes, sample_rate: int = SAMPLE_RATE_HZ) -> float:
    if not pcm_bytes:
        return 0.0
    return len(pcm_bytes) / float(sample_rate * BYTES_PER_SAMPLE)


def db_from_rms(rms: float) -> float:
    if rms <= 1e-6:
        return -120.0
    return 20.0 * math.log10(rms)
