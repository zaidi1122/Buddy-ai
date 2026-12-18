from __future__ import annotations

import asyncio
import time
import uuid
from dataclasses import asdict, dataclass
from typing import Any, Awaitable, Callable, Literal, Optional

import httpx

from ..ai.request_manager import AIRequestManager, DuplicateRequestError
from ..credentials import CredentialManager
from ..database import DatabaseManager, utc_now_iso
from ..models import AssistantState, BuddyPreferences, CredentialProviderKey, LogCategory, LogStatus
from ..state_manager import EmergencyStopActiveError, StateManager
from .commands import VoiceCommandAction, VoiceCommandMatch, normalize_voice_text, parse_voice_command
from .groq_stt import GroqSTTError, GroqSTTProvider
from .microphone import MicrophoneError, MicrophoneManager
from .vad import SpeechSegmenter
from .wake_word import WakeWordDetection, WakeWordDetector

VoiceStage = Literal[
    "mic_off",
    "mic_on",
    "standby",
    "wake_word_detected",
    "listening",
    "transcribing",
    "processing",
    "speaking",
    "paused",
    "stopped",
    "audio_error",
]


@dataclass
class SpeechOutputHookPayload:
    """Compatibility payload forwarded to Phase 5 Voice Output (Azure / ElevenLabs)."""

    event_id: str
    text: str
    source: Literal["activation_response", "ai_response", "voice_feedback"]
    language: Optional[str] = None
    conversation_id: Optional[str] = None
    tts_pending: bool = True
    created_at: str = ""


class VoicePipelineManager:
    """
    Real-time voice orchestration engine connecting:
      Microphone / WebSocket PCM audio -> Adaptive VAD -> Local Vosk Wake Word ->
      Groq Whisper Large V3 STT -> Priority Voice Command Engine -> Existing Gemini AI Brain ->
      Phase 5 Speech Output Compatibility Hook.
    """

    def __init__(
        self,
        *,
        db: DatabaseManager,
        creds: CredentialManager,
        state_mgr: StateManager,
        ai_mgr: AIRequestManager,
        automation_mgr: Optional[Any] = None,
        broadcaster: Optional[Callable[[dict[str, Any]], Awaitable[None]]] = None,
        mic_manager: Optional[MicrophoneManager] = None,
        wake_detector: Optional[WakeWordDetector] = None,
        groq_transport: Optional[httpx.AsyncBaseTransport] = None,
    ) -> None:
        self.db = db
        self.creds = creds
        self.state_mgr = state_mgr
        self.ai_mgr = ai_mgr
        self.automation_mgr = automation_mgr
        self._broadcaster = broadcaster
        self._groq_transport = groq_transport

        self.mic_mgr = mic_manager or MicrophoneManager()
        self.wake_detector = wake_detector or WakeWordDetector()
        self.segmenter = SpeechSegmenter()

        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._lock = asyncio.Lock()
        self._pcm_queue: asyncio.Queue[bytes] = asyncio.Queue(maxsize=320)
        self._processor_task: Optional[asyncio.Task[Any]] = None
        self._transcribe_task: Optional[asyncio.Task[Any]] = None
        self._speech_output_listeners: list[Callable[[SpeechOutputHookPayload], Awaitable[None]]] = []

        self._voice_stage: VoiceStage = "standby"
        self._voice_message: str = "Standby. Say 'Hey Buddy' or tap the mic."
        self._last_wake_phrase: Optional[str] = None
        self._last_activation_response: Optional[str] = None
        self._last_transcript: Optional[str] = None
        self._last_detected_language: Optional[str] = None
        self._last_command: Optional[str] = None
        self._last_error: Optional[str] = None
        self._last_audio_rms: float = 0.0
        self._browser_clients_connected: int = 0

        self._active_conversation_id: Optional[str] = None
        self._last_utterance_norm: str = ""
        self._last_utterance_at: float = 0.0
        self._suppress_until: float = 0.0
        self._last_speech_output_hook: Optional[SpeechOutputHookPayload] = None
        self._speech_stop_cb: Optional[Callable[[str, bool], Awaitable[None]]] = None
        self._speech_pause_cb: Optional[Callable[[str], Awaitable[None]]] = None
        self._speech_resume_cb: Optional[Callable[[], Awaitable[None]]] = None
        self._is_tts_speaking_fn: Optional[Callable[[], bool]] = None

    def set_broadcaster(self, broadcaster: Callable[[dict[str, Any]], Awaitable[None]]) -> None:
        self._broadcaster = broadcaster

    def set_automation_manager(self, automation_mgr: Any) -> None:
        self.automation_mgr = automation_mgr

    def bind_speech_controls(
        self,
        *,
        on_stop: Callable[[str, bool], Awaitable[None]],
        on_pause: Callable[[str], Awaitable[None]],
        on_resume: Callable[[], Awaitable[None]],
        is_speaking_fn: Callable[[], bool],
    ) -> None:
        self._speech_stop_cb = on_stop
        self._speech_pause_cb = on_pause
        self._speech_resume_cb = on_resume
        self._is_tts_speaking_fn = is_speaking_fn

    def register_speech_output_listener(
        self, callback: Callable[[SpeechOutputHookPayload], Awaitable[None]]
    ) -> None:
        """Phase 5 compatibility: allow Azure / ElevenLabs output engine to subscribe to responses."""
        if callback not in self._speech_output_listeners:
            self._speech_output_listeners.append(callback)

    async def _emit(self, event_type: str, payload: dict[str, Any]) -> None:
        if self._broadcaster is not None:
            await self._broadcaster({"type": event_type, "payload": payload})

    async def _dispatch_speech_output_hook(
        self,
        *,
        text: str,
        source: Literal["activation_response", "ai_response", "voice_feedback"],
        language: Optional[str] = None,
        conversation_id: Optional[str] = None,
    ) -> SpeechOutputHookPayload:
        payload = SpeechOutputHookPayload(
            event_id=str(uuid.uuid4()),
            text=text,
            source=source,
            language=language,
            conversation_id=conversation_id,
            tts_pending=True,
            created_at=utc_now_iso(),
        )
        self._last_speech_output_hook = payload
        await self._emit("voice_speech_output_ready", asdict(payload))
        for listener in list(self._speech_output_listeners):
            try:
                await listener(payload)
            except Exception:
                pass
        return payload

    def get_status(self) -> dict[str, Any]:
        snap = self.state_mgr.get_snapshot()
        return {
            "voice_stage": self._voice_stage,
            "voice_message": self._voice_message,
            "assistant_state": snap.state.value,
            "mic_enabled": snap.mic_enabled,
            "emergency_stopped": snap.emergency_stopped,
            "capture_active": self._is_capture_active(snap.mic_enabled, snap.emergency_stopped),
            "transport": self.mic_mgr.active_transport,
            "device_id": self.mic_mgr.active_device_id,
            "device_label": self.mic_mgr.active_device_label,
            "browser_clients_connected": self._browser_clients_connected,
            "wake_word_available": self.wake_detector.available,
            "wake_word_error": self.wake_detector.init_error,
            "last_wake_phrase": self._last_wake_phrase,
            "last_activation_response": self._last_activation_response,
            "last_transcript": self._last_transcript,
            "last_detected_language": self._last_detected_language,
            "last_command": self._last_command,
            "last_error": self._last_error,
            "audio_rms": round(self._last_audio_rms, 4),
            "active_conversation_id": self._active_conversation_id,
            "phase5_output_hook": asdict(self._last_speech_output_hook)
            if self._last_speech_output_hook
            else None,
            "updated_at": utc_now_iso(),
        }

    def _is_capture_active(self, mic_enabled: bool, emergency_stopped: bool) -> bool:
        if not mic_enabled or emergency_stopped:
            return False
        if self.mic_mgr.active_transport == "portaudio":
            return self.mic_mgr.capture_running
        if self.mic_mgr.active_transport == "browser":
            return self._browser_clients_connected > 0 and self._voice_stage != "mic_off"
        return False

    async def _broadcast_voice_state(self) -> None:
        await self._emit("voice_state", self.get_status())

    async def initialize(self, prefs: Optional[BuddyPreferences] = None) -> None:
        self._loop = asyncio.get_running_loop()
        loaded_prefs = prefs or self.db.load_preferences()[0]
        self._apply_preferences_to_components(loaded_prefs)

        # Connect thread-safe PCM & device-error hooks
        def on_pcm_thread(pcm_bytes: bytes) -> None:
            loop = self._loop
            if loop is None or loop.is_closed():
                return
            loop.call_soon_threadsafe(self._enqueue_pcm_nowait, pcm_bytes)

        def on_mic_error_thread(code: str, msg: str) -> None:
            loop = self._loop
            if loop is None or loop.is_closed():
                return
            loop.call_soon_threadsafe(
                lambda: asyncio.create_task(self._handle_audio_error(code, msg))
            )

        self.mic_mgr.set_callbacks(on_pcm_frame=on_pcm_thread, on_error=on_mic_error_thread)

        # Initialize lightweight local wake-word engine lazily without blocking startup if failed
        ok, err = await asyncio.to_thread(self.wake_detector.initialize)
        if not ok and err:
            self.db.add_log(
                category=LogCategory.MICROPHONE,
                message="Local wake-word detector unavailable at startup",
                status=LogStatus.WARNING,
                error_detail=err,
            )

        if self._processor_task is None or self._processor_task.done():
            self._processor_task = asyncio.create_task(self._pcm_consumer_loop())

        await self.sync_with_runtime_state(loaded_prefs)

    def _apply_preferences_to_components(self, prefs: BuddyPreferences) -> None:
        self.segmenter.update_timing(
            silence_duration_ms=prefs.voice.silenceDurationMs,
            listening_timeout_seconds=prefs.voice.listeningTimeoutSeconds,
        )
        self.wake_detector.set_sensitivity(prefs.voice.wakeSensitivity)

    async def on_preferences_updated(self, prefs: BuddyPreferences) -> None:
        prev_device = self.mic_mgr.active_device_id
        self._apply_preferences_to_components(prefs)
        snap = self.state_mgr.get_snapshot()
        if snap.mic_enabled and not snap.emergency_stopped:
            if prefs.voice.selectedDeviceId != prev_device:
                await self._start_mic_hardware(prefs)
            await self.sync_with_runtime_state(prefs)

    async def _start_mic_hardware(self, prefs: BuddyPreferences) -> None:
        try:
            res = self.mic_mgr.start_capture(prefs.voice.selectedDeviceId)
            self._last_error = None
            await self._emit(
                "voice_mic_power",
                {
                    "enabled": True,
                    "transport": res["transport"],
                    "device_id": res["device_id"],
                    "noise_suppression": prefs.voice.noiseSuppression,
                    "auto_gain_control": prefs.voice.autoGainControl,
                },
            )
        except MicrophoneError as exc:
            await self._handle_audio_error(exc.code, exc.message)

    async def sync_with_runtime_state(
        self,
        prefs: Optional[BuddyPreferences] = None,
        *,
        force_standby: bool = False,
    ) -> None:
        active_prefs = prefs or self.db.load_preferences()[0]
        snap = self.state_mgr.get_snapshot()

        if snap.emergency_stopped or snap.state == AssistantState.EMERGENCY_STOPPED:
            self.mic_mgr.stop_capture()
            self._clear_audio_buffers()
            self._voice_stage = "stopped"
            self._voice_message = "Emergency Stop active. Audio input disabled."
            await self._emit("voice_mic_power", {"enabled": False, "reason": "emergency_stop"})
            await self._broadcast_voice_state()
            return

        if not snap.mic_enabled:
            self.mic_mgr.stop_capture()
            self._clear_audio_buffers()
            self._voice_stage = "mic_off"
            self._voice_message = "Microphone OFF. Listening and wake word disabled."
            await self._emit("voice_mic_power", {"enabled": False, "reason": "mic_off"})
            await self._broadcast_voice_state()
            return

        if not self.mic_mgr.capture_running:
            await self._start_mic_hardware(active_prefs)
            if self._voice_stage == "audio_error":
                return

        if snap.state == AssistantState.PAUSED:
            self._voice_stage = "paused"
            self._voice_message = "Paused. Say 'Buddy Resume' or tap the mic."
        elif snap.state == AssistantState.LISTENING:
            self._voice_stage = "listening"
            self._voice_message = "Listening... speak clearly."
        elif snap.state == AssistantState.PROCESSING:
            self._voice_stage = "processing"
            self._voice_message = "Processing with AI Brain..."
        elif snap.state == AssistantState.SPEAKING:
            self._voice_stage = "speaking"
            self._voice_message = "Speaking response..."
        elif self._voice_stage == "stopped" and not force_standby:
            # Stay cleanly in Stopped state until user wakes via 'Hey Buddy' or taps mic
            pass
        else:
            if active_prefs.voice.wakeWordEnabled and active_prefs.voice.standbyListeningEnabled:
                self._voice_stage = "standby"
                self._voice_message = (
                    "Standby · Say 'Hey Buddy' or 'Hello Buddy'"
                    if self.wake_detector.available
                    else "Standby · Tap the mic to speak (wake model unavailable)"
                )
            else:
                self._voice_stage = "mic_on"
                self._voice_message = "Microphone ON · Tap the mic to speak"

        await self._broadcast_voice_state()

    def _clear_audio_buffers(self) -> None:
        self.segmenter.reset()
        self.wake_detector.reset_stream()
        while not self._pcm_queue.empty():
            try:
                self._pcm_queue.get_nowait()
            except asyncio.QueueEmpty:
                break

    def _enqueue_pcm_nowait(self, pcm_bytes: bytes) -> None:
        if not pcm_bytes:
            return
        if self._pcm_queue.full():
            try:
                self._pcm_queue.get_nowait()
            except asyncio.QueueEmpty:
                pass
        try:
            self._pcm_queue.put_nowait(pcm_bytes)
        except asyncio.QueueFull:
            pass

    def register_browser_client(self, delta: int) -> None:
        self._browser_clients_connected = max(0, self._browser_clients_connected + delta)

    async def ingest_browser_pcm(self, pcm_bytes: bytes) -> None:
        snap = self.state_mgr.get_snapshot()
        if not snap.mic_enabled or snap.emergency_stopped:
            return
        if self.mic_mgr.active_transport == "portaudio" and self.mic_mgr.capture_running:
            return
        self._enqueue_pcm_nowait(pcm_bytes)

    async def _handle_audio_error(self, code: str, message: str) -> None:
        self._last_error = message
        self._voice_stage = "audio_error"
        self._voice_message = message
        self.mic_mgr.stop_capture()
        self._clear_audio_buffers()
        entry = self.db.add_log(
            category=LogCategory.MICROPHONE,
            message=f"Audio error ({code}): {message}",
            status=LogStatus.ERROR,
            error_detail=message,
        )
        await self._emit("log_added", entry.model_dump(mode="json"))
        await self._broadcast_voice_state()

    async def set_mic_enabled(self, enabled: bool) -> dict[str, Any]:
        if not enabled and self._transcribe_task and not self._transcribe_task.done():
            self._transcribe_task.cancel()
        snapshot = await self.state_mgr.set_mic_enabled(enabled)
        if not enabled:
            self.mic_mgr.stop_capture()
            self._clear_audio_buffers()
        else:
            self._last_error = None
        await self.sync_with_runtime_state(force_standby=enabled)
        return snapshot.model_dump(mode="json")

    async def start_listening(
        self,
        *,
        conversation_id: Optional[str] = None,
        wake_phrase: Optional[str] = None,
        allow_from_transcribing: bool = False,
    ) -> dict[str, Any]:
        self.state_mgr.ensure_operation_permitted("voice_start_listening")
        snap = self.state_mgr.get_snapshot()
        if not snap.mic_enabled:
            raise MicrophoneError("microphone_off", "Turn Microphone ON before listening.")

        if conversation_id:
            self._active_conversation_id = conversation_id

        prefs, _ = self.db.load_preferences()
        self._apply_preferences_to_components(prefs)

        if not self.mic_mgr.capture_running:
            await self._start_mic_hardware(prefs)
            if self._voice_stage == "audio_error":
                raise MicrophoneError("audio_capture_failure", self._last_error or "Microphone failed.")

        # Prevent duplicate listening overlap while actively transcribing/processing
        if self._voice_stage == "processing" or (
            self._voice_stage == "transcribing" and not allow_from_transcribing
        ):
            return self.get_status()

        async with self._lock:
            self._clear_audio_buffers()
            self._last_error = None

            if wake_phrase:
                self._last_wake_phrase = wake_phrase
                ack = (prefs.voice.activationResponse or "Yes, I'm listening.").strip()
                self._last_activation_response = ack
                self._voice_stage = "wake_word_detected"
                self._voice_message = f"Wake word '{wake_phrase}' detected — {ack}"
                log_w = self.db.add_log(
                    category=LogCategory.MICROPHONE,
                    message=f"Wake phrase detected: '{wake_phrase}' -> '{ack}'",
                    status=LogStatus.INFO,
                )
                await self._emit("log_added", log_w.model_dump(mode="json"))
                await self._emit(
                    "voice_wake_detected",
                    {
                        "phrase": wake_phrase,
                        "activation_response": ack,
                        "timestamp": utc_now_iso(),
                    },
                )
                await self._dispatch_speech_output_hook(
                    text=ack,
                    source="activation_response",
                    language=prefs.general.defaultVoiceLanguage,
                    conversation_id=self._active_conversation_id,
                )
                await self._broadcast_voice_state()
                # Short guard against picking up trailing echoes of the wake word
                self._suppress_until = time.monotonic() + 0.35

            self._voice_stage = "listening"
            self._voice_message = "Listening... speak now."
            await self.state_mgr.transition(
                AssistantState.LISTENING,
                reason="Listening for voice request...",
            )
            await self._broadcast_voice_state()
        return self.get_status()

    async def stop_voice_activity(self, *, return_to_standby: bool = False, reason: str = "Stopped by user.") -> dict[str, Any]:
        """
        Stop active speech capture, cancel any ongoing transcription/AI task,
        wipe temporary audio buffers, and transition cleanly to Stopped or Standby.
        """
        self.state_mgr.ensure_operation_permitted("voice_stop")
        if self._speech_stop_cb is not None:
            await self._speech_stop_cb(reason, return_to_standby)
        if self._transcribe_task and not self._transcribe_task.done():
            self._transcribe_task.cancel()
        await self.ai_mgr.cancel_all(reason=reason)
        self._clear_audio_buffers()
        self._suppress_until = time.monotonic() + 0.8

        snap = self.state_mgr.get_snapshot()
        prefs, _ = self.db.load_preferences()
        if not snap.mic_enabled:
            self._voice_stage = "mic_off"
            self._voice_message = "Microphone OFF."
            await self._broadcast_voice_state()
            return self.get_status()

        if return_to_standby:
            self._voice_stage = "standby" if prefs.voice.wakeWordEnabled else "mic_on"
            self._voice_message = (
                "Standby. Say 'Hey Buddy' or 'Hello Buddy'."
                if prefs.voice.wakeWordEnabled
                else "Microphone ON · Tap the mic to speak"
            )
            await self.state_mgr.transition(AssistantState.STANDBY, reason=self._voice_message)
        else:
            self._voice_stage = "stopped"
            self._voice_message = reason
            await self.state_mgr.transition(AssistantState.STANDBY, reason=reason)
        await self._broadcast_voice_state()
        return self.get_status()

    async def pause_session(self, reason: str = "Assistant paused by voice command.") -> dict[str, Any]:
        """
        Suspend conversational execution safely while preserving active conversation context
        and keeping local resume command listening active when Mic is ON.
        """
        self.state_mgr.ensure_operation_permitted("voice_pause")
        if self._speech_pause_cb is not None:
            await self._speech_pause_cb(reason)
        if self._transcribe_task and not self._transcribe_task.done():
            self._transcribe_task.cancel()
        await self.ai_mgr.cancel_all(reason=reason)
        self._clear_audio_buffers()
        self._suppress_until = time.monotonic() + 0.8

        await self.state_mgr.transition(AssistantState.PAUSED, reason=reason)
        self._voice_stage = "paused"
        self._voice_message = "Paused. Say 'Buddy Resume' or 'Buddy Dobara Shuru Karo' to continue."
        await self._broadcast_voice_state()
        return self.get_status()

    async def resume_session(self, reason: str = "Session resumed.") -> dict[str, Any]:
        self.state_mgr.ensure_operation_permitted("voice_resume")
        snap = self.state_mgr.get_snapshot()
        if not snap.mic_enabled:
            raise MicrophoneError("microphone_off", "Turn Microphone ON before resuming voice session.")

        self._clear_audio_buffers()
        self._suppress_until = time.monotonic() + 0.6
        prefs, _ = self.db.load_preferences()
        target_msg = (
            "Resumed. Standby — say 'Hey Buddy' or speak now."
            if prefs.voice.wakeWordEnabled and prefs.voice.standbyListeningEnabled
            else "Resumed. Tap the mic to speak."
        )
        await self.state_mgr.transition(AssistantState.STANDBY, reason=target_msg)
        self._voice_stage = (
            "standby" if (prefs.voice.wakeWordEnabled and prefs.voice.standbyListeningEnabled) else "mic_on"
        )
        self._voice_message = reason
        await self._broadcast_voice_state()
        if self._speech_resume_cb is not None:
            await self._speech_resume_cb()
        return self.get_status()

    async def on_emergency_stop(self) -> None:
        if self._transcribe_task and not self._transcribe_task.done():
            self._transcribe_task.cancel()
        self.mic_mgr.stop_capture()
        self._clear_audio_buffers()
        self._voice_stage = "stopped"
        self._voice_message = "Emergency Stop active. Audio input halted."
        await self._emit("voice_mic_power", {"enabled": False, "reason": "emergency_stop"})
        await self._broadcast_voice_state()

    async def finalize_and_transcribe_current(self) -> dict[str, Any]:
        """Finish current active listening segment immediately (user clicked mic while listening)."""
        segment = self.segmenter.force_finalize()
        if segment is None:
            return await self.stop_voice_activity(return_to_standby=True, reason="Listening ended.")
        return await self._process_speech_segment(segment)

    async def _pcm_consumer_loop(self) -> None:
        while True:
            try:
                pcm_bytes = await self._pcm_queue.get()
                now = time.monotonic()
                if now < self._suppress_until:
                    continue

                snap = self.state_mgr.get_snapshot()
                if not snap.mic_enabled or snap.emergency_stopped:
                    continue

                if self._voice_stage in ("standby", "stopped", "paused", "processing", "speaking"):
                    prefs, _ = self.db.load_preferences()
                    if not prefs.voice.wakeWordEnabled:
                        continue
                    if self._voice_stage == "standby" and not prefs.voice.standbyListeningEnabled:
                        continue

                    rms, vad_speech = self.segmenter.check_standby_speech(pcm_bytes)
                    self._last_audio_rms = rms
                    detection = self.wake_detector.process_audio(pcm_bytes, vad_active=vad_speech)
                    if detection is not None:
                        tts_active = bool(self._is_tts_speaking_fn and self._is_tts_speaking_fn())
                        if (self._voice_stage == "processing" or tts_active) and detection.kind == "wake":
                            continue
                        await self._handle_local_detection(detection)
                elif self._voice_stage == "listening":
                    res = self.segmenter.push_listening_audio(pcm_bytes)
                    self._last_audio_rms = res.rms
                    if res.timed_out:
                        self._voice_message = "Listening timed out. Back in Standby."
                        await self.stop_voice_activity(
                            return_to_standby=True,
                            reason="Listening timed out (no speech detected).",
                        )
                    elif res.segment_completed is not None:
                        segment = res.segment_completed
                        if self._transcribe_task is None or self._transcribe_task.done():
                            self._transcribe_task = asyncio.create_task(
                                self._process_speech_segment(segment)
                            )
            except asyncio.CancelledError:
                break
            except Exception as exc:
                self._last_error = str(exc)

    async def _handle_local_detection(self, det: WakeWordDetection) -> None:
        snap = self.state_mgr.get_snapshot()
        if snap.emergency_stopped or not snap.mic_enabled:
            return

        if det.kind == "command":
            match = parse_voice_command(det.phrase, is_paused=(snap.state == AssistantState.PAUSED))
            if match.action in (
                VoiceCommandAction.STOP,
                VoiceCommandAction.PAUSE,
                VoiceCommandAction.RESUME,
                VoiceCommandAction.STANDBY,
            ):
                await self._execute_command_match(match, source="local_wake_grammar")
            return

        if det.kind == "wake" and snap.state != AssistantState.PAUSED and self._voice_stage != "listening":
            try:
                await self.start_listening(wake_phrase=det.phrase)
            except Exception:
                pass

    async def process_uploaded_audio(
        self,
        *,
        audio_bytes: bytes,
        filename: str,
        content_type: str,
        conversation_id: Optional[str] = None,
    ) -> dict[str, Any]:
        """Transcribe and process a single uploaded audio clip (WAV/WebM/MP3/OGG/etc.)."""
        self.state_mgr.ensure_operation_permitted("voice_transcribe_upload")
        if conversation_id:
            self._active_conversation_id = conversation_id
        return await self._transcribe_and_handle(
            audio_bytes=audio_bytes,
            filename=filename,
            content_type=content_type,
            is_pcm16=False,
        )

    async def _process_speech_segment(self, pcm_bytes: bytes) -> dict[str, Any]:
        return await self._transcribe_and_handle(
            audio_bytes=pcm_bytes,
            filename="buddy_utterance.wav",
            content_type="audio/wav",
            is_pcm16=True,
        )

    async def _transcribe_and_handle(
        self,
        *,
        audio_bytes: bytes,
        filename: str,
        content_type: str,
        is_pcm16: bool,
    ) -> dict[str, Any]:
        snap = self.state_mgr.get_snapshot()
        if snap.emergency_stopped:
            return {"ok": False, "error": "Emergency Stop is active."}

        prefs, _ = self.db.load_preferences()
        groq_key = self.creds.get_secret_internal(CredentialProviderKey.GROQ)
        stt = GroqSTTProvider(
            api_key=groq_key,
            model=prefs.stt.whisperModel,
            timeout_seconds=min(45, max(10, prefs.aiBrain.requestTimeoutSeconds)),
            transport=self._groq_transport,
        )

        self._voice_stage = "transcribing"
        self._voice_message = f"Transcribing with Groq ({prefs.stt.whisperModel})..."
        await self._broadcast_voice_state()

        try:
            if is_pcm16:
                tr = await stt.transcribe_pcm16(
                    audio_bytes,
                    language_mode=prefs.voice.languageMode,
                )
            else:
                tr = await stt.transcribe_audio_file(
                    audio_bytes=audio_bytes,
                    filename=filename,
                    content_type=content_type,
                    language_mode=prefs.voice.languageMode,
                )
        except asyncio.CancelledError:
            self._clear_audio_buffers()
            return {"ok": False, "cancelled": True}
        except GroqSTTError as exc:
            self._last_error = exc.user_message
            self.db.record_usage_event(
                request_id=f"stt-groq-{uuid.uuid4().hex[:12]}",
                conversation_id=self._active_conversation_id,
                provider="groq",
                model=prefs.stt.whisperModel,
                operation="stt_transcription",
                status="error",
                error_category=exc.code,
            )
            log_err = self.db.add_log(
                category=LogCategory.MICROPHONE,
                message=f"Speech transcription failed ({exc.code}): {exc.user_message}",
                status=LogStatus.WARNING if exc.code == "empty_transcription" else LogStatus.ERROR,
                error_detail=exc.technical_detail,
            )
            await self._emit("log_added", log_err.model_dump(mode="json"))
            await self._emit(
                "voice_error",
                {"code": exc.code, "message": exc.user_message, "timestamp": utc_now_iso()},
            )

            # Empty speech returns cleanly to standby; real configuration/network errors surface honestly
            if exc.code in ("empty_transcription", "empty_audio"):
                await self.stop_voice_activity(
                    return_to_standby=True,
                    reason=exc.user_message,
                )
            else:
                self._voice_stage = "audio_error"
                self._voice_message = exc.user_message
                await self.state_mgr.transition(AssistantState.STANDBY, reason=exc.user_message)
                await self._broadcast_voice_state()
            return {"ok": False, "error_code": exc.code, "error": exc.user_message}

        self.db.record_usage_event(
            request_id=f"stt-groq-{uuid.uuid4().hex[:12]}",
            conversation_id=self._active_conversation_id,
            provider="groq",
            model=tr.model,
            operation="stt_transcription",
            status="success",
            latency_ms=tr.latency_ms,
        )
        return await self.handle_transcribed_text(
            text=tr.text,
            detected_language=tr.detected_language,
            stt_latency_ms=tr.latency_ms,
            stt_model=tr.model,
        )

    async def handle_transcribed_text(
        self,
        *,
        text: str,
        detected_language: Optional[str] = None,
        stt_latency_ms: int = 0,
        stt_model: str = "whisper-large-v3",
    ) -> dict[str, Any]:
        """
        Evaluate recognized speech with priority control commands before routing
        conversational queries to the existing Gemini / Custom AI Brain.
        """
        snap = self.state_mgr.get_snapshot()
        if snap.emergency_stopped:
            return {"ok": False, "error": "Emergency Stop is active."}

        cleaned = (text or "").strip()
        norm = normalize_voice_text(cleaned)
        if not norm:
            return {"ok": False, "error_code": "empty_transcription", "error": "Empty speech."}

        # Prevent duplicate execution of the exact same utterance back-to-back
        now = time.monotonic()
        if norm == self._last_utterance_norm and (now - self._last_utterance_at) < 2.5:
            return {"ok": False, "error_code": "duplicate_utterance", "error": "Duplicate speech ignored."}
        self._last_utterance_norm = norm
        self._last_utterance_at = now

        self._last_transcript = cleaned
        self._last_detected_language = detected_language
        await self._emit(
            "voice_transcript",
            {
                "text": cleaned,
                "language": detected_language,
                "model": stt_model,
                "latency_ms": stt_latency_ms,
                "timestamp": utc_now_iso(),
            },
        )

        is_paused = snap.state == AssistantState.PAUSED
        match = parse_voice_command(cleaned, is_paused=is_paused)

        if match.action in (
            VoiceCommandAction.STOP,
            VoiceCommandAction.PAUSE,
            VoiceCommandAction.RESUME,
            VoiceCommandAction.STANDBY,
            VoiceCommandAction.ACTIVATE,
        ):
            return await self._execute_command_match(match, source="groq_whisper")

        if is_paused:
            self._voice_stage = "paused"
            self._voice_message = "Paused — say 'Buddy Resume' before asking questions."
            await self._broadcast_voice_state()
            return {"ok": False, "paused": True, "transcript": cleaned}

        query_text = match.cleaned_query or cleaned
        conv_id = self._active_conversation_id
        if not conv_id:
            prefs, _ = self.db.load_preferences()
            prov_key = "gemini" if prefs.aiBrain.provider.value == "google_gemini" else "custom_api"
            created = self.db.create_conversation(title="Voice Conversation", provider=prov_key)
            conv_id = created.id
            self._active_conversation_id = conv_id
            await self._emit(
                "voice_conversation_started",
                {"conversation_id": conv_id, "title": created.title},
            )

        self._voice_stage = "processing"
        self._voice_message = f"Thinking about: \"{query_text[:64]}\""
        await self._broadcast_voice_state()

        if self.automation_mgr is not None:
            try:
                auto_res = await self.automation_mgr.try_handle_voice_or_chat_command(
                    query_text,
                    source="voice",
                )
            except EmergencyStopActiveError as exc:
                await self.on_emergency_stop()
                return {"ok": False, "error_code": "emergency_stop_active", "error": str(exc)}
            if auto_res is not None:
                reply_text = str(auto_res.get("reply_text") or "").strip()
                if reply_text:
                    self.db.add_conversation_message(
                        conversation_id=conv_id,
                        role="user",
                        content=query_text,
                        provider="voice",
                        status="completed",
                    )
                    self.db.add_conversation_message(
                        conversation_id=conv_id,
                        role="assistant",
                        content=reply_text,
                        provider="automation",
                        status="completed" if auto_res.get("ok") else "error",
                    )
                    await self._dispatch_speech_output_hook(
                        text=reply_text,
                        source="ai_response",
                        language=detected_language,
                        conversation_id=conv_id,
                    )
                post_snap = self.state_mgr.get_snapshot()
                if (
                    post_snap.state not in (AssistantState.PAUSED, AssistantState.EMERGENCY_STOPPED)
                    and self._voice_stage != "stopped"
                ):
                    await self.sync_with_runtime_state(force_standby=True)
                return {
                    "ok": bool(auto_res.get("ok")),
                    "action": "automation",
                    "transcript": cleaned,
                    "query": query_text,
                    "detected_language": detected_language,
                    "conversation_id": conv_id,
                    "automation_task": auto_res.get("task"),
                    "reply_text": reply_text,
                }

        try:
            ai_res = await self.ai_mgr.execute_chat_turn(
                conversation_id=conv_id,
                user_message=query_text,
                request_id=f"voice-{uuid.uuid4().hex[:12]}",
                stream=True,
            )
        except DuplicateRequestError as exc:
            self._last_error = str(exc)
            await self.sync_with_runtime_state()
            return {"ok": False, "error_code": "duplicate_request", "error": str(exc)}
        except EmergencyStopActiveError as exc:
            await self.on_emergency_stop()
            return {"ok": False, "error_code": "emergency_stop_active", "error": str(exc)}

        if ai_res.get("ok") and ai_res.get("assistant_message"):
            reply_text = str(ai_res["assistant_message"].get("content") or "")
            if reply_text:
                await self._dispatch_speech_output_hook(
                    text=reply_text,
                    source="ai_response",
                    language=detected_language,
                    conversation_id=conv_id,
                )

        # Ensure voice pipeline doesn't overwrite a Pause/Stop issued mid-generation
        post_snap = self.state_mgr.get_snapshot()
        if (
            post_snap.state not in (AssistantState.PAUSED, AssistantState.EMERGENCY_STOPPED)
            and self._voice_stage != "stopped"
            and not ai_res.get("cancelled")
        ):
            await self.sync_with_runtime_state(force_standby=True)

        return {
            "ok": bool(ai_res.get("ok")),
            "action": "conversation",
            "transcript": cleaned,
            "query": query_text,
            "detected_language": detected_language,
            "conversation_id": conv_id,
            "ai_result": ai_res,
        }

    async def _execute_command_match(self, match: VoiceCommandMatch, *, source: str) -> dict[str, Any]:
        self._last_command = f"{match.action.value}: {match.matched_phrase or match.raw_text}"
        log_cmd = self.db.add_log(
            category=LogCategory.MICROPHONE,
            message=f"Voice command [{match.action.value}] ({source}): {match.matched_phrase or match.raw_text}",
            status=LogStatus.INFO,
        )
        await self._emit("log_added", log_cmd.model_dump(mode="json"))
        await self._emit(
            "voice_command_executed",
            {
                "action": match.action.value,
                "matched_phrase": match.matched_phrase,
                "source": source,
                "timestamp": utc_now_iso(),
            },
        )

        if match.action == VoiceCommandAction.STOP:
            status = await self.stop_voice_activity(return_to_standby=False, reason="Stopped by voice command.")
            return {"ok": True, "action": "stop", "voice_status": status}

        if match.action == VoiceCommandAction.PAUSE:
            status = await self.pause_session("Paused by voice command.")
            return {"ok": True, "action": "pause", "voice_status": status}

        if match.action == VoiceCommandAction.RESUME:
            status = await self.resume_session("Session resumed by voice command.")
            return {"ok": True, "action": "resume", "voice_status": status}

        if match.action == VoiceCommandAction.STANDBY:
            status = await self.stop_voice_activity(
                return_to_standby=True,
                reason="Returned to Standby by voice command.",
            )
            return {"ok": True, "action": "standby", "voice_status": status}

        if match.action == VoiceCommandAction.ACTIVATE:
            status = await self.start_listening(
                wake_phrase=match.matched_phrase or "Hey Buddy",
                allow_from_transcribing=(source == "groq_whisper"),
            )
            return {"ok": True, "action": "activate", "voice_status": status}

        return {"ok": False, "action": match.action.value}

    async def shutdown(self) -> None:
        if self._transcribe_task and not self._transcribe_task.done():
            self._transcribe_task.cancel()
        if self._processor_task and not self._processor_task.done():
            self._processor_task.cancel()
        self.mic_mgr.stop_capture()
        self._clear_audio_buffers()
