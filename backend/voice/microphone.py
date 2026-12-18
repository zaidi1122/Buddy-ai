from __future__ import annotations

import queue
import sys
import threading
import time
from dataclasses import dataclass
from typing import Any, Callable, Optional

from .vad import FRAME_SAMPLES, SAMPLE_RATE_HZ


@dataclass(frozen=True)
class MicrophoneDeviceInfo:
    id: str
    name: str
    is_default: bool
    channels: int
    sample_rate: int
    transport: str  # "portaudio" | "browser"
    available: bool = True


class MicrophoneError(RuntimeError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


class MicrophoneManager:
    """
    Manages Windows/desktop PortAudio microphone enumeration and exclusive streaming
    plus safe handling for headless environments where the browser client captures audio.
    """

    def __init__(
        self,
        *,
        on_pcm_frame: Optional[Callable[[bytes], None]] = None,
        on_error: Optional[Callable[[str, str], None]] = None,
        sounddevice_module: Optional[Any] = None,
    ) -> None:
        self._on_pcm_frame = on_pcm_frame
        self._on_error = on_error
        self._injected_sd = sounddevice_module

        self._lock = threading.RLock()
        self._sd: Optional[Any] = None
        self._sd_error: Optional[str] = None
        self._stream: Optional[Any] = None
        self._worker: Optional[threading.Thread] = None
        self._stop_event = threading.Event()
        self._audio_q: queue.Queue[bytes] = queue.Queue(maxsize=250)

        self._active_device_id: str = "default"
        self._active_transport: str = "none"  # "portaudio" | "browser" | "none"
        self._active_device_label: str = "Unassigned"
        self._capture_running: bool = False
        self._last_error: Optional[str] = None

    def set_callbacks(
        self,
        *,
        on_pcm_frame: Callable[[bytes], None],
        on_error: Callable[[str, str], None],
    ) -> None:
        self._on_pcm_frame = on_pcm_frame
        self._on_error = on_error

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
    def host_audio_available(self) -> bool:
        return self._load_sounddevice() is not None

    @property
    def capture_running(self) -> bool:
        return self._capture_running

    @property
    def active_device_id(self) -> str:
        return self._active_device_id

    @property
    def active_transport(self) -> str:
        return self._active_transport

    @property
    def active_device_label(self) -> str:
        return self._active_device_label

    @property
    def last_error(self) -> Optional[str]:
        return self._last_error

    def list_devices(self) -> dict[str, Any]:
        devices: list[MicrophoneDeviceInfo] = []
        sd = self._load_sounddevice()
        host_inputs = 0
        default_input_idx: Optional[int] = None

        if sd is not None:
            try:
                raw_default = getattr(sd.default, "device", (None, None))
                if isinstance(raw_default, (list, tuple)) and len(raw_default) >= 1:
                    if isinstance(raw_default[0], int) and raw_default[0] >= 0:
                        default_input_idx = raw_default[0]
                elif isinstance(raw_default, int) and raw_default >= 0:
                    default_input_idx = raw_default

                raw_devices = sd.query_devices()
                for idx, dev in enumerate(raw_devices):
                    max_in = int(dev.get("max_input_channels", 0) or 0)
                    if max_in <= 0:
                        continue
                    host_inputs += 1
                    is_def = idx == default_input_idx or (default_input_idx is None and host_inputs == 1)
                    devices.append(
                        MicrophoneDeviceInfo(
                            id=f"hw:{idx}",
                            name=str(dev.get("name") or f"Microphone #{idx}"),
                            is_default=is_def,
                            channels=max_in,
                            sample_rate=int(dev.get("default_samplerate") or SAMPLE_RATE_HZ),
                            transport="portaudio",
                            available=True,
                        )
                    )
            except Exception as exc:
                self._sd_error = str(exc)

        # Always include Browser Web Audio option so desktop-or-browser preview captures real mic audio
        devices.append(
            MicrophoneDeviceInfo(
                id="browser",
                name="Browser / Web Audio Microphone",
                is_default=(host_inputs == 0),
                channels=1,
                sample_rate=SAMPLE_RATE_HZ,
                transport="browser",
                available=True,
            )
        )

        return {
            "platform": sys.platform,
            "host_audio_available": sd is not None,
            "host_audio_error": self._sd_error,
            "has_hardware_input": host_inputs > 0,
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

    def _resolve_target(self, requested_id: str) -> tuple[str, Optional[int], str]:
        """Return (transport, portaudio_index_or_none, label)."""
        catalog = self.list_devices()
        dev_list = catalog["devices"]
        hw_devices = [d for d in dev_list if d["transport"] == "portaudio"]

        cleaned = (requested_id or "default").strip()
        if cleaned == "browser":
            return "browser", None, "Browser / Web Audio Microphone"

        if cleaned == "default":
            if hw_devices:
                default_hw = next((d for d in hw_devices if d["is_default"]), hw_devices[0])
                idx = int(default_hw["id"].split(":", 1)[1])
                return "portaudio", idx, str(default_hw["name"])
            if self._sd is not None and not hw_devices:
                # PortAudio present on Windows desktop, zero mics plugged in
                return "browser", None, "Browser Microphone (No OS mic detected)"
            return "browser", None, "Browser / Web Audio Microphone"

        matched = next((d for d in dev_list if d["id"] == cleaned), None)
        if matched is None:
            raise MicrophoneError(
                "microphone_not_found",
                f"Selected microphone '{cleaned}' is no longer connected.",
            )
        if matched["transport"] == "browser":
            return "browser", None, str(matched["name"])

        idx = int(matched["id"].split(":", 1)[1])
        return "portaudio", idx, str(matched["name"])

    def _classify_portaudio_error(self, exc: Exception) -> MicrophoneError:
        msg = str(exc)
        low = msg.lower()
        if "permission" in low or "denied" in low or "access" in low:
            return MicrophoneError(
                "microphone_permission_denied",
                "Microphone permission denied by the operating system.",
            )
        if "busy" in low or "in use" in low or "unavailable" in low:
            return MicrophoneError(
                "microphone_busy",
                "Selected microphone is currently busy or used exclusively by another application.",
            )
        if "no device" in low or "not found" in low or "invalid device" in low:
            return MicrophoneError(
                "microphone_not_found",
                "No usable microphone input device was found.",
            )
        return MicrophoneError("audio_capture_failure", f"Microphone capture error: {msg}")

    def start_capture(self, device_id: str = "default") -> dict[str, Any]:
        with self._lock:
            # Prevent duplicate hardware streams
            self.stop_capture()
            self._last_error = None

            transport, hw_index, label = self._resolve_target(device_id)
            if transport == "browser":
                self._active_device_id = device_id or "browser"
                self._active_transport = "browser"
                self._active_device_label = label
                self._capture_running = True
                return {
                    "running": True,
                    "transport": "browser",
                    "device_id": self._active_device_id,
                    "device_label": label,
                }

            sd = self._load_sounddevice()
            if sd is None:
                raise MicrophoneError(
                    "host_audio_unavailable",
                    self._sd_error or "Host audio library is unavailable.",
                )

            self._stop_event.clear()
            while not self._audio_q.empty():
                try:
                    self._audio_q.get_nowait()
                except queue.Empty:
                    break

            def audio_callback(indata: Any, _frames: int, _time_info: Any, status: Any) -> None:
                if status:
                    status_str = str(status)
                    if "overflow" not in status_str.lower() and self._on_error is not None:
                        self._last_error = f"Audio input status error: {status_str}"
                try:
                    raw = bytes(indata) if isinstance(indata, (bytes, bytearray, memoryview)) else indata.tobytes()
                    if not self._stop_event.is_set():
                        try:
                            self._audio_q.put_nowait(raw)
                        except queue.Full:
                            # Drop oldest frame cleanly to stay real-time
                            try:
                                self._audio_q.get_nowait()
                                self._audio_q.put_nowait(raw)
                            except queue.Empty:
                                pass
                except Exception as exc:
                    self._last_error = str(exc)

            try:
                stream = sd.RawInputStream(
                    samplerate=SAMPLE_RATE_HZ,
                    blocksize=FRAME_SAMPLES,
                    device=hw_index,
                    channels=1,
                    dtype="int16",
                    callback=audio_callback,
                )
                stream.start()
            except Exception as exc:
                err = self._classify_portaudio_error(exc)
                self._last_error = err.message
                self._capture_running = False
                self._active_transport = "none"
                raise err from exc

            self._stream = stream
            self._active_device_id = device_id
            self._active_transport = "portaudio"
            self._active_device_label = label
            self._capture_running = True

            self._worker = threading.Thread(
                target=self._drain_worker,
                name="BuddyMicDrainWorker",
                daemon=True,
            )
            self._worker.start()

            return {
                "running": True,
                "transport": "portaudio",
                "device_id": self._active_device_id,
                "device_label": label,
            }

    def _drain_worker(self) -> None:
        while not self._stop_event.is_set():
            try:
                stream = self._stream
                if stream is not None and hasattr(stream, "active") and not stream.active:
                    if not self._stop_event.is_set():
                        self._last_error = "Microphone stream stopped unexpectedly (device disconnected)."
                        if self._on_error is not None:
                            self._on_error("device_disconnected", self._last_error)
                        break
            except Exception as exc:
                self._last_error = f"Microphone disconnected or failed: {exc}"
                if self._on_error is not None:
                    self._on_error("device_disconnected", self._last_error)
                break

            try:
                pcm_chunk = self._audio_q.get(timeout=0.15)
            except queue.Empty:
                continue

            if self._stop_event.is_set():
                break

            if self._on_pcm_frame is not None:
                try:
                    self._on_pcm_frame(pcm_chunk)
                except Exception as exc:
                    self._last_error = str(exc)

    def stop_capture(self) -> None:
        with self._lock:
            self._stop_event.set()
            stream = self._stream
            self._stream = None
            worker = self._worker
            self._worker = None

            if stream is not None:
                try:
                    stream.stop()
                except Exception:
                    pass
                try:
                    stream.close()
                except Exception:
                    pass

            if worker is not None and worker.is_alive() and worker is not threading.current_thread():
                worker.join(timeout=1.0)

            while not self._audio_q.empty():
                try:
                    self._audio_q.get_nowait()
                except queue.Empty:
                    break

            self._capture_running = False
            self._active_transport = "none"

    def restart_capture(self, device_id: Optional[str] = None) -> dict[str, Any]:
        target = device_id or self._active_device_id or "default"
        time.sleep(0.1)
        return self.start_capture(target)
