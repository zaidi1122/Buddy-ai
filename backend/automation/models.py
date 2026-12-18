from __future__ import annotations

from enum import Enum
from typing import Any, Optional
from pydantic import BaseModel, Field


class RiskLevel(str, Enum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"


class ToolName(str, Enum):
    GET_SYSTEM_INFO = "get_system_info"
    GET_ACTIVE_WINDOW = "get_active_window"
    LIST_WINDOWS = "list_windows"
    LIST_PROCESSES = "list_processes"
    LIST_INSTALLED_APPS = "list_installed_apps"
    CAPTURE_SCREEN = "capture_screen"
    ANALYZE_SCREEN = "analyze_screen"
    INSPECT_UI_ELEMENTS = "inspect_ui_elements"
    UI_CLICK = "ui_click"
    UI_ENTER_TEXT = "ui_enter_text"
    UI_SELECT_OPTION = "ui_select_option"
    UI_SCROLL = "ui_scroll"
    MOUSE_MOVE = "mouse_move"
    MOUSE_CLICK = "mouse_click"
    MOUSE_SCROLL = "mouse_scroll"
    KEYBOARD_TYPE = "keyboard_type"
    KEYBOARD_HOTKEY = "keyboard_hotkey"
    OPEN_APPLICATION = "open_application"
    OPEN_FILE_OR_FOLDER = "open_file_or_folder"
    FOCUS_WINDOW = "focus_window"
    MINIMIZE_WINDOW = "minimize_window"
    MAXIMIZE_WINDOW = "maximize_window"
    RESTORE_WINDOW = "restore_window"
    CLOSE_WINDOW = "close_window"
    OPEN_WINDOWS_SETTINGS = "open_windows_settings"
    OPEN_SYSTEM_UTILITY = "open_system_utility"
    SET_VOLUME = "set_volume"
    SET_BRIGHTNESS = "set_brightness"
    TERMINATE_PROCESS = "terminate_process"
    BROWSER_NAVIGATE = "browser_navigate"
    BROWSER_NEW_TAB = "browser_new_tab"
    BROWSER_READ_PAGE = "browser_read_page"
    BROWSER_CLICK = "browser_click"
    BROWSER_FILL = "browser_fill"
    BROWSER_SEARCH = "browser_search"
    BROWSER_CLOSE = "browser_close"
    LIST_DIRECTORY = "list_directory"
    SEARCH_FILES = "search_files"
    READ_TEXT_FILE = "read_text_file"
    CREATE_FOLDER = "create_folder"
    CREATE_TEXT_FILE = "create_text_file"
    RENAME_PATH = "rename_path"
    COPY_PATH = "copy_path"
    MOVE_PATH = "move_path"
    DELETE_PATH = "delete_path"


class ToolSpec(BaseModel):
    tool: ToolName
    label: str
    description: str
    risk_level: RiskLevel
    category: str
    requires_windows: bool = False


class ActionStep(BaseModel):
    step_id: str
    tool: ToolName
    description: str
    arguments: dict[str, Any] = Field(default_factory=dict)
    risk_level: RiskLevel = RiskLevel.LOW
    requires_confirmation: bool = False
    depends_on_previous: bool = True
    max_retries: int = 1
    status: str = "pending"
    attempts: int = 0
    result_summary: Optional[str] = None
    result_data: Optional[dict[str, Any]] = None
    error_code: Optional[str] = None
    error_detail: Optional[str] = None


class TaskPlan(BaseModel):
    goal: str
    summary: str
    steps: list[ActionStep] = Field(default_factory=list)
    clarification_needed: bool = False
    clarification_question: Optional[str] = None


class ConfirmationRequest(BaseModel):
    confirmation_id: str
    tool: ToolName
    arguments: dict[str, Any] = Field(default_factory=dict)
    risk_level: RiskLevel
    title: str
    summary: str
    target: Optional[str] = None
    task_id: Optional[str] = None
    step_id: Optional[str] = None
    expires_at: str
    created_at: str


class TaskRunSnapshot(BaseModel):
    task_id: str
    goal: str
    source: str
    status: str
    summary: str
    current_step_index: int = 0
    total_steps: int = 0
    steps: list[ActionStep] = Field(default_factory=list)
    pending_confirmation: Optional[ConfirmationRequest] = None
    clarification_question: Optional[str] = None
    final_message: Optional[str] = None
    error_detail: Optional[str] = None
    created_at: str
    updated_at: str


class WindowInfo(BaseModel):
    handle: int
    title: str
    process_name: str
    pid: int
    is_minimized: bool = False
    is_maximized: bool = False
    is_active: bool = False
    bounds: dict[str, int] = Field(default_factory=dict)


class ProcessEntry(BaseModel):
    pid: int
    name: str
    username: Optional[str] = None
    cpu_percent: float = 0.0
    memory_mb: float = 0.0
    status: str = "running"
    is_protected: bool = False


class InstalledAppEntry(BaseModel):
    name: str
    executable_path: str
    source: str
    publisher: Optional[str] = None


class ScreenCaptureResult(BaseModel):
    capture_id: str
    scope: str
    window_label: Optional[str] = None
    width: int
    height: int
    mime_type: str = "image/png"
    preview_base64: Optional[str] = None
    captured_at: str


class ToolExecutionResult(BaseModel):
    ok: bool
    tool: str
    status: str
    summary: str
    data: Optional[dict[str, Any]] = None
    confirmation: Optional[ConfirmationRequest] = None
    error_code: Optional[str] = None
    error_detail: Optional[str] = None
