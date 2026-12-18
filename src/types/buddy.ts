export enum AssistantStatus {
  READY = 'ready',
  STANDBY = 'standby',
  LISTENING = 'listening',
  PROCESSING = 'processing',
  SPEAKING = 'speaking',
  PAUSED = 'paused',
  MIC_OFF = 'mic_off',
  EMERGENCY_STOPPED = 'emergency_stopped',
  BACKEND_ERROR = 'backend_error',
}

export enum DashboardSection {
  MAIN = 'main',
  SCREEN_ANALYZE = 'screen_analyze',
  ACTIVITY_LOGS = 'activity_logs',
  SETTINGS = 'settings',
}

export enum SettingsTab {
  AI_BRAIN = 'ai_brain',
  SPEECH_TO_TEXT = 'speech_to_text',
  TEXT_TO_SPEECH = 'text_to_speech',
  CUSTOM_API = 'custom_api',
  GENERAL = 'general',
}

export enum LogStatus {
  SUCCESS = 'success',
  WARNING = 'warning',
  ERROR = 'error',
  INFO = 'info',
}

export enum LogCategory {
  SYSTEM = 'System',
  AI = 'AI Brain',
  MICROPHONE = 'Microphone',
  EMERGENCY = 'Emergency',
  NAVIGATION = 'Navigation',
  SCREEN_ANALYZE = 'Screen Analyze',
  SETTINGS = 'Settings',
  CREDENTIALS = 'Credentials',
  DATABASE = 'Database',
}

export interface ActivityLogEntry {
  id: string;
  timestamp: string;
  timestamp_iso?: string;
  category: LogCategory;
  message: string;
  status: LogStatus;
  error_detail?: string | null;
}

export enum CaptureScope {
  FULL_SCREEN = 'full_screen',
  SELECTED_WINDOW = 'selected_window',
}

export enum ScreenAnalysisStatus {
  IDLE = 'idle',
  ERROR_PENDING = 'error_pending',
}

export enum AiBrainProvider {
  GOOGLE_GEMINI = 'google_gemini',
  CUSTOM_API = 'custom_api',
}

export enum TtsProvider {
  AZURE = 'azure',
  ELEVENLABS = 'elevenlabs',
}

export enum CustomAuthType {
  BEARER = 'bearer',
  API_KEY_HEADER = 'api_key_header',
  QUERY_PARAM = 'query_param',
  CUSTOM_HEADER = 'custom_header',
  NONE = 'none',
}

export enum CustomRequestFormat {
  CHAT_COMPLETIONS = 'chat_completions',
  PROMPT_JSON = 'prompt_json',
  GEMINI_COMPATIBLE = 'gemini_compatible',
}

export enum CustomResponseFormat {
  AUTO = 'auto',
  JSON_PATH = 'json_path',
  PLAIN_TEXT = 'plain_text',
}

export enum ThemeMode {
  DARK = 'dark',
  LIGHT = 'light',
}

export type CredentialProviderKey =
  | 'gemini'
  | 'groq'
  | 'azure_tts'
  | 'elevenlabs'
  | 'custom_api';

export interface CredentialStatus {
  provider: CredentialProviderKey;
  configured: boolean;
  masked_preview: string | null;
  backend_name: string;
  updated_at: string | null;
}

export type CredentialStatusMap = Record<CredentialProviderKey, CredentialStatus>;

export interface ProviderReadiness {
  provider: string;
  label: string;
  implemented: boolean;
  connected: boolean;
  config_valid: boolean;
  credentials_stored: boolean;
  status_text: string;
  model?: string | null;
  last_tested_at?: string | null;
  last_error?: string | null;
  issues: string[];
}

export type ProviderReadinessMap = Record<string, ProviderReadiness>;

export interface BackendHealth {
  ok: boolean;
  status: 'healthy' | 'degraded' | 'error';
  backend_reachable: boolean;
  phase: string;
  assistant_state: AssistantStatus;
  mic_enabled: boolean;
  emergency_stopped: boolean;
  database: {
    available: boolean;
    schema_version: number;
    path: string;
    error: string | null;
  };
  credential_storage: {
    available: boolean;
    backend: string;
    is_os_native: boolean;
    error: string | null;
  };
  config_valid: boolean;
  config_issues: string[];
  providers: ProviderReadinessMap;
  active_ws_connections: number;
  startup_warnings: string[];
  timestamp: string;
}

export interface BackendStateSnapshot {
  state: AssistantStatus;
  mic_enabled: boolean;
  emergency_stopped: boolean;
  status_message: string;
  emergency_reason: string | null;
  audio_pipeline_active: boolean;
  phase: string;
  allowed_transitions: AssistantStatus[];
  updated_at: string;
}

export interface AiBrainSettings {
  provider: AiBrainProvider;
  geminiModel: string;
  geminiApiKey: string;
  temperature: number;
  maxOutputTokens: number;
  requestTimeoutSeconds: number;
  streamingEnabled: boolean;
  autoFallbackEnabled: boolean;
  fallbackProvider: AiBrainProvider | null;
}

export interface SttSettings {
  provider: 'groq';
  whisperModel: string;
  groqApiKey: string;
}

export interface AzureTtsSettings {
  apiKey: string;
  region: string;
  voice: string;
  speakingRate: number;
  pitchPercent: number;
  expressiveStyle: string;
  styleDegree: number;
}

export interface ElevenLabsTtsSettings {
  apiKey: string;
  voice: string;
  model: string;
  stability: number;
  similarityBoost: number;
  style: number;
  useSpeakerBoost: boolean;
  speed: number;
}

export interface TtsSettings {
  provider: TtsProvider;
  azure: AzureTtsSettings;
  elevenlabs: ElevenLabsTtsSettings;
  outputDeviceId: string;
  autoSpeakVoiceReplies: boolean;
  autoSpeakChatReplies: boolean;
  autoFallbackEnabled: boolean;
  fallbackProvider: TtsProvider | null;
}

export interface CustomApiSettings {
  enabled: boolean;
  providerName: string;
  baseUrl: string;
  apiKey: string;
  modelId: string;
  authType: CustomAuthType;
  customAuthHeader: string;
  requestFormat: CustomRequestFormat;
  responseFormat: CustomResponseFormat;
  responseJsonPath: string;
  streamingSupported: boolean;
  timeoutSeconds: number;
  temperature: number;
  maxTokens: number;
  allowLocalEndpoints: boolean;
}

export interface GeneralSettings {
  launchOnStartup: boolean;
  startMinimized: boolean;
  initialState: 'standby' | 'mic_off';
  theme: ThemeMode;
  reducedMotionOrb: boolean;
  compactLogDensity: boolean;
  defaultVoiceLanguage: string;
  wakePhraseSensitivity: 'low' | 'balanced' | 'high';
  confirmClearLogs: boolean;
  confirmEmergencyRearm: boolean;
  enableFutureMemory: boolean;
  memoryRetention: 'session' | '30_days' | 'indefinite';
}

export type VoiceStage =
  | 'mic_off'
  | 'mic_on'
  | 'standby'
  | 'wake_word_detected'
  | 'listening'
  | 'transcribing'
  | 'processing'
  | 'speaking'
  | 'paused'
  | 'stopped'
  | 'audio_error';

export interface VoiceDeviceInfo {
  id: string;
  name: string;
  is_default: boolean;
  channels: number;
  sample_rate: number;
  transport: 'portaudio' | 'browser';
  available: boolean;
}

export interface VoiceDevicesResponse {
  platform: string;
  host_audio_available: boolean;
  host_audio_error: string | null;
  has_hardware_input: boolean;
  devices: VoiceDeviceInfo[];
}

export interface SpeechOutputHookPayload {
  event_id: string;
  text: string;
  source: 'activation_response' | 'ai_response' | 'voice_feedback';
  language?: string | null;
  conversation_id?: string | null;
  tts_pending: boolean;
  created_at: string;
}

export interface VoiceStatusSnapshot {
  voice_stage: VoiceStage;
  voice_message: string;
  assistant_state: AssistantStatus;
  mic_enabled: boolean;
  emergency_stopped: boolean;
  capture_active: boolean;
  transport: 'portaudio' | 'browser' | 'none';
  device_id: string;
  device_label: string;
  browser_clients_connected: number;
  wake_word_available: boolean;
  wake_word_error: string | null;
  last_wake_phrase: string | null;
  last_activation_response: string | null;
  last_transcript: string | null;
  last_detected_language: string | null;
  last_command: string | null;
  last_error: string | null;
  audio_rms: number;
  active_conversation_id: string | null;
  phase5_output_hook: SpeechOutputHookPayload | null;
  updated_at: string;
}

export interface VoiceSettings {
  wakeWordEnabled: boolean;
  standbyListeningEnabled: boolean;
  selectedDeviceId: string;
  languageMode: 'auto' | 'ur' | 'en';
  silenceDurationMs: number;
  listeningTimeoutSeconds: number;
  wakeSensitivity: 'low' | 'balanced' | 'high';
  activationResponse: string;
  noiseSuppression: boolean;
  autoGainControl: boolean;
}

export type TtsStage =
  | 'idle'
  | 'generating_speech'
  | 'speaking'
  | 'paused'
  | 'stopped'
  | 'error';

export interface TtsVoiceInfo {
  voice_id: string;
  display_name: string;
  provider: 'azure' | 'elevenlabs';
  locale: string;
  gender?: string | null;
  styles: string[];
  supports_styles: boolean;
  multilingual_note?: string | null;
  verified_languages: string[];
  is_preset: boolean;
}

export interface TtsDeviceInfo {
  id: string;
  name: string;
  is_default: boolean;
  channels: number;
  sample_rate: number;
  transport: 'portaudio' | 'browser';
  available: boolean;
}

export interface TtsDevicesResponse {
  platform: string;
  host_output_available: boolean;
  host_output_error: string | null;
  has_hardware_output: boolean;
  devices: TtsDeviceInfo[];
}

export interface TtsStatusSnapshot {
  tts_stage: TtsStage;
  tts_message: string;
  provider: string;
  voice_id: string;
  active_provider: string | null;
  active_voice_id: string | null;
  output_device_id: string;
  output_transport: 'portaudio' | 'browser' | 'none';
  output_device_label: string;
  is_speaking: boolean;
  is_paused: boolean;
  can_resume: boolean;
  preview_active: boolean;
  current_chunk_index: number;
  total_chunks: number;
  fallback_notice: string | null;
  compatibility_warning: string | null;
  last_error: string | null;
  updated_at: string;
}

export interface TtsPlayClipEvent {
  clip_id: string;
  session_id: string;
  chunk_index: number;
  total_chunks: number;
  mime_type: string;
  url: string;
  is_preview: boolean;
  provider: string;
  voice_id: string;
  text_preview: string;
}

export interface BuddySettingsState {
  aiBrain: AiBrainSettings;
  stt: SttSettings;
  tts: TtsSettings;
  customApi: CustomApiSettings;
  general: GeneralSettings;
  voice: VoiceSettings;
}

// Phase 3 Conversation & Usage Types

export interface ConversationSummary {
  id: string;
  title: string;
  provider: string | null;
  model: string | null;
  message_count: number;
  has_summary: boolean;
  created_at: string;
  updated_at: string;
}

export interface ConversationMessage {
  id: number | string;
  message_uid: string;
  conversation_id: string;
  role: 'user' | 'assistant';
  content: string;
  provider?: string | null;
  model?: string | null;
  status: 'completed' | 'streaming' | 'cancelled' | 'error';
  error_code?: string | null;
  error_detail?: string | null;
  input_tokens?: number | null;
  output_tokens?: number | null;
  total_tokens?: number | null;
  latency_ms?: number | null;
  created_at: string;
}

export interface ConversationDetail {
  conversation: ConversationSummary;
  messages: ConversationMessage[];
  context_summary?: string | null;
}

export interface UsageProviderStats {
  provider: string;
  total_requests: number;
  succeeded: number;
  failed: number;
  cancelled: number;
  input_tokens: number;
  output_tokens: number;
  total_tokens: number;
  tokens_reported_count: number;
  last_request_at: string | null;
  last_model: string | null;
}

export interface UsageEventRecord {
  event_uid: string;
  request_id: string;
  conversation_id: string | null;
  provider: string;
  model: string | null;
  operation: string;
  status: string;
  error_category: string | null;
  input_tokens: number | null;
  output_tokens: number | null;
  total_tokens: number | null;
  latency_ms: number | null;
  created_at: string;
}

export interface UsageSummary {
  total_requests: number;
  succeeded: number;
  failed: number;
  cancelled: number;
  active_requests: number;
  input_tokens: number;
  output_tokens: number;
  total_tokens: number;
  tokens_reported_count: number;
  last_request_at: string | null;
  by_provider: Record<string, UsageProviderStats>;
  recent_errors: Record<string, number>;
  recent_events: UsageEventRecord[];
}

export const DEFAULT_CREDENTIAL_STATUSES: CredentialStatusMap = {
  gemini: {
    provider: 'gemini',
    configured: false,
    masked_preview: null,
    backend_name: 'Not Checked',
    updated_at: null,
  },
  groq: {
    provider: 'groq',
    configured: false,
    masked_preview: null,
    backend_name: 'Not Checked',
    updated_at: null,
  },
  azure_tts: {
    provider: 'azure_tts',
    configured: false,
    masked_preview: null,
    backend_name: 'Not Checked',
    updated_at: null,
  },
  elevenlabs: {
    provider: 'elevenlabs',
    configured: false,
    masked_preview: null,
    backend_name: 'Not Checked',
    updated_at: null,
  },
  custom_api: {
    provider: 'custom_api',
    configured: false,
    masked_preview: null,
    backend_name: 'Not Checked',
    updated_at: null,
  },
};

export const DEFAULT_SETTINGS: BuddySettingsState = {
  aiBrain: {
    provider: AiBrainProvider.GOOGLE_GEMINI,
    geminiModel: 'gemini-3.5-flash-lite',
    geminiApiKey: '',
    temperature: 0.7,
    maxOutputTokens: 2048,
    requestTimeoutSeconds: 45,
    streamingEnabled: true,
    autoFallbackEnabled: false,
    fallbackProvider: null,
  },
  stt: {
    provider: 'groq',
    whisperModel: 'whisper-large-v3',
    groqApiKey: '',
  },
  tts: {
    provider: TtsProvider.AZURE,
    azure: {
      apiKey: '',
      region: 'eastus',
      voice: 'ur-PK-AsadNeural',
      speakingRate: 1.0,
      pitchPercent: 0,
      expressiveStyle: 'auto',
      styleDegree: 1.0,
    },
    elevenlabs: {
      apiKey: '',
      voice: 'Rachel',
      model: 'eleven_multilingual_v2',
      stability: 0.5,
      similarityBoost: 0.75,
      style: 0.0,
      useSpeakerBoost: true,
      speed: 1.0,
    },
    outputDeviceId: 'default',
    autoSpeakVoiceReplies: true,
    autoSpeakChatReplies: false,
    autoFallbackEnabled: false,
    fallbackProvider: null,
  },
  customApi: {
    enabled: true,
    providerName: '',
    baseUrl: '',
    apiKey: '',
    modelId: '',
    authType: CustomAuthType.BEARER,
    customAuthHeader: 'X-Custom-Auth',
    requestFormat: CustomRequestFormat.CHAT_COMPLETIONS,
    responseFormat: CustomResponseFormat.AUTO,
    responseJsonPath: '',
    streamingSupported: true,
    timeoutSeconds: 45,
    temperature: 0.7,
    maxTokens: 2048,
    allowLocalEndpoints: false,
  },
  general: {
    launchOnStartup: false,
    startMinimized: false,
    initialState: 'standby',
    theme: ThemeMode.DARK,
    reducedMotionOrb: false,
    compactLogDensity: false,
    defaultVoiceLanguage: 'en-US',
    wakePhraseSensitivity: 'balanced',
    confirmClearLogs: true,
    confirmEmergencyRearm: true,
    enableFutureMemory: false,
    memoryRetention: 'session',
  },
  voice: {
    wakeWordEnabled: true,
    standbyListeningEnabled: true,
    selectedDeviceId: 'default',
    languageMode: 'auto',
    silenceDurationMs: 1200,
    listeningTimeoutSeconds: 12,
    wakeSensitivity: 'balanced',
    activationResponse: "Yes, I'm listening.",
    noiseSuppression: true,
    autoGainControl: true,
  },
};
