from __future__ import annotations

from enum import Enum
from typing import Any, Literal, Optional
from pydantic import BaseModel, ConfigDict, Field, field_validator


class AssistantState(str, Enum):
    READY = "ready"
    STANDBY = "standby"
    LISTENING = "listening"
    PROCESSING = "processing"
    SPEAKING = "speaking"
    PAUSED = "paused"
    EMERGENCY_STOPPED = "emergency_stopped"
    BACKEND_ERROR = "backend_error"


class LogCategory(str, Enum):
    SYSTEM = "System"
    AI = "AI Brain"
    MICROPHONE = "Microphone"
    EMERGENCY = "Emergency"
    NAVIGATION = "Navigation"
    SCREEN_ANALYZE = "Screen Analyze"
    SETTINGS = "Settings"
    CREDENTIALS = "Credentials"
    DATABASE = "Database"
    AUTOMATION = "Automation"



class LogStatus(str, Enum):
    SUCCESS = "success"
    WARNING = "warning"
    ERROR = "error"
    INFO = "info"


class CredentialProviderKey(str, Enum):
    GEMINI = "gemini"
    GROQ = "groq"
    AZURE_TTS = "azure_tts"
    ELEVENLABS = "elevenlabs"
    CUSTOM_API = "custom_api"


class AiBrainProvider(str, Enum):
    GOOGLE_GEMINI = "google_gemini"
    CUSTOM_API = "custom_api"


class TtsProvider(str, Enum):
    AZURE = "azure"
    ELEVENLABS = "elevenlabs"


class CustomAuthType(str, Enum):
    BEARER = "bearer"
    API_KEY_HEADER = "api_key_header"
    QUERY_PARAM = "query_param"
    CUSTOM_HEADER = "custom_header"
    NONE = "none"


class CustomRequestFormat(str, Enum):
    CHAT_COMPLETIONS = "chat_completions"
    PROMPT_JSON = "prompt_json"
    GEMINI_COMPATIBLE = "gemini_compatible"


class CustomResponseFormat(str, Enum):
    AUTO = "auto"
    JSON_PATH = "json_path"
    PLAIN_TEXT = "plain_text"


class ThemeMode(str, Enum):
    DARK = "dark"
    LIGHT = "light"


class AiBrainPreferences(BaseModel):
    model_config = ConfigDict(extra="ignore")
    provider: AiBrainProvider = AiBrainProvider.GOOGLE_GEMINI
    geminiModel: str = Field(default="gemini-3.5-flash-lite", min_length=1, max_length=120)
    temperature: float = Field(default=0.7, ge=0.0, le=2.0)
    maxOutputTokens: int = Field(default=2048, ge=64, le=8192)
    requestTimeoutSeconds: int = Field(default=45, ge=5, le=180)
    streamingEnabled: bool = True
    autoFallbackEnabled: bool = False
    fallbackProvider: Optional[AiBrainProvider] = None

    @field_validator("geminiModel")
    @classmethod
    def validate_gemini_model(cls, v: str) -> str:
        cleaned = v.strip()
        if not cleaned or any(ch.isspace() for ch in cleaned):
            raise ValueError("Gemini model identifier must be non-empty and contain no spaces.")
        return cleaned


class SttPreferences(BaseModel):
    model_config = ConfigDict(extra="ignore")
    provider: Literal["groq"] = "groq"
    whisperModel: str = Field(default="whisper-large-v3", min_length=1, max_length=120)


class AzureTtsPreferences(BaseModel):
    model_config = ConfigDict(extra="ignore")
    region: str = Field(default="eastus", min_length=1, max_length=64)
    voice: str = Field(default="ur-PK-AsadNeural", min_length=1, max_length=120)
    speakingRate: float = Field(default=1.0, ge=0.5, le=2.0)
    pitchPercent: int = Field(default=0, ge=-30, le=30)
    expressiveStyle: str = Field(default="auto", min_length=1, max_length=40)
    styleDegree: float = Field(default=1.0, ge=0.5, le=2.0)

    @field_validator("region")
    @classmethod
    def validate_region(cls, v: str) -> str:
        cleaned = v.strip()
        if not cleaned or any(ch.isspace() for ch in cleaned):
            raise ValueError("Azure region must be non-empty and cannot contain spaces.")
        return cleaned


class ElevenLabsTtsPreferences(BaseModel):
    model_config = ConfigDict(extra="ignore")
    voice: str = Field(default="Rachel", min_length=1, max_length=120)
    model: str = Field(default="eleven_multilingual_v2", min_length=1, max_length=120)
    stability: float = Field(default=0.5, ge=0.0, le=1.0)
    similarityBoost: float = Field(default=0.75, ge=0.0, le=1.0)
    style: float = Field(default=0.0, ge=0.0, le=1.0)
    useSpeakerBoost: bool = True
    speed: float = Field(default=1.0, ge=0.7, le=1.2)

    @field_validator("voice")
    @classmethod
    def validate_voice(cls, v: str) -> str:
        cleaned = v.strip()
        if not cleaned:
            raise ValueError("ElevenLabs voice or Voice ID cannot be empty.")
        return cleaned


class TtsPreferences(BaseModel):
    model_config = ConfigDict(extra="ignore")
    provider: TtsProvider = TtsProvider.AZURE
    azure: AzureTtsPreferences = Field(default_factory=AzureTtsPreferences)
    elevenlabs: ElevenLabsTtsPreferences = Field(default_factory=ElevenLabsTtsPreferences)
    outputDeviceId: str = Field(default="default", min_length=1, max_length=120)
    autoSpeakVoiceReplies: bool = True
    autoSpeakChatReplies: bool = False
    autoFallbackEnabled: bool = False
    fallbackProvider: Optional[TtsProvider] = None


class CustomApiPreferences(BaseModel):
    model_config = ConfigDict(extra="ignore")
    enabled: bool = True
    providerName: str = Field(default="", max_length=120)
    baseUrl: str = Field(default="", max_length=512)
    modelId: str = Field(default="", max_length=160)
    authType: CustomAuthType = CustomAuthType.BEARER
    customAuthHeader: str = Field(default="X-Custom-Auth", max_length=80)
    requestFormat: CustomRequestFormat = CustomRequestFormat.CHAT_COMPLETIONS
    responseFormat: CustomResponseFormat = CustomResponseFormat.AUTO
    responseJsonPath: str = Field(default="", max_length=200)
    streamingSupported: bool = True
    timeoutSeconds: int = Field(default=45, ge=5, le=180)
    temperature: float = Field(default=0.7, ge=0.0, le=2.0)
    maxTokens: int = Field(default=2048, ge=64, le=8192)
    allowLocalEndpoints: bool = False

    @field_validator("baseUrl")
    @classmethod
    def validate_base_url(cls, v: str) -> str:
        cleaned = v.strip()
        if not cleaned:
            return ""
        if not (cleaned.startswith("http://") or cleaned.startswith("https://")):
            raise ValueError("Base URL must begin with http:// or https://.")
        return cleaned


class GeneralPreferences(BaseModel):
    model_config = ConfigDict(extra="ignore")
    launchOnStartup: bool = False
    startMinimized: bool = False
    initialState: Literal["standby", "mic_off"] = "standby"
    theme: ThemeMode = ThemeMode.DARK
    reducedMotionOrb: bool = False
    compactLogDensity: bool = False
    defaultVoiceLanguage: str = Field(default="en-US", min_length=2, max_length=24)
    wakePhraseSensitivity: Literal["low", "balanced", "high"] = "balanced"
    confirmClearLogs: bool = True
    confirmEmergencyRearm: bool = True
    enableFutureMemory: bool = False
    memoryRetention: Literal["session", "30_days", "indefinite"] = "session"


class VoicePreferences(BaseModel):
    model_config = ConfigDict(extra="ignore")
    wakeWordEnabled: bool = True
    standbyListeningEnabled: bool = True
    selectedDeviceId: str = Field(default="default", min_length=1, max_length=120)
    languageMode: Literal["auto", "ur", "en"] = "auto"
    silenceDurationMs: int = Field(default=1200, ge=400, le=4000)
    listeningTimeoutSeconds: int = Field(default=12, ge=3, le=45)
    wakeSensitivity: Literal["low", "balanced", "high"] = "balanced"
    activationResponse: str = Field(default="Yes, I'm listening.", min_length=1, max_length=120)
    noiseSuppression: bool = True
    autoGainControl: bool = True

    @field_validator("activationResponse")
    @classmethod
    def validate_activation_response(cls, v: str) -> str:
        cleaned = v.strip()
        return cleaned or "Yes, I'm listening."


class TrustedAppAlias(BaseModel):
    model_config = ConfigDict(extra="ignore")
    alias: str = Field(..., min_length=1, max_length=80)
    executable_path: str = Field(..., min_length=1, max_length=512)
    args: list[str] = Field(default_factory=list, max_length=16)

    @field_validator("alias", "executable_path")
    @classmethod
    def validate_non_empty(cls, v: str) -> str:
        cleaned = v.strip()
        if not cleaned:
            raise ValueError("Alias and executable path cannot be empty.")
        return cleaned


class AutomationPreferences(BaseModel):
    model_config = ConfigDict(extra="ignore")
    screenAnalysisEnabled: bool = True
    includeScreenshotPreview: bool = True
    desktopControlEnabled: bool = True
    browserAutomationEnabled: bool = True
    fileManagementEnabled: bool = True
    processControlEnabled: bool = True
    requireConfirmMediumRisk: bool = True
    requireConfirmHighRisk: bool = True
    allowBrowserLocalhost: bool = False
    trustedAppAliases: list[TrustedAppAlias] = Field(default_factory=list, max_length=64)
    allowedFileRoots: list[str] = Field(default_factory=list, max_length=32)


class BuddyPreferences(BaseModel):
    model_config = ConfigDict(extra="ignore")
    aiBrain: AiBrainPreferences = Field(default_factory=AiBrainPreferences)
    stt: SttPreferences = Field(default_factory=SttPreferences)
    tts: TtsPreferences = Field(default_factory=TtsPreferences)
    customApi: CustomApiPreferences = Field(default_factory=CustomApiPreferences)
    general: GeneralPreferences = Field(default_factory=GeneralPreferences)
    voice: VoicePreferences = Field(default_factory=VoicePreferences)
    automation: AutomationPreferences = Field(default_factory=AutomationPreferences)


class PreferencesPatchRequest(BaseModel):
    model_config = ConfigDict(extra="ignore")
    section: Optional[
        Literal["aiBrain", "stt", "tts", "customApi", "general", "voice", "automation"]
    ] = None
    aiBrain: Optional[AiBrainPreferences] = None
    stt: Optional[SttPreferences] = None
    tts: Optional[TtsPreferences] = None
    customApi: Optional[CustomApiPreferences] = None
    general: Optional[GeneralPreferences] = None
    voice: Optional[VoicePreferences] = None
    automation: Optional[AutomationPreferences] = None



class CredentialStatus(BaseModel):
    provider: CredentialProviderKey
    configured: bool
    masked_preview: Optional[str] = None
    backend_name: str
    updated_at: Optional[str] = None


class CredentialSaveRequest(BaseModel):
    api_key: str = Field(..., min_length=1, max_length=1024)

    @field_validator("api_key")
    @classmethod
    def validate_key(cls, v: str) -> str:
        cleaned = v.strip()
        if not cleaned:
            raise ValueError("API key cannot be empty or whitespace.")
        return cleaned


class StateSnapshot(BaseModel):
    state: AssistantState
    mic_enabled: bool
    emergency_stopped: bool
    status_message: str
    emergency_reason: Optional[str] = None
    audio_pipeline_active: bool = False
    phase: str = "phase_6_automation"
    allowed_transitions: list[AssistantState] = Field(default_factory=list)
    updated_at: str


class StateTransitionRequest(BaseModel):
    target_state: AssistantState
    reason: Optional[str] = Field(default=None, max_length=240)


class MicToggleRequest(BaseModel):
    enabled: bool


class EmergencyStopRequest(BaseModel):
    reason: Optional[str] = Field(default="User activated Emergency Stop", max_length=240)


class EmergencyRearmRequest(BaseModel):
    confirmed: bool = True


class LogCreateRequest(BaseModel):
    category: LogCategory
    message: str = Field(..., min_length=1, max_length=1000)
    status: LogStatus = LogStatus.INFO
    error_detail: Optional[str] = Field(default=None, max_length=2000)


class ActivityLogEntry(BaseModel):
    id: str
    timestamp: str
    timestamp_iso: str
    category: LogCategory
    message: str
    status: LogStatus
    error_detail: Optional[str] = None


class ProviderReadiness(BaseModel):
    provider: str
    label: str
    implemented: bool = False
    connected: bool = False
    config_valid: bool
    credentials_stored: bool
    status_text: str
    model: Optional[str] = None
    last_tested_at: Optional[str] = None
    last_error: Optional[str] = None
    issues: list[str] = Field(default_factory=list)


class ScreenAnalyzeRequest(BaseModel):
    scope: Literal["full_screen", "selected_window"] = "full_screen"
    window_label: Optional[str] = Field(default=None, max_length=200)
    prompt: Optional[str] = Field(default=None, max_length=2000)
    monitor_index: int = Field(default=1, ge=0, le=16)


class DatabaseHealth(BaseModel):
    available: bool
    schema_version: int
    path: str
    error: Optional[str] = None


class CredentialStorageHealth(BaseModel):
    available: bool
    backend: str
    is_os_native: bool
    error: Optional[str] = None


class HealthResponse(BaseModel):
    ok: bool
    status: Literal["healthy", "degraded", "error"]
    backend_reachable: bool = True
    phase: str = "Phase 6 — Windows OS Control, Screen Vision & Desktop Automation"
    assistant_state: AssistantState
    mic_enabled: bool
    emergency_stopped: bool
    database: DatabaseHealth
    credential_storage: CredentialStorageHealth
    config_valid: bool
    config_issues: list[str] = Field(default_factory=list)
    providers: dict[str, ProviderReadiness] = Field(default_factory=dict)
    active_ws_connections: int = 0
    startup_warnings: list[str] = Field(default_factory=list)
    timestamp: str
    details: dict[str, Any] = Field(default_factory=dict)


# Phase 3 Conversation & AI Usage Models


class ConversationSummary(BaseModel):
    id: str
    title: str
    provider: Optional[str] = None
    model: Optional[str] = None
    message_count: int = 0
    has_summary: bool = False
    created_at: str
    updated_at: str


class ConversationMessageRecord(BaseModel):
    id: int
    message_uid: str
    conversation_id: str
    role: Literal["user", "assistant"]
    content: str
    provider: Optional[str] = None
    model: Optional[str] = None
    status: Literal["completed", "streaming", "cancelled", "error"] = "completed"
    error_code: Optional[str] = None
    error_detail: Optional[str] = None
    input_tokens: Optional[int] = None
    output_tokens: Optional[int] = None
    total_tokens: Optional[int] = None
    latency_ms: Optional[int] = None
    created_at: str


class ConversationDetail(BaseModel):
    conversation: ConversationSummary
    messages: list[ConversationMessageRecord] = Field(default_factory=list)
    context_summary: Optional[str] = None


class CreateConversationRequest(BaseModel):
    title: Optional[str] = Field(default=None, max_length=120)


class ChatSendRequest(BaseModel):
    conversation_id: Optional[str] = Field(default=None, max_length=80)
    message: str = Field(..., min_length=1, max_length=16000)
    request_id: Optional[str] = Field(default=None, max_length=80)
    stream: bool = True

    @field_validator("message")
    @classmethod
    def validate_message(cls, v: str) -> str:
        cleaned = v.strip()
        if not cleaned:
            raise ValueError("Message cannot be empty or whitespace.")
        return cleaned


class ChatRetryRequest(BaseModel):
    conversation_id: str = Field(..., min_length=1, max_length=80)
    message_id: Optional[int] = None
    request_id: Optional[str] = Field(default=None, max_length=80)
    stream: bool = True


class ChatCancelRequest(BaseModel):
    request_id: Optional[str] = Field(default=None, max_length=80)
    conversation_id: Optional[str] = Field(default=None, max_length=80)


class UsageProviderStats(BaseModel):
    provider: str
    total_requests: int = 0
    succeeded: int = 0
    failed: int = 0
    cancelled: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    total_tokens: int = 0
    tokens_reported_count: int = 0
    last_request_at: Optional[str] = None
    last_model: Optional[str] = None


class UsageEventRecord(BaseModel):
    event_uid: str
    request_id: str
    conversation_id: Optional[str] = None
    provider: str
    model: Optional[str] = None
    operation: str
    status: str
    error_category: Optional[str] = None
    input_tokens: Optional[int] = None
    output_tokens: Optional[int] = None
    total_tokens: Optional[int] = None
    latency_ms: Optional[int] = None
    created_at: str


class UsageSummaryResponse(BaseModel):
    total_requests: int = 0
    succeeded: int = 0
    failed: int = 0
    cancelled: int = 0
    active_requests: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    total_tokens: int = 0
    tokens_reported_count: int = 0
    last_request_at: Optional[str] = None
    by_provider: dict[str, UsageProviderStats] = Field(default_factory=dict)
    recent_errors: dict[str, int] = Field(default_factory=dict)
    recent_events: list[UsageEventRecord] = Field(default_factory=list)


# Phase 4 Voice Control Request Models


class VoiceListenStartRequest(BaseModel):
    conversation_id: Optional[str] = Field(default=None, max_length=80)
    wake_phrase: Optional[str] = Field(default=None, max_length=120)


class VoiceStopRequest(BaseModel):
    return_to_standby: bool = False
    reason: Optional[str] = Field(default=None, max_length=200)


# Phase 5 Text-to-Speech & Audio Output Request Models


class TtsSpeakRequest(BaseModel):
    text: str = Field(..., min_length=1, max_length=12000)
    source: Literal["manual", "ai_response", "activation_response", "task_announcement"] = "manual"
    language_hint: Optional[str] = Field(default=None, max_length=24)
    conversation_id: Optional[str] = Field(default=None, max_length=80)
    wait: bool = False

    @field_validator("text")
    @classmethod
    def validate_tts_text(cls, v: str) -> str:
        cleaned = v.strip()
        if not cleaned:
            raise ValueError("Speech text cannot be empty.")
        return cleaned


class TtsPreviewRequest(BaseModel):
    text: str = Field(..., min_length=1, max_length=1000)
    provider: Optional[Literal["azure", "elevenlabs"]] = None
    voice: Optional[str] = Field(default=None, max_length=120)
    region: Optional[str] = Field(default=None, max_length=64)
    model: Optional[str] = Field(default=None, max_length=120)
    speaking_rate: Optional[float] = Field(default=None, ge=0.5, le=2.0)
    pitch_percent: Optional[int] = Field(default=None, ge=-30, le=30)
    expressive_style: Optional[str] = Field(default=None, max_length=40)


class TtsStopRequest(BaseModel):
    return_to_standby: bool = True
    reason: Optional[str] = Field(default=None, max_length=200)


class TtsPlaybackAckRequest(BaseModel):
    clip_id: str = Field(..., min_length=4, max_length=80)
    status: Literal["started", "completed", "error", "stopped"]
    error_detail: Optional[str] = Field(default=None, max_length=300)


# Phase 6 Desktop Automation, Screen Vision & OS Control Request Models


class AutomationToolExecuteRequest(BaseModel):
    tool: str = Field(..., min_length=1, max_length=100)
    arguments: dict[str, Any] = Field(default_factory=dict)
    confirmation_id: Optional[str] = Field(default=None, max_length=80)
    source: Literal["dashboard", "voice", "planner", "api"] = "dashboard"


class AutomationPlanExecuteRequest(BaseModel):
    goal: str = Field(..., min_length=1, max_length=4000)
    conversation_id: Optional[str] = Field(default=None, max_length=80)
    speak_summary: bool = False
    execute: bool = True

    @field_validator("goal")
    @classmethod
    def validate_goal(cls, v: str) -> str:
        cleaned = v.strip()
        if not cleaned:
            raise ValueError("Task goal cannot be empty.")
        return cleaned


class AutomationConfirmationDecisionRequest(BaseModel):
    approved: bool
    reason: Optional[str] = Field(default=None, max_length=300)


class AutomationCancelRequest(BaseModel):
    task_id: Optional[str] = Field(default=None, max_length=80)
    reason: Optional[str] = Field(default=None, max_length=300)



