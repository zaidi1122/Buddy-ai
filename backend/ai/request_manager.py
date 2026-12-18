from __future__ import annotations

import asyncio
import time
import uuid
from collections import deque
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable, Optional

from ..credentials import CredentialManager
from ..database import DatabaseManager
from ..models import (
    AiBrainProvider,
    AssistantState,
    BuddyPreferences,
    ConversationMessageRecord,
    CredentialProviderKey,
    LogCategory,
    LogStatus,
)
from ..state_manager import StateManager
from .base import (
    AIErrorCategory,
    AIProviderError,
    AIRequest,
    AITurn,
    AIUsage,
    BaseAIProvider,
)
from .context_manager import ContextManager, derive_conversation_title
from .custom_provider import CustomAPIProvider
from .gemini_provider import GeminiProvider


class DuplicateRequestError(RuntimeError):
    """Raised when a duplicate or concurrent request is submitted for the same conversation."""


@dataclass
class ActiveGeneration:
    request_id: str
    conversation_id: str
    task: Optional[asyncio.Task[Any]] = None
    cancelled: bool = False
    cancel_reason: Optional[str] = None
    partial_content: str = ""
    started_at: float = field(default_factory=time.monotonic)


def build_provider_instance(
    *,
    provider_choice: AiBrainProvider,
    prefs: BuddyPreferences,
    creds: CredentialManager,
    gemini_client_factory: Optional[Callable[[str, int], Any]] = None,
    custom_transport: Optional[Any] = None,
) -> tuple[BaseAIProvider, str, str]:
    """
    Instantiate configured AI provider along with (provider_key, model_name).
    """
    if provider_choice == AiBrainProvider.GOOGLE_GEMINI:
        api_key = creds.get_secret_internal(CredentialProviderKey.GEMINI)
        model = prefs.aiBrain.geminiModel.strip()
        prov = GeminiProvider(
            api_key=api_key,
            model=model,
            timeout_seconds=prefs.aiBrain.requestTimeoutSeconds,
            client_factory=gemini_client_factory,
        )
        return prov, "gemini", model

    api_key = creds.get_secret_internal(CredentialProviderKey.CUSTOM_API)
    model = prefs.customApi.modelId.strip()
    prov = CustomAPIProvider(
        config=prefs.customApi,
        api_key=api_key,
        transport=custom_transport,
    )
    return prov, "custom_api", model


class AIRequestManager:
    """
    Coordinates active AI requests, duplicate submission prevention, cancellation,
    bounded retry, explicit fallback policy, state synchronization, and usage recording.
    """

    def __init__(
        self,
        *,
        db: DatabaseManager,
        creds: CredentialManager,
        state_mgr: StateManager,
        broadcaster: Optional[Callable[[dict[str, Any]], Awaitable[None]]] = None,
        gemini_client_factory: Optional[Callable[[str, int], Any]] = None,
        custom_transport: Optional[Any] = None,
    ) -> None:
        self.db = db
        self.creds = creds
        self.state_mgr = state_mgr
        self._broadcaster = broadcaster
        self._gemini_client_factory = gemini_client_factory
        self._custom_transport = custom_transport
        self._context_mgr = ContextManager(db=db)
        self._lock = asyncio.Lock()
        self._active_by_req: dict[str, ActiveGeneration] = {}
        self._active_by_conv: dict[str, ActiveGeneration] = {}
        self._recent_request_ids: set[str] = set()
        self._recent_request_order: deque[str] = deque()

    @property
    def active_count(self) -> int:
        return len(self._active_by_req)

    async def _emit(self, event_type: str, payload: dict[str, Any]) -> None:
        if self._broadcaster is not None:
            await self._broadcaster({"type": event_type, "payload": payload})

    async def cancel_request(
        self,
        *,
        request_id: Optional[str] = None,
        conversation_id: Optional[str] = None,
        reason: str = "Generation cancelled by user",
    ) -> bool:
        async with self._lock:
            target: Optional[ActiveGeneration] = None
            if request_id and request_id in self._active_by_req:
                target = self._active_by_req[request_id]
            elif conversation_id and conversation_id in self._active_by_conv:
                target = self._active_by_conv[conversation_id]
            elif not request_id and not conversation_id and self._active_by_req:
                target = next(iter(self._active_by_req.values()))

            if target is None:
                return False

            target.cancelled = True
            target.cancel_reason = reason
            if target.task and not target.task.done():
                target.task.cancel()
            return True

    async def cancel_all(self, reason: str = "Cancelled by Emergency Stop") -> int:
        async with self._lock:
            count = 0
            for gen in list(self._active_by_req.values()):
                gen.cancelled = True
                gen.cancel_reason = reason
                if gen.task and not gen.task.done():
                    gen.task.cancel()
                    count += 1
            return count

    def _validate_provider_ready(
        self,
        choice: AiBrainProvider,
        prefs: BuddyPreferences,
    ) -> Optional[AIProviderError]:
        if choice == AiBrainProvider.GOOGLE_GEMINI:
            if not self.creds.get_status(CredentialProviderKey.GEMINI).configured:
                return AIProviderError(
                    category=AIErrorCategory.MISSING_CREDENTIALS,
                    user_message="Google Gemini API key is not configured. Open Settings -> AI Brain to save your API key.",
                )
            if not prefs.aiBrain.geminiModel.strip():
                return AIProviderError(
                    category=AIErrorCategory.INVALID_MODEL,
                    user_message="No Google Gemini model is selected.",
                )
            return None

        if not prefs.customApi.enabled:
            return AIProviderError(
                category=AIErrorCategory.PROVIDER_DISABLED,
                user_message="Custom API provider is disabled in Custom API Settings.",
            )
        if not (
            prefs.customApi.providerName.strip()
            and prefs.customApi.baseUrl.strip()
            and prefs.customApi.modelId.strip()
        ):
            return AIProviderError(
                category=AIErrorCategory.INVALID_ENDPOINT,
                user_message="Custom API configuration is incomplete (Provider Name, Base URL, or Model ID missing).",
            )
        return None

    async def execute_chat_turn(
        self,
        *,
        conversation_id: str,
        user_message: str,
        request_id: Optional[str] = None,
        stream: bool = True,
        on_chunk: Optional[Callable[[str, str], Awaitable[None]]] = None,
        skip_user_persist: bool = False,
    ) -> dict[str, Any]:
        """
        Execute a conversational AI turn end-to-end (sync wait or streaming callback).
        Never suppresses failures or invents fallback responses.
        """
        self.state_mgr.ensure_operation_permitted("ai_chat")
        req_id = (request_id or str(uuid.uuid4())).strip()

        prefs, _ = self.db.load_preferences()
        primary_choice = prefs.aiBrain.provider

        async with self._lock:
            if req_id in self._active_by_req or req_id in self._recent_request_ids:
                raise DuplicateRequestError("Duplicate request ID ignored; a response is already processing.")
            if conversation_id in self._active_by_conv:
                raise DuplicateRequestError("A response is already being generated for this conversation.")

            gen = ActiveGeneration(
                request_id=req_id,
                conversation_id=conversation_id,
                task=asyncio.current_task(),
            )
            self._active_by_req[req_id] = gen
            self._active_by_conv[conversation_id] = gen
            self._recent_request_ids.add(req_id)
            self._recent_request_order.append(req_id)
            while len(self._recent_request_order) > 500:
                oldest_id = self._recent_request_order.popleft()
                self._recent_request_ids.discard(oldest_id)

        if gen.task is not None:
            self.state_mgr.register_nonessential_task(gen.task)

        started_mono = time.monotonic()
        user_msg_rec: Optional[ConversationMessageRecord] = None
        assistant_msg_rec: Optional[ConversationMessageRecord] = None
        accumulated = ""
        used_provider_key = "gemini" if primary_choice == AiBrainProvider.GOOGLE_GEMINI else "custom_api"
        used_model = (
            prefs.aiBrain.geminiModel.strip()
            if primary_choice == AiBrainProvider.GOOGLE_GEMINI
            else prefs.customApi.modelId.strip()
        )
        fallback_notice: Optional[str] = None
        usage_obj: Optional[AIUsage] = None

        try:
            # Ensure conversation exists and set title if first message
            detail = self.db.get_conversation_detail(conversation_id)
            if detail is None:
                raise AIProviderError(
                    category=AIErrorCategory.UNKNOWN,
                    user_message="Conversation was not found.",
                )

            is_first_turn = detail.conversation.message_count == 0
            if not skip_user_persist:
                user_msg_rec = self.db.add_conversation_message(
                    conversation_id=conversation_id,
                    role="user",
                    content=user_message,
                    status="completed",
                )
            if is_first_turn or detail.conversation.title == "New Conversation":
                self.db.update_conversation_meta(
                    conversation_id=conversation_id,
                    title=derive_conversation_title(user_message),
                    provider=used_provider_key,
                    model=used_model,
                )

            # Create placeholder assistant row so streaming progress/failures/cancellations persist
            assistant_msg_rec = self.db.add_conversation_message(
                conversation_id=conversation_id,
                role="assistant",
                content="",
                provider=used_provider_key,
                model=used_model,
                status="streaming",
            )

            # Transition assistant state -> PROCESSING
            if not self.state_mgr.get_snapshot().emergency_stopped:
                await self.state_mgr.transition(
                    AssistantState.PROCESSING,
                    reason=f"Thinking with {'Google Gemini' if used_provider_key == 'gemini' else 'Custom API'} ({used_model})...",
                )

            await self._emit(
                "chat_stream_start",
                {
                    "request_id": req_id,
                    "conversation_id": conversation_id,
                    "message_id": assistant_msg_rec.id,
                    "provider": used_provider_key,
                    "model": used_model,
                },
            )

            # Validate primary readiness
            readiness_err = self._validate_provider_ready(primary_choice, prefs)
            if readiness_err is not None:
                raise readiness_err

            primary_provider, used_provider_key, used_model = build_provider_instance(
                provider_choice=primary_choice,
                prefs=prefs,
                creds=self.creds,
                gemini_client_factory=self._gemini_client_factory,
                custom_transport=self._custom_transport,
            )

            # Build context window (excluding our in-progress assistant placeholder)
            system_inst, turns = await self._context_mgr.build_turns(
                conversation_id=conversation_id,
                preferred_language=prefs.general.defaultVoiceLanguage,
                summarizer_provider=primary_provider,
                summarizer_model=used_model,
            )
            if not turns or turns[-1].role != "user":
                turns.append(AITurn(role="user", content=user_message))

            should_stream = bool(
                stream
                and prefs.aiBrain.streamingEnabled
                and (
                    primary_choice == AiBrainProvider.GOOGLE_GEMINI
                    or prefs.customApi.streamingSupported
                )
            )
            timeout_sec = (
                prefs.aiBrain.requestTimeoutSeconds
                if primary_choice == AiBrainProvider.GOOGLE_GEMINI
                else prefs.customApi.timeoutSeconds
            )
            temp_val = (
                prefs.aiBrain.temperature
                if primary_choice == AiBrainProvider.GOOGLE_GEMINI
                else prefs.customApi.temperature
            )
            max_tok = (
                prefs.aiBrain.maxOutputTokens
                if primary_choice == AiBrainProvider.GOOGLE_GEMINI
                else prefs.customApi.maxTokens
            )

            ai_req = AIRequest(
                request_id=req_id,
                model=used_model,
                system_instruction=system_inst,
                messages=turns,
                temperature=temp_val,
                max_output_tokens=max_tok,
                timeout_seconds=timeout_sec,
                stream=should_stream,
            )

            try:
                accumulated, usage_obj = await self._run_with_responsible_retry(
                    provider=primary_provider,
                    ai_req=ai_req,
                    should_stream=should_stream,
                    gen=gen,
                    assistant_msg_id=assistant_msg_rec.id,
                    conversation_id=conversation_id,
                    provider_key=used_provider_key,
                    on_chunk=on_chunk,
                )
            except AIProviderError as primary_err:
                # NEVER silently switch providers unless user explicitly enabled autoFallbackEnabled
                fb_choice = prefs.aiBrain.fallbackProvider
                can_fallback = (
                    prefs.aiBrain.autoFallbackEnabled
                    and fb_choice is not None
                    and fb_choice != primary_choice
                    and not accumulated  # Do not mix partial stream from two providers
                    and self._validate_provider_ready(fb_choice, prefs) is None
                )
                if not can_fallback:
                    raise primary_err

                assert fb_choice is not None
                fb_provider, used_provider_key, used_model = build_provider_instance(
                    provider_choice=fb_choice,
                    prefs=prefs,
                    creds=self.creds,
                    gemini_client_factory=self._gemini_client_factory,
                    custom_transport=self._custom_transport,
                )
                fallback_notice = (
                    f"Primary provider failed ({primary_err.category.value}); "
                    f"explicitly fell back to {fb_provider.label} ({used_model}) as configured."
                )
                log_fb = self.db.add_log(
                    category=LogCategory.AI,
                    message=fallback_notice,
                    status=LogStatus.WARNING,
                    error_detail=primary_err.user_message,
                )
                await self._emit("log_added", log_fb.model_dump(mode="json"))

                fb_req = AIRequest(
                    request_id=req_id,
                    model=used_model,
                    system_instruction=system_inst,
                    messages=turns,
                    temperature=prefs.aiBrain.temperature if fb_choice == AiBrainProvider.GOOGLE_GEMINI else prefs.customApi.temperature,
                    max_output_tokens=prefs.aiBrain.maxOutputTokens if fb_choice == AiBrainProvider.GOOGLE_GEMINI else prefs.customApi.maxTokens,
                    timeout_seconds=prefs.aiBrain.requestTimeoutSeconds if fb_choice == AiBrainProvider.GOOGLE_GEMINI else prefs.customApi.timeoutSeconds,
                    stream=should_stream,
                )
                accumulated, usage_obj = await self._run_with_responsible_retry(
                    provider=fb_provider,
                    ai_req=fb_req,
                    should_stream=should_stream,
                    gen=gen,
                    assistant_msg_id=assistant_msg_rec.id,
                    conversation_id=conversation_id,
                    provider_key=used_provider_key,
                    on_chunk=on_chunk,
                )

            latency_ms = int((time.monotonic() - started_mono) * 1000)
            in_tok = usage_obj.input_tokens if usage_obj else None
            out_tok = usage_obj.output_tokens if usage_obj else None
            tot_tok = usage_obj.total_tokens if usage_obj else None

            self.db.update_conversation_message(
                message_id=assistant_msg_rec.id,
                content=accumulated,
                status="completed",
                provider=used_provider_key,
                model=used_model,
                input_tokens=in_tok,
                output_tokens=out_tok,
                total_tokens=tot_tok,
                latency_ms=latency_ms,
            )
            self.db.update_conversation_meta(
                conversation_id=conversation_id,
                provider=used_provider_key,
                model=used_model,
            )
            self.db.record_usage_event(
                request_id=req_id,
                conversation_id=conversation_id,
                provider=used_provider_key,
                model=used_model,
                operation="chat",
                status="success",
                input_tokens=in_tok,
                output_tokens=out_tok,
                total_tokens=tot_tok,
                latency_ms=latency_ms,
            )

            log_ok = self.db.add_log(
                category=LogCategory.AI,
                message=f"Response completed via {used_provider_key} ({used_model}) in {latency_ms} ms",
                status=LogStatus.SUCCESS,
            )
            await self._emit("log_added", log_ok.model_dump(mode="json"))

            done_payload = {
                "request_id": req_id,
                "conversation_id": conversation_id,
                "message_id": assistant_msg_rec.id,
                "provider": used_provider_key,
                "model": used_model,
                "content": accumulated,
                "latency_ms": latency_ms,
                "fallback_notice": fallback_notice,
                "usage": {
                    "input_tokens": in_tok,
                    "output_tokens": out_tok,
                    "total_tokens": tot_tok,
                }
                if usage_obj
                else None,
            }
            await self._emit("chat_stream_done", done_payload)
            await self._restore_idle_state("Response ready.")
            return {
                "ok": True,
                "request_id": req_id,
                "conversation_id": conversation_id,
                "user_message": user_msg_rec.model_dump(mode="json") if user_msg_rec else None,
                "assistant_message": {
                    **assistant_msg_rec.model_dump(mode="json"),
                    "content": accumulated,
                    "provider": used_provider_key,
                    "model": used_model,
                    "status": "completed",
                    "input_tokens": in_tok,
                    "output_tokens": out_tok,
                    "total_tokens": tot_tok,
                    "latency_ms": latency_ms,
                },
                "fallback_notice": fallback_notice,
            }

        except asyncio.CancelledError:
            latency_ms = int((time.monotonic() - started_mono) * 1000)
            cancel_msg = gen.cancel_reason or "Generation cancelled."
            partial_text = gen.partial_content or accumulated
            if assistant_msg_rec is not None:
                self.db.update_conversation_message(
                    message_id=assistant_msg_rec.id,
                    content=partial_text,
                    status="cancelled",
                    error_code=AIErrorCategory.CANCELLED.value,
                    error_detail=cancel_msg,
                    latency_ms=latency_ms,
                )
            self.db.record_usage_event(
                request_id=req_id,
                conversation_id=conversation_id,
                provider=used_provider_key,
                model=used_model,
                operation="chat",
                status="cancelled",
                error_category=AIErrorCategory.CANCELLED.value,
                latency_ms=latency_ms,
            )
            log_c = self.db.add_log(
                category=LogCategory.AI,
                message=f"AI generation cancelled ({used_provider_key} · {used_model})",
                status=LogStatus.WARNING,
                error_detail=cancel_msg,
            )
            await self._emit("log_added", log_c.model_dump(mode="json"))
            await self._emit(
                "chat_stream_cancelled",
                {
                    "request_id": req_id,
                    "conversation_id": conversation_id,
                    "message_id": assistant_msg_rec.id if assistant_msg_rec else None,
                    "partial_content": partial_text,
                    "reason": cancel_msg,
                },
            )
            await self._restore_idle_state("Response cancelled.")
            return {
                "ok": False,
                "cancelled": True,
                "request_id": req_id,
                "conversation_id": conversation_id,
                "message_id": assistant_msg_rec.id if assistant_msg_rec else None,
                "partial_content": partial_text,
                "reason": cancel_msg,
            }

        except AIProviderError as err:
            latency_ms = int((time.monotonic() - started_mono) * 1000)
            partial_text = gen.partial_content or accumulated
            if assistant_msg_rec is not None:
                self.db.update_conversation_message(
                    message_id=assistant_msg_rec.id,
                    content=partial_text,
                    status="error",
                    error_code=err.category.value,
                    error_detail=err.user_message,
                    latency_ms=latency_ms,
                )
            self.db.record_usage_event(
                request_id=req_id,
                conversation_id=conversation_id,
                provider=used_provider_key,
                model=used_model,
                operation="chat",
                status="error",
                error_category=err.category.value,
                latency_ms=latency_ms,
            )
            log_e = self.db.add_log(
                category=LogCategory.AI,
                message=f"AI request failed ({used_provider_key} · {used_model}): {err.user_message}",
                status=LogStatus.ERROR,
                error_detail=err.technical_detail,
            )
            await self._emit("log_added", log_e.model_dump(mode="json"))
            await self._emit(
                "chat_stream_error",
                {
                    "request_id": req_id,
                    "conversation_id": conversation_id,
                    "message_id": assistant_msg_rec.id if assistant_msg_rec else None,
                    "provider": used_provider_key,
                    "model": used_model,
                    "error_code": err.category.value,
                    "error": err.user_message,
                    "partial_content": partial_text,
                },
            )
            await self._restore_idle_state(err.user_message)
            return {
                "ok": False,
                "error_code": err.category.value,
                "error": err.user_message,
                "request_id": req_id,
                "conversation_id": conversation_id,
                "message_id": assistant_msg_rec.id if assistant_msg_rec else None,
                "partial_content": partial_text,
            }

        finally:
            async with self._lock:
                if self._active_by_req.get(req_id) is gen:
                    del self._active_by_req[req_id]
                if self._active_by_conv.get(conversation_id) is gen:
                    del self._active_by_conv[conversation_id]

    async def _run_with_responsible_retry(
        self,
        *,
        provider: BaseAIProvider,
        ai_req: AIRequest,
        should_stream: bool,
        gen: ActiveGeneration,
        assistant_msg_id: int,
        conversation_id: str,
        provider_key: str,
        on_chunk: Optional[Callable[[str, str], Awaitable[None]]],
    ) -> tuple[str, Optional[AIUsage]]:
        max_attempts = 2
        for attempt in range(max_attempts):
            accumulated = ""
            gen.partial_content = ""
            usage_obj: Optional[AIUsage] = None
            try:
                if should_stream:
                    async for ev in provider.stream_generate(ai_req):
                        if gen.cancelled:
                            raise asyncio.CancelledError()
                        if ev.type == "delta" and ev.text:
                            accumulated += ev.text
                            gen.partial_content = accumulated
                            if on_chunk is not None:
                                await on_chunk(ev.text, accumulated)
                            await self._emit(
                                "chat_stream_delta",
                                {
                                    "request_id": ai_req.request_id,
                                    "conversation_id": conversation_id,
                                    "message_id": assistant_msg_id,
                                    "provider": provider_key,
                                    "model": ai_req.model,
                                    "delta": ev.text,
                                },
                            )
                        elif ev.type in ("usage", "done") and ev.usage is not None:
                            usage_obj = ev.usage
                else:
                    res = await provider.generate(ai_req)
                    accumulated = res.text
                    gen.partial_content = accumulated
                    usage_obj = res.usage
                    if on_chunk is not None:
                        await on_chunk(accumulated, accumulated)
                    await self._emit(
                        "chat_stream_delta",
                        {
                            "request_id": ai_req.request_id,
                            "conversation_id": conversation_id,
                            "message_id": assistant_msg_id,
                            "provider": provider_key,
                            "model": ai_req.model,
                            "delta": accumulated,
                        },
                    )
                return accumulated, usage_obj
            except AIProviderError as err:
                # Only retry transient pre-stream failures once with brief backoff
                if (
                    attempt == 0
                    and err.retryable
                    and not accumulated
                    and not gen.cancelled
                ):
                    await asyncio.sleep(0.45)
                    continue
                raise

        raise AIProviderError(
            category=AIErrorCategory.UNKNOWN,
            user_message="AI generation failed after retry.",
        )

    async def _restore_idle_state(self, status_reason: str) -> None:
        snap = self.state_mgr.get_snapshot()
        if snap.emergency_stopped or snap.state == AssistantState.EMERGENCY_STOPPED:
            return
        target = AssistantState.STANDBY if snap.mic_enabled else AssistantState.PAUSED
        try:
            await self.state_mgr.transition(target, reason=status_reason)
        except Exception:
            pass
