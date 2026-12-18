from __future__ import annotations

import asyncio
from typing import Any, Awaitable, Callable, Optional

from .database import DatabaseManager, utc_now_iso
from .models import (
    AssistantState,
    BuddyPreferences,
    LogCategory,
    LogStatus,
    StateSnapshot,
)


class InvalidStateTransitionError(ValueError):
    """Raised when an invalid or unsafe assistant state transition is requested."""


class EmergencyStopActiveError(RuntimeError):
    """Raised when an operation is blocked because Emergency Stop is active."""


ALLOWED_TRANSITIONS: dict[AssistantState, set[AssistantState]] = {
    AssistantState.READY: {
        AssistantState.STANDBY,
        AssistantState.LISTENING,
        AssistantState.SPEAKING,
        AssistantState.PAUSED,
        AssistantState.EMERGENCY_STOPPED,
        AssistantState.BACKEND_ERROR,
    },
    AssistantState.STANDBY: {
        AssistantState.READY,
        AssistantState.LISTENING,
        AssistantState.PROCESSING,
        AssistantState.SPEAKING,
        AssistantState.PAUSED,
        AssistantState.EMERGENCY_STOPPED,
        AssistantState.BACKEND_ERROR,
    },
    AssistantState.LISTENING: {
        AssistantState.STANDBY,
        AssistantState.PROCESSING,
        AssistantState.SPEAKING,
        AssistantState.PAUSED,
        AssistantState.EMERGENCY_STOPPED,
        AssistantState.BACKEND_ERROR,
    },
    AssistantState.PROCESSING: {
        AssistantState.SPEAKING,
        AssistantState.STANDBY,
        AssistantState.READY,
        AssistantState.PAUSED,
        AssistantState.EMERGENCY_STOPPED,
        AssistantState.BACKEND_ERROR,
    },
    AssistantState.SPEAKING: {
        AssistantState.STANDBY,
        AssistantState.READY,
        AssistantState.LISTENING,
        AssistantState.PAUSED,
        AssistantState.EMERGENCY_STOPPED,
        AssistantState.BACKEND_ERROR,
    },
    AssistantState.PAUSED: {
        AssistantState.READY,
        AssistantState.STANDBY,
        AssistantState.PROCESSING,
        AssistantState.EMERGENCY_STOPPED,
        AssistantState.BACKEND_ERROR,
    },
    AssistantState.EMERGENCY_STOPPED: {
        # Normal transitions out of Emergency Stopped are strictly forbidden; must call rearm()
        AssistantState.EMERGENCY_STOPPED,
        AssistantState.BACKEND_ERROR,
    },
    AssistantState.BACKEND_ERROR: {
        AssistantState.READY,
        AssistantState.STANDBY,
        AssistantState.PAUSED,
        AssistantState.EMERGENCY_STOPPED,
    },
}


class StateManager:
    """
    Centralized, async-locked assistant state machine with persistent Emergency Stop
    protection and nonessential task cancellation.
    """

    def __init__(
        self,
        db: DatabaseManager,
        broadcaster: Optional[Callable[[dict[str, Any]], Awaitable[None]]] = None,
    ) -> None:
        self.db = db
        self._broadcaster = broadcaster
        self._lock = asyncio.Lock()
        self._nonessential_tasks: set[asyncio.Task[Any]] = set()

        self._state: AssistantState = AssistantState.STANDBY
        self._mic_enabled: bool = True
        self._emergency_stopped: bool = False
        self._status_message: str = "Tap the mic to start"
        self._emergency_reason: Optional[str] = None
        self._updated_at: str = utc_now_iso()

    def set_broadcaster(
        self, broadcaster: Callable[[dict[str, Any]], Awaitable[None]]
    ) -> None:
        self._broadcaster = broadcaster

    async def _broadcast(self, event_type: str, payload: dict[str, Any]) -> None:
        if self._broadcaster is not None:
            await self._broadcaster({"type": event_type, "payload": payload})

    def register_nonessential_task(self, task: asyncio.Task[Any]) -> None:
        self._nonessential_tasks.add(task)
        task.add_done_callback(self._nonessential_tasks.discard)

    def _cancel_nonessential_tasks(self) -> int:
        cancelled = 0
        for task in list(self._nonessential_tasks):
            if not task.done():
                task.cancel()
                cancelled += 1
        return cancelled

    def _allowed_for_current(self) -> list[AssistantState]:
        if self._emergency_stopped:
            return []
        candidates = sorted(ALLOWED_TRANSITIONS.get(self._state, set()), key=lambda s: s.value)
        if not self._mic_enabled:
            candidates = [s for s in candidates if s != AssistantState.LISTENING]
        return candidates

    def get_snapshot(self) -> StateSnapshot:
        return StateSnapshot(
            state=self._state,
            mic_enabled=self._mic_enabled,
            emergency_stopped=self._emergency_stopped,
            status_message=self._status_message,
            emergency_reason=self._emergency_reason,
            audio_pipeline_active=bool(self._mic_enabled and not self._emergency_stopped),
            phase="phase_5_tts",
            allowed_transitions=self._allowed_for_current(),
            updated_at=self._updated_at,
        )

    def _persist(self) -> None:
        self.db.save_runtime_state(
            state=self._state,
            mic_enabled=self._mic_enabled,
            emergency_stopped=self._emergency_stopped,
            status_message=self._status_message,
            emergency_reason=self._emergency_reason,
            updated_at=self._updated_at,
        )

    async def initialize(self, prefs: BuddyPreferences) -> None:
        async with self._lock:
            saved = self.db.get_runtime_state()
            if saved is not None and saved.get("emergency_stopped"):
                # Critical safety invariant: NEVER auto-resume after restart when Emergency Stop was active
                self._emergency_stopped = True
                self._state = AssistantState.EMERGENCY_STOPPED
                self._mic_enabled = bool(saved.get("mic_enabled", True))
                self._emergency_reason = saved.get("emergency_reason") or "Previous Emergency Stop remains active"
                self._status_message = "Emergency stop active. Manual rearm required."
                self._updated_at = utc_now_iso()
                self._persist()
                self.db.add_log(
                    category=LogCategory.EMERGENCY,
                    message="Restored active Emergency Stop after backend startup (manual rearm required)",
                    status=LogStatus.WARNING,
                )
                return

            if prefs.general.initialState == "mic_off":
                self._mic_enabled = False
            elif saved is not None:
                self._mic_enabled = bool(saved.get("mic_enabled", True))
            else:
                self._mic_enabled = True

            self._emergency_stopped = False
            self._emergency_reason = None
            self._state = AssistantState.STANDBY if self._mic_enabled else AssistantState.PAUSED
            self._status_message = (
                "Tap the mic to start"
                if self._mic_enabled
                else "Microphone is off. Listening is disabled."
            )
            self._updated_at = utc_now_iso()
            self._persist()

    def ensure_operation_permitted(self, operation_name: str) -> None:
        if self._emergency_stopped or self._state == AssistantState.EMERGENCY_STOPPED:
            raise EmergencyStopActiveError(
                f"Operation '{operation_name}' blocked because Emergency Stop is active. Rearm Buddy AI first."
            )

    async def transition(
        self,
        target_state: AssistantState,
        *,
        reason: Optional[str] = None,
    ) -> StateSnapshot:
        async with self._lock:
            if target_state == AssistantState.EMERGENCY_STOPPED:
                return await self._activate_emergency_stop_locked(
                    reason or "Emergency Stop requested via state transition"
                )

            if self._emergency_stopped:
                raise EmergencyStopActiveError(
                    "Cannot transition state while Emergency Stop is active. Rearm manually first."
                )

            if target_state == self._state:
                cleaned_reason = reason.strip() if reason else ""
                if cleaned_reason and cleaned_reason != self._status_message:
                    self._status_message = cleaned_reason
                    self._updated_at = utc_now_iso()
                    self._persist()
                    snapshot = self.get_snapshot()
                    await self._broadcast("state_changed", snapshot.model_dump(mode="json"))
                    return snapshot
                return self.get_snapshot()

            allowed = ALLOWED_TRANSITIONS.get(self._state, set())
            if target_state not in allowed:
                raise InvalidStateTransitionError(
                    f"Invalid state transition from '{self._state.value}' to '{target_state.value}'."
                )

            if target_state == AssistantState.LISTENING and not self._mic_enabled:
                raise InvalidStateTransitionError(
                    "Cannot enter Listening state while Microphone is switched OFF."
                )

            prev = self._state
            self._state = target_state
            self._updated_at = utc_now_iso()

            default_messages = {
                AssistantState.READY: "Backend ready.",
                AssistantState.STANDBY: (
                    "Standby. Tap the mic to start"
                    if self._mic_enabled
                    else "Microphone is off. Listening is disabled."
                ),
                AssistantState.LISTENING: "Listening... speak clearly.",
                AssistantState.PROCESSING: "Thinking...",
                AssistantState.SPEAKING: "Speaking...",
                AssistantState.PAUSED: (
                    "Microphone is off. Listening is disabled."
                    if not self._mic_enabled
                    else "Assistant paused."
                ),
                AssistantState.BACKEND_ERROR: reason or "Backend error reported.",
            }
            self._status_message = reason.strip() if reason and reason.strip() else default_messages[target_state]
            self._persist()

            entry = self.db.add_log(
                category=LogCategory.SYSTEM,
                message=f"State changed: {prev.value} -> {target_state.value}",
                status=LogStatus.ERROR if target_state == AssistantState.BACKEND_ERROR else LogStatus.INFO,
                error_detail=reason if target_state == AssistantState.BACKEND_ERROR else None,
            )
            snapshot = self.get_snapshot()

        await self._broadcast("state_changed", snapshot.model_dump(mode="json"))
        await self._broadcast("log_added", entry.model_dump(mode="json"))
        return snapshot

    async def set_mic_enabled(self, enabled: bool) -> StateSnapshot:
        async with self._lock:
            if self._emergency_stopped:
                raise EmergencyStopActiveError(
                    "Cannot change microphone state while Emergency Stop is active."
                )

            self._mic_enabled = enabled
            if enabled:
                if self._state == AssistantState.PAUSED:
                    self._state = AssistantState.STANDBY
                self._status_message = "Microphone is on. Tap the mic to start"
                log_msg = "Microphone switched ON (Standby)"
                log_status = LogStatus.INFO
            else:
                self._state = AssistantState.PAUSED
                self._status_message = "Microphone is off. Listening is disabled."
                log_msg = "Microphone switched OFF (disabled)"
                log_status = LogStatus.WARNING

            self._updated_at = utc_now_iso()
            self._persist()
            entry = self.db.add_log(
                category=LogCategory.MICROPHONE,
                message=log_msg,
                status=log_status,
            )
            snapshot = self.get_snapshot()

        await self._broadcast("state_changed", snapshot.model_dump(mode="json"))
        await self._broadcast("log_added", entry.model_dump(mode="json"))
        return snapshot

    async def _activate_emergency_stop_locked(self, reason: str) -> StateSnapshot:
        already_stopped = self._emergency_stopped and self._state == AssistantState.EMERGENCY_STOPPED
        cancelled_count = self._cancel_nonessential_tasks()

        self._emergency_stopped = True
        self._state = AssistantState.EMERGENCY_STOPPED
        self._emergency_reason = reason.strip() if reason.strip() else "Emergency Stop activated"
        self._status_message = "Emergency stop activated. Rearm to resume controls."
        self._updated_at = utc_now_iso()
        self._persist()

        suffix = f" ({cancelled_count} queued task(s) cancelled)" if cancelled_count else ""
        msg = (
            f"Emergency Stop already active — repeated request handled safely{suffix}"
            if already_stopped
            else f"Emergency Stop activated: {self._emergency_reason}{suffix}"
        )
        entry = self.db.add_log(
            category=LogCategory.EMERGENCY,
            message=msg,
            status=LogStatus.ERROR if not already_stopped else LogStatus.WARNING,
        )
        snapshot = self.get_snapshot()
        await self._broadcast("state_changed", snapshot.model_dump(mode="json"))
        await self._broadcast("log_added", entry.model_dump(mode="json"))
        return snapshot

    async def trigger_emergency_stop(self, reason: Optional[str] = None) -> StateSnapshot:
        async with self._lock:
            return await self._activate_emergency_stop_locked(
                reason or "User activated Emergency Stop"
            )

    async def rearm_emergency_stop(self, confirmed: bool = True) -> StateSnapshot:
        if not confirmed:
            raise InvalidStateTransitionError("Explicit user confirmation is required to rearm Emergency Stop.")

        async with self._lock:
            if not self._emergency_stopped and self._state != AssistantState.EMERGENCY_STOPPED:
                return self.get_snapshot()

            self._emergency_stopped = False
            self._emergency_reason = None
            self._state = AssistantState.STANDBY if self._mic_enabled else AssistantState.PAUSED
            self._status_message = (
                "Rearmed. Tap the mic to start"
                if self._mic_enabled
                else "Rearmed. Microphone is off."
            )
            self._updated_at = utc_now_iso()
            self._persist()
            entry = self.db.add_log(
                category=LogCategory.EMERGENCY,
                message="Emergency Stop manually rearmed by user",
                status=LogStatus.SUCCESS,
            )
            snapshot = self.get_snapshot()

        await self._broadcast("state_changed", snapshot.model_dump(mode="json"))
        await self._broadcast("log_added", entry.model_dump(mode="json"))
        return snapshot

    async def record_backend_error(self, message: str, detail: Optional[str] = None) -> StateSnapshot:
        async with self._lock:
            if not self._emergency_stopped:
                self._state = AssistantState.BACKEND_ERROR
                self._status_message = message
                self._updated_at = utc_now_iso()
                self._persist()
            entry = self.db.add_log(
                category=LogCategory.SYSTEM,
                message=message,
                status=LogStatus.ERROR,
                error_detail=detail,
            )
            snapshot = self.get_snapshot()

        await self._broadcast("state_changed", snapshot.model_dump(mode="json"))
        await self._broadcast("log_added", entry.model_dump(mode="json"))
        return snapshot

    async def shutdown_cancel_tasks(self) -> int:
        async with self._lock:
            return self._cancel_nonessential_tasks()
