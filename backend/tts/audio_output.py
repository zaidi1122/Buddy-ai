from __future__ import annotations

import io
import sys
import threading
import time
import uuid
import wave
from dataclasses import dataclass, field
from typing import Any, Callable, Optional

import numpy as np


class AudioOutputError(RuntimeError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass
class AudioClipRecord:
    clip_id: str
    session_id: str
    chunk_index: int
    total_chunks: int
    audio_bytes: bytes
    mime_type: str
    provider: str
    voice_id: str
    is_preview: bool
    text_preview: str
    created_at_mono: float = field(default_factory=time.monotonic)


@dataclass(frozen=True)
class OutputDeviceInfo:
    id: str
    name: str
    is_default: bool
    channels: int
    sample_rate: int
    transport: str  # "portaudio" | "browser"
    available: bool = True


def decode_wav_to_pcm_array(wav_bytes: bytes) -> tuple[np.ndarray, int, int]:
    """Decode standard RIFF WAV bytes into float32 numpy array (frames, channels)."""
    try:
        with wave.open(io.BytesIO(wav_bytes), "rb") as wf:
            channels = wf.getnchannels()
            sampwidth = wf.getsampwidth()
            sample_rate = wf.getframerate()
            n_frames = wf.getnframes()
            raw = wf.readframes(n_frames)
    except Exception as exc:
        raise AudioOutputError(
            "invalid_audio_data",
            f"Unable to decode WAV audio output: {exc}",
        ) from exc

    if not raw:
        raise AudioOutputError("empty_audio", "Decoded audio stream contains zero frames.")

    if sampwidth == 2:
        samples = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
    elif sampwidth == 1:
        samples = (np.frombuffer(raw, dtype=np.uint8).astype(np.float32) - 128.0) / 128.0
    elif sampwidth == 4:
        samples = np.frombuffer(raw, dtype=np.int32).astype(np.float32) / 2147483648.0
    else:
        raise AudioOutputError(
            "unsupported_sample_width",
            f"Unsupported WAV sample width ({sampwidth * 8}-bit).",
        )

    if channels > 1:
        samples = samples.reshape(-1, channels)
    else:
        samples = samples.reshape(-1, 1)

    return samples, sample_rate, channels


class AudioOutputManager:
    """
    Manages desktop PortAudio speaker output (via sounddevice) AND ephemeral
    in-memory audio clip delivery for browser Web Audio playback.
    Guarantees single-stream playback, immediate cancellation, cursor-accurate
    pause/resume, and automatic memory buffer cleanup.
    """

    EPHEMERAL_TTL_SECONDS = 120.0

    def __init__(
        self,
        *,
        sounddevice_module: Optional[Any] = None,
    ) -> None:
        self._injected_sd = sounddevice_module
        self._sd: Optional[Any] = None
        self._sd_error: Optional[str] = None
        self._lock = threading.RLock()

        # Desktop PortAudio playback state
        self._stop_flag = threading.Event()
        self._pause_flag = threading.Event()
        self._playing = False
        self._active_stream: Optional[Any] = None
        self._selected_device_id: str = "default"
        self._active_transport: str = "none"
        self._active_device_label: str = "Unassigned"

        # Ephemeral in-memory browser clip store (cleared on stop/TTL/shutdown)
        self._clips: dict[str, AudioClipRecord] = {}

    def _load_sounddevice(self) -> Optional[Any]:
        if self._injected_sd is not None:
            self._sd = self._injected_sd
            self._sd_error = None
            return self._sd
        if self._sd is not None:
            return self._sd
        try:
            import sounddevice as sd  # type: ignore

            self._sd = sd
            self._sd_error = None
            return sd
        except (ImportError, OSError) as exc:
            self._sd = None
            self._sd_error = str(exc)
            return None

    @property
    def host_output_available(self) -> bool:
        return self._load_sounddevice() is not None

    @property
    def is_playing(self) -> bool:
        return self._playing

    @property
    def active_transport(self) -> str:
        return self._active_transport

    @property
    def active_device_label(self) -> str:
        return self._active_device_label

    def list_output_devices(self) -> dict[str, Any]:
        devices: list[OutputDeviceInfo] = []
        sd = self._load_sounddevice()
        host_outputs = 0
        default_out_idx: Optional[int] = None

        if sd is not None:
            try:
                raw_devs = sd.query_devices()
                default_pair = getattr(getattr(sd, "default", None), "device", (None, None))
                if isinstance(default_pair, (list, tuple)) and len(default_pair) >= 2:
                    default_out_idx = default_pair[1]
                elif isinstance(default_pair, int):
                    default_out_idx = default_pair

                for idx, dev in enumerate(raw_devs):
                    max_out = int(dev.get("max_output_channels", 0) or 0)
                    if max_out <= 0:
                        continue
                    host_outputs += 1
                    devices.append(
                        OutputDeviceInfo(
                            id=f"portaudio:{idx}",
                            name=str(dev.get("name", f"Speaker {idx}")),
                            is_default=(idx == default_out_idx),
                            channels=max_out,
                            sample_rate=int(dev.get("default_samplerate") or 24000),
                            transport="portaudio",
                            available=True,
                        )
                    )
            except Exception as exc:
                self._sd_error = str(exc)

        if devices:
            default_dev = next((d for d in devices if d.is_default), devices[0])
            devices.insert(
                0,
                OutputDeviceInfo(
                    id="default",
                    name=f"System Default ({default_dev.name})",
                    is_default=True,
                    channels=default_dev.channels,
                    sample_rate=default_dev.sample_rate,
                    transport="portaudio",
                    available=True,
                ),
            )

        # Always include browser audio output option for web dashboard & headless hosts
        devices.append(
            OutputDeviceInfo(
                id="browser",
                name="Browser Audio Output (Web Audio)",
                is_default=(host_outputs == 0),
                channels=2,
                sample_rate=44100,
                transport="browser",
                available=True,
            )
        )

        return {
            "platform": sys.platform,
            "host_output_available": host_outputs > 0,
            "host_output_error": self._sd_error,
            "has_hardware_output": host_outputs > 0,
            "devices": [
                {
                    "id": d.id,
                    "name": d.name,
                    "is_default": d.is_default,
                    "channels": d.channels,
                    "sample_rate": d.sample_rate,
                    "transport": d.transport,
                    "available": d.available,
                }
                for d in devices
            ],
        }

    def resolve_transport(self, selected_device_id: str, *, browser_clients_connected: int = 0) -> tuple[str, Optional[int], str]:
        """
        Determine whether to play on desktop PortAudio or deliver audio to browser.
        Returns (transport: "portaudio"|"browser"|"none", device_index, device_label).
        """
        sel = (selected_device_id or "default").strip()
        if sel == "browser":
            self._active_transport = "browser"
            self._active_device_label = "Browser Audio Output (Web Audio)"
            return "browser", None, self._active_device_label

        dev_info = self.list_output_devices()
        portaudio_devs = [d for d in dev_info["devices"] if d["transport"] == "portaudio" and d["id"] != "default"]

        if portaudio_devs and sel != "browser":
            if sel == "default":
                chosen = next((d for d in portaudio_devs if d["is_default"]), portaudio_devs[0])
                idx = int(chosen["id"].split(":", 1)[1])
                self._active_transport = "portaudio"
                self._active_device_label = chosen["name"]
                return "portaudio", idx, chosen["name"]
            if sel.startswith("portaudio:"):
                matched = next((d for d in portaudio_devs if d["id"] == sel), None)
                if matched:
                    idx = int(sel.split(":", 1)[1])
                    self._active_transport = "portaudio"
                    self._active_device_label = matched["name"]
                    return "portaudio", idx, matched["name"]
                raise AudioOutputError(
                    "output_device_unavailable",
                    f"Selected output speaker '{sel}' is no longer connected.",
                )

        if browser_clients_connected > 0:
            self._active_transport = "browser"
            self._active_device_label = "Browser Audio Output (Web Audio)"
            return "browser", None, self._active_device_label

        self._active_transport = "none"
        self._active_device_label = "No audio output device"
        return "none", None, self._active_device_label

    def play_wav_blocking(
        self,
        *,
        wav_bytes: bytes,
        device_index: Optional[int],
        on_started: Optional[Callable[[], None]] = None,
    ) -> str:
        """
        Play WAV audio synchronously in chunks via sounddevice OutputStream so
        stop/pause take effect almost immediately and hardware resources always release.
        Returns "completed" | "stopped" | "paused".
        """
        sd = self._load_sounddevice()
        if sd is None:
            raise AudioOutputError(
                "host_output_unavailable",
                f"PortAudio speaker output unavailable: {self._sd_error or 'driver missing'}.",
            )

        samples, sample_rate, channels = decode_wav_to_pcm_array(wav_bytes)
        total_frames = len(samples)
        block_frames = max(512, int(sample_rate * 0.04))  # 40ms chunks for fast stop/pause

        with self._lock:
            self._stop_flag.clear()
            self._pause_flag.clear()
            self._playing = True

        started_notified = False
        stream = None
        cursor = 0
        try:
            stream = sd.OutputStream(
                samplerate=sample_rate,
                channels=channels,
                dtype="float32",
                device=device_index,
                blocksize=block_frames,
            )
            with self._lock:
                self._active_stream = stream
            stream.start()
            if on_started is not None:
                started_notified = True
                on_started()

            while cursor < total_frames:
                if self._stop_flag.is_set():
                    return "stopped"
                if self._pause_flag.is_set():
                    return "paused"
                end = min(total_frames, cursor + block_frames)
                chunk = np.ascontiguousarray(samples[cursor:end], dtype=np.float32)
                stream.write(chunk)
                cursor = end

            return "completed"
        except AudioOutputError:
            raise
        except Exception as exc:
            raise AudioOutputError(
                "audio_playback_failed",
                f"Speaker audio output failed: {exc}",
            ) from exc
        finally:
            if not started_notified and self._stop_flag.is_set():
                pass
            with self._lock:
                self._playing = False
                self._active_stream = None
            if stream is not None:
                try:
                    stream.stop()
                except Exception:
                    pass
                try:
                    stream.close()
                except Exception:
                    pass

    def request_stop(self) -> None:
        with self._lock:
            self._stop_flag.set()
            self._pause_flag.clear()
            stream = self._active_stream
        if stream is not None:
            try:
                stream.abort()
            except Exception:
                pass

    def request_pause(self) -> None:
        with self._lock:
            self._pause_flag.set()

    def store_ephemeral_clip(
        self,
        *,
        session_id: str,
        chunk_index: int,
        total_chunks: int,
        audio_bytes: bytes,
        mime_type: str,
        provider: str,
        voice_id: str,
        is_preview: bool,
        text_preview: str,
    ) -> AudioClipRecord:
        self.prune_expired_clips()
        clip_id = f"clip-{uuid.uuid4().hex[:16]}"
        rec = AudioClipRecord(
            clip_id=clip_id,
            session_id=session_id,
            chunk_index=chunk_index,
            total_chunks=total_chunks,
            audio_bytes=audio_bytes,
            mime_type=mime_type,
            provider=provider,
            voice_id=voice_id,
            is_preview=is_preview,
            text_preview=text_preview[:120],
        )
        with self._lock:
            self._clips[clip_id] = rec
        return rec

    def get_clip(self, clip_id: str) -> Optional[AudioClipRecord]:
        self.prune_expired_clips()
        with self._lock:
            return self._clips.get(clip_id)

    def remove_clip(self, clip_id: str) -> None:
        with self._lock:
            self._clips.pop(clip_id, None)

    def clear_session_clips(self, session_id: Optional[str] = None, *, previews_only: Optional[bool] = None) -> int:
        with self._lock:
            to_delete = []
            for cid, rec in self._clips.items():
                if session_id is not None and rec.session_id != session_id:
                    continue
                if previews_only is not None and rec.is_preview != previews_only:
                    continue
                to_delete.append(cid)
            for cid in to_delete:
                self._clips.pop(cid, None)
            return len(to_delete)

    def prune_expired_clips(self) -> int:
        now = time.monotonic()
        with self._lock:
            expired = [
                cid
                for cid, rec in self._clips.items()
                if (now - rec.created_at_mono) > self.EPHEMERAL_TTL_SECONDS
            ]
            for cid in expired:
                self._clips.pop(cid, None)
            return len(expired)

    def shutdown(self) -> None:
        self.request_stop()
        with self._lock:
            self._clips.clear()
