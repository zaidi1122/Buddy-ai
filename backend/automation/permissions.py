from __future__ import annotations

from datetime import datetime, timedelta, timezone
import uuid
from typing import Optional

from ..models import BuddyPreferences
from .models import RiskLevel, ToolName, ToolSpec, ConfirmationRequest

TOOL_REGISTRY: dict[ToolName, ToolSpec] = {
    ToolName.GET_SYSTEM_INFO: ToolSpec(
        tool=ToolName.GET_SYSTEM_INFO,
        label="Get System Info",
        description="Retrieve operating system, CPU, memory, disk, and network summary.",
        risk_level=RiskLevel.LOW,
        category="Environment",
    ),
    ToolName.GET_ACTIVE_WINDOW: ToolSpec(
        tool=ToolName.GET_ACTIVE_WINDOW,
        label="Get Active Window",
        description="Inspect the currently focused foreground window.",
        risk_level=RiskLevel.LOW,
        category="Windows Control",
    ),
    ToolName.LIST_WINDOWS: ToolSpec(
        tool=ToolName.LIST_WINDOWS,
        label="List Windows",
        description="List all visible open windows on the desktop.",
        risk_level=RiskLevel.LOW,
        category="Windows Control",
    ),
    ToolName.LIST_PROCESSES: ToolSpec(
        tool=ToolName.LIST_PROCESSES,
        label="List Processes",
        description="List running system processes sorted by memory or CPU usage.",
        risk_level=RiskLevel.LOW,
        category="Process Control",
    ),
    ToolName.LIST_INSTALLED_APPS: ToolSpec(
        tool=ToolName.LIST_INSTALLED_APPS,
        label="List Installed Apps",
        description="Discover installed applications and trusted shortcuts.",
        risk_level=RiskLevel.LOW,
        category="Environment",
    ),
    ToolName.CAPTURE_SCREEN: ToolSpec(
        tool=ToolName.CAPTURE_SCREEN,
        label="Capture Screen",
        description="Capture screenshot of full screen or selected window.",
        risk_level=RiskLevel.MEDIUM,
        category="Screen Vision",
    ),
    ToolName.ANALYZE_SCREEN: ToolSpec(
        tool=ToolName.ANALYZE_SCREEN,
        label="Analyze Screen with Gemini",
        description="Capture screenshot and inspect visual context using Google Gemini multimodal vision.",
        risk_level=RiskLevel.MEDIUM,
        category="Screen Vision",
    ),
    ToolName.INSPECT_UI_ELEMENTS: ToolSpec(
        tool=ToolName.INSPECT_UI_ELEMENTS,
        label="Inspect UI Elements",
        description="Inspect accessible UI Automation tree elements of a window.",
        risk_level=RiskLevel.LOW,
        category="Windows Control",
        requires_windows=True,
    ),
    ToolName.UI_CLICK: ToolSpec(
        tool=ToolName.UI_CLICK,
        label="UI Click",
        description="Click a named control in a target window using Windows UI Automation.",
        risk_level=RiskLevel.MEDIUM,
        category="Windows Control",
        requires_windows=True,
    ),
    ToolName.UI_ENTER_TEXT: ToolSpec(
        tool=ToolName.UI_ENTER_TEXT,
        label="UI Enter Text",
        description="Enter text into a target window control.",
        risk_level=RiskLevel.MEDIUM,
        category="Windows Control",
        requires_windows=True,
    ),
    ToolName.UI_SELECT_OPTION: ToolSpec(
        tool=ToolName.UI_SELECT_OPTION,
        label="UI Select Option",
        description="Select an option in a dropdown or list control.",
        risk_level=RiskLevel.MEDIUM,
        category="Windows Control",
        requires_windows=True,
    ),
    ToolName.UI_SCROLL: ToolSpec(
        tool=ToolName.UI_SCROLL,
        label="UI Scroll",
        description="Scroll a window UI control view.",
        risk_level=RiskLevel.LOW,
        category="Windows Control",
        requires_windows=True,
    ),
    ToolName.MOUSE_MOVE: ToolSpec(
        tool=ToolName.MOUSE_MOVE,
        label="Mouse Move",
        description="Move mouse cursor to coordinates (x, y).",
        risk_level=RiskLevel.MEDIUM,
        category="Mouse & Keyboard",
    ),
    ToolName.MOUSE_CLICK: ToolSpec(
        tool=ToolName.MOUSE_CLICK,
        label="Mouse Click",
        description="Perform mouse click at coordinates or current position.",
        risk_level=RiskLevel.MEDIUM,
        category="Mouse & Keyboard",
    ),
    ToolName.MOUSE_SCROLL: ToolSpec(
        tool=ToolName.MOUSE_SCROLL,
        label="Mouse Scroll",
        description="Scroll mouse wheel at current or specified position.",
        risk_level=RiskLevel.LOW,
        category="Mouse & Keyboard",
    ),
    ToolName.KEYBOARD_TYPE: ToolSpec(
        tool=ToolName.KEYBOARD_TYPE,
        label="Keyboard Type",
        description="Type text string into the active window.",
        risk_level=RiskLevel.MEDIUM,
        category="Mouse & Keyboard",
    ),
    ToolName.KEYBOARD_HOTKEY: ToolSpec(
        tool=ToolName.KEYBOARD_HOTKEY,
        label="Keyboard Hotkey",
        description="Press keyboard shortcut combination (e.g., ['ctrl', 'c']).",
        risk_level=RiskLevel.MEDIUM,
        category="Mouse & Keyboard",
    ),
    ToolName.OPEN_APPLICATION: ToolSpec(
        tool=ToolName.OPEN_APPLICATION,
        label="Open Application",
        description="Launch an application via trusted alias or executable path.",
        risk_level=RiskLevel.MEDIUM,
        category="App Management",
    ),
    ToolName.OPEN_FILE_OR_FOLDER: ToolSpec(
        tool=ToolName.OPEN_FILE_OR_FOLDER,
        label="Open File or Folder",
        description="Open file or folder path with system default handler.",
        risk_level=RiskLevel.MEDIUM,
        category="File Management",
    ),
    ToolName.FOCUS_WINDOW: ToolSpec(
        tool=ToolName.FOCUS_WINDOW,
        label="Focus Window",
        description="Bring target window to foreground focus.",
        risk_level=RiskLevel.LOW,
        category="Windows Control",
    ),
    ToolName.MINIMIZE_WINDOW: ToolSpec(
        tool=ToolName.MINIMIZE_WINDOW,
        label="Minimize Window",
        description="Minimize target window.",
        risk_level=RiskLevel.LOW,
        category="Windows Control",
    ),
    ToolName.MAXIMIZE_WINDOW: ToolSpec(
        tool=ToolName.MAXIMIZE_WINDOW,
        label="Maximize Window",
        description="Maximize target window.",
        risk_level=RiskLevel.LOW,
        category="Windows Control",
    ),
    ToolName.RESTORE_WINDOW: ToolSpec(
        tool=ToolName.RESTORE_WINDOW,
        label="Restore Window",
        description="Restore minimized/maximized window.",
        risk_level=RiskLevel.LOW,
        category="Windows Control",
    ),
    ToolName.CLOSE_WINDOW: ToolSpec(
        tool=ToolName.CLOSE_WINDOW,
        label="Close Window",
        description="Close target window gracefully.",
        risk_level=RiskLevel.MEDIUM,
        category="Windows Control",
    ),
    ToolName.OPEN_WINDOWS_SETTINGS: ToolSpec(
        tool=ToolName.OPEN_WINDOWS_SETTINGS,
        label="Open Windows Settings",
        description="Open allowlisted Windows Settings URI page.",
        risk_level=RiskLevel.LOW,
        category="System Utilities",
    ),
    ToolName.OPEN_SYSTEM_UTILITY: ToolSpec(
        tool=ToolName.OPEN_SYSTEM_UTILITY,
        label="Open System Utility",
        description="Open allowlisted system utility (e.g., notepad, calc, taskmgr).",
        risk_level=RiskLevel.MEDIUM,
        category="System Utilities",
    ),
    ToolName.SET_VOLUME: ToolSpec(
        tool=ToolName.SET_VOLUME,
        label="Set Volume",
        description="Adjust system audio volume level or mute state.",
        risk_level=RiskLevel.LOW,
        category="System Utilities",
    ),
    ToolName.SET_BRIGHTNESS: ToolSpec(
        tool=ToolName.SET_BRIGHTNESS,
        label="Set Brightness",
        description="Adjust display screen brightness percentage.",
        risk_level=RiskLevel.LOW,
        category="System Utilities",
    ),
    ToolName.TERMINATE_PROCESS: ToolSpec(
        tool=ToolName.TERMINATE_PROCESS,
        label="Terminate Process",
        description="Terminate process by PID or name (guarded by critical OS denylist).",
        risk_level=RiskLevel.HIGH,
        category="Process Control",
    ),
    ToolName.BROWSER_NAVIGATE: ToolSpec(
        tool=ToolName.BROWSER_NAVIGATE,
        label="Browser Navigate",
        description="Navigate automated browser to a safe URL.",
        risk_level=RiskLevel.MEDIUM,
        category="Browser",
    ),
    ToolName.BROWSER_NEW_TAB: ToolSpec(
        tool=ToolName.BROWSER_NEW_TAB,
        label="Browser New Tab",
        description="Open new browser tab optionally with URL.",
        risk_level=RiskLevel.LOW,
        category="Browser",
    ),
    ToolName.BROWSER_READ_PAGE: ToolSpec(
        tool=ToolName.BROWSER_READ_PAGE,
        label="Browser Read Page",
        description="Read text content of current browser page.",
        risk_level=RiskLevel.LOW,
        category="Browser",
    ),
    ToolName.BROWSER_CLICK: ToolSpec(
        tool=ToolName.BROWSER_CLICK,
        label="Browser Click Element",
        description="Click element matching CSS selector in browser.",
        risk_level=RiskLevel.MEDIUM,
        category="Browser",
    ),
    ToolName.BROWSER_FILL: ToolSpec(
        tool=ToolName.BROWSER_FILL,
        label="Browser Fill Field",
        description="Fill form input field matching CSS selector.",
        risk_level=RiskLevel.MEDIUM,
        category="Browser",
    ),
    ToolName.BROWSER_SEARCH: ToolSpec(
        tool=ToolName.BROWSER_SEARCH,
        label="Browser Search Web",
        description="Search web via search engine.",
        risk_level=RiskLevel.MEDIUM,
        category="Browser",
    ),
    ToolName.BROWSER_CLOSE: ToolSpec(
        tool=ToolName.BROWSER_CLOSE,
        label="Browser Close",
        description="Close browser session.",
        risk_level=RiskLevel.LOW,
        category="Browser",
    ),
    ToolName.LIST_DIRECTORY: ToolSpec(
        tool=ToolName.LIST_DIRECTORY,
        label="List Directory",
        description="List files and folders in directory path.",
        risk_level=RiskLevel.LOW,
        category="File Management",
    ),
    ToolName.SEARCH_FILES: ToolSpec(
        tool=ToolName.SEARCH_FILES,
        label="Search Files",
        description="Search files matching name or extension.",
        risk_level=RiskLevel.LOW,
        category="File Management",
    ),
    ToolName.READ_TEXT_FILE: ToolSpec(
        tool=ToolName.READ_TEXT_FILE,
        label="Read Text File",
        description="Read text file contents.",
        risk_level=RiskLevel.LOW,
        category="File Management",
    ),
    ToolName.CREATE_FOLDER: ToolSpec(
        tool=ToolName.CREATE_FOLDER,
        label="Create Folder",
        description="Create folder path.",
        risk_level=RiskLevel.MEDIUM,
        category="File Management",
    ),
    ToolName.CREATE_TEXT_FILE: ToolSpec(
        tool=ToolName.CREATE_TEXT_FILE,
        label="Create Text File",
        description="Create or overwrite text file with content.",
        risk_level=RiskLevel.MEDIUM,
        category="File Management",
    ),
    ToolName.RENAME_PATH: ToolSpec(
        tool=ToolName.RENAME_PATH,
        label="Rename Path",
        description="Rename file or folder.",
        risk_level=RiskLevel.MEDIUM,
        category="File Management",
    ),
    ToolName.COPY_PATH: ToolSpec(
        tool=ToolName.COPY_PATH,
        label="Copy Path",
        description="Copy file or folder.",
        risk_level=RiskLevel.MEDIUM,
        category="File Management",
    ),
    ToolName.MOVE_PATH: ToolSpec(
        tool=ToolName.MOVE_PATH,
        label="Move Path",
        description="Move file or folder.",
        risk_level=RiskLevel.MEDIUM,
        category="File Management",
    ),
    ToolName.DELETE_PATH: ToolSpec(
        tool=ToolName.DELETE_PATH,
        label="Delete Path",
        description="Delete file or folder path.",
        risk_level=RiskLevel.HIGH,
        category="File Management",
    ),
}


class PermissionManager:
    """
    Manages risk tiers, capability toggles, and per-step confirmation tokens.
    """

    def __init__(self) -> None:
        self._pending_confirmations: dict[str, ConfirmationRequest] = {}
        self._approved_tokens: set[str] = set()

    def check_category_enabled(self, tool: ToolName, prefs: BuddyPreferences) -> Optional[str]:
        spec = TOOL_REGISTRY.get(tool)
        if spec is None:
            return f"Unknown tool '{tool.value}'."

        cat = spec.category
        if cat == "Screen Vision" and not prefs.automation.screenAnalysisEnabled:
            return "Screen Analysis capability is disabled in Settings -> Automation & Safety."
        if cat in ("Windows Control", "Mouse & Keyboard", "App Management", "System Utilities") and not prefs.automation.desktopControlEnabled:
            return "Desktop Control capability is disabled in Settings -> Automation & Safety."
        if cat == "Browser" and not prefs.automation.browserAutomationEnabled:
            return "Browser Automation capability is disabled in Settings -> Automation & Safety."
        if cat == "File Management" and not prefs.automation.fileManagementEnabled:
            return "File Management capability is disabled in Settings -> Automation & Safety."
        if cat == "Process Control" and not prefs.automation.processControlEnabled:
            return "Process Control capability is disabled in Settings -> Automation & Safety."
        return None

    def compute_effective_risk(self, tool: ToolName, args: dict[str, Any]) -> RiskLevel:
        spec = TOOL_REGISTRY.get(tool)
        if spec is None:
            return RiskLevel.HIGH
        base = spec.risk_level
        # Upgrade certain destructive arguments to High risk
        if tool == ToolName.DELETE_PATH:
            return RiskLevel.HIGH
        if tool == ToolName.TERMINATE_PROCESS:
            return RiskLevel.HIGH
        if tool == ToolName.BROWSER_CLICK or tool == ToolName.BROWSER_FILL:
            if "password" in str(args).lower() or "pay" in str(args).lower():
                return RiskLevel.HIGH
        return base

    def requires_confirmation(self, tool: ToolName, args: dict[str, Any], prefs: BuddyPreferences) -> tuple[bool, RiskLevel]:
        risk = self.compute_effective_risk(tool, args)
        if risk == RiskLevel.HIGH and prefs.automation.requireConfirmHighRisk:
            return True, RiskLevel.HIGH
        if risk == RiskLevel.MEDIUM and prefs.automation.requireConfirmMediumRisk:
            return True, RiskLevel.MEDIUM
        return False, risk

    def create_confirmation(
        self,
        *,
        tool: ToolName,
        arguments: dict[str, Any],
        risk_level: RiskLevel,
        title: str,
        summary: str,
        task_id: Optional[str] = None,
        step_id: Optional[str] = None,
        target: Optional[str] = None,
    ) -> ConfirmationRequest:
        cid = f"conf-{uuid.uuid4().hex[:10]}"
        now = datetime.now(timezone.utc)
        req = ConfirmationRequest(
            confirmation_id=cid,
            tool=tool,
            arguments=arguments,
            risk_level=risk_level,
            title=title,
            summary=summary,
            target=target,
            task_id=task_id,
            step_id=step_id,
            expires_at=(now + timedelta(minutes=5)).isoformat(),
            created_at=now.isoformat(),
        )
        self._pending_confirmations[cid] = req
        return req

    def resolve_confirmation(self, confirmation_id: str, *, approved: bool) -> Optional[ConfirmationRequest]:
        req = self._pending_confirmations.pop(confirmation_id, None)
        if req is None:
            return None
        if approved:
            self._approved_tokens.add(confirmation_id)
        return req

    def consume_approved_token(self, confirmation_id: Optional[str], tool: ToolName) -> bool:
        if confirmation_id and confirmation_id in self._approved_tokens:
            self._approved_tokens.discard(confirmation_id)
            return True
        return False

    def list_pending(self) -> list[ConfirmationRequest]:
        return list(self._pending_confirmations.values())

    def cancel_all_pending(self) -> int:
        count = len(self._pending_confirmations)
        self._pending_confirmations.clear()
        return count
