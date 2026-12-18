from __future__ import annotations

import asyncio
import json
import uuid
from contextlib import asynccontextmanager
from typing import Any, Callable, Optional

from fastapi import FastAPI, File, Form, HTTPException, Query, Request, UploadFile, WebSocket, WebSocketDisconnect
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, Response, StreamingResponse
from pydantic import BaseModel, Field

from .ai.base import AIProviderError
from .ai.request_manager import AIRequestManager, DuplicateRequestError
from .ai.security import validate_custom_endpoint_url, validate_custom_header_name
from .automation import (
    AutomationManager,
    BrowserAutomationService,
    FileManagerService,
    ScreenCaptureError,
    ScreenVisionService,
    SystemEnvironmentService,
    WindowsControlService,
)
from .config import BackendConfig, normalize_origin
from .credentials import CredentialManager, CredentialStorageError
from .database import DatabaseError, DatabaseManager, redact_secrets, utc_now_iso
from .models import (
    ActivityLogEntry,
    AutomationCancelRequest,
    AutomationConfirmationDecisionRequest,
    AutomationPlanExecuteRequest,
    AutomationToolExecuteRequest,
    BuddyPreferences,
    ChatCancelRequest,
    ChatRetryRequest,
    ChatSendRequest,
    ConversationDetail,
    ConversationSummary,
    CreateConversationRequest,
    CredentialProviderKey,
    CredentialSaveRequest,
    CredentialStatus,
    CustomAuthType,
    EmergencyRearmRequest,
    EmergencyStopRequest,
    HealthResponse,
    LogCategory,
    LogCreateRequest,
    LogStatus,
    MicToggleRequest,
    PreferencesPatchRequest,
    ScreenAnalyzeRequest,
    StateSnapshot,
    StateTransitionRequest,
    TtsPlaybackAckRequest,
    TtsPreviewRequest,
    TtsSpeakRequest,
    TtsStopRequest,
    UsageSummaryResponse,
    VoiceListenStartRequest,
    VoiceStopRequest,
)
from .providers import evaluate_provider_readiness, test_provider_connection
from .state_manager import (
    EmergencyStopActiveError,
    InvalidStateTransitionError,
    StateManager,
)
from .tts.audio_output import AudioOutputError, AudioOutputManager
from .tts.base import TTSError
from .tts.manager import SpeechOutputManager
from .voice.manager import VoicePipelineManager
from .voice.microphone import MicrophoneError, MicrophoneManager
from .voice.wake_word import WakeWordDetector


class ConnectionHub:
    """Manages active WebSocket clients for real-time backend state synchronization."""

    def __init__(self) -> None:
        self._connections: set[WebSocket] = set()
        self._lock = asyncio.Lock()

    async def connect(self, ws: WebSocket) -> None:
        await ws.accept()
        async with self._lock:
            self._connections.add(ws)

    async def disconnect(self, ws: WebSocket) -> None:
        async with self._lock:
            self._connections.discard(ws)

    @property
    def count(self) -> int:
        return len(self._connections)

    async def broadcast(self, event: dict[str, Any]) -> None:
        payload = json.dumps(event, separators=(",", ":"))
        async with self._lock:
            targets = list(self._connections)

        stale: list[WebSocket] = []
        for ws in targets:
            try:
                await ws.send_text(payload)
            except Exception:
                stale.append(ws)

        if stale:
            async with self._lock:
                for ws in stale:
                    self._connections.discard(ws)


class PreviewInputRequest(BaseModel):
    text: str = Field(..., min_length=1, max_length=2000)


class SettingsResetRequest(BaseModel):
    section: Optional[str] = Field(default=None)


def create_app(
    config: Optional[BackendConfig] = None,
    *,
    keyring_backend: Optional[Any] = None,
    gemini_client_factory: Optional[Callable[[str, int], Any]] = None,
    custom_transport: Optional[Any] = None,
    groq_transport: Optional[Any] = None,
    azure_transport: Optional[Any] = None,
    elevenlabs_transport: Optional[Any] = None,
    mic_manager: Optional[MicrophoneManager] = None,
    wake_detector: Optional[WakeWordDetector] = None,
    tts_audio_output: Optional[AudioOutputManager] = None,
    playback_start_timeout_seconds: float = 8.0,
    playback_complete_timeout_seconds: float = 65.0,
    automation_mgr: Optional[AutomationManager] = None,
    platform_override: Optional[str] = None,
    capture_backend: Optional[Any] = None,
    browser_driver: Optional[Any] = None,
    window_backend: Optional[Any] = None,
    uia_backend: Optional[Any] = None,
    input_backend: Optional[Any] = None,
    app_backend: Optional[Any] = None,
    system_backend: Optional[Any] = None,
    file_opener: Optional[Any] = None,
    app_discovery_override: Optional[Any] = None,
) -> FastAPI:
    cfg = config or BackendConfig()
    db = DatabaseManager(cfg.db_path)
    creds = CredentialManager(
        db=db,
        service_name=cfg.keyring_service,
        vault_path=cfg.vault_path,
        key_path=cfg.vault_key_path,
        allow_vault_fallback=cfg.allow_vault_fallback,
        keyring_backend=keyring_backend,
    )
    hub = ConnectionHub()
    state_mgr = StateManager(db=db, broadcaster=hub.broadcast)
    ai_mgr = AIRequestManager(
        db=db,
        creds=creds,
        state_mgr=state_mgr,
        broadcaster=hub.broadcast,
        gemini_client_factory=gemini_client_factory,
        custom_transport=custom_transport,
    )
    tts_mgr = SpeechOutputManager(
        db=db,
        creds=creds,
        state_mgr=state_mgr,
        audio_output=tts_audio_output,
        broadcaster=hub.broadcast,
        azure_transport=azure_transport,
        elevenlabs_transport=elevenlabs_transport,
        browser_client_count_fn=lambda: hub.count,
        playback_start_timeout_seconds=playback_start_timeout_seconds,
        playback_complete_timeout_seconds=playback_complete_timeout_seconds,
    )
    if automation_mgr is None:
        env_svc = SystemEnvironmentService(
            platform_override=platform_override,
            window_backend=window_backend,
            app_discovery_override=app_discovery_override,
        )
        vision_svc = ScreenVisionService(
            db=db,
            creds=creds,
            env_service=env_svc,
            capture_backend=capture_backend,
            gemini_client_factory=gemini_client_factory,
        )
        file_svc = FileManagerService(
            extra_protected_dirs=[db.db_path.parent],
            opener_fn=file_opener,
        )
        win_ctrl = WindowsControlService(
            env_service=env_svc,
            uia_backend=uia_backend,
            input_backend=input_backend,
            app_backend=app_backend,
            system_backend=system_backend,
        )
        browser_svc = BrowserAutomationService(driver=browser_driver)
        automation_mgr = AutomationManager(
            db=db,
            creds=creds,
            state_mgr=state_mgr,
            broadcaster=hub.broadcast,
            env_service=env_svc,
            vision_service=vision_svc,
            file_service=file_svc,
            windows_control=win_ctrl,
            browser_service=browser_svc,
            gemini_client_factory=gemini_client_factory,
        )
    else:
        automation_mgr.set_broadcaster(hub.broadcast)

    voice_mgr = VoicePipelineManager(
        db=db,
        creds=creds,
        state_mgr=state_mgr,
        ai_mgr=ai_mgr,
        automation_mgr=automation_mgr,
        broadcaster=hub.broadcast,
        mic_manager=mic_manager,
        wake_detector=wake_detector,
        groq_transport=groq_transport,
    )
    voice_mgr.register_speech_output_listener(tts_mgr.handle_voice_output_hook)

    async def _voice_stop_tts(reason: str, return_to_standby: bool) -> None:
        await tts_mgr.stop_all_audio(reason=reason, return_to_standby=return_to_standby)

    async def _voice_pause_tts(reason: str) -> None:
        await tts_mgr.pause_speech(reason=reason)

    async def _voice_resume_tts() -> None:
        await tts_mgr.resume_speech()

    voice_mgr.bind_speech_controls(
        on_stop=_voice_stop_tts,
        on_pause=_voice_pause_tts,
        on_resume=_voice_resume_tts,
        is_speaking_fn=lambda: tts_mgr.is_speaking,
    )

    startup_warnings: list[str] = []

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        startup_warnings.clear()
        try:
            db.initialize()
            prefs, warnings = db.load_preferences()
            startup_warnings.extend(warnings)
            for warning in warnings:
                db.add_log(
                    category=LogCategory.DATABASE,
                    message=warning,
                    status=LogStatus.WARNING,
                )
            await state_mgr.initialize(prefs)
            await voice_mgr.initialize(prefs)
            cred_health = creds.check_health()
            if not cred_health.available:
                startup_warnings.append(
                    f"Credential storage unavailable: {cred_health.error or 'unknown error'}"
                )
                db.add_log(
                    category=LogCategory.CREDENTIALS,
                    message="Credential storage check reported unavailable backend during startup",
                    status=LogStatus.ERROR,
                    error_detail=cred_health.error,
                )
            db.add_log(
                category=LogCategory.SYSTEM,
                message=f"Buddy AI Python backend started (Phase 6 OS Control & Screen Vision · {cred_health.backend})",
                status=LogStatus.SUCCESS if cred_health.available else LogStatus.WARNING,
            )
        except Exception as exc:
            err_text = redact_secrets(str(exc)) or "Unknown startup failure"
            startup_warnings.append(err_text)
            await state_mgr.record_backend_error("Backend startup encountered an error", err_text)

        yield

        try:
            await automation_mgr.shutdown()
            await tts_mgr.shutdown()
            await voice_mgr.shutdown()
            await ai_mgr.cancel_all(reason="Backend shutdown")
            cancelled = await state_mgr.shutdown_cancel_tasks()
            db.add_log(
                category=LogCategory.SYSTEM,
                message=(
                    f"Buddy AI Python backend shutdown complete ({cancelled} queued task(s) cancelled)"
                    if cancelled
                    else "Buddy AI Python backend shutdown complete"
                ),
                status=LogStatus.INFO,
            )
        except Exception:
            pass

    app = FastAPI(
        title="Buddy AI Backend",
        version="6.0.0",
        description="Phase 6 local backend for Buddy AI (Windows OS Control, Screen Vision, Desktop Automation, Voice & Gemini AI Brain).",
        lifespan=lifespan,
    )

    app.state.config = cfg
    app.state.db = db
    app.state.creds = creds
    app.state.state_mgr = state_mgr
    app.state.ai_mgr = ai_mgr
    app.state.tts_mgr = tts_mgr
    app.state.voice_mgr = voice_mgr
    app.state.automation_mgr = automation_mgr
    app.state.hub = hub

    app.add_middleware(
        CORSMiddleware,
        allow_origins=cfg.allowed_origins,
        allow_credentials=False,
        allow_methods=["GET", "POST", "PUT", "DELETE", "OPTIONS"],
        allow_headers=["Content-Type", "Authorization", "X-Requested-With"],
    )

    @app.middleware("http")
    async def add_security_headers(request: Request, call_next: Callable[[Request], Any]) -> Any:
        response = await call_next(request)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
        return response

    @app.exception_handler(RequestValidationError)
    async def validation_exception_handler(_: Request, exc: RequestValidationError):
        return JSONResponse(
            status_code=422,
            content={
                "error": "validation_error",
                "detail": "Request validation failed.",
                "errors": [
                    {
                        "loc": [str(part) for part in err.get("loc", [])],
                        "msg": redact_secrets(str(err.get("msg", "Invalid value"))),
                    }
                    for err in exc.errors()
                ],
            },
        )

    @app.exception_handler(EmergencyStopActiveError)
    async def emergency_stop_exception_handler(_: Request, exc: EmergencyStopActiveError):
        return JSONResponse(
            status_code=423,
            content={
                "error": "emergency_stop_active",
                "detail": str(exc),
            },
        )

    @app.exception_handler(InvalidStateTransitionError)
    async def invalid_transition_handler(_: Request, exc: InvalidStateTransitionError):
        return JSONResponse(
            status_code=409,
            content={
                "error": "invalid_state_transition",
                "detail": str(exc),
            },
        )

    @app.exception_handler(DuplicateRequestError)
    async def duplicate_request_handler(_: Request, exc: DuplicateRequestError):
        return JSONResponse(
            status_code=409,
            content={
                "error": "duplicate_request",
                "detail": str(exc),
            },
        )

    @app.exception_handler(CredentialStorageError)
    async def credential_error_handler(_: Request, exc: CredentialStorageError):
        safe_msg = redact_secrets(str(exc)) or "Credential storage operation failed."
        try:
            db.add_log(
                category=LogCategory.CREDENTIALS,
                message="Secure credential storage operation failed",
                status=LogStatus.ERROR,
                error_detail=safe_msg,
            )
        except Exception:
            pass
        return JSONResponse(
            status_code=500,
            content={
                "error": "credential_storage_error",
                "detail": safe_msg,
            },
        )

    @app.exception_handler(DatabaseError)
    async def database_error_handler(_: Request, exc: DatabaseError):
        safe_msg = redact_secrets(str(exc)) or "Database operation failed."
        return JSONResponse(
            status_code=500,
            content={
                "error": "database_error",
                "detail": safe_msg,
            },
        )

    @app.exception_handler(MicrophoneError)
    async def microphone_error_handler(_: Request, exc: MicrophoneError):
        return JSONResponse(
            status_code=400,
            content={
                "error": exc.code,
                "detail": exc.message,
            },
        )

    @app.exception_handler(TTSError)
    async def tts_error_handler(_: Request, exc: TTSError):
        status_code = 400
        if exc.category.value in ("missing_credentials", "invalid_api_key"):
            status_code = 400
        elif exc.category.value in ("rate_limit", "quota_exceeded"):
            status_code = 429
        elif exc.category.value in ("timeout", "network_error", "provider_unavailable"):
            status_code = 502
        return JSONResponse(
            status_code=status_code,
            content={
                "error": exc.category.value,
                "detail": exc.user_message,
            },
        )

    @app.exception_handler(AudioOutputError)
    async def audio_output_error_handler(_: Request, exc: AudioOutputError):
        return JSONResponse(
            status_code=400,
            content={
                "error": exc.code,
                "detail": exc.message,
            },
        )

    def _build_health() -> HealthResponse:
        db_health = db.check_health()
        cred_health = creds.check_health()
        snapshot = state_mgr.get_snapshot()

        if db_health.available:
            try:
                prefs, _ = db.load_preferences()
                providers, config_valid, config_issues = evaluate_provider_readiness(
                    prefs, creds, db
                )
            except Exception as exc:
                providers = {}
                config_valid = False
                config_issues = [redact_secrets(str(exc)) or "Unable to validate configuration."]
        else:
            providers = {}
            config_valid = False
            config_issues = ["Database unavailable; configuration could not be loaded."]

        if not db_health.available or not cred_health.available:
            status_str = "error"
            ok = False
        elif startup_warnings or not config_valid:
            status_str = "degraded"
            ok = True
        else:
            status_str = "healthy"
            ok = True

        return HealthResponse(
            ok=ok,
            status=status_str,
            backend_reachable=True,
            assistant_state=snapshot.state,
            mic_enabled=snapshot.mic_enabled,
            emergency_stopped=snapshot.emergency_stopped,
            database=db_health,
            credential_storage=cred_health,
            config_valid=config_valid,
            config_issues=config_issues,
            providers=providers,
            active_ws_connections=hub.count,
            startup_warnings=list(startup_warnings),
            timestamp=utc_now_iso(),
        )

    @app.get("/api/health", response_model=HealthResponse)
    async def get_health() -> HealthResponse:
        return _build_health()

    @app.get("/api/state", response_model=StateSnapshot)
    async def get_state() -> StateSnapshot:
        return state_mgr.get_snapshot()

    @app.post("/api/state/transition", response_model=StateSnapshot)
    async def transition_state(req: StateTransitionRequest) -> StateSnapshot:
        return await state_mgr.transition(req.target_state, reason=req.reason)

    @app.post("/api/state/mic", response_model=StateSnapshot)
    async def set_mic_state(req: MicToggleRequest) -> Any:
        return await voice_mgr.set_mic_enabled(req.enabled)

    @app.post("/api/state/emergency-stop", response_model=StateSnapshot)
    async def emergency_stop(req: Optional[EmergencyStopRequest] = None) -> StateSnapshot:
        reason = req.reason if req else None
        await automation_mgr.on_emergency_stop()
        await tts_mgr.on_emergency_stop()
        await ai_mgr.cancel_all(reason=reason or "Emergency Stop activated")
        snap = await state_mgr.trigger_emergency_stop(reason=reason)
        await voice_mgr.on_emergency_stop()
        return snap

    @app.post("/api/state/rearm", response_model=StateSnapshot)
    async def rearm_emergency_stop(req: Optional[EmergencyRearmRequest] = None) -> StateSnapshot:
        confirmed = req.confirmed if req else True
        snap = await state_mgr.rearm_emergency_stop(confirmed=confirmed)
        automation_mgr.on_rearm()
        await hub.broadcast({"type": "automation_state", "payload": automation_mgr.get_status()})
        await voice_mgr.sync_with_runtime_state(force_standby=True)
        return snap

    # ---------------- Phase 3 AI Chat & Conversations ----------------

    @app.get("/api/conversations", response_model=list[ConversationSummary])
    async def list_conversations(limit: int = Query(default=40, ge=1, le=100)) -> list[ConversationSummary]:
        return db.list_conversations(limit=limit)

    @app.post("/api/conversations", response_model=ConversationSummary)
    async def create_conversation(req: Optional[CreateConversationRequest] = None) -> ConversationSummary:
        prefs, _ = db.load_preferences()
        provider_key = "gemini" if prefs.aiBrain.provider.value == "google_gemini" else "custom_api"
        model_name = (
            prefs.aiBrain.geminiModel
            if provider_key == "gemini"
            else prefs.customApi.modelId or None
        )
        return db.create_conversation(
            title=(req.title if req and req.title else "New Conversation"),
            provider=provider_key,
            model=model_name,
        )

    @app.get("/api/conversations/{conversation_id}", response_model=ConversationDetail)
    async def get_conversation(conversation_id: str) -> ConversationDetail:
        detail = db.get_conversation_detail(conversation_id)
        if detail is None:
            raise HTTPException(status_code=404, detail="Conversation not found.")
        return detail

    @app.post("/api/conversations/{conversation_id}/clear")
    async def clear_conversation(conversation_id: str) -> dict[str, Any]:
        detail = db.get_conversation_detail(conversation_id)
        if detail is None:
            raise HTTPException(status_code=404, detail="Conversation not found.")
        await ai_mgr.cancel_request(conversation_id=conversation_id, reason="Conversation cleared")
        deleted = db.clear_conversation(conversation_id)
        entry = db.add_log(
            category=LogCategory.AI,
            message=f"Cleared conversation history ({deleted} message(s) removed)",
            status=LogStatus.INFO,
        )
        await hub.broadcast({"type": "log_added", "payload": entry.model_dump(mode="json")})
        return {"conversation_id": conversation_id, "deleted": deleted}

    @app.delete("/api/conversations/{conversation_id}")
    async def delete_conversation(conversation_id: str) -> dict[str, Any]:
        await ai_mgr.cancel_request(conversation_id=conversation_id, reason="Conversation deleted")
        ok = db.delete_conversation(conversation_id)
        if not ok:
            raise HTTPException(status_code=404, detail="Conversation not found.")
        return {"deleted": True, "conversation_id": conversation_id}

    async def _stream_chat_response(
        *,
        conversation_id: str,
        user_message: str,
        request_id: str,
        stream: bool,
        skip_user_persist: bool = False,
    ) -> Any:
        if not stream:
            result = await ai_mgr.execute_chat_turn(
                conversation_id=conversation_id,
                user_message=user_message,
                request_id=request_id,
                stream=False,
                skip_user_persist=skip_user_persist,
            )
            if result.get("ok") and result.get("assistant_message"):
                prefs_chat, _ = db.load_preferences()
                if prefs_chat.tts.autoSpeakChatReplies:
                    reply_txt = str(result["assistant_message"].get("content") or "").strip()
                    if reply_txt:
                        try:
                            await tts_mgr.speak_text(
                                text=reply_txt,
                                source="ai_response",
                                conversation_id=conversation_id,
                                wait=False,
                            )
                        except Exception:
                            pass
            return JSONResponse(status_code=200, content=result)

        queue: asyncio.Queue[Optional[dict[str, Any]]] = asyncio.Queue()

        async def on_chunk(delta: str, _acc: str) -> None:
            await queue.put(
                {
                    "type": "delta",
                    "request_id": request_id,
                    "conversation_id": conversation_id,
                    "delta": delta,
                }
            )

        async def runner() -> None:
            try:
                res = await ai_mgr.execute_chat_turn(
                    conversation_id=conversation_id,
                    user_message=user_message,
                    request_id=request_id,
                    stream=True,
                    on_chunk=on_chunk,
                    skip_user_persist=skip_user_persist,
                )
                if res.get("ok"):
                    prefs_chat, _ = db.load_preferences()
                    if prefs_chat.tts.autoSpeakChatReplies and res.get("assistant_message"):
                        reply_txt = str(res["assistant_message"].get("content") or "").strip()
                        if reply_txt:
                            try:
                                await tts_mgr.speak_text(
                                    text=reply_txt,
                                    source="ai_response",
                                    conversation_id=conversation_id,
                                    wait=False,
                                )
                            except Exception:
                                pass
                    await queue.put({"type": "done", **res})
                elif res.get("cancelled"):
                    await queue.put({"type": "cancelled", **res})
                else:
                    await queue.put({"type": "error", **res})
            except DuplicateRequestError as exc:
                await queue.put(
                    {
                        "type": "error",
                        "ok": False,
                        "error_code": "duplicate_request",
                        "error": str(exc),
                        "request_id": request_id,
                        "conversation_id": conversation_id,
                    }
                )
            except EmergencyStopActiveError as exc:
                await queue.put(
                    {
                        "type": "error",
                        "ok": False,
                        "error_code": "emergency_stop_active",
                        "error": str(exc),
                        "request_id": request_id,
                        "conversation_id": conversation_id,
                    }
                )
            except Exception as exc:
                await queue.put(
                    {
                        "type": "error",
                        "ok": False,
                        "error_code": "internal_error",
                        "error": redact_secrets(str(exc)) or "Unexpected generation failure.",
                        "request_id": request_id,
                        "conversation_id": conversation_id,
                    }
                )
            finally:
                await queue.put(None)

        task = asyncio.create_task(runner())

        async def sse_events():
            yield f"data: {json.dumps({'type': 'start', 'request_id': request_id, 'conversation_id': conversation_id})}\n\n"
            try:
                while True:
                    item = await queue.get()
                    if item is None:
                        break
                    yield f"data: {json.dumps(item, separators=(',', ':'))}\n\n"
            except asyncio.CancelledError:
                await ai_mgr.cancel_request(
                    request_id=request_id,
                    reason="Client disconnected from response stream",
                )
                if not task.done():
                    try:
                        await task
                    except Exception:
                        pass
                raise

        return StreamingResponse(
            sse_events(),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-cache",
                "Connection": "keep-alive",
                "X-Accel-Buffering": "no",
            },
        )

    @app.post("/api/chat/send")
    async def chat_send(req: ChatSendRequest) -> Any:
        state_mgr.ensure_operation_permitted("ai_chat")
        conv_id = req.conversation_id
        if conv_id:
            detail = db.get_conversation_detail(conv_id)
            if detail is None:
                raise HTTPException(status_code=404, detail="Conversation not found.")
        else:
            prefs, _ = db.load_preferences()
            provider_key = "gemini" if prefs.aiBrain.provider.value == "google_gemini" else "custom_api"
            created = db.create_conversation(title="New Conversation", provider=provider_key)
            conv_id = created.id

        request_id = (req.request_id or str(uuid.uuid4())).strip()
        return await _stream_chat_response(
            conversation_id=conv_id,
            user_message=req.message,
            request_id=request_id,
            stream=req.stream,
        )

    @app.post("/api/chat/retry")
    async def chat_retry(req: ChatRetryRequest) -> Any:
        state_mgr.ensure_operation_permitted("ai_chat_retry")
        detail = db.get_conversation_detail(req.conversation_id)
        if detail is None:
            raise HTTPException(status_code=404, detail="Conversation not found.")

        target_user_text: Optional[str] = None
        if req.message_id is not None:
            for idx, m in enumerate(detail.messages):
                if m.id == req.message_id:
                    if m.role == "user":
                        target_user_text = m.content
                    else:
                        for j in range(idx - 1, -1, -1):
                            if detail.messages[j].role == "user":
                                target_user_text = detail.messages[j].content
                                break
                    break

        if target_user_text is None:
            for m in reversed(detail.messages):
                if m.role == "user":
                    target_user_text = m.content
                    break

        if not target_user_text or not target_user_text.strip():
            raise HTTPException(status_code=400, detail="No user prompt available to retry.")

        request_id = (req.request_id or str(uuid.uuid4())).strip()
        return await _stream_chat_response(
            conversation_id=req.conversation_id,
            user_message=target_user_text,
            request_id=request_id,
            stream=req.stream,
            skip_user_persist=True,
        )

    @app.post("/api/chat/cancel")
    async def chat_cancel(req: Optional[ChatCancelRequest] = None) -> dict[str, Any]:
        cancelled = await ai_mgr.cancel_request(
            request_id=req.request_id if req else None,
            conversation_id=req.conversation_id if req else None,
            reason="Generation cancelled by user",
        )
        return {"cancelled": cancelled}

    @app.get("/api/usage", response_model=UsageSummaryResponse)
    async def get_usage_summary() -> UsageSummaryResponse:
        return db.get_usage_summary(active_requests=ai_mgr.active_count)

    @app.post("/api/assistant/preview-input")
    async def preview_input(req: PreviewInputRequest) -> dict[str, Any]:
        state_mgr.ensure_operation_permitted("assistant_preview_input")
        cleaned = req.text.strip()
        if not cleaned:
            raise HTTPException(status_code=422, detail="Input text cannot be empty.")
        created = db.create_conversation(title="Quick Message")
        res = await ai_mgr.execute_chat_turn(
            conversation_id=created.id,
            user_message=cleaned,
            stream=False,
        )
        return {
            "accepted": bool(res.get("ok")),
            "implemented": True,
            "status": "completed" if res.get("ok") else res.get("error_code", "error"),
            "message": (res.get("assistant_message") or {}).get("content") or res.get("error") or "",
            "conversation_id": created.id,
        }

    # ---------------- Settings & Credentials ----------------

    @app.get("/api/settings")
    async def get_settings() -> dict[str, Any]:
        prefs, warnings = db.load_preferences()
        cred_statuses = {k.value: v.model_dump(mode="json") for k, v in creds.list_statuses().items()}
        providers, config_valid, config_issues = evaluate_provider_readiness(prefs, creds, db)
        return {
            "preferences": prefs.model_dump(mode="json"),
            "credentials": cred_statuses,
            "providers": {k: v.model_dump(mode="json") for k, v in providers.items()},
            "config_valid": config_valid,
            "config_issues": config_issues,
            "warnings": warnings,
        }

    @app.put("/api/settings")
    async def update_settings(req: PreferencesPatchRequest) -> dict[str, Any]:
        current, _ = db.load_preferences()
        updated_dict = current.model_dump(mode="json")
        changed_sections: list[str] = []

        for section_name in ("aiBrain", "stt", "tts", "customApi", "general", "voice", "automation"):
            incoming = getattr(req, section_name)
            if incoming is not None:
                payload = incoming.model_dump(mode="json")
                updated_dict[section_name] = payload
                changed_sections.append(section_name)

        if not changed_sections:
            raise HTTPException(
                status_code=400,
                detail="No valid settings section was provided in the update request.",
            )

        updated_prefs = BuddyPreferences.model_validate(updated_dict)

        if "customApi" in changed_sections:
            if updated_prefs.customApi.baseUrl.strip():
                try:
                    validate_custom_endpoint_url(
                        updated_prefs.customApi.baseUrl,
                        allow_local_endpoints=updated_prefs.customApi.allowLocalEndpoints,
                        resolve_dns=False,
                    )
                except AIProviderError as exc:
                    raise HTTPException(status_code=422, detail=exc.user_message) from exc
            if (
                updated_prefs.customApi.authType == CustomAuthType.CUSTOM_HEADER
                and updated_prefs.customApi.customAuthHeader.strip()
            ):
                try:
                    validate_custom_header_name(updated_prefs.customApi.customAuthHeader)
                except AIProviderError as exc:
                    raise HTTPException(status_code=422, detail=exc.user_message) from exc

        for section_name in changed_sections:
            db.save_preferences_section(section_name, updated_dict[section_name])

        # Invalidate verified test status if active model/endpoint/voice settings changed
        if "aiBrain" in changed_sections and updated_prefs.aiBrain.geminiModel != current.aiBrain.geminiModel:
            db.invalidate_provider_test_metadata("gemini")
        if "stt" in changed_sections and updated_prefs.stt.whisperModel != current.stt.whisperModel:
            db.invalidate_provider_test_metadata("groq")
        if "tts" in changed_sections:
            if (
                updated_prefs.tts.azure.region != current.tts.azure.region
                or updated_prefs.tts.azure.voice != current.tts.azure.voice
            ):
                db.invalidate_provider_test_metadata("azure_tts")
            if (
                updated_prefs.tts.elevenlabs.voice != current.tts.elevenlabs.voice
                or updated_prefs.tts.elevenlabs.model != current.tts.elevenlabs.model
            ):
                db.invalidate_provider_test_metadata("elevenlabs")
        if "customApi" in changed_sections and updated_prefs.customApi != current.customApi:
            db.invalidate_provider_test_metadata("custom_api")

        await voice_mgr.on_preferences_updated(updated_prefs)

        cred_statuses = {k.value: v.model_dump(mode="json") for k, v in creds.list_statuses().items()}
        providers, config_valid, config_issues = evaluate_provider_readiness(updated_prefs, creds, db)

        label = ", ".join(changed_sections)
        entry = db.add_log(
            category=LogCategory.SETTINGS,
            message=f"Saved persistent preferences to SQLite ({label})",
            status=LogStatus.SUCCESS,
        )
        await hub.broadcast({"type": "log_added", "payload": entry.model_dump(mode="json")})
        await hub.broadcast(
            {
                "type": "settings_updated",
                "payload": {
                    "preferences": updated_prefs.model_dump(mode="json"),
                    "credentials": cred_statuses,
                    "providers": {k: v.model_dump(mode="json") for k, v in providers.items()},
                    "config_valid": config_valid,
                    "config_issues": config_issues,
                },
            }
        )
        return {
            "preferences": updated_prefs.model_dump(mode="json"),
            "credentials": cred_statuses,
            "providers": {k: v.model_dump(mode="json") for k, v in providers.items()},
            "config_valid": config_valid,
            "config_issues": config_issues,
            "log": entry.model_dump(mode="json"),
        }

    @app.post("/api/settings/reset")
    async def reset_settings(req: Optional[SettingsResetRequest] = None) -> dict[str, Any]:
        section = req.section if req else None
        defaults = BuddyPreferences()
        if section is not None:
            if section not in ("aiBrain", "stt", "tts", "customApi", "general", "voice", "automation"):
                raise HTTPException(status_code=400, detail=f"Unknown settings section '{section}'.")
            current, _ = db.load_preferences()
            default_section = getattr(defaults, section).model_dump(mode="json")
            db.save_preferences_section(section, default_section)
            current_dict = current.model_dump(mode="json")
            current_dict[section] = default_section
            next_prefs = BuddyPreferences.model_validate(current_dict)
            if section == "aiBrain":
                db.invalidate_provider_test_metadata("gemini")
            elif section == "stt":
                db.invalidate_provider_test_metadata("groq")
            elif section == "tts":
                db.invalidate_provider_test_metadata("azure_tts")
                db.invalidate_provider_test_metadata("elevenlabs")
            elif section == "customApi":
                db.invalidate_provider_test_metadata("custom_api")
            msg = f"Reset '{section}' settings to defaults"
        else:
            next_prefs = db.reset_preferences()
            db.invalidate_provider_test_metadata("gemini")
            db.invalidate_provider_test_metadata("groq")
            db.invalidate_provider_test_metadata("azure_tts")
            db.invalidate_provider_test_metadata("elevenlabs")
            db.invalidate_provider_test_metadata("custom_api")
            msg = "Reset all settings preferences to defaults"

        await voice_mgr.on_preferences_updated(next_prefs)
        cred_statuses = {k.value: v.model_dump(mode="json") for k, v in creds.list_statuses().items()}
        providers, config_valid, config_issues = evaluate_provider_readiness(next_prefs, creds, db)
        entry = db.add_log(
            category=LogCategory.SETTINGS,
            message=msg,
            status=LogStatus.INFO,
        )
        await hub.broadcast({"type": "log_added", "payload": entry.model_dump(mode="json")})
        await hub.broadcast(
            {
                "type": "settings_updated",
                "payload": {
                    "preferences": next_prefs.model_dump(mode="json"),
                    "credentials": cred_statuses,
                    "providers": {k: v.model_dump(mode="json") for k, v in providers.items()},
                    "config_valid": config_valid,
                    "config_issues": config_issues,
                },
            }
        )
        return {
            "preferences": next_prefs.model_dump(mode="json"),
            "credentials": cred_statuses,
            "providers": {k: v.model_dump(mode="json") for k, v in providers.items()},
            "config_valid": config_valid,
            "config_issues": config_issues,
            "log": entry.model_dump(mode="json"),
        }

    @app.get("/api/credentials")
    async def list_credentials() -> dict[str, CredentialStatus]:
        return {k.value: v for k, v in creds.list_statuses().items()}

    @app.put("/api/credentials/{provider}", response_model=CredentialStatus)
    async def save_credential(
        provider: CredentialProviderKey,
        req: CredentialSaveRequest,
    ) -> CredentialStatus:
        status_obj = creds.set_secret(provider, req.api_key)
        entry = db.add_log(
            category=LogCategory.CREDENTIALS,
            message=f"Stored masked credential for {provider.value} in {status_obj.backend_name}",
            status=LogStatus.SUCCESS,
        )
        await hub.broadcast({"type": "log_added", "payload": entry.model_dump(mode="json")})
        await hub.broadcast(
            {
                "type": "credentials_updated",
                "payload": {k.value: v.model_dump(mode="json") for k, v in creds.list_statuses().items()},
            }
        )
        return status_obj

    @app.delete("/api/credentials/{provider}", response_model=CredentialStatus)
    async def delete_credential(provider: CredentialProviderKey) -> CredentialStatus:
        status_obj = creds.delete_secret(provider)
        entry = db.add_log(
            category=LogCategory.CREDENTIALS,
            message=f"Deleted stored credential for {provider.value}",
            status=LogStatus.WARNING,
        )
        await hub.broadcast({"type": "log_added", "payload": entry.model_dump(mode="json")})
        await hub.broadcast(
            {
                "type": "credentials_updated",
                "payload": {k.value: v.model_dump(mode="json") for k, v in creds.list_statuses().items()},
            }
        )
        return status_obj

    @app.post("/api/providers/{provider}/test")
    async def test_provider(provider: str) -> dict[str, Any]:
        state_mgr.ensure_operation_permitted(f"provider_test:{provider}")
        prefs, _ = db.load_preferences()
        try:
            result = await test_provider_connection(
                provider_key=provider,
                prefs=prefs,
                creds=creds,
                db=db,
                gemini_client_factory=gemini_client_factory,
                custom_transport=custom_transport,
                groq_transport=groq_transport,
                azure_transport=azure_transport,
                elevenlabs_transport=elevenlabs_transport,
            )
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        if "log" in result:
            await hub.broadcast({"type": "log_added", "payload": result["log"]})
        providers, config_valid, config_issues = evaluate_provider_readiness(prefs, creds, db)
        await hub.broadcast(
            {
                "type": "providers_updated",
                "payload": {
                    "providers": {k: v.model_dump(mode="json") for k, v in providers.items()},
                    "config_valid": config_valid,
                    "config_issues": config_issues,
                },
            }
        )
        return result

    @app.get("/api/logs", response_model=list[ActivityLogEntry])
    async def list_logs(
        limit: int = Query(default=200, ge=1, le=500),
        category: Optional[LogCategory] = Query(default=None),
        status: Optional[LogStatus] = Query(default=None),
        search: Optional[str] = Query(default=None, max_length=200),
    ) -> list[ActivityLogEntry]:
        return db.list_logs(limit=limit, category=category, status=status, search=search)

    @app.post("/api/logs", response_model=ActivityLogEntry)
    async def create_log(req: LogCreateRequest) -> ActivityLogEntry:
        entry = db.add_log(
            category=req.category,
            message=req.message,
            status=req.status,
            error_detail=req.error_detail,
        )
        await hub.broadcast({"type": "log_added", "payload": entry.model_dump(mode="json")})
        return entry

    @app.delete("/api/logs")
    async def clear_logs(confirm: bool = Query(default=False)) -> dict[str, Any]:
        if not confirm:
            raise HTTPException(
                status_code=400,
                detail="Clearing persistent activity logs requires explicit confirmation (?confirm=true).",
            )
        deleted = db.clear_logs()
        await hub.broadcast({"type": "logs_cleared", "payload": {"deleted": deleted}})
        return {"deleted": deleted}

    @app.post("/api/screen-analyze")
    async def screen_analyze(req: ScreenAnalyzeRequest) -> JSONResponse:
        state_mgr.ensure_operation_permitted("screen_analyze")
        if req.scope == "selected_window" and (not req.window_label or not req.window_label.strip()):
            raise HTTPException(
                status_code=422,
                detail="Selected Window capture requires a non-empty window_label.",
            )
        target = (
            "Full Screen"
            if req.scope == "full_screen"
            else f"Selected Window ({req.window_label.strip()})"
        )
        try:
            res = await automation_mgr.vision_service.analyze_screen(
                scope=req.scope,
                window_label=req.window_label.strip() if req.window_label else None,
                prompt=req.prompt,
                monitor_index=req.monitor_index,
            )
            entry = db.add_log(
                category=LogCategory.SCREEN_ANALYZE,
                message=f"Screen Vision analyzed {target} via Gemini ({res.get('model')})",
                status=LogStatus.SUCCESS,
            )
            await hub.broadcast({"type": "log_added", "payload": entry.model_dump(mode="json")})
            return JSONResponse(status_code=200, content={**res, "log": entry.model_dump(mode="json")})
        except ScreenCaptureError as exc:
            status_code = 503 if exc.code in ("no_display_available", "capture_unavailable") else 400
            entry = db.add_log(
                category=LogCategory.SCREEN_ANALYZE,
                message=f"Screen Analyze failed for {target} ({exc.code})",
                status=LogStatus.WARNING if status_code == 400 else LogStatus.ERROR,
                error_detail=exc.message,
            )
            await hub.broadcast({"type": "log_added", "payload": entry.model_dump(mode="json")})
            return JSONResponse(
                status_code=status_code,
                content={
                    "implemented": True,
                    "ok": False,
                    "status": "error",
                    "error_code": exc.code,
                    "detail": exc.message,
                    "log": entry.model_dump(mode="json"),
                },
            )

    # ---------------- Phase 6 OS Control, Screen Vision & Desktop Automation ----------------

    @app.get("/api/automation/status")
    async def get_automation_status() -> dict[str, Any]:
        return automation_mgr.get_status()

    @app.get("/api/automation/tools")
    async def list_automation_tools() -> dict[str, Any]:
        return {"tools": automation_mgr.list_tools()}

    @app.get("/api/automation/system-info")
    async def get_automation_system_info() -> dict[str, Any]:
        return await asyncio.to_thread(automation_mgr.env_service.get_system_info)

    @app.get("/api/automation/windows")
    async def list_automation_windows() -> dict[str, Any]:
        return await asyncio.to_thread(automation_mgr.env_service.list_windows)

    @app.get("/api/automation/processes")
    async def list_automation_processes(
        limit: int = Query(default=60, ge=1, le=150),
        search: Optional[str] = Query(default=None, max_length=120),
        sort_by: str = Query(default="memory"),
    ) -> dict[str, Any]:
        procs = await asyncio.to_thread(
            automation_mgr.env_service.list_processes,
            limit=limit,
            search=search,
            sort_by=sort_by,
        )
        return {"count": len(procs), "processes": [p.model_dump(mode="json") for p in procs]}

    @app.get("/api/automation/apps")
    async def list_automation_apps(
        search: Optional[str] = Query(default=None, max_length=120),
    ) -> dict[str, Any]:
        prefs, _ = db.load_preferences()
        apps = await asyncio.to_thread(
            automation_mgr.env_service.discover_installed_apps,
            prefs=prefs,
            search=search,
        )
        return {"count": len(apps), "apps": [a.model_dump(mode="json") for a in apps]}

    @app.get("/api/automation/tasks")
    async def list_automation_tasks(limit: int = Query(default=20, ge=1, le=50)) -> dict[str, Any]:
        return {"tasks": automation_mgr.list_tasks(limit=limit)}

    @app.get("/api/automation/tasks/{task_id}")
    async def get_automation_task(task_id: str) -> dict[str, Any]:
        t = automation_mgr.get_task(task_id)
        if t is None:
            raise HTTPException(status_code=404, detail="Automation task not found.")
        return t

    @app.post("/api/automation/execute")
    async def execute_automation_tool(req: AutomationToolExecuteRequest) -> dict[str, Any]:
        res = await automation_mgr.execute_tool(
            tool_name=req.tool,
            arguments=req.arguments,
            confirmation_id=req.confirmation_id,
            source=req.source,
        )
        return res.model_dump(mode="json")

    @app.post("/api/automation/plan")
    async def plan_and_run_automation(req: AutomationPlanExecuteRequest) -> dict[str, Any]:
        run = await automation_mgr.plan_and_run_task(
            goal=req.goal,
            execute=req.execute,
            source="dashboard",
            wait_for_confirmations=False,
        )
        if req.speak_summary and run.final_message:
            try:
                await tts_mgr.speak_text(
                    text=run.final_message,
                    source="task_announcement",
                    conversation_id=req.conversation_id,
                    wait=False,
                )
            except Exception:
                pass
        return run.model_dump(mode="json")

    @app.post("/api/automation/cancel")
    async def cancel_automation_task(req: Optional[AutomationCancelRequest] = None) -> dict[str, Any]:
        cancelled = await automation_mgr.cancel_task(
            task_id=req.task_id if req else None,
            reason=req.reason if req else None,
        )
        return {"cancelled": cancelled}

    @app.post("/api/automation/confirm/{confirmation_id}")
    async def decide_automation_confirmation(
        confirmation_id: str,
        req: AutomationConfirmationDecisionRequest,
    ) -> dict[str, Any]:
        decided = await automation_mgr.decide_confirmation(
            confirmation_id,
            approved=req.approved,
            reason=req.reason,
        )
        if decided is None:
            raise HTTPException(status_code=404, detail="Pending confirmation request not found or already resolved.")
        return decided.model_dump(mode="json")

    # ---------------- Phase 4 Voice Recognition & Control ----------------

    @app.get("/api/voice/status")
    async def get_voice_status() -> dict[str, Any]:
        return voice_mgr.get_status()

    @app.get("/api/voice/devices")
    async def get_voice_devices() -> dict[str, Any]:
        return voice_mgr.mic_mgr.list_devices()

    @app.post("/api/voice/listen/start")
    async def start_voice_listening(
        req: Optional[VoiceListenStartRequest] = None,
    ) -> dict[str, Any]:
        return await voice_mgr.start_listening(
            conversation_id=req.conversation_id if req else None,
            wake_phrase=req.wake_phrase if req else None,
        )

    @app.post("/api/voice/listen/finalize")
    async def finalize_voice_listening() -> dict[str, Any]:
        return await voice_mgr.finalize_and_transcribe_current()

    @app.post("/api/voice/listen/stop")
    async def stop_voice_listening(
        req: Optional[VoiceStopRequest] = None,
    ) -> dict[str, Any]:
        return await voice_mgr.stop_voice_activity(
            return_to_standby=bool(req.return_to_standby) if req else False,
            reason=(req.reason if req and req.reason else "Stopped by user."),
        )

    @app.post("/api/voice/pause")
    async def pause_voice() -> dict[str, Any]:
        return await voice_mgr.pause_session("Paused by user.")

    @app.post("/api/voice/resume")
    async def resume_voice() -> dict[str, Any]:
        return await voice_mgr.resume_session("Session resumed.")

    @app.post("/api/voice/standby")
    async def standby_voice() -> dict[str, Any]:
        return await voice_mgr.stop_voice_activity(
            return_to_standby=True,
            reason="Returned to Standby.",
        )

    @app.post("/api/voice/transcribe")
    async def transcribe_voice_upload(
        file: UploadFile = File(...),
        conversation_id: Optional[str] = Form(default=None),
    ) -> dict[str, Any]:
        audio_bytes = await file.read()
        return await voice_mgr.process_uploaded_audio(
            audio_bytes=audio_bytes,
            filename=file.filename or "audio.wav",
            content_type=file.content_type or "audio/wav",
            conversation_id=conversation_id,
        )

    # ---------------- Phase 5 Natural Voice Output & TTS ----------------

    @app.get("/api/tts/status")
    async def get_tts_status() -> dict[str, Any]:
        return tts_mgr.get_status()

    @app.get("/api/tts/devices")
    async def get_tts_devices() -> dict[str, Any]:
        return tts_mgr.audio_output.list_output_devices()

    @app.get("/api/tts/voices/{provider}")
    async def get_tts_voices(provider: str) -> dict[str, Any]:
        if provider not in ("azure", "azure_tts", "elevenlabs"):
            raise HTTPException(status_code=404, detail=f"Unknown TTS provider '{provider}'.")
        voices = await tts_mgr.list_voices(provider)
        return {
            "provider": provider,
            "voices": [
                {
                    "voice_id": v.voice_id,
                    "display_name": v.display_name,
                    "provider": v.provider,
                    "locale": v.locale,
                    "gender": v.gender,
                    "styles": v.styles,
                    "supports_styles": v.supports_styles,
                    "multilingual_note": v.multilingual_note,
                    "verified_languages": v.verified_languages,
                    "is_preset": v.is_preset,
                }
                for v in voices
            ],
        }

    @app.post("/api/tts/speak")
    async def speak_tts(req: TtsSpeakRequest) -> dict[str, Any]:
        return await tts_mgr.speak_text(
            text=req.text,
            source=req.source,
            language_hint=req.language_hint,
            conversation_id=req.conversation_id,
            wait=req.wait,
        )

    @app.post("/api/tts/stop")
    async def stop_tts(req: Optional[TtsStopRequest] = None) -> dict[str, Any]:
        return await tts_mgr.stop_all_audio(
            reason=(req.reason if req and req.reason else "Speech stopped by user."),
            return_to_standby=(req.return_to_standby if req else True),
        )

    @app.post("/api/tts/pause")
    async def pause_tts() -> dict[str, Any]:
        return await tts_mgr.pause_speech("Speech paused by user.")

    @app.post("/api/tts/resume")
    async def resume_tts() -> dict[str, Any]:
        return await tts_mgr.resume_speech()

    @app.post("/api/tts/preview")
    async def preview_tts(req: TtsPreviewRequest) -> dict[str, Any]:
        return await tts_mgr.preview_voice(
            text=req.text,
            provider_override=req.provider,
            voice_override=req.voice,
            region_override=req.region,
            model_override=req.model,
            speaking_rate_override=req.speaking_rate,
            pitch_override=req.pitch_percent,
            expressive_style_override=req.expressive_style,
        )

    @app.post("/api/tts/preview/stop")
    async def stop_preview_tts() -> dict[str, Any]:
        return await tts_mgr.stop_preview()

    @app.post("/api/tts/playback-ack")
    async def tts_playback_ack(req: TtsPlaybackAckRequest) -> dict[str, Any]:
        return await tts_mgr.handle_browser_playback_ack(
            clip_id=req.clip_id,
            status=req.status,
            error_detail=req.error_detail,
        )

    @app.get("/api/tts/audio/{clip_id}")
    async def get_tts_audio_clip(clip_id: str) -> Response:
        rec = tts_mgr.audio_output.get_clip(clip_id)
        if rec is None:
            raise HTTPException(status_code=404, detail="Audio clip expired or not found.")
        return Response(
            content=rec.audio_bytes,
            media_type=rec.mime_type,
            headers={
                "Cache-Control": "no-store, no-cache, must-revalidate",
                "Pragma": "no-cache",
            },
        )

    @app.websocket("/ws/voice")
    async def websocket_voice(ws: WebSocket) -> None:
        raw_origin = ws.headers.get("origin")
        if raw_origin:
            norm_origin = normalize_origin(raw_origin)
            host_header = (ws.headers.get("host") or "").strip().lower()
            host_allowed = bool(
                host_header
                and norm_origin in (f"http://{host_header}", f"https://{host_header}")
            )
            if not norm_origin or (norm_origin not in cfg.allowed_origins and not host_allowed):
                await ws.close(code=1008)
                return

        await ws.accept()
        voice_mgr.register_browser_client(1)
        try:
            await voice_mgr.sync_with_runtime_state()
            await ws.send_text(
                json.dumps(
                    {"type": "voice_state", "payload": voice_mgr.get_status()},
                    separators=(",", ":"),
                )
            )
            while True:
                msg = await ws.receive()
                if msg.get("type") == "websocket.disconnect":
                    break
                pcm_bytes = msg.get("bytes")
                if pcm_bytes is not None:
                    await voice_mgr.ingest_browser_pcm(pcm_bytes)
                    continue
                txt = msg.get("text")
                if txt and txt.startswith("{"):
                    try:
                        parsed = json.loads(txt)
                    except json.JSONDecodeError:
                        continue
                    if not isinstance(parsed, dict):
                        continue
                    mtype = parsed.get("type")
                    if mtype == "set_conversation":
                        conv_id = parsed.get("conversation_id")
                        if isinstance(conv_id, str) and conv_id.strip():
                            voice_mgr._active_conversation_id = conv_id.strip()
                    elif mtype == "ping":
                        await ws.send_text(
                            json.dumps(
                                {"type": "pong", "payload": {"timestamp": utc_now_iso()}},
                                separators=(",", ":"),
                            )
                        )
        except WebSocketDisconnect:
            pass
        except Exception:
            pass
        finally:
            voice_mgr.register_browser_client(-1)

    @app.websocket("/ws/state")
    async def websocket_state(ws: WebSocket) -> None:
        raw_origin = ws.headers.get("origin")
        if raw_origin:
            norm_origin = normalize_origin(raw_origin)
            host_header = (ws.headers.get("host") or "").strip().lower()
            host_allowed = bool(
                host_header
                and norm_origin in (f"http://{host_header}", f"https://{host_header}")
            )
            if not norm_origin or (norm_origin not in cfg.allowed_origins and not host_allowed):
                await ws.close(code=1008)
                return

        await hub.connect(ws)
        try:
            initial_snapshot = state_mgr.get_snapshot()
            initial_health = _build_health()
            await ws.send_text(
                json.dumps(
                    {
                        "type": "snapshot",
                        "payload": {
                            "state": initial_snapshot.model_dump(mode="json"),
                            "health": initial_health.model_dump(mode="json"),
                            "automation": automation_mgr.get_status(),
                        },
                    },
                    separators=(",", ":"),
                )
            )
            while True:
                msg = await ws.receive_text()
                is_ping = msg == "ping"
                if not is_ping and msg.startswith("{"):
                    try:
                        parsed = json.loads(msg)
                        if isinstance(parsed, dict):
                            mtype = parsed.get("type")
                            if mtype == "ping":
                                is_ping = True
                            elif mtype == "tts_playback_ack" and isinstance(parsed.get("clip_id"), str):
                                await tts_mgr.handle_browser_playback_ack(
                                    clip_id=parsed["clip_id"],
                                    status=parsed.get("status", "completed"),
                                    error_detail=parsed.get("error_detail"),
                                )
                    except (json.JSONDecodeError, Exception):
                        is_ping = False
                if is_ping:
                    await ws.send_text(
                        json.dumps(
                            {
                                "type": "pong",
                                "payload": {"timestamp": utc_now_iso()},
                            },
                            separators=(",", ":"),
                        )
                    )
        except WebSocketDisconnect:
            await hub.disconnect(ws)
        except Exception:
            await hub.disconnect(ws)

    return app


app = create_app()
