from __future__ import annotations

import asyncio
import time
import uuid
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable, Literal, Optional

import httpx

from ..credentials import CredentialManager
from ..database import DatabaseManager, redact_secrets, utc_now_iso
from ..models import (
    AssistantState,
    BuddyPreferences,
    CredentialProviderKey,
    LogCategory,
    LogStatus,
    TtsProvider,
)
from ..state_manager import EmergencyStopActiveError, StateManager
from .audio_output import AudioOutputError, AudioOutputManager
from .azure_provider import AzureTTSProvider
from .base import (
    BaseTTSProvider,
    SpeechToneStyle,
    TTSError,
    TTSErrorCategory,
    TTSGenerationResult,
    TTSVoiceInfo,
)
from .elevenlabs_provider import ElevenLabsTTSProvider
from .text_normalizer import chunk_speech_text, infer_speech_tone, normalize_for_tts

TTSStage = Literal["idle", "generating_speech", "speaking", "paused", "stopped", "error"]


@dataclass
class SpeechSession:
    session_id: str
    source: str
    raw_text: str
    normalized_text: str
    chunks: list[str]
    next_chunk_index: int = 0
    provider_used: Optional[str] = None
    voice_id: Optional[str] = None
    tone_style: SpeechToneStyle = SpeechToneStyle.NEUTRAL
    language_hint: Optional[str] = None
    conversation_id: Optional[str] = None
    is_preview: bool = False
    paused: bool = False
    cancelled: bool = False
    started_playback: bool = False
    last_error: Optional[str] = None
    compatibility_warning: Optional[str] = None
    created_at: str = field(default_factory=utc_now_iso)


class SpeechOutputManager:
    """
    Phase 5 Natural AI Voice Output & Speech Orchestration Engine.
    - Converts AI replies, activation responses, and future task announcements to speech
    - Streams/chunks long text at sentence boundaries without duplicates
    - Transitions AssistantState -> SPEAKING strictly after real playback begins
    - Supports Stop, Pause, Resume (without re-speaking finished chunks), Interruption,
      Emergency Stop immediate buffer wipe, explicit fallback (off by default), and
      isolated Settings Voice Preview.
    """

    def __init__(
        self,
        *,
        db: DatabaseManager,
        creds: CredentialManager,
        state_mgr: StateManager,
        audio_output: Optional[AudioOutputManager] = None,
        broadcaster: Optional[Callable[[dict[str, Any]], Awaitable[None]]] = None,
        azure_transport: Optional[httpx.AsyncBaseTransport] = None,
        elevenlabs_transport: Optional[httpx.AsyncBaseTransport] = None,
        browser_client_count_fn: Optional[Callable[[], int]] = None,
        playback_start_timeout_seconds: float = 8.0,
        playback_complete_timeout_seconds: float = 65.0,
    ) -> None:
        self.db = db
        self.creds = creds
        self.state_mgr = state_mgr
        self.audio_output = audio_output or AudioOutputManager()
        self._broadcaster = broadcaster
        self._azure_transport = azure_transport
        self._elevenlabs_transport = elevenlabs_transport
        self._browser_client_count_fn = browser_client_count_fn
        self._playback_start_timeout = playback_start_timeout_seconds
        self._playback_complete_timeout = playback_complete_timeout_seconds

        self._lock = asyncio.Lock()
        self._tts_stage: TTSStage = "idle"
        self._tts_message: str = "Voice output ready."
        self._active_provider: Optional[str] = None
        self._active_voice_id: Optional[str] = None
        self._last_error: Optional[str] = None
        self._last_warning: Optional[str] = None
        self._fallback_notice: Optional[str] = None

        self._active_session: Optional[SpeechSession] = None
        self._active_task: Optional[asyncio.Task[Any]] = None
        self._paused_session: Optional[SpeechSession] = None

        self._preview_session: Optional[SpeechSession] = None
        self._preview_task: Optional[asyncio.Task[Any]] = None

        # Browser playback synchronization events keyed by clip_id
        self._clip_start_events: dict[str, asyncio.Event] = {}
        self._clip_done_events: dict[str, asyncio.Event] = {}
        self._clip_outcomes: dict[str, dict[str, Any]] = {}

        # Duplicate speech deduplication guard
        self._recent_speech_key: str = ""
        self._recent_speech_at: float = 0.0

    def set_broadcaster(self, broadcaster: Callable[[dict[str, Any]], Awaitable[None]]) -> None:
        self._broadcaster = broadcaster

    def set_browser_client_counter(self, fn: Callable[[], int]) -> None:
        self._browser_client_count_fn = fn

    @property
    def is_speaking(self) -> bool:
        return self._tts_stage == "speaking"

    @property
    def is_busy(self) -> bool:
        return self._tts_stage in ("generating_speech", "speaking")

    async def _emit(self, event_type: str, payload: dict[str, Any]) -> None:
        if self._broadcaster is not None:
            await self._broadcaster({"type": event_type, "payload": payload})

    def _browser_clients_count(self) -> int:
        if self._browser_client_count_fn is None:
            return 0
        try:
            return max(0, int(self._browser_client_count_fn()))
        except Exception:
            return 0

    def get_status(self) -> dict[str, Any]:
        prefs, _ = self.db.load_preferences()
        sess = self._active_session or self._paused_session
        return {
            "tts_stage": self._tts_stage,
            "tts_message": self._tts_message,
            "provider": prefs.tts.provider.value,
            "voice_id": (
                prefs.tts.azure.voice
                if prefs.tts.provider == TtsProvider.AZURE
                else prefs.tts.elevenlabs.voice
            ),
            "active_provider": self._active_provider,
            "active_voice_id": self._active_voice_id,
            "output_device_id": prefs.tts.outputDeviceId,
            "output_transport": self.audio_output.active_transport,
            "output_device_label": self.audio_output.active_device_label,
            "is_speaking": self._tts_stage == "speaking",
            "is_paused": self._tts_stage == "paused" and self._paused_session is not None,
            "can_resume": bool(
                self._paused_session is not None
                and self._paused_session.next_chunk_index < len(self._paused_session.chunks)
            ),
            "preview_active": self._preview_session is not None,
            "current_chunk_index": sess.next_chunk_index if sess else 0,
            "total_chunks": len(sess.chunks) if sess else 0,
            "fallback_notice": self._fallback_notice,
            "compatibility_warning": self._last_warning,
            "last_error": self._last_error,
            "updated_at": utc_now_iso(),
        }

    async def _broadcast_tts_state(self) -> None:
        await self._emit("tts_state", self.get_status())

    def build_provider(
        self,
        provider_kind: TtsProvider,
        prefs: BuddyPreferences,
    ) -> BaseTTSProvider:
        if provider_kind == TtsProvider.AZURE:
            api_key = self.creds.get_secret_internal(CredentialProviderKey.AZURE_TTS)
            return AzureTTSProvider(
                api_key=api_key,
                region=prefs.tts.azure.region,
                voice=prefs.tts.azure.voice,
                speaking_rate=prefs.tts.azure.speakingRate,
                pitch_percent=prefs.tts.azure.pitchPercent,
                style_degree=prefs.tts.azure.styleDegree,
                transport=self._azure_transport,
            )

        api_key = self.creds.get_secret_internal(CredentialProviderKey.ELEVENLABS)
        return ElevenLabsTTSProvider(
            api_key=api_key,
            voice=prefs.tts.elevenlabs.voice,
            model=prefs.tts.elevenlabs.model,
            stability=prefs.tts.elevenlabs.stability,
            similarity_boost=prefs.tts.elevenlabs.similarityBoost,
            style=prefs.tts.elevenlabs.style,
            use_speaker_boost=prefs.tts.elevenlabs.useSpeakerBoost,
            speed=prefs.tts.elevenlabs.speed,
            transport=self._elevenlabs_transport,
        )

    async def list_voices(self, provider_name: str) -> list[TTSVoiceInfo]:
        prefs, _ = self.db.load_preferences()
        kind = TtsProvider.AZURE if provider_name in ("azure", "azure_tts") else TtsProvider.ELEVENLABS
        adapter = self.build_provider(kind, prefs)
        return await adapter.list_voices()

    async def handle_voice_output_hook(self, payload: Any) -> None:
        """
        Phase 4 -> Phase 5 bridge listener registered on VoicePipelineManager.
        Speaks activation acknowledgments & AI replies automatically when configured.
        """
        snap = self.state_mgr.get_snapshot()
        if snap.emergency_stopped or snap.state == AssistantState.PAUSED:
            return

        prefs, _ = self.db.load_preferences()
        source = getattr(payload, "source", "ai_response")
        text = str(getattr(payload, "text", "") or "").strip()
        if not text:
            return
        if source in ("ai_response", "activation_response") and not prefs.tts.autoSpeakVoiceReplies:
            return

        # Require an output target OR active audio hardware; fail cleanly without blocking voice loop
        await self.speak_text(
            text=text,
            source=source,
            language_hint=getattr(payload, "language", None),
            conversation_id=getattr(payload, "conversation_id", None),
            wait=False,
        )

    async def announce_task_status(
        self,
        *,
        message: str,
        task_label: Optional[str] = None,
        urgent: bool = False,
    ) -> dict[str, Any]:
        """Clean Phase 6+ hook allowing future task engines to announce progress/completion."""
        text = f"{task_label}: {message}" if task_label else message
        return await self.speak_text(
            text=text,
            source="task_announcement",
            tone_override=SpeechToneStyle.SERIOUS if urgent else SpeechToneStyle.PROFESSIONAL,
            wait=False,
        )

    async def speak_text(
        self,
        *,
        text: str,
        source: str = "manual",
        language_hint: Optional[str] = None,
        conversation_id: Optional[str] = None,
        tone_override: Optional[SpeechToneStyle] = None,
        wait: bool = True,
    ) -> dict[str, Any]:
        self.state_mgr.ensure_operation_permitted("tts_speak")
        raw = (text or "").strip()
        if not raw:
            raise TTSError(
                category=TTSErrorCategory.INVALID_CONFIG,
                user_message="Cannot generate speech for empty text.",
            )

        prefs, _ = self.db.load_preferences()
        tone = tone_override or infer_speech_tone(
            raw,
            source=source,
            configured_tone=(
                prefs.tts.azure.expressiveStyle
                if prefs.tts.provider == TtsProvider.AZURE
                else "auto"
            ),
        )
        normalized = normalize_for_tts(raw, language_hint=language_hint, tone_style=tone)
        chunks = chunk_speech_text(normalized)
        if not chunks:
            raise TTSError(
                category=TTSErrorCategory.INVALID_CONFIG,
                user_message="No speakable words remain after formatting.",
            )

        # Duplicate speech guard within 2 seconds for identical text + source
        dedup_key = f"{source}:{conversation_id or ''}:{normalized}"
        now = time.monotonic()
        if dedup_key == self._recent_speech_key and (now - self._recent_speech_at) < 2.0 and self.is_busy:
            return {"ok": True, "deduplicated": True, **self.get_status()}
        self._recent_speech_key = dedup_key
        self._recent_speech_at = now

        # Interrupt any active speech or preview cleanly so two clips never talk over each other
        await self.stop_all_audio(reason="Interrupted by new response", return_to_standby=False)

        session = SpeechSession(
            session_id=f"tts-{uuid.uuid4().hex[:14]}",
            source=source,
            raw_text=raw,
            normalized_text=normalized,
            chunks=chunks,
            tone_style=tone,
            language_hint=language_hint,
            conversation_id=conversation_id,
            is_preview=False,
        )
        async with self._lock:
            self._paused_session = None
            self._active_session = session
            self._fallback_notice = None
            self._last_error = None
            self._last_warning = None
            self._tts_stage = "generating_speech"
            self._tts_message = "Generating speech..."
            task = asyncio.create_task(self._run_session(session))
            self._active_task = task

        await self._broadcast_tts_state()
        if wait:
            return await task
        return {"ok": True, "queued": True, "session_id": session.session_id, **self.get_status()}

    async def preview_voice(
        self,
        *,
        text: str,
        provider_override: Optional[str] = None,
        voice_override: Optional[str] = None,
        region_override: Optional[str] = None,
        model_override: Optional[str] = None,
        speaking_rate_override: Optional[float] = None,
        pitch_override: Optional[int] = None,
        expressive_style_override: Optional[str] = None,
    ) -> dict[str, Any]:
        """
        Isolated Settings voice preview. Uses selected/draft voice options without
        altering active conversation history, AI Brain state, or standby voice flow.
        """
        self.state_mgr.ensure_operation_permitted("tts_preview")
        raw = (text or "").strip()
        if not raw:
            raise TTSError(
                category=TTSErrorCategory.INVALID_CONFIG,
                user_message="Enter sample text before previewing speech.",
            )

        await self.stop_preview()

        prefs, _ = self.db.load_preferences()
        # Copy preferences so preview overrides never mutate persisted settings
        preview_prefs = prefs.model_copy(deep=True)
        if provider_override in ("azure", "elevenlabs"):
            preview_prefs.tts.provider = TtsProvider(provider_override)
        if preview_prefs.tts.provider == TtsProvider.AZURE:
            if voice_override:
                preview_prefs.tts.azure.voice = voice_override.strip()
            if region_override:
                preview_prefs.tts.azure.region = region_override.strip().lower()
            if speaking_rate_override is not None:
                preview_prefs.tts.azure.speakingRate = speaking_rate_override
            if pitch_override is not None:
                preview_prefs.tts.azure.pitchPercent = pitch_override
            if expressive_style_override:
                preview_prefs.tts.azure.expressiveStyle = expressive_style_override
        else:
            if voice_override:
                preview_prefs.tts.elevenlabs.voice = voice_override.strip()
            if model_override:
                preview_prefs.tts.elevenlabs.model = model_override.strip()

        tone = infer_speech_tone(
            raw,
            source="preview",
            configured_tone=(
                preview_prefs.tts.azure.expressiveStyle
                if preview_prefs.tts.provider == TtsProvider.AZURE
                else "auto"
            ),
        )
        normalized = normalize_for_tts(raw, tone_style=tone)
        chunks = chunk_speech_text(normalized, max_chars=450)[:2]  # Safe concise preview

        session = SpeechSession(
            session_id=f"preview-{uuid.uuid4().hex[:12]}",
            source="settings_preview",
            raw_text=raw,
            normalized_text=normalized,
            chunks=chunks,
            tone_style=tone,
            is_preview=True,
        )
        self._preview_session = session
        task = asyncio.create_task(self._run_session(session, prefs_override=preview_prefs))
        self._preview_task = task
        return await task

    async def stop_preview(self) -> dict[str, Any]:
        task = self._preview_task
        sess = self._preview_session
        if sess:
            sess.cancelled = True
        self.audio_output.request_stop()
        self.audio_output.clear_session_clips(previews_only=True)
        self._cancel_pending_clip_events(previews_only=True)
        if task and not task.done():
            task.cancel()
            try:
                await task
            except (asyncio.CancelledError, Exception):
                pass
        self._preview_session = None
        self._preview_task = None
        await self._emit("tts_stop_playback", {"preview_only": True})
        return {"stopped": True, **self.get_status()}

    async def pause_speech(self, reason: str = "Speech paused.") -> dict[str, Any]:
        self.state_mgr.ensure_operation_permitted("tts_pause")
        sess = self._active_session
        if sess is None or self._tts_stage not in ("generating_speech", "speaking"):
            return self.get_status()

        sess.paused = True
        self.audio_output.request_pause()
        self._cancel_pending_clip_events(session_id=sess.session_id, outcome="paused")
        task = self._active_task
        if task and not task.done():
            task.cancel()
            try:
                await task
            except (asyncio.CancelledError, Exception):
                pass

        self._paused_session = sess
        self._active_session = None
        self._active_task = None
        self._tts_stage = "paused"
        self._tts_message = reason
        await self._emit("tts_pause_playback", {"session_id": sess.session_id})
        await self._broadcast_tts_state()
        return self.get_status()

    async def resume_speech(self) -> dict[str, Any]:
        self.state_mgr.ensure_operation_permitted("tts_resume")
        sess = self._paused_session
        if sess is None or sess.next_chunk_index >= len(sess.chunks):
            return {"resumed": False, **self.get_status()}

        sess.paused = False
        sess.cancelled = False
        self._paused_session = None
        self._active_session = sess
        self._tts_stage = "generating_speech"
        self._tts_message = "Resuming speech..."
        task = asyncio.create_task(self._run_session(sess))
        self._active_task = task
        await self._broadcast_tts_state()
        return {"resumed": True, "session_id": sess.session_id, **self.get_status()}

    async def stop_all_audio(
        self,
        *,
        reason: str = "Speech stopped.",
        return_to_standby: bool = True,
        clear_paused: bool = True,
    ) -> dict[str, Any]:
        if self._active_session:
            self._active_session.cancelled = True
        if self._preview_session:
            self._preview_session.cancelled = True
        if clear_paused:
            self._paused_session = None

        self.audio_output.request_stop()
        self.audio_output.clear_session_clips()
        self._cancel_pending_clip_events(outcome="stopped")

        for t in (self._active_task, self._preview_task):
            if t and not t.done():
                t.cancel()
                try:
                    await t
                except (asyncio.CancelledError, Exception):
                    pass

        self._active_session = None
        self._active_task = None
        self._preview_session = None
        self._preview_task = None

        snap = self.state_mgr.get_snapshot()
        if snap.emergency_stopped:
            self._tts_stage = "stopped"
            self._tts_message = "Emergency Stop active. Voice output halted."
        elif return_to_standby:
            self._tts_stage = "idle"
            self._tts_message = reason
            if snap.state in (AssistantState.SPEAKING, AssistantState.PAUSED) and snap.mic_enabled:
                await self.state_mgr.transition(
                    AssistantState.STANDBY,
                    reason=reason,
                )
            elif snap.state == AssistantState.SPEAKING and not snap.mic_enabled:
                await self.state_mgr.transition(
                    AssistantState.PAUSED,
                    reason=reason,
                )
        else:
            self._tts_stage = "stopped"
            self._tts_message = reason

        await self._emit("tts_stop_playback", {"preview_only": False, "reason": reason})
        await self._broadcast_tts_state()
        return self.get_status()

    async def on_emergency_stop(self) -> None:
        await self.stop_all_audio(
            reason="Emergency Stop activated — audio playback terminated.",
            return_to_standby=False,
            clear_paused=True,
        )

    async def handle_browser_playback_ack(
        self,
        *,
        clip_id: str,
        status: Literal["started", "completed", "error", "stopped"],
        error_detail: Optional[str] = None,
    ) -> dict[str, Any]:
        if status == "started":
            ev = self._clip_start_events.get(clip_id)
            if ev and not ev.is_set():
                ev.set()
            return {"ack": True, "clip_id": clip_id, "status": status}

        self._clip_outcomes[clip_id] = {
            "status": status,
            "error": error_detail,
        }
        start_ev = self._clip_start_events.get(clip_id)
        if start_ev and not start_ev.is_set():
            start_ev.set()
        done_ev = self._clip_done_events.get(clip_id)
        if done_ev and not done_ev.is_set():
            done_ev.set()
        if status in ("completed", "error", "stopped"):
            self.audio_output.remove_clip(clip_id)
        return {"ack": True, "clip_id": clip_id, "status": status}

    def _cancel_pending_clip_events(
        self,
        *,
        session_id: Optional[str] = None,
        previews_only: bool = False,
        outcome: str = "stopped",
    ) -> None:
        for cid in list(self._clip_done_events.keys()):
            rec = self.audio_output.get_clip(cid)
            if previews_only and (rec is None or not rec.is_preview):
                continue
            if session_id is not None and rec is not None and rec.session_id != session_id:
                continue
            self._clip_outcomes.setdefault(cid, {"status": outcome})
            sev = self._clip_start_events.get(cid)
            if sev and not sev.is_set():
                sev.set()
            dev = self._clip_done_events.get(cid)
            if dev and not dev.is_set():
                dev.set()

    async def _synthesize_with_explicit_fallback(
        self,
        *,
        chunk_text: str,
        prefs: BuddyPreferences,
        tone_style: SpeechToneStyle,
        language_hint: Optional[str],
        prefer_wav: bool,
        session: SpeechSession,
    ) -> TTSGenerationResult:
        primary_kind = prefs.tts.provider
        primary_adapter = self.build_provider(primary_kind, prefs)
        try:
            res = await primary_adapter.synthesize(
                text=chunk_text,
                tone_style=tone_style,
                language_hint=language_hint,
                prefer_wav=prefer_wav,
            )
            self._record_usage_success(session, res)
            return res
        except TTSError as primary_err:
            self._record_usage_error(session, primary_kind.value, primary_err)
            # Strict rule: NO silent fallback; only fallback when explicitly enabled by user
            fallback_kind = prefs.tts.fallbackProvider
            if (
                not prefs.tts.autoFallbackEnabled
                or fallback_kind is None
                or fallback_kind == primary_kind
            ):
                raise

            notice = (
                f"Primary TTS ({primary_kind.value}) failed ({primary_err.user_message}); "
                f"using explicitly enabled fallback ({fallback_kind.value})."
            )
            self._fallback_notice = notice
            log_fb = self.db.add_log(
                category=LogCategory.SETTINGS,
                message=notice,
                status=LogStatus.WARNING,
            )
            await self._emit("log_added", log_fb.model_dump(mode="json"))

            fb_adapter = self.build_provider(fallback_kind, prefs)
            try:
                res = await fb_adapter.synthesize(
                    text=chunk_text,
                    tone_style=tone_style,
                    language_hint=language_hint,
                    prefer_wav=prefer_wav,
                )
                self._record_usage_success(session, res)
                return res
            except TTSError as fb_err:
                self._record_usage_error(session, fallback_kind.value, fb_err)
                raise TTSError(
                    category=fb_err.category,
                    user_message=(
                        f"Both primary TTS ({primary_kind.value}) and fallback ({fallback_kind.value}) failed. "
                        f"Fallback error: {fb_err.user_message}"
                    ),
                    technical_detail=f"{primary_err.technical_detail or ''} | {fb_err.technical_detail or ''}",
                ) from fb_err

    def _record_usage_success(self, session: SpeechSession, res: TTSGenerationResult) -> None:
        self.db.record_usage_event(
            request_id=f"{session.session_id}-c{session.next_chunk_index}",
            conversation_id=session.conversation_id,
            provider=res.provider,
            model=res.model,
            operation="tts_preview" if session.is_preview else "tts_synthesis",
            status="success",
            latency_ms=res.latency_ms,
        )

    def _record_usage_error(self, session: SpeechSession, provider: str, err: TTSError) -> None:
        self.db.record_usage_event(
            request_id=f"{session.session_id}-c{session.next_chunk_index}",
            conversation_id=session.conversation_id,
            provider=provider,
            model=None,
            operation="tts_preview" if session.is_preview else "tts_synthesis",
            status="error",
            error_category=err.category.value,
        )

    async def _run_session(
        self,
        session: SpeechSession,
        *,
        prefs_override: Optional[BuddyPreferences] = None,
    ) -> dict[str, Any]:
        prefs = prefs_override or self.db.load_preferences()[0]
        is_preview = session.is_preview
        loop = asyncio.get_running_loop()

        try:
            transport, device_idx, device_label = self.audio_output.resolve_transport(
                prefs.tts.outputDeviceId,
                browser_clients_connected=self._browser_clients_count(),
            )
            if transport == "none":
                raise TTSError(
                    category=TTSErrorCategory.AUDIO_PLAYBACK_FAILED,
                    user_message=(
                        "No speaker hardware or connected browser audio player is available to play speech."
                    ),
                )

            prefer_wav = transport == "portaudio"

            if not is_preview:
                self._tts_stage = "generating_speech"
                self._tts_message = "Generating speech..."
                await self._broadcast_tts_state()

            # Pre-synthesize next chunk pipeline for smooth multi-sentence playback
            prefetched_task: Optional[asyncio.Task[TTSGenerationResult]] = None

            while session.next_chunk_index < len(session.chunks):
                if session.cancelled or session.paused:
                    break
                snap = self.state_mgr.get_snapshot()
                if snap.emergency_stopped:
                    session.cancelled = True
                    break

                idx = session.next_chunk_index
                chunk_text = session.chunks[idx]

                if prefetched_task is not None:
                    gen_res = await prefetched_task
                    prefetched_task = None
                else:
                    gen_res = await self._synthesize_with_explicit_fallback(
                        chunk_text=chunk_text,
                        prefs=prefs,
                        tone_style=session.tone_style,
                        language_hint=session.language_hint,
                        prefer_wav=prefer_wav,
                        session=session,
                    )

                if session.cancelled or session.paused:
                    break

                session.provider_used = gen_res.provider
                session.voice_id = gen_res.voice_id
                if gen_res.compatibility_warning:
                    session.compatibility_warning = gen_res.compatibility_warning
                    self._last_warning = gen_res.compatibility_warning

                if not is_preview:
                    self._active_provider = gen_res.provider
                    self._active_voice_id = gen_res.voice_id

                # Start pre-generating the next sentence concurrently while playing current
                if idx + 1 < len(session.chunks):
                    prefetched_task = asyncio.create_task(
                        self._synthesize_with_explicit_fallback(
                            chunk_text=session.chunks[idx + 1],
                            prefs=prefs,
                            tone_style=session.tone_style,
                            language_hint=session.language_hint,
                            prefer_wav=prefer_wav,
                            session=session,
                        )
                    )

                outcome = await self._play_generated_chunk(
                    session=session,
                    gen_res=gen_res,
                    chunk_index=idx,
                    chunk_text=chunk_text,
                    transport=transport,
                    device_idx=device_idx,
                    loop=loop,
                )

                if outcome == "paused":
                    if prefetched_task and not prefetched_task.done():
                        prefetched_task.cancel()
                    return {"ok": True, "paused": True, "session_id": session.session_id}

                if outcome == "stopped":
                    if prefetched_task and not prefetched_task.done():
                        prefetched_task.cancel()
                    return {"ok": False, "cancelled": True, "session_id": session.session_id}

                # Completed this chunk cleanly; advance cursor so Pause/Resume never repeats it
                session.next_chunk_index = idx + 1

            if is_preview:
                self._preview_session = None
                self._preview_task = None
                return {
                    "ok": True,
                    "preview": True,
                    "provider": session.provider_used or prefs.tts.provider.value,
                    "voice_id": session.voice_id,
                    "device_label": device_label,
                    "compatibility_warning": session.compatibility_warning,
                    "message": "Voice preview completed.",
                }

            # Normal completion for active speech
            self._active_session = None
            self._active_task = None
            post_snap = self.state_mgr.get_snapshot()
            if not session.cancelled and not session.paused and not post_snap.emergency_stopped:
                self._tts_stage = "idle"
                self._tts_message = "Speech completed."
                if post_snap.state == AssistantState.SPEAKING:
                    await self.state_mgr.transition(
                        AssistantState.STANDBY if post_snap.mic_enabled else AssistantState.PAUSED,
                        reason="Tap the mic to start"
                        if post_snap.mic_enabled
                        else "Microphone is off. Listening is disabled.",
                    )
                await self._broadcast_tts_state()

            return {
                "ok": True,
                "session_id": session.session_id,
                "provider": session.provider_used,
                "voice_id": session.voice_id,
                "chunks_spoken": session.next_chunk_index,
                "compatibility_warning": session.compatibility_warning,
                "fallback_notice": self._fallback_notice,
            }

        except asyncio.CancelledError:
            if is_preview:
                self._preview_session = None
                self._preview_task = None
            return {"ok": False, "cancelled": True, "session_id": session.session_id}
        except (TTSError, AudioOutputError) as exc:
            err_msg = exc.user_message if isinstance(exc, TTSError) else exc.message
            err_code = exc.category.value if isinstance(exc, TTSError) else exc.code
            err_detail = exc.technical_detail if isinstance(exc, TTSError) else None

            self._last_error = err_msg
            log_err = self.db.add_log(
                category=LogCategory.SETTINGS,
                message=f"Speech output failed ({err_code}): {err_msg}",
                status=LogStatus.ERROR,
                error_detail=err_detail,
            )
            await self._emit("log_added", log_err.model_dump(mode="json"))

            if is_preview:
                self._preview_session = None
                self._preview_task = None
                return {
                    "ok": False,
                    "preview": True,
                    "error_code": err_code,
                    "error": err_msg,
                }

            self._active_session = None
            self._active_task = None
            self._tts_stage = "error"
            self._tts_message = err_msg
            post_snap = self.state_mgr.get_snapshot()
            if post_snap.state == AssistantState.SPEAKING:
                await self.state_mgr.transition(
                    AssistantState.STANDBY if post_snap.mic_enabled else AssistantState.PAUSED,
                    reason=err_msg,
                )
            await self._emit("tts_error", {"code": err_code, "message": err_msg})
            await self._broadcast_tts_state()
            return {"ok": False, "error_code": err_code, "error": err_msg}
        except Exception as exc:
            safe_err = redact_secrets(str(exc)) or "Unexpected voice output failure."
            self._last_error = safe_err
            if is_preview:
                self._preview_session = None
                self._preview_task = None
                return {"ok": False, "preview": True, "error": safe_err}

            self._active_session = None
            self._active_task = None
            self._tts_stage = "error"
            self._tts_message = safe_err
            post_snap = self.state_mgr.get_snapshot()
            if post_snap.state == AssistantState.SPEAKING:
                await self.state_mgr.transition(
                    AssistantState.STANDBY if post_snap.mic_enabled else AssistantState.PAUSED,
                    reason=safe_err,
                )
            await self._broadcast_tts_state()
            return {"ok": False, "error": safe_err}

    async def _play_generated_chunk(
        self,
        *,
        session: SpeechSession,
        gen_res: TTSGenerationResult,
        chunk_index: int,
        chunk_text: str,
        transport: str,
        device_idx: Optional[int],
        loop: asyncio.AbstractEventLoop,
    ) -> str:
        is_preview = session.is_preview

        if transport == "portaudio":
            if gen_res.audio_format != "wav":
                raise TTSError(
                    category=TTSErrorCategory.AUDIO_PLAYBACK_FAILED,
                    user_message=(
                        "Desktop PortAudio playback requires WAV/PCM output, but the selected "
                        "provider plan returned MP3. Switch output device to Browser Audio Output "
                        "or enable PCM output on ElevenLabs."
                    ),
                )

            def on_stream_started() -> None:
                if loop.is_closed():
                    return
                loop.call_soon_threadsafe(
                    lambda: asyncio.create_task(self._mark_playback_started(session, gen_res))
                )

            outcome = await asyncio.to_thread(
                self.audio_output.play_wav_blocking,
                wav_bytes=gen_res.audio_bytes,
                device_index=device_idx,
                on_started=on_stream_started,
            )
            return outcome

        # Browser Web Audio playback via ephemeral memory store + WS trigger + real ack
        clip = self.audio_output.store_ephemeral_clip(
            session_id=session.session_id,
            chunk_index=chunk_index,
            total_chunks=len(session.chunks),
            audio_bytes=gen_res.audio_bytes,
            mime_type=gen_res.mime_type,
            provider=gen_res.provider,
            voice_id=gen_res.voice_id,
            is_preview=is_preview,
            text_preview=chunk_text,
        )
        start_ev = asyncio.Event()
        done_ev = asyncio.Event()
        self._clip_start_events[clip.clip_id] = start_ev
        self._clip_done_events[clip.clip_id] = done_ev

        try:
            await self._emit(
                "tts_play_clip",
                {
                    "clip_id": clip.clip_id,
                    "session_id": session.session_id,
                    "chunk_index": chunk_index,
                    "total_chunks": len(session.chunks),
                    "mime_type": clip.mime_type,
                    "url": f"/api/tts/audio/{clip.clip_id}",
                    "is_preview": is_preview,
                    "provider": gen_res.provider,
                    "voice_id": gen_res.voice_id,
                    "text_preview": clip.text_preview,
                },
            )

            # Wait strictly for browser playback_started before entering SPEAKING
            try:
                await asyncio.wait_for(start_ev.wait(), timeout=self._playback_start_timeout)
            except asyncio.TimeoutError as exc:
                raise TTSError(
                    category=TTSErrorCategory.AUDIO_PLAYBACK_FAILED,
                    user_message="Browser audio player did not start playback in time (check browser autoplay or audio device).",
                ) from exc

            outcome_early = self._clip_outcomes.get(clip.clip_id)
            if outcome_early:
                st = outcome_early.get("status")
                if st == "error":
                    raise TTSError(
                        category=TTSErrorCategory.AUDIO_PLAYBACK_FAILED,
                        user_message=str(outcome_early.get("error") or "Browser audio playback failed."),
                    )
                if st in ("paused", "stopped"):
                    return st

            await self._mark_playback_started(session, gen_res)

            try:
                await asyncio.wait_for(done_ev.wait(), timeout=self._playback_complete_timeout)
            except asyncio.TimeoutError as exc:
                raise TTSError(
                    category=TTSErrorCategory.TIMEOUT,
                    user_message="Timed out waiting for browser audio playback completion.",
                ) from exc

            final_out = self._clip_outcomes.get(clip.clip_id, {"status": "completed"})
            st = str(final_out.get("status") or "completed")
            if st == "error":
                raise TTSError(
                    category=TTSErrorCategory.AUDIO_PLAYBACK_FAILED,
                    user_message=str(final_out.get("error") or "Browser audio playback failed."),
                )
            if st in ("paused", "stopped"):
                return st
            return "completed"
        finally:
            self._clip_start_events.pop(clip.clip_id, None)
            self._clip_done_events.pop(clip.clip_id, None)
            self._clip_outcomes.pop(clip.clip_id, None)
            self.audio_output.remove_clip(clip.clip_id)

    async def _mark_playback_started(
        self,
        session: SpeechSession,
        gen_res: TTSGenerationResult,
    ) -> None:
        if session.cancelled or session.paused or session.is_preview:
            return
        if not session.started_playback:
            session.started_playback = True
        self._tts_stage = "speaking"
        self._tts_message = f"Speaking ({gen_res.provider} · {gen_res.voice_id})"
        snap = self.state_mgr.get_snapshot()
        if not snap.emergency_stopped and snap.state in (
            AssistantState.STANDBY,
            AssistantState.READY,
            AssistantState.PROCESSING,
            AssistantState.LISTENING,
            AssistantState.PAUSED,
        ):
            try:
                if snap.state == AssistantState.PAUSED:
                    await self.state_mgr.transition(
                        AssistantState.READY,
                        reason="Preparing voice output...",
                    )
                await self.state_mgr.transition(
                    AssistantState.SPEAKING,
                    reason=f"Speaking ({gen_res.voice_id})",
                )
            except Exception:
                pass
        await self._broadcast_tts_state()

    async def shutdown(self) -> None:
        await self.stop_all_audio(
            reason="Backend shutdown",
            return_to_standby=False,
            clear_paused=True,
        )
        self.audio_output.shutdown()
