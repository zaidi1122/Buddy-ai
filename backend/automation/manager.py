from __future__ import annotations

import asyncio
import time
import uuid
from typing import Any, Awaitable, Callable, Optional

from ..credentials import CredentialManager
from ..database import DatabaseManager, redact_secrets, utc_now_iso
from ..models import AssistantState, BuddyPreferences, LogCategory, LogStatus
from ..state_manager import EmergencyStopActiveError, StateManager
from .browser import BrowserAutomationError, BrowserAutomationService
from .environment import SystemEnvironmentService
from .files import FileManagerService, FileOperationError
from .models import (
    ActionStep,
    ConfirmationRequest,
    RiskLevel,
    TaskPlan,
    TaskRunSnapshot,
    ToolExecutionResult,
    ToolName,
)
from .permissions import TOOL_REGISTRY, PermissionManager
from .planner import TaskPlanner, looks_like_automation_intent
from .security import AutomationSecurityError
from .vision import ScreenCaptureError, ScreenVisionService
from .windows_control import WindowsControlError, WindowsControlService


class AutomationManager:
    """
    Phase 6 Desktop Automation Orchestrator.
    Coordinates validated tool execution, multi-step task plans, confirmation gating,
    duplicate action debouncing, live WebSocket progress updates, voice integration,
    and immediate Emergency Stop cancellation.
    """

    def __init__(
        self,
        *,
        db: DatabaseManager,
        creds: CredentialManager,
        state_mgr: StateManager,
        broadcaster: Optional[Callable[[dict[str, Any]], Awaitable[None]]] = None,
        env_service: Optional[SystemEnvironmentService] = None,
        vision_service: Optional[ScreenVisionService] = None,
        file_service: Optional[FileManagerService] = None,
        windows_control: Optional[WindowsControlService] = None,
        browser_service: Optional[BrowserAutomationService] = None,
        planner: Optional[TaskPlanner] = None,
        gemini_client_factory: Optional[Callable[[str, int], Any]] = None,
    ) -> None:
        self.db = db
        self.creds = creds
        self.state_mgr = state_mgr
        self._broadcaster = broadcaster

        self.env_service = env_service or SystemEnvironmentService()
        self.vision_service = vision_service or ScreenVisionService(
            db=db,
            creds=creds,
            env_service=self.env_service,
            gemini_client_factory=gemini_client_factory,
        )
        self.file_service = file_service or FileManagerService(
            extra_protected_dirs=[db.db_path.parent]
        )
        self.windows_control = windows_control or WindowsControlService(
            env_service=self.env_service
        )
        self.browser_service = browser_service or BrowserAutomationService()
        self.permissions = PermissionManager()
        self.planner = planner or TaskPlanner(
            db=db,
            creds=creds,
            gemini_client_factory=gemini_client_factory,
        )

        self._lock = asyncio.Lock()
        self._tasks: dict[str, TaskRunSnapshot] = {}
        self._running_coroutines: dict[str, asyncio.Task[Any]] = {}
        self._confirmation_waiters: dict[str, asyncio.Future[bool]] = {}
        self._cancelled_tasks: set[str] = set()
        self._ai_execution_armed: bool = True
        self._last_tool_sig: str = ""
        self._last_tool_ts: float = 0.0

    def set_broadcaster(self, broadcaster: Callable[[dict[str, Any]], Awaitable[None]]) -> None:
        self._broadcaster = broadcaster

    async def _emit(self, event_type: str, payload: dict[str, Any]) -> None:
        if self._broadcaster is not None:
            await self._broadcaster({"type": event_type, "payload": payload})

    async def _log(
        self,
        message: str,
        *,
        status: LogStatus = LogStatus.INFO,
        error_detail: Optional[str] = None,
    ) -> None:
        entry = self.db.add_log(
            category=LogCategory.AUTOMATION,
            message=message,
            status=status,
            error_detail=error_detail,
        )
        await self._emit("log_added", entry.model_dump(mode="json"))

    def get_status(self) -> dict[str, Any]:
        snap = self.state_mgr.get_snapshot()
        prefs, _ = self.db.load_preferences()
        active_tasks = [
            t.model_dump(mode="json")
            for t in self._tasks.values()
            if t.status in ("running", "awaiting_confirmation", "planned")
        ]
        recent_tasks = [
            t.model_dump(mode="json")
            for t in list(self._tasks.values())[-10:]
        ]
        recent_tasks.reverse()
        pending_confs = [c.model_dump(mode="json") for c in self.permissions.list_pending()]
        return {
            "implemented": True,
            "platform": self.env_service.platform_name,
            "is_windows": self.env_service.is_windows,
            "ai_execution_armed": self._ai_execution_armed and not snap.emergency_stopped,
            "emergency_stopped": snap.emergency_stopped,
            "capabilities": {
                "screen_analysis": prefs.automation.screenAnalysisEnabled,
                "desktop_control": prefs.automation.desktopControlEnabled,
                "browser_automation": prefs.automation.browserAutomationEnabled,
                "file_management": prefs.automation.fileManagementEnabled,
                "process_control": prefs.automation.processControlEnabled,
            },
            "active_task_count": len(active_tasks),
            "active_tasks": active_tasks,
            "recent_tasks": recent_tasks,
            "pending_confirmations": pending_confs,
            "updated_at": utc_now_iso(),
        }

    def list_tools(self) -> list[dict[str, Any]]:
        return [spec.model_dump(mode="json") for spec in TOOL_REGISTRY.values()]

    def list_tasks(self, limit: int = 20) -> list[dict[str, Any]]:
        items = list(self._tasks.values())[-max(1, min(limit, 50)) :]
        items.reverse()
        return [t.model_dump(mode="json") for t in items]

    def get_task(self, task_id: str) -> Optional[dict[str, Any]]:
        t = self._tasks.get(task_id)
        return t.model_dump(mode="json") if t else None

    async def on_emergency_stop(self) -> dict[str, Any]:
        self._ai_execution_armed = False
        cancelled_count = 0
        for tid, task in list(self._running_coroutines.items()):
            self._cancelled_tasks.add(tid)
            if not task.done():
                task.cancel()
                cancelled_count += 1
        for conf_id, fut in list(self._confirmation_waiters.items()):
            if not fut.done():
                fut.set_result(False)
        conf_cancelled = self.permissions.cancel_all_pending()

        now = utc_now_iso()
        for t in self._tasks.values():
            if t.status in ("running", "awaiting_confirmation", "planned"):
                t.status = "cancelled"
                t.final_message = "Halted immediately by Emergency Stop."
                t.updated_at = now
                for s in t.steps:
                    if s.status in ("pending", "running", "awaiting_confirmation"):
                        s.status = "cancelled"
                await self._emit("automation_task_updated", t.model_dump(mode="json"))

        try:
            await self.browser_service.emergency_stop()
        except Exception:
            pass

        await self._log(
            f"Emergency Stop halted automation ({cancelled_count} active task(s), {conf_cancelled} pending confirmation(s) cancelled)",
            status=LogStatus.WARNING,
        )
        await self._emit("automation_state", self.get_status())
        return {"cancelled_tasks": cancelled_count, "cancelled_confirmations": conf_cancelled}

    def on_rearm(self) -> None:
        if not self.state_mgr.get_snapshot().emergency_stopped:
            self._ai_execution_armed = True

    async def shutdown(self) -> None:
        for tid, task in list(self._running_coroutines.items()):
            self._cancelled_tasks.add(tid)
            if not task.done():
                task.cancel()
        for fut in list(self._confirmation_waiters.values()):
            if not fut.done():
                fut.set_result(False)
        self.permissions.cancel_all_pending()
        try:
            await self.browser_service.close()
        except Exception:
            pass

    async def decide_confirmation(
        self,
        confirmation_id: str,
        *,
        approved: bool,
        reason: Optional[str] = None,
    ) -> Optional[ConfirmationRequest]:
        req = self.permissions.resolve_confirmation(confirmation_id, approved=approved)
        if req is None:
            return None
        fut = self._confirmation_waiters.get(confirmation_id)
        if fut is not None and not fut.done():
            fut.set_result(bool(approved))
        elif req.task_id and req.task_id in self._tasks and req.task_id not in self._running_coroutines:
            run = self._tasks[req.task_id]
            if run.status == "awaiting_confirmation":
                run.pending_confirmation = None
                if not approved:
                    now = utc_now_iso()
                    hit_step = False
                    for s in run.steps:
                        if s.step_id == req.step_id:
                            s.status = "cancelled"
                            hit_step = True
                        elif hit_step and s.status == "pending":
                            s.status = "skipped"
                    run.status = "cancelled"
                    run.final_message = reason or "Task cancelled because confirmation was denied."
                    run.updated_at = now
                    await self._emit("automation_task_updated", run.model_dump(mode="json"))
                else:
                    start_idx = 0
                    for idx, s in enumerate(run.steps):
                        if s.step_id == req.step_id:
                            start_idx = idx
                            break

                    async def _resume() -> None:
                        cur_task = asyncio.current_task()
                        if cur_task is not None:
                            self._running_coroutines[run.task_id] = cur_task
                            self.state_mgr.register_nonessential_task(cur_task)
                        try:
                            await self._execute_task_steps(
                                run,
                                source=run.source,
                                wait_for_confirmations=False,
                                start_index=start_idx,
                                pre_approved_step_id=req.step_id,
                            )
                        finally:
                            self._running_coroutines.pop(run.task_id, None)
                            await self._emit("automation_state", self.get_status())

                    asyncio.create_task(_resume())

        await self._log(
            f"Confirmation {confirmation_id} ({req.tool.value}) {'APPROVED' if approved else 'DENIED'}"
            + (f" — {reason}" if reason else ""),
            status=LogStatus.INFO if approved else LogStatus.WARNING,
        )
        await self._emit("automation_confirmation_resolved", req.model_dump(mode="json"))
        await self._emit("automation_state", self.get_status())
        return req

    async def cancel_task(self, task_id: Optional[str] = None, reason: Optional[str] = None) -> bool:
        cancelled_any = False
        targets = (
            [task_id]
            if task_id
            else [
                tid
                for tid, t in self._tasks.items()
                if t.status in ("running", "awaiting_confirmation", "planned")
            ]
        )
        now = utc_now_iso()
        for tid in targets:
            t = self._tasks.get(tid)
            if t is None:
                continue
            self._cancelled_tasks.add(tid)
            coro = self._running_coroutines.get(tid)
            if coro is not None and not coro.done():
                coro.cancel()
            if t.pending_confirmation:
                cid = t.pending_confirmation.confirmation_id
                self.permissions.resolve_confirmation(cid, approved=False)
                fut = self._confirmation_waiters.get(cid)
                if fut is not None and not fut.done():
                    fut.set_result(False)
            t.status = "cancelled"
            t.final_message = reason or "Task cancelled by user."
            t.updated_at = now
            for s in t.steps:
                if s.status in ("pending", "running", "awaiting_confirmation"):
                    s.status = "cancelled"
            await self._emit("automation_task_updated", t.model_dump(mode="json"))
            cancelled_any = True

        if cancelled_any:
            await self._emit("automation_state", self.get_status())
        return cancelled_any

    async def execute_tool(
        self,
        *,
        tool_name: str,
        arguments: Optional[dict[str, Any]] = None,
        confirmation_id: Optional[str] = None,
        source: str = "dashboard",
        task_id: Optional[str] = None,
        step_id: Optional[str] = None,
        already_confirmed: bool = False,
    ) -> ToolExecutionResult:
        self.state_mgr.ensure_operation_permitted(f"automation:{tool_name}")
        if source in ("planner", "voice") and not self._ai_execution_armed:
            return ToolExecutionResult(
                ok=False,
                tool=tool_name,
                status="blocked",
                summary="AI-triggered automation is disarmed after Emergency Stop until manually rearmed.",
                error_code="ai_execution_disarmed",
            )

        try:
            tool = ToolName(tool_name)
        except ValueError:
            return ToolExecutionResult(
                ok=False,
                tool=tool_name,
                status="blocked",
                summary=f"Unknown or unapproved tool '{tool_name}'.",
                error_code="unknown_tool",
            )

        args = dict(arguments or {})
        prefs, _ = self.db.load_preferences()
        disabled_msg = self.permissions.check_category_enabled(tool, prefs)
        if disabled_msg:
            await self._log(f"Blocked {tool.value}: {disabled_msg}", status=LogStatus.WARNING)
            return ToolExecutionResult(
                ok=False,
                tool=tool.value,
                status="blocked",
                summary=disabled_msg,
                error_code="capability_disabled",
            )

        # Duplicate accidental action guard for stateful input/control actions
        if tool in (
            ToolName.MOUSE_CLICK,
            ToolName.KEYBOARD_TYPE,
            ToolName.KEYBOARD_HOTKEY,
            ToolName.DELETE_PATH,
            ToolName.MOVE_PATH,
            ToolName.TERMINATE_PROCESS,
        ):
            sig = f"{tool.value}:{sorted(args.items())}"
            now_mono = time.monotonic()
            if sig == self._last_tool_sig and (now_mono - self._last_tool_ts) < 0.35 and not confirmation_id:
                return ToolExecutionResult(
                    ok=False,
                    tool=tool.value,
                    status="blocked",
                    summary="Duplicate action throttled to prevent unintended repetition.",
                    error_code="duplicate_action_blocked",
                )
            self._last_tool_sig = sig
            self._last_tool_ts = now_mono

        if not already_confirmed:
            needs_confirm, risk = self.permissions.requires_confirmation(tool, args, prefs)
            if needs_confirm and not self.permissions.consume_approved_token(confirmation_id, tool):
                spec = TOOL_REGISTRY[tool]
                conf = self.permissions.create_confirmation(
                    tool=tool,
                    arguments=args,
                    risk_level=risk,
                    title=f"Confirm {tool.value.replace('_', ' ').title()}",
                    summary=spec.description,
                    task_id=task_id,
                    step_id=step_id,
                    target=str(
                        args.get("path")
                        or args.get("src_path")
                        or args.get("url")
                        or args.get("window_title")
                        or args.get("app_name")
                        or args.get("name")
                        or args.get("pid")
                        or ""
                    )
                    or None,
                )
                await self._log(
                    f"Confirmation required ({risk.value} risk) for {tool.value}",
                    status=LogStatus.WARNING,
                )
                await self._emit("automation_confirmation_required", conf.model_dump(mode="json"))
                await self._emit("automation_state", self.get_status())
                return ToolExecutionResult(
                    ok=False,
                    tool=tool.value,
                    status="awaiting_confirmation",
                    summary=f"Confirmation required before running {tool.value}.",
                    confirmation=conf,
                )

        # Dispatch verified execution
        try:
            data = await self._dispatch_tool(tool, args, prefs, already_confirmed=already_confirmed or bool(confirmation_id))
            await self._log(f"Executed {tool.value} ({source})", status=LogStatus.SUCCESS)
            return ToolExecutionResult(
                ok=True,
                tool=tool.value,
                status="completed",
                summary=self._summarize_tool_result(tool, data),
                data=data,
            )
        except (
            ScreenCaptureError,
            FileOperationError,
            WindowsControlError,
            BrowserAutomationError,
            AutomationSecurityError,
        ) as exc:
            err_code = getattr(exc, "code", "tool_error")
            err_msg = getattr(exc, "message", str(exc))
            status_val = "platform_unsupported" if err_code == "platform_unsupported" else "failed"
            await self._log(
                f"Automation tool {tool.value} failed ({err_code})",
                status=LogStatus.WARNING if status_val == "platform_unsupported" else LogStatus.ERROR,
                error_detail=err_msg,
            )
            return ToolExecutionResult(
                ok=False,
                tool=tool.value,
                status=status_val,
                summary=err_msg,
                error_code=err_code,
                error_detail=err_msg,
            )
        except asyncio.CancelledError:
            return ToolExecutionResult(
                ok=False,
                tool=tool.value,
                status="cancelled",
                summary=f"{tool.value} cancelled.",
                error_code="cancelled",
            )
        except Exception as exc:
            safe_err = redact_secrets(str(exc)) or "Unexpected tool failure."
            await self._log(
                f"Automation tool {tool.value} crashed",
                status=LogStatus.ERROR,
                error_detail=safe_err,
            )
            return ToolExecutionResult(
                ok=False,
                tool=tool.value,
                status="failed",
                summary=safe_err,
                error_code="internal_error",
                error_detail=safe_err,
            )

    async def _dispatch_tool(
        self,
        tool: ToolName,
        args: dict[str, Any],
        prefs: BuddyPreferences,
        *,
        already_confirmed: bool = False,
    ) -> dict[str, Any]:
        allowed_roots = prefs.automation.allowedFileRoots

        if tool == ToolName.GET_SYSTEM_INFO:
            return await asyncio.to_thread(self.env_service.get_system_info)
        if tool == ToolName.GET_ACTIVE_WINDOW:
            return await asyncio.to_thread(self.env_service.get_active_window)
        if tool == ToolName.LIST_WINDOWS:
            return await asyncio.to_thread(self.env_service.list_windows)
        if tool == ToolName.LIST_PROCESSES:
            procs = await asyncio.to_thread(
                self.env_service.list_processes,
                limit=int(args.get("limit", 60)),
                search=args.get("search"),
                sort_by=str(args.get("sort_by", "memory")),
            )
            return {"count": len(procs), "processes": [p.model_dump(mode="json") for p in procs]}
        if tool == ToolName.LIST_INSTALLED_APPS:
            apps = await asyncio.to_thread(
                self.env_service.discover_installed_apps,
                prefs=prefs,
                search=args.get("search"),
            )
            return {"count": len(apps), "apps": [a.model_dump(mode="json") for a in apps]}

        if tool == ToolName.CAPTURE_SCREEN:
            frame = await asyncio.to_thread(
                self.vision_service.capture_screen,
                scope=args.get("scope", "full_screen"),
                window_label=args.get("window_label"),
                monitor_index=int(args.get("monitor_index", 1)),
                prefs=prefs,
            )
            return {"capture": frame.metadata.model_dump(mode="json")}
        if tool == ToolName.ANALYZE_SCREEN:
            return await self.vision_service.analyze_screen(
                scope=args.get("scope", "full_screen"),
                window_label=args.get("window_label"),
                prompt=args.get("prompt"),
                monitor_index=int(args.get("monitor_index", 1)),
            )

        if tool == ToolName.INSPECT_UI_ELEMENTS:
            return await asyncio.to_thread(
                self.windows_control.inspect_ui_elements,
                window_title=args.get("window_title"),
                max_elements=int(args.get("max_elements", 50)),
            )
        if tool == ToolName.UI_CLICK:
            return await asyncio.to_thread(
                self.windows_control.ui_click,
                window_title=str(args.get("window_title") or ""),
                control_name=str(args.get("control_name") or ""),
                control_type=args.get("control_type"),
            )
        if tool == ToolName.UI_ENTER_TEXT:
            return await asyncio.to_thread(
                self.windows_control.ui_enter_text,
                window_title=str(args.get("window_title") or ""),
                text=str(args.get("text") or ""),
                control_name=args.get("control_name"),
            )
        if tool == ToolName.UI_SELECT_OPTION:
            return await asyncio.to_thread(
                self.windows_control.ui_select_option,
                window_title=str(args.get("window_title") or ""),
                control_name=str(args.get("control_name") or ""),
                option_text=str(args.get("option_text") or ""),
            )
        if tool == ToolName.UI_SCROLL:
            return await asyncio.to_thread(
                self.windows_control.ui_scroll,
                window_title=str(args.get("window_title") or ""),
                direction=str(args.get("direction") or "down"),
                amount=int(args.get("amount", 3)),
            )

        if tool == ToolName.MOUSE_MOVE:
            return await asyncio.to_thread(
                self.windows_control.mouse_move,
                x=int(args.get("x", 0)),
                y=int(args.get("y", 0)),
                duration=float(args.get("duration", 0.15)),
            )
        if tool == ToolName.MOUSE_CLICK:
            return await asyncio.to_thread(
                self.windows_control.mouse_click,
                x=int(args["x"]) if args.get("x") is not None else None,
                y=int(args["y"]) if args.get("y") is not None else None,
                button=str(args.get("button", "left")),
                clicks=int(args.get("clicks", 1)),
                expected_window=args.get("expected_window"),
            )
        if tool == ToolName.MOUSE_SCROLL:
            return await asyncio.to_thread(
                self.windows_control.mouse_scroll,
                clicks=int(args.get("clicks", -3)),
                x=int(args["x"]) if args.get("x") is not None else None,
                y=int(args["y"]) if args.get("y") is not None else None,
                expected_window=args.get("expected_window"),
            )
        if tool == ToolName.KEYBOARD_TYPE:
            return await asyncio.to_thread(
                self.windows_control.keyboard_type,
                text=str(args.get("text") or ""),
                interval=float(args.get("interval", 0.01)),
                expected_window=args.get("expected_window"),
            )
        if tool == ToolName.KEYBOARD_HOTKEY:
            keys = args.get("keys") or []
            if isinstance(keys, str):
                keys = [k.strip() for k in keys.split("+") if k.strip()]
            return await asyncio.to_thread(
                self.windows_control.keyboard_hotkey,
                keys=[str(k) for k in keys],
                expected_window=args.get("expected_window"),
            )

        if tool == ToolName.OPEN_APPLICATION:
            return await asyncio.to_thread(
                self.windows_control.open_application,
                app_name=str(args.get("app_name") or ""),
                prefs=prefs,
            )
        if tool == ToolName.OPEN_FILE_OR_FOLDER:
            return await asyncio.to_thread(
                self.file_service.open_path,
                str(args.get("path") or ""),
                allowed_roots=allowed_roots,
            )
        if tool in (
            ToolName.FOCUS_WINDOW,
            ToolName.MINIMIZE_WINDOW,
            ToolName.MAXIMIZE_WINDOW,
            ToolName.RESTORE_WINDOW,
            ToolName.CLOSE_WINDOW,
        ):
            action_map = {
                ToolName.FOCUS_WINDOW: "focus",
                ToolName.MINIMIZE_WINDOW: "minimize",
                ToolName.MAXIMIZE_WINDOW: "maximize",
                ToolName.RESTORE_WINDOW: "restore",
                ToolName.CLOSE_WINDOW: "close",
            }
            return await asyncio.to_thread(
                self.windows_control.control_window,
                window_title=str(args.get("window_title") or ""),
                action=action_map[tool],
            )

        if tool == ToolName.OPEN_WINDOWS_SETTINGS:
            return await asyncio.to_thread(
                self.windows_control.open_windows_settings,
                page=str(args.get("page") or "home"),
            )
        if tool == ToolName.OPEN_SYSTEM_UTILITY:
            return await asyncio.to_thread(
                self.windows_control.open_system_utility,
                utility=str(args.get("utility") or ""),
            )
        if tool == ToolName.SET_VOLUME:
            return await asyncio.to_thread(
                self.windows_control.set_volume,
                level_percent=int(args["level_percent"]) if args.get("level_percent") is not None else None,
                mute=bool(args["mute"]) if args.get("mute") is not None else None,
            )
        if tool == ToolName.SET_BRIGHTNESS:
            return await asyncio.to_thread(
                self.windows_control.set_brightness,
                level_percent=int(args.get("level_percent", 50)),
            )

        if tool == ToolName.TERMINATE_PROCESS:
            return await asyncio.to_thread(
                self.windows_control.terminate_process,
                pid=int(args["pid"]) if args.get("pid") is not None else None,
                name=args.get("name"),
                force=bool(args.get("force", False)),
            )

        if tool == ToolName.BROWSER_NAVIGATE:
            return await self.browser_service.navigate(
                url=str(args.get("url") or ""),
                allow_local=prefs.automation.allowBrowserLocalhost,
            )
        if tool == ToolName.BROWSER_NEW_TAB:
            return await self.browser_service.new_tab(
                url=args.get("url"),
                allow_local=prefs.automation.allowBrowserLocalhost,
            )
        if tool == ToolName.BROWSER_READ_PAGE:
            return await self.browser_service.read_page(max_chars=int(args.get("max_chars", 5000)))
        if tool == ToolName.BROWSER_CLICK:
            return await self.browser_service.click_element(
                selector=str(args.get("selector") or ""),
                confirmed_sensitive=already_confirmed,
            )
        if tool == ToolName.BROWSER_FILL:
            return await self.browser_service.fill_field(
                selector=str(args.get("selector") or ""),
                value=str(args.get("value") or ""),
                confirmed_sensitive=already_confirmed,
            )
        if tool == ToolName.BROWSER_SEARCH:
            return await self.browser_service.search_site(
                query=str(args.get("query") or ""),
                site=str(args.get("site") or "duckduckgo"),
                allow_local=prefs.automation.allowBrowserLocalhost,
            )
        if tool == ToolName.BROWSER_CLOSE:
            return await self.browser_service.close()

        if tool == ToolName.LIST_DIRECTORY:
            return await asyncio.to_thread(
                self.file_service.list_directory,
                str(args.get("path") or "."),
                allowed_roots=allowed_roots,
                include_hidden=bool(args.get("include_hidden", False)),
            )
        if tool == ToolName.SEARCH_FILES:
            return await asyncio.to_thread(
                self.file_service.search_files,
                str(args.get("root_path") or "."),
                str(args.get("query") or ""),
                allowed_roots=allowed_roots,
                extension=args.get("extension"),
                max_depth=int(args.get("max_depth", 4)),
            )
        if tool == ToolName.READ_TEXT_FILE:
            return await asyncio.to_thread(
                self.file_service.read_text_file,
                str(args.get("path") or ""),
                allowed_roots=allowed_roots,
            )
        if tool == ToolName.CREATE_FOLDER:
            return await asyncio.to_thread(
                self.file_service.create_folder,
                str(args.get("path") or ""),
                allowed_roots=allowed_roots,
                exist_ok=bool(args.get("exist_ok", False)),
            )
        if tool == ToolName.CREATE_TEXT_FILE:
            return await asyncio.to_thread(
                self.file_service.create_text_file,
                str(args.get("path") or ""),
                str(args.get("content") or ""),
                allowed_roots=allowed_roots,
                overwrite=bool(args.get("overwrite", False)),
            )
        if tool == ToolName.RENAME_PATH:
            return await asyncio.to_thread(
                self.file_service.rename_path,
                str(args.get("src_path") or ""),
                str(args.get("new_name") or ""),
                allowed_roots=allowed_roots,
                overwrite=bool(args.get("overwrite", False)),
            )
        if tool == ToolName.COPY_PATH:
            return await asyncio.to_thread(
                self.file_service.copy_path,
                str(args.get("src_path") or ""),
                str(args.get("dst_path") or ""),
                allowed_roots=allowed_roots,
                overwrite=bool(args.get("overwrite", False)),
            )
        if tool == ToolName.MOVE_PATH:
            return await asyncio.to_thread(
                self.file_service.move_path,
                str(args.get("src_path") or ""),
                str(args.get("dst_path") or ""),
                allowed_roots=allowed_roots,
                overwrite=bool(args.get("overwrite", False)),
            )
        if tool == ToolName.DELETE_PATH:
            return await asyncio.to_thread(
                self.file_service.delete_path,
                str(args.get("path") or ""),
                allowed_roots=allowed_roots,
                recursive=bool(args.get("recursive", False)),
            )

        raise AutomationSecurityError("unknown_tool", f"Unsupported tool '{tool.value}'.")

    @staticmethod
    def _summarize_tool_result(tool: ToolName, data: dict[str, Any]) -> str:
        if tool == ToolName.GET_SYSTEM_INFO:
            cpu = data.get("cpu", {})
            mem = data.get("memory", {})
            return (
                f"{data.get('os_name')} ({data.get('computer_name')}): "
                f"{cpu.get('physical_cores')} cores / {cpu.get('usage_percent')}% CPU, "
                f"{mem.get('used_gb')}/{mem.get('total_gb')} GB RAM ({mem.get('percent')}% used)."
            )
        if tool == ToolName.ANALYZE_SCREEN:
            return str(data.get("analysis") or "Screen analysis completed.")
        if tool == ToolName.BROWSER_SEARCH:
            return f"Searched {data.get('site', 'web')} for '{data.get('query', '')}' — page: {data.get('title') or data.get('url')}."
        if tool == ToolName.BROWSER_NAVIGATE:
            return f"Opened {data.get('title') or data.get('url')}."
        if tool == ToolName.BROWSER_READ_PAGE:
            return f"Read '{data.get('title') or data.get('url')}': {str(data.get('text') or '')[:220]}"
        if tool == ToolName.OPEN_APPLICATION:
            return f"Launched {data.get('app')}."
        if tool == ToolName.TERMINATE_PROCESS:
            return f"Terminated {data.get('name')} (PID {data.get('pid')}) via {data.get('method')}."
        if tool == ToolName.SET_VOLUME:
            return f"Audio volume set ({data.get('volume_percent')}% · muted={data.get('muted')})."
        return f"Completed {tool.value.replace('_', ' ')}."

    async def plan_and_run_task(
        self,
        *,
        goal: str,
        execute: bool = True,
        source: str = "dashboard",
        allow_ai_planner: bool = True,
        wait_for_confirmations: bool = True,
    ) -> TaskRunSnapshot:
        self.state_mgr.ensure_operation_permitted("automation_task")
        if source in ("planner", "voice") and not self._ai_execution_armed:
            raise EmergencyStopActiveError(
                "AI-triggered desktop automation is disarmed following Emergency Stop. Rearm Buddy first."
            )

        plan: TaskPlan = await self.planner.build_plan(goal, allow_ai_planner=allow_ai_planner)
        now = utc_now_iso()
        task_id = f"task-{uuid.uuid4().hex[:10]}"

        if plan.clarification_needed:
            run = TaskRunSnapshot(
                task_id=task_id,
                goal=plan.goal,
                source=source,
                status="clarification_needed",
                summary=plan.summary,
                total_steps=0,
                steps=[],
                clarification_question=plan.clarification_question,
                final_message=plan.clarification_question,
                created_at=now,
                updated_at=now,
            )
            self._tasks[task_id] = run
            await self._emit("automation_task_updated", run.model_dump(mode="json"))
            return run

        prefs, _ = self.db.load_preferences()
        for step in plan.steps:
            needs_c, risk = self.permissions.requires_confirmation(step.tool, step.arguments, prefs)
            step.risk_level = risk
            step.requires_confirmation = needs_c

        run = TaskRunSnapshot(
            task_id=task_id,
            goal=plan.goal,
            source=source,
            status="planned" if not execute else "running",
            summary=plan.summary,
            current_step_index=0,
            total_steps=len(plan.steps),
            steps=plan.steps,
            created_at=now,
            updated_at=now,
        )
        self._tasks[task_id] = run
        await self._emit("automation_task_updated", run.model_dump(mode="json"))
        await self._emit("automation_state", self.get_status())

        if not execute:
            return run

        cur_task = asyncio.current_task()
        if cur_task is not None:
            self._running_coroutines[task_id] = cur_task
            self.state_mgr.register_nonessential_task(cur_task)

        try:
            await self._execute_task_steps(run, source=source, wait_for_confirmations=wait_for_confirmations)
        finally:
            self._running_coroutines.pop(task_id, None)
            await self._emit("automation_state", self.get_status())

        return run

    async def _execute_task_steps(
        self,
        run: TaskRunSnapshot,
        *,
        source: str,
        wait_for_confirmations: bool,
        start_index: int = 0,
        pre_approved_step_id: Optional[str] = None,
    ) -> None:
        prefs, _ = self.db.load_preferences()
        loop = asyncio.get_running_loop()

        for idx, step in enumerate(run.steps):
            if idx < start_index:
                continue
            if (
                run.task_id in self._cancelled_tasks
                or self.state_mgr.get_snapshot().emergency_stopped
            ):
                run.status = "cancelled"
                run.final_message = "Task halted."
                step.status = "cancelled"
                run.updated_at = utc_now_iso()
                await self._emit("automation_task_updated", run.model_dump(mode="json"))
                return

            run.current_step_index = idx
            step.status = "running"
            run.status = "running"
            run.updated_at = utc_now_iso()
            await self._emit("automation_task_updated", run.model_dump(mode="json"))

            # Enforce explicit per-step confirmation before executing medium/high-risk steps
            already_confirmed = pre_approved_step_id == step.step_id
            needs_confirm, risk = self.permissions.requires_confirmation(step.tool, step.arguments, prefs)
            if needs_confirm and not already_confirmed:
                conf = self.permissions.create_confirmation(
                    tool=step.tool,
                    arguments=step.arguments,
                    risk_level=risk,
                    title=f"Approve Step {idx + 1}: {step.tool.value.replace('_', ' ').title()}",
                    summary=step.description,
                    task_id=run.task_id,
                    step_id=step.step_id,
                    target=str(
                        step.arguments.get("path")
                        or step.arguments.get("url")
                        or step.arguments.get("window_title")
                        or step.arguments.get("app_name")
                        or ""
                    )
                    or None,
                )
                step.status = "awaiting_confirmation"
                run.status = "awaiting_confirmation"
                run.pending_confirmation = conf
                run.updated_at = utc_now_iso()
                await self._emit("automation_confirmation_required", conf.model_dump(mode="json"))
                await self._emit("automation_task_updated", run.model_dump(mode="json"))

                if not wait_for_confirmations:
                    return

                fut: asyncio.Future[bool] = loop.create_future()
                self._confirmation_waiters[conf.confirmation_id] = fut
                try:
                    approved = await asyncio.wait_for(fut, timeout=180.0)
                except asyncio.TimeoutError:
                    approved = False
                finally:
                    self._confirmation_waiters.pop(conf.confirmation_id, None)
                    run.pending_confirmation = None

                if not approved:
                    step.status = "cancelled"
                    run.status = "cancelled"
                    run.final_message = f"Cancelled because confirmation for '{step.description}' was denied or timed out."
                    for rem in run.steps[idx + 1 :]:
                        rem.status = "skipped"
                    run.updated_at = utc_now_iso()
                    await self._emit("automation_task_updated", run.model_dump(mode="json"))
                    return

                already_confirmed = True
                step.status = "running"
                run.status = "running"
                run.updated_at = utc_now_iso()
                await self._emit("automation_task_updated", run.model_dump(mode="json"))

            # Execute step with bounded retry for recoverable failures
            max_attempts = max(1, min(step.max_retries + 1, 3))
            last_res: Optional[ToolExecutionResult] = None
            for attempt in range(max_attempts):
                step.attempts = attempt + 1
                res = await self.execute_tool(
                    tool_name=step.tool.value,
                    arguments=step.arguments,
                    source=source,
                    task_id=run.task_id,
                    step_id=step.step_id,
                    already_confirmed=already_confirmed,
                )
                last_res = res
                if res.ok:
                    break
                if res.error_code in (
                    "capability_disabled",
                    "platform_unsupported",
                    "protected_process_blocked",
                    "protected_os_path",
                    "protected_path",
                    "outside_allowed_roots",
                    "disallowed_url_scheme",
                    "local_url_blocked",
                    "captcha_bypass_forbidden",
                    "sensitive_form_requires_confirmation",
                    "cancelled",
                ):
                    break
                if attempt + 1 < max_attempts:
                    await asyncio.sleep(0.3)

            assert last_res is not None
            if last_res.ok:
                step.status = "completed"
                step.result_summary = last_res.summary
                step.result_data = last_res.data
            else:
                step.status = "cancelled" if last_res.status == "cancelled" else "failed"
                step.error_code = last_res.error_code
                step.error_detail = last_res.summary
                run.status = "cancelled" if last_res.status == "cancelled" else "failed"
                run.error_detail = last_res.summary
                run.final_message = last_res.summary
                for rem in run.steps[idx + 1 :]:
                    if rem.depends_on_previous:
                        rem.status = "skipped"
                run.updated_at = utc_now_iso()
                await self._emit("automation_task_updated", run.model_dump(mode="json"))
                return

            run.updated_at = utc_now_iso()
            await self._emit("automation_task_updated", run.model_dump(mode="json"))

        run.status = "completed"
        summaries = [s.result_summary for s in run.steps if s.result_summary]
        run.final_message = summaries[-1] if summaries else "Task completed."
        run.updated_at = utc_now_iso()
        await self._emit("automation_task_updated", run.model_dump(mode="json"))

    async def try_handle_voice_or_chat_command(
        self,
        text: str,
        *,
        source: str = "voice",
    ) -> Optional[dict[str, Any]]:
        """
        Inspect a natural-language utterance from Voice Pipeline or Chat.
        Only intercepts genuine desktop/screen/environment/browser/file automation intents;
        returns None for ordinary conversational questions so normal AI Brain handles them!
        """
        if not looks_like_automation_intent(text):
            return None

        # Run deterministic planner first so conversational false triggers NEVER hijack chat
        prefs, _ = self.db.load_preferences()
        det = self.planner.plan_deterministic(text, prefs=prefs)
        if det is None:
            return None

        run = await self.plan_and_run_task(
            goal=text,
            execute=True,
            source=source,
            allow_ai_planner=False,
            wait_for_confirmations=True,
        )
        return {
            "handled": True,
            "task": run.model_dump(mode="json"),
            "reply_text": run.final_message or run.error_detail or run.summary,
            "ok": run.status == "completed",
        }
