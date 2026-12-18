import { useEffect, useState } from 'react';
import {
  Brain,
  Mic,
  Volume2,
  Plug,
  Sliders,
  Eye,
  EyeOff,
  ArrowLeft,
  CheckCircle2,
  AlertTriangle,
  XCircle,
  Play,
  Save,
  Wifi,
  WifiOff,
  RotateCcw,
  Trash2,
  ShieldCheck,
  Database,
  Activity,
  RefreshCw,
  Square,
} from 'lucide-react';
import {
  AiBrainProvider,
  BackendHealth,
  BuddySettingsState,
  CredentialProviderKey,
  CredentialStatus,
  CredentialStatusMap,
  CustomAuthType,
  CustomRequestFormat,
  CustomResponseFormat,
  LogCategory,
  LogStatus,
  ProviderReadiness,
  SettingsTab,
  ThemeMode,
  TtsDevicesResponse,
  TtsProvider,
  TtsStatusSnapshot,
  TtsVoiceInfo,
  UsageSummary,
  VoiceDevicesResponse,
} from '../types/buddy';
import { backendClient, type ProviderTestResult } from '../services/backendClient';
import { ConfirmDialog } from './ConfirmDialog';

const GEMINI_MODEL_OPTIONS = [
  { value: 'gemini-3.5-flash-lite', label: 'gemini-3.5-flash-lite (Fast, reliable default)' },
  { value: 'gemini-4-hydrogen', label: 'gemini-4-hydrogen (Gemini 4 balanced)' },
  { value: 'gemini-4-neon', label: 'gemini-4-neon (Gemini 4 high-reasoning)' },
  { value: 'gemini-4-argon', label: 'gemini-4-argon (Gemini 4 deep reasoning)' },
  { value: 'gemini-4-carbon', label: 'gemini-4-carbon (Gemini 4 lightweight)' },
  { value: 'gemini-3.1-pro-preview', label: 'gemini-3.1-pro-preview (Advanced preview)' },
  { value: 'gemini-2.5-flash-lite', label: 'gemini-2.5-flash-lite (Legacy fast)' },
] as const;

const AZURE_REGION_PRESETS = [
  { value: 'eastus', label: 'eastus (East US)' },
  { value: 'westus2', label: 'westus2 (West US 2)' },
  { value: 'westeurope', label: 'westeurope (West Europe)' },
  { value: 'southeastasia', label: 'southeastasia (Southeast Asia)' },
  { value: 'uaenorth', label: 'uaenorth (UAE North)' },
  { value: 'centralindia', label: 'centralindia (Central India)' },
] as const;

const AZURE_VOICE_FALLBACKS: TtsVoiceInfo[] = [
  {
    voice_id: 'ur-PK-AsadNeural',
    display_name: 'ur-PK-AsadNeural — Pakistani Urdu (Male)',
    provider: 'azure',
    locale: 'ur-PK',
    gender: 'Male',
    styles: [],
    supports_styles: false,
    verified_languages: ['ur-PK'],
    is_preset: true,
  },
  {
    voice_id: 'ur-PK-UzmaNeural',
    display_name: 'ur-PK-UzmaNeural — Pakistani Urdu (Female)',
    provider: 'azure',
    locale: 'ur-PK',
    gender: 'Female',
    styles: [],
    supports_styles: false,
    verified_languages: ['ur-PK'],
    is_preset: true,
  },
  {
    voice_id: 'en-US-JennyNeural',
    display_name: 'en-US-JennyNeural — English US (Female)',
    provider: 'azure',
    locale: 'en-US',
    gender: 'Female',
    styles: ['friendly', 'cheerful', 'empathetic', 'sad', 'angry', 'whispering', 'assistant', 'chat'],
    supports_styles: true,
    verified_languages: ['en-US'],
    is_preset: true,
  },
  {
    voice_id: 'en-US-GuyNeural',
    display_name: 'en-US-GuyNeural — English US (Male)',
    provider: 'azure',
    locale: 'en-US',
    gender: 'Male',
    styles: ['newscast', 'cheerful', 'excited', 'friendly', 'sad', 'hopeful'],
    supports_styles: true,
    verified_languages: ['en-US'],
    is_preset: true,
  },
  {
    voice_id: 'en-US-AriaNeural',
    display_name: 'en-US-AriaNeural — English US (Female)',
    provider: 'azure',
    locale: 'en-US',
    gender: 'Female',
    styles: ['chat', 'customerservice', 'empathetic', 'cheerful', 'excited', 'friendly', 'hopeful'],
    supports_styles: true,
    verified_languages: ['en-US'],
    is_preset: true,
  },
  {
    voice_id: 'en-GB-SoniaNeural',
    display_name: 'en-GB-SoniaNeural — English UK (Female)',
    provider: 'azure',
    locale: 'en-GB',
    gender: 'Female',
    styles: ['cheerful', 'sad'],
    supports_styles: true,
    verified_languages: ['en-GB'],
    is_preset: true,
  },
];

const ELEVENLABS_VOICE_PRESETS = [
  { value: 'Rachel', label: 'Rachel (Calm, conversational)' },
  { value: 'Adam', label: 'Adam (Deep, narrative)' },
  { value: 'Bella', label: 'Bella (Warm, clear)' },
  { value: 'Antoni', label: 'Antoni (Balanced, articulate)' },
  { value: 'Josh', label: 'Josh (Crisp, direct)' },
] as const;

const AZURE_STYLE_OPTIONS = [
  { value: 'auto', label: 'Auto (Infer from reply context)' },
  { value: 'neutral', label: 'Neutral' },
  { value: 'friendly', label: 'Friendly' },
  { value: 'calm', label: 'Calm' },
  { value: 'excited', label: 'Excited' },
  { value: 'serious', label: 'Serious' },
  { value: 'apologetic', label: 'Apologetic' },
  { value: 'reassuring', label: 'Reassuring' },
  { value: 'casual', label: 'Casual' },
  { value: 'professional', label: 'Professional' },
] as const;

type SettingsSectionKey = 'aiBrain' | 'stt' | 'tts' | 'customApi' | 'general' | 'voice';

interface SettingsViewProps {
  activeTab: SettingsTab;
  draft: BuddySettingsState;
  saved: BuddySettingsState;
  credentials: CredentialStatusMap;
  backendConnected: boolean;
  backendHealth: BackendHealth | null;
  usageSummary?: UsageSummary | null;
  voiceDevices?: VoiceDevicesResponse | null;
  ttsDevices?: TtsDevicesResponse | null;
  ttsStatus?: TtsStatusSnapshot | null;
  onRefreshVoiceDevices?: () => void;
  onRefreshTtsDevices?: () => void;
  onPreviewSpeech?: (params: {
    text: string;
    provider?: 'azure' | 'elevenlabs';
    voice?: string;
    region?: string;
    model?: string;
    speaking_rate?: number;
    pitch_percent?: number;
    expressive_style?: string;
  }) => Promise<Record<string, unknown>>;
  onStopPreviewSpeech?: () => Promise<Record<string, unknown>>;
  onOpenMicPermissions?: () => void;
  onRefreshUsage?: () => void;
  onChangeTab: (tab: SettingsTab) => void;
  onUpdateDraft: (updater: (prev: BuddySettingsState) => BuddySettingsState) => void;
  onSaveSection: (
    section: SettingsSectionKey,
    sectionLabel: string,
    credentialToSave?: { provider: CredentialProviderKey; apiKey: string },
    secondarySection?: 'voice'
  ) => Promise<void>;
  onDeleteCredential: (provider: CredentialProviderKey) => Promise<void>;
  onTestProvider: (provider: string) => Promise<ProviderTestResult>;
  onResetSettings: (section?: SettingsSectionKey) => Promise<void>;
  onLogEvent: (category: LogCategory, message: string, status: LogStatus) => void;
  onBackToDashboard: () => void;
}

interface SectionFeedback {
  type: 'info' | 'warning' | 'error';
  message: string;
}

interface ApiKeyInputProps {
  id: string;
  label: string;
  value: string;
  placeholder: string;
  credentialStatus?: CredentialStatus;
  error?: string;
  busy?: boolean;
  onChange: (value: string) => void;
  onDeleteStored?: () => Promise<void>;
}

function ApiKeyInput({
  id,
  label,
  value,
  placeholder,
  credentialStatus,
  error,
  busy,
  onChange,
  onDeleteStored,
}: ApiKeyInputProps) {
  const [visible, setVisible] = useState(false);
  const isStored = Boolean(credentialStatus?.configured);

  return (
    <div>
      <div className="flex flex-wrap items-center justify-between gap-2">
        <label
          htmlFor={id}
          className="block text-xs font-semibold text-zinc-700 dark:text-zinc-300"
        >
          {label}
        </label>
        {isStored && credentialStatus && (
          <div className="flex items-center gap-2">
            <span className="inline-flex items-center gap-1.5 rounded-lg border border-emerald-500/30 bg-emerald-500/10 px-2 py-0.5 font-mono-tabular text-[11px] font-medium text-emerald-700 dark:text-emerald-300">
              <ShieldCheck className="h-3 w-3 shrink-0" />
              Stored: {credentialStatus.masked_preview || '••••'}
            </span>
            {onDeleteStored && (
              <button
                type="button"
                disabled={busy}
                onClick={() => {
                  void onDeleteStored();
                }}
                aria-label={`Delete stored ${label}`}
                className="inline-flex items-center gap-1 rounded-lg border border-rose-500/30 bg-rose-500/10 px-2 py-0.5 text-[11px] font-medium text-rose-700 dark:text-rose-300 hover:bg-rose-500/20 disabled:opacity-50 cursor-pointer transition-colors"
              >
                <Trash2 className="h-3 w-3" />
                Remove
              </button>
            )}
          </div>
        )}
      </div>
      <div className="relative mt-1.5">
        <input
          id={id}
          type={visible ? 'text' : 'password'}
          value={value}
          aria-invalid={Boolean(error)}
          aria-describedby={error ? `${id}-error` : `${id}-hint`}
          onChange={(e) => onChange(e.target.value)}
          placeholder={isStored ? 'Enter a new key to replace stored credential' : placeholder}
          autoComplete="off"
          spellCheck={false}
          className={`w-full rounded-xl border bg-white dark:bg-[#0d0d11] py-2.5 pl-3.5 pr-11 font-mono-tabular text-sm text-zinc-900 dark:text-zinc-100 placeholder:text-zinc-400 focus:outline-none ${
            error
              ? 'border-rose-500 focus:border-rose-500'
              : 'border-zinc-300 dark:border-zinc-700 focus:border-[#c6f432]'
          }`}
        />
        <button
          type="button"
          onClick={() => setVisible((prev) => !prev)}
          aria-label={visible ? `Hide ${label}` : `Show ${label}`}
          aria-pressed={visible}
          className="absolute right-2 top-1/2 -translate-y-1/2 rounded-lg p-1.5 text-zinc-500 hover:bg-zinc-100 hover:text-zinc-800 dark:text-zinc-400 dark:hover:bg-zinc-800 dark:hover:text-zinc-100 focus-visible:outline-2 focus-visible:outline-[#c6f432] cursor-pointer"
        >
          {visible ? <EyeOff className="h-4 w-4" aria-hidden="true" /> : <Eye className="h-4 w-4" aria-hidden="true" />}
        </button>
      </div>
      {error ? (
        <p id={`${id}-error`} role="alert" className="mt-1.5 text-xs font-medium text-rose-600 dark:text-rose-400">
          {error}
        </p>
      ) : (
        <p id={`${id}-hint`} className="mt-1.5 text-xs text-zinc-500 dark:text-zinc-400">
          {isStored
            ? `Saved in ${credentialStatus?.backend_name || 'secure storage'}. Raw credentials are never returned to the frontend or stored in browser storage.`
            : `Stored securely in ${credentialStatus?.backend_name || 'backend credential storage'} on Save (never written to browser storage).`}
        </p>
      )}
    </div>
  );
}

function BoundedNumberInput({
  id,
  value,
  min,
  max,
  step,
  fallback,
  onCommit,
}: {
  id: string;
  value: number;
  min: number;
  max: number;
  step?: number;
  fallback: number;
  onCommit: (nextValue: number) => void;
}) {
  const [raw, setRaw] = useState(String(value));
  const [focused, setFocused] = useState(false);

  useEffect(() => {
    if (!focused) {
      setRaw(String(value));
    }
  }, [value, focused]);

  const parsed = Number(raw);
  const isOutOfRange =
    raw.trim() === '' || Number.isNaN(parsed) || parsed < min || parsed > max;

  return (
    <input
      id={id}
      type="number"
      min={min}
      max={max}
      step={step}
      value={raw}
      aria-invalid={focused && isOutOfRange}
      onFocus={() => setFocused(true)}
      onChange={(e) => {
        const nextRaw = e.target.value;
        setRaw(nextRaw);
        const num = Number(nextRaw);
        if (nextRaw.trim() !== '' && Number.isFinite(num) && num >= min && num <= max) {
          onCommit(Math.round(num));
        }
      }}
      onBlur={() => {
        setFocused(false);
        const num = Number(raw);
        const clamped =
          raw.trim() === '' || !Number.isFinite(num)
            ? fallback
            : Math.max(min, Math.min(max, Math.round(num)));
        setRaw(String(clamped));
        onCommit(clamped);
      }}
      className={`mt-1.5 w-full rounded-xl border bg-white dark:bg-[#0d0d11] px-3.5 py-2 font-mono-tabular text-sm text-zinc-900 dark:text-zinc-100 focus:outline-none ${
        focused && isOutOfRange
          ? 'border-amber-500 focus:border-amber-500'
          : 'border-zinc-300 dark:border-zinc-700 focus:border-[#c6f432]'
      }`}
    />
  );
}

function ConnectionStatusReadout({
  configured,
  backendConnected,
  providerStatus,
  pendingVoicePhase = false,
}: {
  configured: boolean;
  backendConnected: boolean;
  providerStatus?: ProviderReadiness;
  pendingVoicePhase?: boolean;
}) {
  const isVerifiedConnected = Boolean(backendConnected && providerStatus?.connected);
  const statusLabel = !backendConnected
    ? 'Backend Offline'
    : pendingVoicePhase
      ? configured
        ? 'Not Connected (Configured · Voice Phase Pending)'
        : 'Not Configured'
      : isVerifiedConnected
        ? providerStatus?.status_text || 'Connected'
        : providerStatus?.status_text || (configured ? 'Configured · Not Tested' : 'Not Configured');

  return (
    <div
      className={`inline-flex items-center gap-2 rounded-xl border px-3 py-1.5 text-xs font-semibold whitespace-nowrap ${
        !backendConnected
          ? 'border-rose-500/40 bg-rose-500/10 text-rose-700 dark:text-rose-300'
          : isVerifiedConnected
            ? 'border-emerald-500/40 bg-emerald-500/10 text-emerald-700 dark:text-emerald-300'
            : configured
              ? 'border-amber-500/40 bg-amber-500/10 text-amber-700 dark:text-amber-300'
              : 'border-zinc-300 dark:border-zinc-700 bg-zinc-100 dark:bg-zinc-900 text-zinc-600 dark:text-zinc-400'
      }`}
    >
      {isVerifiedConnected ? (
        <Wifi className="h-3.5 w-3.5 shrink-0" />
      ) : (
        <WifiOff className="h-3.5 w-3.5 shrink-0" />
      )}
      <span>{statusLabel}</span>
    </div>
  );
}

function FeedbackBanner({ feedback }: { feedback: SectionFeedback | null }) {
  if (!feedback) return null;
  const styles =
    feedback.type === 'error'
      ? 'border-rose-500/40 bg-rose-500/10 text-rose-700 dark:text-rose-300'
      : feedback.type === 'warning'
        ? 'border-amber-500/40 bg-amber-500/10 text-amber-700 dark:text-amber-300'
        : 'border-zinc-300 dark:border-zinc-700 bg-zinc-100 dark:bg-zinc-800/70 text-zinc-800 dark:text-zinc-200';
  const Icon =
    feedback.type === 'error'
      ? XCircle
      : feedback.type === 'warning'
        ? AlertTriangle
        : CheckCircle2;

  return (
    <div
      role="status"
      aria-live="polite"
      className={`mt-5 flex items-start gap-2.5 rounded-xl border px-4 py-3 text-xs leading-relaxed ${styles}`}
    >
      <Icon className="mt-0.5 h-4 w-4 shrink-0" />
      <span>{feedback.message}</span>
    </div>
  );
}

function ToggleRow({
  id,
  label,
  description,
  checked,
  onChange,
}: {
  id: string;
  label: string;
  description: string;
  checked: boolean;
  onChange: (next: boolean) => void;
}) {
  return (
    <div className="flex items-center justify-between gap-4 py-3.5">
      <div className="min-w-0">
        <label
          htmlFor={id}
          className="block text-sm font-medium text-zinc-900 dark:text-zinc-100 cursor-pointer"
        >
          {label}
        </label>
        <p className="mt-0.5 text-xs text-zinc-500 dark:text-zinc-400">{description}</p>
      </div>
      <button
        id={id}
        type="button"
        role="switch"
        aria-checked={checked}
        onClick={() => onChange(!checked)}
        className={`relative inline-flex h-6 w-11 shrink-0 cursor-pointer items-center rounded-full border transition-colors focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[#c6f432] ${
          checked
            ? 'border-[#c6f432] bg-[#c6f432]'
            : 'border-zinc-300 dark:border-zinc-700 bg-zinc-200 dark:bg-zinc-800'
        }`}
      >
        <span
          className={`inline-block h-4 w-4 rounded-full transition-transform ${
            checked ? 'translate-x-6 bg-black' : 'translate-x-1 bg-white dark:bg-zinc-400'
          }`}
        />
      </button>
    </div>
  );
}

export function SettingsView({
  activeTab,
  draft,
  saved,
  credentials,
  backendConnected,
  backendHealth,
  usageSummary,
  voiceDevices,
  ttsDevices,
  ttsStatus,
  onRefreshVoiceDevices,
  onRefreshTtsDevices,
  onPreviewSpeech,
  onStopPreviewSpeech,
  onOpenMicPermissions,
  onRefreshUsage,
  onChangeTab,
  onUpdateDraft,
  onSaveSection,
  onDeleteCredential,
  onTestProvider,
  onResetSettings,
  onLogEvent: _onLogEvent,
  onBackToDashboard,
}: SettingsViewProps) {
  const [errors, setErrors] = useState<Record<string, string>>({});
  const [feedbackByTab, setFeedbackByTab] = useState<Partial<Record<SettingsTab, SectionFeedback>>>({});
  const [resetGeneralConfirmOpen, setResetGeneralConfirmOpen] = useState(false);
  const [resetAllConfirmOpen, setResetAllConfirmOpen] = useState(false);
  const [busyAction, setBusyAction] = useState<string | null>(null);
  const [previewText, setPreviewText] = useState(
    "Hello! I'm Buddy, your voice assistant. Ready when you are."
  );
  const [previewPlaying, setPreviewPlaying] = useState(false);
  const [azureVoices, setAzureVoices] = useState<TtsVoiceInfo[]>(AZURE_VOICE_FALLBACKS);
  const [elevenVoices, setElevenVoices] = useState<TtsVoiceInfo[]>([]);

  const setTabFeedback = (tab: SettingsTab, feedback: SectionFeedback | null) => {
    setFeedbackByTab((prev) => {
      const next = { ...prev };
      if (feedback) next[tab] = feedback;
      else delete next[tab];
      return next;
    });
  };

  const clearFieldError = (key: string) => {
    setErrors((prev) => {
      if (!prev[key]) return prev;
      const next = { ...prev };
      delete next[key];
      return next;
    });
  };

  const clearSectionErrors = (keys: string[]) => {
    setErrors((prev) => {
      const next = { ...prev };
      for (const k of keys) delete next[k];
      return next;
    });
  };

  const isSectionDirty = (tab: SettingsTab): boolean => {
    switch (tab) {
      case SettingsTab.AI_BRAIN:
        return JSON.stringify(draft.aiBrain) !== JSON.stringify(saved.aiBrain);
      case SettingsTab.SPEECH_TO_TEXT:
        return (
          JSON.stringify(draft.stt) !== JSON.stringify(saved.stt) ||
          JSON.stringify(draft.voice) !== JSON.stringify(saved.voice)
        );
      case SettingsTab.TEXT_TO_SPEECH:
        return JSON.stringify(draft.tts) !== JSON.stringify(saved.tts);
      case SettingsTab.CUSTOM_API:
        return JSON.stringify(draft.customApi) !== JSON.stringify(saved.customApi);
      case SettingsTab.GENERAL:
        return JSON.stringify(draft.general) !== JSON.stringify(saved.general);
    }
  };

  const validateAiBrain = (requireCredential: boolean): boolean => {
    clearSectionErrors(['geminiApiKey']);
    const nextErrors: Record<string, string> = {};
    if (draft.aiBrain.provider === AiBrainProvider.GOOGLE_GEMINI) {
      const typed = draft.aiBrain.geminiApiKey.trim();
      if (requireCredential && !typed && !credentials.gemini.configured) {
        nextErrors.geminiApiKey = 'Enter and save a Google Gemini API key before testing.';
      } else if (typed && typed.length < 10) {
        nextErrors.geminiApiKey = 'API key appears too short to be valid.';
      }
    }
    setErrors((prev) => ({ ...prev, ...nextErrors }));
    return Object.keys(nextErrors).length === 0;
  };

  const validateStt = (requireCredential: boolean): boolean => {
    clearSectionErrors(['groqApiKey']);
    const nextErrors: Record<string, string> = {};
    const typed = draft.stt.groqApiKey.trim();
    if (requireCredential && !typed && !credentials.groq.configured) {
      nextErrors.groqApiKey = 'Enter and save a Groq API key before testing.';
    } else if (typed && typed.length < 10) {
      nextErrors.groqApiKey = 'Groq API key appears too short to be valid.';
    }
    setErrors((prev) => ({ ...prev, ...nextErrors }));
    return Object.keys(nextErrors).length === 0;
  };

  const validateTts = (requireCredential: boolean): boolean => {
    clearSectionErrors(['azureApiKey', 'azureRegion', 'elevenlabsApiKey', 'elevenlabsVoice']);
    const nextErrors: Record<string, string> = {};
    if (draft.tts.provider === TtsProvider.AZURE) {
      const typed = draft.tts.azure.apiKey.trim();
      if (requireCredential && !typed && !credentials.azure_tts.configured) {
        nextErrors.azureApiKey = 'Enter and save a Microsoft Azure Speech API key.';
      } else if (typed && typed.length < 10) {
        nextErrors.azureApiKey = 'Azure Speech API key appears too short to be valid.';
      }
      if (!draft.tts.azure.region.trim()) {
        nextErrors.azureRegion = 'Enter an Azure Speech region (e.g., eastus).';
      } else if (/\s/.test(draft.tts.azure.region.trim())) {
        nextErrors.azureRegion = 'Azure region identifier cannot contain spaces.';
      }
    } else {
      const typed = draft.tts.elevenlabs.apiKey.trim();
      if (requireCredential && !typed && !credentials.elevenlabs.configured) {
        nextErrors.elevenlabsApiKey = 'Enter and save an ElevenLabs API key.';
      } else if (typed && typed.length < 10) {
        nextErrors.elevenlabsApiKey = 'ElevenLabs API key appears too short to be valid.';
      }
      if (!draft.tts.elevenlabs.voice.trim()) {
        nextErrors.elevenlabsVoice = 'Select a preset voice or enter an ElevenLabs Voice ID.';
      }
    }
    setErrors((prev) => ({ ...prev, ...nextErrors }));
    return Object.keys(nextErrors).length === 0;
  };

  const validateCustomApi = (requireCredential: boolean): boolean => {
    clearSectionErrors([
      'customProviderName',
      'customBaseUrl',
      'customModelId',
      'customApiKey',
      'customAuthHeader',
      'customResponseJsonPath',
    ]);
    const nextErrors: Record<string, string> = {};
    const anyCustomField =
      Boolean(draft.customApi.providerName.trim()) ||
      Boolean(draft.customApi.baseUrl.trim()) ||
      Boolean(draft.customApi.modelId.trim()) ||
      Boolean(draft.customApi.apiKey.trim());

    if (requireCredential || anyCustomField) {
      if (!draft.customApi.providerName.trim()) {
        nextErrors.customProviderName = 'Provider name is required.';
      }
      if (!draft.customApi.baseUrl.trim()) {
        nextErrors.customBaseUrl = 'Base URL / endpoint is required.';
      } else {
        try {
          const parsed = new URL(draft.customApi.baseUrl.trim());
          if (parsed.protocol !== 'http:' && parsed.protocol !== 'https:') {
            nextErrors.customBaseUrl = 'Base URL must begin with http:// or https://.';
          }
        } catch {
          nextErrors.customBaseUrl = 'Enter a valid URL (e.g., https://api.example.com/v1).';
        }
      }
      if (!draft.customApi.modelId.trim()) {
        nextErrors.customModelId = 'Model identifier is required.';
      }
    }
    const typedKey = draft.customApi.apiKey.trim();
    if (
      requireCredential &&
      draft.customApi.authType !== CustomAuthType.NONE &&
      !typedKey &&
      !credentials.custom_api.configured
    ) {
      nextErrors.customApiKey = 'API key is required for the selected authentication method.';
    } else if (typedKey && typedKey.length < 6) {
      nextErrors.customApiKey = 'Credential appears too short to be valid.';
    }
    if (
      draft.customApi.authType === CustomAuthType.CUSTOM_HEADER &&
      !draft.customApi.customAuthHeader.trim()
    ) {
      nextErrors.customAuthHeader = 'Specify the custom authentication header name.';
    }
    if (
      draft.customApi.responseFormat === CustomResponseFormat.JSON_PATH &&
      !draft.customApi.responseJsonPath.trim()
    ) {
      nextErrors.customResponseJsonPath =
        'Specify a dot/bracket JSON path (e.g., choices[0].message.content) when using JSON Path extraction.';
    }
    setErrors((prev) => ({ ...prev, ...nextErrors }));
    return Object.keys(nextErrors).length === 0;
  };

  const handleDeleteProviderCredential = async (
    tab: SettingsTab,
    provider: CredentialProviderKey,
    label: string
  ) => {
    setBusyAction(`delete:${provider}`);
    try {
      await onDeleteCredential(provider);
      setTabFeedback(tab, {
        type: 'info',
        message: `${label} removed from secure credential storage.`,
      });
    } catch (err) {
      setTabFeedback(tab, {
        type: 'error',
        message: err instanceof Error ? err.message : `Failed to remove ${label}.`,
      });
    } finally {
      setBusyAction(null);
    }
  };

  const tabs = [
    { id: SettingsTab.AI_BRAIN, label: 'AI Brain', icon: Brain },
    { id: SettingsTab.SPEECH_TO_TEXT, label: 'Speech-to-Text', icon: Mic },
    { id: SettingsTab.TEXT_TO_SPEECH, label: 'Text-to-Speech', icon: Volume2 },
    { id: SettingsTab.CUSTOM_API, label: 'Custom API', icon: Plug },
    { id: SettingsTab.GENERAL, label: 'General', icon: Sliders },
  ];

  const customApiConfigured = Boolean(
    saved.customApi.providerName.trim() &&
      saved.customApi.baseUrl.trim() &&
      saved.customApi.modelId.trim() &&
      (saved.customApi.authType === CustomAuthType.NONE || credentials.custom_api.configured)
  );

  const aiBrainConfigured =
    saved.aiBrain.provider === AiBrainProvider.GOOGLE_GEMINI
      ? credentials.gemini.configured
      : customApiConfigured;

  const sttConfigured = credentials.groq.configured;

  const ttsConfigured =
    saved.tts.provider === TtsProvider.AZURE
      ? Boolean(credentials.azure_tts.configured && saved.tts.azure.region.trim())
      : Boolean(credentials.elevenlabs.configured && saved.tts.elevenlabs.voice.trim());

  return (
    <div className="mx-auto w-full max-w-[1100px] px-4 py-6 sm:px-6 lg:py-8 animate-panel-enter">
      <div className="rounded-[24px] border border-zinc-200 dark:border-[#34303f] bg-white dark:bg-[#111115] p-6 sm:p-8">
        {/* Header */}
        <div className="flex flex-col gap-4 border-b border-zinc-200/80 dark:border-[#2a2832] pb-6 sm:flex-row sm:items-start sm:justify-between">
          <div>
            <h1 className="text-2xl font-semibold tracking-tight text-zinc-900 dark:text-zinc-50">
              Settings
            </h1>
            <p className="mt-1.5 text-sm text-zinc-600 dark:text-zinc-400">
              Preferences persist to local SQLite; provider API keys are stored separately in
              secure backend credential storage and never returned in responses.
            </p>
          </div>

          <div className="flex flex-wrap items-center gap-2.5 shrink-0">
            <button
              type="button"
              disabled={!backendConnected || busyAction !== null}
              onClick={() => setResetAllConfirmOpen(true)}
              className="inline-flex items-center gap-1.5 rounded-xl border border-zinc-200 dark:border-zinc-800 px-3.5 py-2 text-xs font-medium text-zinc-700 dark:text-zinc-300 hover:bg-zinc-100 dark:hover:bg-zinc-800 disabled:opacity-50 disabled:cursor-not-allowed transition-colors whitespace-nowrap shrink-0 cursor-pointer"
            >
              <RotateCcw className="h-3.5 w-3.5" />
              Reset All Settings
            </button>

            <button
              type="button"
              onClick={onBackToDashboard}
              className="inline-flex items-center gap-1.5 self-start rounded-xl border border-zinc-200 dark:border-zinc-800 px-3.5 py-2 text-xs font-medium text-zinc-700 dark:text-zinc-300 hover:bg-zinc-100 dark:hover:bg-zinc-800 transition-colors whitespace-nowrap shrink-0 cursor-pointer"
            >
              <ArrowLeft className="h-3.5 w-3.5" />
              Back to Dashboard
            </button>
          </div>
        </div>

        {!backendConnected && (
          <div
            role="alert"
            className="mt-5 flex items-start gap-2.5 rounded-xl border border-rose-500/40 bg-rose-500/10 px-4 py-3 text-xs leading-relaxed text-rose-700 dark:text-rose-300"
          >
            <WifiOff className="mt-0.5 h-4 w-4 shrink-0" />
            <span>
              Local Python backend is currently offline (attempting to reconnect...). Save, Test
              Connection, and Reset buttons are disabled until the backend reconnects.
            </span>
          </div>
        )}

        {/* Settings Layout: Tab Navigation + Section Form */}
        <div className="mt-6 grid gap-6 lg:grid-cols-[240px_1fr] items-start">
          {/* Section Navigation */}
          <nav aria-label="Settings sections" className="flex flex-row lg:flex-col gap-1.5 overflow-x-auto pb-2 lg:pb-0">
            {tabs.map((tab) => {
              const Icon = tab.icon;
              const isActive = activeTab === tab.id;
              const dirty = isSectionDirty(tab.id);
              return (
                <button
                  key={tab.id}
                  type="button"
                  onClick={() => onChangeTab(tab.id)}
                  aria-current={isActive ? 'page' : undefined}
                  className={`flex items-center justify-between gap-2.5 rounded-xl px-3.5 py-2.5 text-sm font-medium transition-colors whitespace-nowrap shrink-0 cursor-pointer ${
                    isActive
                      ? 'bg-[#c6f432] text-black font-semibold'
                      : 'text-zinc-700 dark:text-zinc-300 hover:bg-zinc-100 dark:hover:bg-zinc-800/80'
                  }`}
                >
                  <span className="flex items-center gap-2.5">
                    <Icon className="h-4 w-4 shrink-0" />
                    <span>{tab.label}</span>
                  </span>
                  {dirty && (
                    <span
                      className={`text-[11px] font-semibold ${
                        isActive ? 'text-black/80' : 'text-amber-600 dark:text-amber-400'
                      }`}
                    >
                      Unsaved
                    </span>
                  )}
                </button>
              );
            })}
          </nav>

          {/* Active Tab Content */}
          <div className="rounded-xl border border-zinc-200 dark:border-zinc-800 bg-zinc-50/50 dark:bg-[#15151a] p-5 sm:p-7">
            {/* A. AI BRAIN SETTINGS */}
            {activeTab === SettingsTab.AI_BRAIN && (
              <div>
                <div className="flex flex-wrap items-start justify-between gap-3 border-b border-zinc-200 dark:border-zinc-800 pb-4">
                  <div>
                    <h2 className="text-lg font-semibold text-zinc-900 dark:text-zinc-50">
                      AI Brain Settings
                    </h2>
                    <p className="mt-1 text-xs text-zinc-500 dark:text-zinc-400">
                      Select the primary reasoning model provider for Buddy AI conversations, streaming, and explicit fallback.
                    </p>
                  </div>
                  <ConnectionStatusReadout
                    configured={aiBrainConfigured}
                    backendConnected={backendConnected}
                    providerStatus={
                      saved.aiBrain.provider === AiBrainProvider.GOOGLE_GEMINI
                        ? backendHealth?.providers?.gemini
                        : backendHealth?.providers?.custom_api
                    }
                  />
                </div>

                <div className="mt-5 space-y-5">
                  <div>
                    <span
                      id="ai-brain-provider-label"
                      className="block text-xs font-semibold text-zinc-700 dark:text-zinc-300"
                    >
                      AI Brain Provider
                    </span>
                    <div
                      role="group"
                      aria-labelledby="ai-brain-provider-label"
                      className="mt-2 grid gap-3 sm:grid-cols-2"
                    >
                      <button
                        type="button"
                        onClick={() => {
                          setTabFeedback(SettingsTab.AI_BRAIN, null);
                          onUpdateDraft((prev) => ({
                            ...prev,
                            aiBrain: { ...prev.aiBrain, provider: AiBrainProvider.GOOGLE_GEMINI },
                          }));
                        }}
                        aria-pressed={draft.aiBrain.provider === AiBrainProvider.GOOGLE_GEMINI}
                        className={`rounded-xl border p-4 text-left transition-colors cursor-pointer ${
                          draft.aiBrain.provider === AiBrainProvider.GOOGLE_GEMINI
                            ? 'border-[#c6f432] bg-[#c6f432]/10'
                            : 'border-zinc-200 dark:border-zinc-800 bg-white dark:bg-[#0e0e12] hover:border-zinc-300 dark:hover:border-zinc-700'
                        }`}
                      >
                        <div className="text-sm font-semibold text-zinc-900 dark:text-zinc-100">
                          Google Gemini
                        </div>
                        <div className="mt-0.5 text-xs text-zinc-500 dark:text-zinc-400">
                          Official Google GenAI reasoning & multilingual models
                        </div>
                      </button>

                      <button
                        type="button"
                        onClick={() => {
                          setTabFeedback(SettingsTab.AI_BRAIN, null);
                          onUpdateDraft((prev) => ({
                            ...prev,
                            aiBrain: { ...prev.aiBrain, provider: AiBrainProvider.CUSTOM_API },
                          }));
                        }}
                        aria-pressed={draft.aiBrain.provider === AiBrainProvider.CUSTOM_API}
                        className={`rounded-xl border p-4 text-left transition-colors cursor-pointer ${
                          draft.aiBrain.provider === AiBrainProvider.CUSTOM_API
                            ? 'border-[#c6f432] bg-[#c6f432]/10'
                            : 'border-zinc-200 dark:border-zinc-800 bg-white dark:bg-[#0e0e12] hover:border-zinc-300 dark:hover:border-zinc-700'
                        }`}
                      >
                        <div className="text-sm font-semibold text-zinc-900 dark:text-zinc-100">
                          Custom API
                        </div>
                        <div className="mt-0.5 text-xs text-zinc-500 dark:text-zinc-400">
                          Use your configured external REST API provider
                        </div>
                      </button>
                    </div>
                  </div>

                  {draft.aiBrain.provider === AiBrainProvider.GOOGLE_GEMINI ? (
                    <>
                      <div>
                        <label
                          htmlFor="gemini-model-select"
                          className="block text-xs font-semibold text-zinc-700 dark:text-zinc-300"
                        >
                          Gemini Model
                        </label>
                        <select
                          id="gemini-model-select"
                          value={draft.aiBrain.geminiModel}
                          onChange={(e) => {
                            setTabFeedback(SettingsTab.AI_BRAIN, null);
                            onUpdateDraft((prev) => ({
                              ...prev,
                              aiBrain: { ...prev.aiBrain, geminiModel: e.target.value },
                            }));
                          }}
                          className="mt-1.5 w-full rounded-xl border border-zinc-300 dark:border-zinc-700 bg-white dark:bg-[#0d0d11] px-3.5 py-2.5 text-sm text-zinc-900 dark:text-zinc-100 focus:border-[#c6f432] focus:outline-none cursor-pointer"
                        >
                          {!GEMINI_MODEL_OPTIONS.some((m) => m.value === draft.aiBrain.geminiModel) && (
                            <option value={draft.aiBrain.geminiModel}>
                              {draft.aiBrain.geminiModel} (Saved custom model)
                            </option>
                          )}
                          {GEMINI_MODEL_OPTIONS.map((m) => (
                            <option key={m.value} value={m.value}>
                              {m.label}
                            </option>
                          ))}
                        </select>
                      </div>

                      <ApiKeyInput
                        id="gemini-api-key"
                        label="Google Gemini API Key"
                        value={draft.aiBrain.geminiApiKey}
                        placeholder="Enter Gemini API key"
                        credentialStatus={credentials.gemini}
                        error={errors.geminiApiKey}
                        busy={busyAction !== null}
                        onDeleteStored={() =>
                          handleDeleteProviderCredential(
                            SettingsTab.AI_BRAIN,
                            'gemini',
                            'Google Gemini API Key'
                          )
                        }
                        onChange={(val) => {
                          clearFieldError('geminiApiKey');
                          setTabFeedback(SettingsTab.AI_BRAIN, null);
                          onUpdateDraft((prev) => ({
                            ...prev,
                            aiBrain: { ...prev.aiBrain, geminiApiKey: val },
                          }));
                        }}
                      />
                    </>
                  ) : (
                    <div className="rounded-xl border border-zinc-200 dark:border-zinc-800 bg-white dark:bg-[#0e0e12] p-4">
                      <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
                        <div>
                          <div className="text-sm font-semibold text-zinc-900 dark:text-zinc-100">
                            Custom API Provider Selected
                          </div>
                          <p className="mt-1 text-xs text-zinc-500 dark:text-zinc-400">
                            {draft.customApi.providerName.trim()
                              ? `Configured endpoint: ${draft.customApi.providerName} (${draft.customApi.modelId || 'No model specified'})${draft.customApi.enabled ? '' : ' · Disabled'}`
                              : 'No custom API provider has been configured yet.'}
                          </p>
                        </div>
                        <button
                          type="button"
                          onClick={() => onChangeTab(SettingsTab.CUSTOM_API)}
                          className="inline-flex items-center gap-1.5 rounded-xl border border-zinc-300 dark:border-zinc-700 px-3.5 py-2 text-xs font-semibold text-zinc-800 dark:text-zinc-200 hover:bg-zinc-100 dark:hover:bg-zinc-800 transition-colors whitespace-nowrap shrink-0 cursor-pointer"
                        >
                          <Plug className="h-3.5 w-3.5" />
                          Configure Custom API
                        </button>
                      </div>
                    </div>
                  )}

                  {/* Generation & Streaming Parameters */}
                  <div className="border-t border-zinc-200 dark:border-zinc-800 pt-5">
                    <h3 className="text-xs font-semibold uppercase tracking-wider text-zinc-500 dark:text-zinc-400">
                      Response & Streaming Parameters
                    </h3>
                    <div className="mt-3 grid gap-4 sm:grid-cols-3">
                      <div>
                        <label
                          htmlFor="ai-timeout-seconds"
                          className="block text-xs font-semibold text-zinc-700 dark:text-zinc-300"
                        >
                          Request Timeout (sec)
                        </label>
                        <BoundedNumberInput
                          id="ai-timeout-seconds"
                          min={5}
                          max={180}
                          fallback={45}
                          value={draft.aiBrain.requestTimeoutSeconds}
                          onCommit={(val) =>
                            onUpdateDraft((prev) => ({
                              ...prev,
                              aiBrain: { ...prev.aiBrain, requestTimeoutSeconds: val },
                            }))
                          }
                        />
                      </div>

                      <div>
                        <label
                          htmlFor="ai-max-tokens"
                          className="block text-xs font-semibold text-zinc-700 dark:text-zinc-300"
                        >
                          Max Output Tokens
                        </label>
                        <BoundedNumberInput
                          id="ai-max-tokens"
                          min={64}
                          max={8192}
                          step={64}
                          fallback={2048}
                          value={draft.aiBrain.maxOutputTokens}
                          onCommit={(val) =>
                            onUpdateDraft((prev) => ({
                              ...prev,
                              aiBrain: { ...prev.aiBrain, maxOutputTokens: val },
                            }))
                          }
                        />
                      </div>

                      <div>
                        <label
                          htmlFor="ai-temperature"
                          className="block text-xs font-semibold text-zinc-700 dark:text-zinc-300"
                        >
                          Temperature ({draft.aiBrain.temperature.toFixed(1)})
                        </label>
                        <input
                          id="ai-temperature"
                          type="range"
                          min={0}
                          max={2}
                          step={0.1}
                          value={draft.aiBrain.temperature}
                          onChange={(e) => {
                            const val = Number(e.target.value);
                            onUpdateDraft((prev) => ({
                              ...prev,
                              aiBrain: { ...prev.aiBrain, temperature: val },
                            }));
                          }}
                          className="mt-3 w-full accent-[#c6f432] cursor-pointer"
                        />
                      </div>
                    </div>

                    <div className="mt-2 divide-y divide-zinc-200/80 dark:divide-zinc-800/80">
                      <ToggleRow
                        id="toggle-ai-streaming"
                        label="Stream responses in real time"
                        description="Display tokens incrementally as they arrive from Gemini or Custom API endpoints."
                        checked={draft.aiBrain.streamingEnabled}
                        onChange={(v) =>
                          onUpdateDraft((p) => ({
                            ...p,
                            aiBrain: { ...p.aiBrain, streamingEnabled: v },
                          }))
                        }
                      />

                      <ToggleRow
                        id="toggle-ai-explicit-fallback"
                        label="Allow explicit provider fallback on failure"
                        description="Disabled by default. When enabled, Buddy may try your chosen fallback provider if the primary provider fails and will clearly notify you."
                        checked={draft.aiBrain.autoFallbackEnabled}
                        onChange={(v) =>
                          onUpdateDraft((p) => ({
                            ...p,
                            aiBrain: {
                              ...p.aiBrain,
                              autoFallbackEnabled: v,
                              fallbackProvider:
                                v && !p.aiBrain.fallbackProvider
                                  ? p.aiBrain.provider === AiBrainProvider.GOOGLE_GEMINI
                                    ? AiBrainProvider.CUSTOM_API
                                    : AiBrainProvider.GOOGLE_GEMINI
                                  : p.aiBrain.fallbackProvider,
                            },
                          }))
                        }
                      />
                    </div>

                    {draft.aiBrain.autoFallbackEnabled && (
                      <div className="mt-3">
                        <label
                          htmlFor="ai-fallback-provider"
                          className="block text-xs font-semibold text-zinc-700 dark:text-zinc-300"
                        >
                          Fallback Provider
                        </label>
                        <select
                          id="ai-fallback-provider"
                          value={
                            draft.aiBrain.fallbackProvider ||
                            (draft.aiBrain.provider === AiBrainProvider.GOOGLE_GEMINI
                              ? AiBrainProvider.CUSTOM_API
                              : AiBrainProvider.GOOGLE_GEMINI)
                          }
                          onChange={(e) =>
                            onUpdateDraft((prev) => ({
                              ...prev,
                              aiBrain: {
                                ...prev.aiBrain,
                                fallbackProvider: e.target.value as AiBrainProvider,
                              },
                            }))
                          }
                          className="mt-1.5 w-full sm:w-72 rounded-xl border border-zinc-300 dark:border-zinc-700 bg-white dark:bg-[#0d0d11] px-3.5 py-2 text-sm text-zinc-900 dark:text-zinc-100 focus:border-[#c6f432] focus:outline-none cursor-pointer"
                        >
                          <option value={AiBrainProvider.CUSTOM_API}>Custom API</option>
                          <option value={AiBrainProvider.GOOGLE_GEMINI}>Google Gemini</option>
                        </select>
                      </div>
                    )}
                  </div>

                  {/* AI Usage & Metrics Panel */}
                  <div className="border-t border-zinc-200 dark:border-zinc-800 pt-5">
                    <div className="flex items-center justify-between gap-2">
                      <div className="flex items-center gap-2">
                        <Activity className="h-4 w-4 text-[#c6f432]" />
                        <h3 className="text-xs font-semibold uppercase tracking-wider text-zinc-500 dark:text-zinc-400">
                          AI Usage & Metrics
                        </h3>
                      </div>
                      {onRefreshUsage && (
                        <button
                          type="button"
                          onClick={onRefreshUsage}
                          disabled={!backendConnected}
                          className="inline-flex items-center gap-1 rounded-lg border border-zinc-200 dark:border-zinc-800 px-2.5 py-1 text-[11px] font-medium text-zinc-600 dark:text-zinc-300 hover:bg-zinc-100 dark:hover:bg-zinc-800 disabled:opacity-50 cursor-pointer"
                        >
                          <RefreshCw className="h-3 w-3" />
                          Refresh
                        </button>
                      )}
                    </div>

                    <div className="mt-3 grid grid-cols-2 gap-2.5 sm:grid-cols-4">
                      <div className="rounded-xl border border-zinc-200 dark:border-zinc-800 bg-white dark:bg-[#0e0e12] p-3">
                        <div className="text-[11px] text-zinc-500 dark:text-zinc-400">Requests</div>
                        <div className="mt-0.5 font-mono-tabular text-base font-semibold text-zinc-900 dark:text-zinc-100">
                          {usageSummary?.total_requests ?? 0}
                        </div>
                        <div className="text-[10px] text-zinc-400">
                          Active: {usageSummary?.active_requests ?? 0}
                        </div>
                      </div>
                      <div className="rounded-xl border border-zinc-200 dark:border-zinc-800 bg-white dark:bg-[#0e0e12] p-3">
                        <div className="text-[11px] text-zinc-500 dark:text-zinc-400">Succeeded</div>
                        <div className="mt-0.5 font-mono-tabular text-base font-semibold text-emerald-600 dark:text-emerald-400">
                          {usageSummary?.succeeded ?? 0}
                        </div>
                        <div className="text-[10px] text-zinc-400">
                          Cancelled: {usageSummary?.cancelled ?? 0}
                        </div>
                      </div>
                      <div className="rounded-xl border border-zinc-200 dark:border-zinc-800 bg-white dark:bg-[#0e0e12] p-3">
                        <div className="text-[11px] text-zinc-500 dark:text-zinc-400">Failed</div>
                        <div className="mt-0.5 font-mono-tabular text-base font-semibold text-rose-600 dark:text-rose-400">
                          {usageSummary?.failed ?? 0}
                        </div>
                        <div className="text-[10px] text-zinc-400">Real API outcomes</div>
                      </div>
                      <div className="rounded-xl border border-zinc-200 dark:border-zinc-800 bg-white dark:bg-[#0e0e12] p-3">
                        <div className="text-[11px] text-zinc-500 dark:text-zinc-400">API-Reported Tokens</div>
                        <div className="mt-0.5 font-mono-tabular text-base font-semibold text-zinc-900 dark:text-zinc-100">
                          {usageSummary && usageSummary.tokens_reported_count > 0
                            ? usageSummary.total_tokens.toLocaleString()
                            : '—'}
                        </div>
                        <div className="text-[10px] text-zinc-400">
                          {usageSummary && usageSummary.tokens_reported_count > 0
                            ? `In ${usageSummary.input_tokens.toLocaleString()} · Out ${usageSummary.output_tokens.toLocaleString()}`
                            : 'Awaiting reported usage'}
                        </div>
                      </div>
                    </div>

                    {usageSummary && Object.keys(usageSummary.by_provider).length > 0 && (
                      <div className="mt-2.5 flex flex-wrap gap-2 text-[11px] text-zinc-500 dark:text-zinc-400">
                        {Object.values(usageSummary.by_provider).map((p) => (
                          <span
                            key={p.provider}
                            className="rounded-lg border border-zinc-200 dark:border-zinc-800 bg-white dark:bg-[#0e0e12] px-2.5 py-1 font-mono-tabular"
                          >
                            {p.provider}: {p.succeeded}/{p.total_requests} ok
                            {p.last_model ? ` · ${p.last_model}` : ''}
                          </span>
                        ))}
                      </div>
                    )}
                  </div>

                  <FeedbackBanner feedback={feedbackByTab[SettingsTab.AI_BRAIN] || null} />

                  <div className="flex flex-wrap items-center gap-3 border-t border-zinc-200 dark:border-zinc-800 pt-5">
                    <button
                      type="button"
                      disabled={!backendConnected || busyAction !== null}
                      onClick={async () => {
                        if (isSectionDirty(SettingsTab.AI_BRAIN)) {
                          setTabFeedback(SettingsTab.AI_BRAIN, {
                            type: 'warning',
                            message:
                              'You have unsaved AI Brain changes or a typed API key. Save Settings first so the backend tests your updated configuration and stored credential.',
                          });
                          return;
                        }
                        if (draft.aiBrain.provider === AiBrainProvider.CUSTOM_API) {
                          if (!validateCustomApi(true)) {
                            setTabFeedback(SettingsTab.AI_BRAIN, {
                              type: 'error',
                              message:
                                'Custom API configuration is incomplete. Open the Custom API tab to complete and save required fields.',
                            });
                            return;
                          }
                        } else if (!validateAiBrain(true)) {
                          setTabFeedback(SettingsTab.AI_BRAIN, {
                            type: 'error',
                            message: 'Please store a valid Google Gemini API key before testing the connection.',
                          });
                          return;
                        }
                        const providerKey =
                          draft.aiBrain.provider === AiBrainProvider.GOOGLE_GEMINI
                            ? 'gemini'
                            : 'custom_api';
                        setBusyAction('test:aiBrain');
                        try {
                          const res = await onTestProvider(providerKey);
                          setTabFeedback(SettingsTab.AI_BRAIN, {
                            type: res.connected ? 'info' : 'error',
                            message: res.message,
                          });
                        } catch (err) {
                          setTabFeedback(SettingsTab.AI_BRAIN, {
                            type: 'error',
                            message: err instanceof Error ? err.message : 'Backend connection test failed.',
                          });
                        } finally {
                          setBusyAction(null);
                        }
                      }}
                      className="inline-flex items-center gap-2 rounded-xl border border-zinc-300 dark:border-zinc-700 bg-white dark:bg-[#0e0e12] px-4 py-2.5 text-sm font-semibold text-zinc-800 dark:text-zinc-200 hover:bg-zinc-100 dark:hover:bg-zinc-800 disabled:opacity-50 disabled:cursor-not-allowed transition-colors cursor-pointer"
                    >
                      {busyAction === 'test:aiBrain' ? 'Testing...' : 'Test Connection'}
                    </button>

                    <button
                      type="button"
                      disabled={!backendConnected || busyAction !== null}
                      onClick={async () => {
                        if (
                          draft.aiBrain.provider === AiBrainProvider.GOOGLE_GEMINI &&
                          !validateAiBrain(false)
                        ) {
                          setTabFeedback(SettingsTab.AI_BRAIN, {
                            type: 'error',
                            message: 'Please fix the highlighted Google Gemini API key error before saving.',
                          });
                          return;
                        }
                        setBusyAction('save:aiBrain');
                        try {
                          const cred =
                            draft.aiBrain.provider === AiBrainProvider.GOOGLE_GEMINI &&
                            draft.aiBrain.geminiApiKey.trim()
                              ? {
                                  provider: 'gemini' as CredentialProviderKey,
                                  apiKey: draft.aiBrain.geminiApiKey.trim(),
                                }
                              : undefined;
                          await onSaveSection('aiBrain', 'AI Brain Settings', cred);
                          setTabFeedback(SettingsTab.AI_BRAIN, {
                            type: 'info',
                            message: cred
                              ? 'AI Brain preferences persisted to SQLite and credential saved in secure backend storage. Test Connection to verify the live API.'
                              : 'AI Brain preferences persisted to SQLite.',
                          });
                        } catch (err) {
                          setTabFeedback(SettingsTab.AI_BRAIN, {
                            type: 'error',
                            message: err instanceof Error ? err.message : 'Failed to save AI Brain settings.',
                          });
                        } finally {
                          setBusyAction(null);
                        }
                      }}
                      className="inline-flex items-center gap-2 rounded-xl bg-[#c6f432] px-5 py-2.5 text-sm font-semibold text-black hover:bg-[#b5e424] disabled:opacity-50 disabled:cursor-not-allowed transition-colors cursor-pointer"
                    >
                      <Save className="h-4 w-4" aria-hidden="true" />
                      {busyAction === 'save:aiBrain' ? 'Saving...' : 'Save Settings'}
                    </button>
                  </div>
                </div>
              </div>
            )}

            {/* B. SPEECH-TO-TEXT & VOICE SETTINGS */}
            {activeTab === SettingsTab.SPEECH_TO_TEXT && (
              <div>
                <div className="flex flex-wrap items-start justify-between gap-3 border-b border-zinc-200 dark:border-zinc-800 pb-4">
                  <div>
                    <h2 className="text-lg font-semibold text-zinc-900 dark:text-zinc-50">
                      Speech-to-Text & Voice Settings
                    </h2>
                    <p className="mt-1 text-xs text-zinc-500 dark:text-zinc-400">
                      Configure Groq Whisper transcription, local wake-word detection, microphone selection, and voice command sensitivity.
                    </p>
                  </div>
                  <ConnectionStatusReadout
                    configured={sttConfigured}
                    backendConnected={backendConnected}
                    providerStatus={backendHealth?.providers?.groq}
                  />
                </div>

                <div className="mt-5 space-y-5">
                  <div>
                    <label
                      htmlFor="stt-provider-display"
                      className="block text-xs font-semibold text-zinc-700 dark:text-zinc-300"
                    >
                      Speech-to-Text Provider
                    </label>
                    <input
                      id="stt-provider-display"
                      type="text"
                      value="Groq API (Whisper)"
                      readOnly
                      className="mt-1.5 w-full rounded-xl border border-zinc-200 dark:border-zinc-800 bg-zinc-100 dark:bg-zinc-900/70 px-3.5 py-2.5 text-sm font-medium text-zinc-700 dark:text-zinc-300 focus:outline-none"
                    />
                  </div>

                  <div>
                    <label
                      htmlFor="whisper-model-select"
                      className="block text-xs font-semibold text-zinc-700 dark:text-zinc-300"
                    >
                      Whisper Model
                    </label>
                    <select
                      id="whisper-model-select"
                      value={draft.stt.whisperModel}
                      onChange={(e) => {
                        setTabFeedback(SettingsTab.SPEECH_TO_TEXT, null);
                        onUpdateDraft((prev) => ({
                          ...prev,
                          stt: { ...prev.stt, whisperModel: e.target.value },
                        }));
                      }}
                      className="mt-1.5 w-full rounded-xl border border-zinc-300 dark:border-zinc-700 bg-white dark:bg-[#0d0d11] px-3.5 py-2.5 text-sm text-zinc-900 dark:text-zinc-100 focus:border-[#c6f432] focus:outline-none cursor-pointer"
                    >
                      <option value="whisper-large-v3">whisper-large-v3 (High accuracy multilingual)</option>
                      <option value="whisper-large-v3-turbo">whisper-large-v3-turbo (Faster transcription)</option>
                      <option value="distil-whisper-large-v3-en">distil-whisper-large-v3-en (English optimized)</option>
                    </select>
                  </div>

                  <ApiKeyInput
                    id="groq-api-key"
                    label="Groq API Key"
                    value={draft.stt.groqApiKey}
                    placeholder="Enter Groq API key"
                    credentialStatus={credentials.groq}
                    error={errors.groqApiKey}
                    busy={busyAction !== null}
                    onDeleteStored={() =>
                      handleDeleteProviderCredential(
                        SettingsTab.SPEECH_TO_TEXT,
                        'groq',
                        'Groq API Key'
                      )
                    }
                    onChange={(val) => {
                      clearFieldError('groqApiKey');
                      setTabFeedback(SettingsTab.SPEECH_TO_TEXT, null);
                      onUpdateDraft((prev) => ({
                        ...prev,
                        stt: { ...prev.stt, groqApiKey: val },
                      }));
                    }}
                  />

                  {/* Microphone & Voice Control */}
                  <div className="border-t border-zinc-200 dark:border-zinc-800 pt-5 space-y-4">
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <div>
                        <h3 className="text-xs font-semibold uppercase tracking-wider text-zinc-500 dark:text-zinc-400">
                          Microphone & Voice Control
                        </h3>
                        {voiceDevices && (
                          <p className="mt-0.5 text-[11px] text-zinc-500 dark:text-zinc-400">
                            {voiceDevices.has_hardware_input
                              ? `Desktop audio ready (${voiceDevices.platform}).`
                              : voiceDevices.host_audio_error
                                ? `Host PortAudio unavailable (${voiceDevices.host_audio_error}). Browser Web Audio capture is active.`
                                : 'No host hardware microphone detected; Browser Web Audio capture is active.'}
                          </p>
                        )}
                      </div>
                      <div className="flex flex-wrap items-center gap-2">
                        {onOpenMicPermissions && (
                          <button
                            type="button"
                            onClick={onOpenMicPermissions}
                            disabled={!backendConnected}
                            className="inline-flex items-center gap-1 rounded-lg border border-zinc-200 dark:border-zinc-800 px-2.5 py-1 text-[11px] font-medium text-zinc-700 dark:text-zinc-200 hover:border-[#c6f432] disabled:opacity-50 cursor-pointer"
                          >
                            <Mic className="h-3 w-3" />
                            Mic Permissions
                          </button>
                        )}
                        {onRefreshVoiceDevices && (
                          <button
                            type="button"
                            onClick={onRefreshVoiceDevices}
                            disabled={!backendConnected}
                            className="inline-flex items-center gap-1 rounded-lg border border-zinc-200 dark:border-zinc-800 px-2.5 py-1 text-[11px] font-medium text-zinc-600 dark:text-zinc-300 hover:bg-zinc-100 dark:hover:bg-zinc-800 disabled:opacity-50 cursor-pointer"
                          >
                            <RefreshCw className="h-3 w-3" />
                            Refresh Devices
                          </button>
                        )}
                      </div>
                    </div>

                    <div>
                      <label
                        htmlFor="voice-device-select"
                        className="block text-xs font-semibold text-zinc-700 dark:text-zinc-300"
                      >
                        Microphone Input Device
                      </label>
                      <select
                        id="voice-device-select"
                        value={draft.voice.selectedDeviceId}
                        onChange={(e) => {
                          setTabFeedback(SettingsTab.SPEECH_TO_TEXT, null);
                          onUpdateDraft((prev) => ({
                            ...prev,
                            voice: { ...prev.voice, selectedDeviceId: e.target.value },
                          }));
                        }}
                        className="mt-1.5 w-full rounded-xl border border-zinc-300 dark:border-zinc-700 bg-white dark:bg-[#0d0d11] px-3.5 py-2.5 text-sm text-zinc-900 dark:text-zinc-100 focus:border-[#c6f432] focus:outline-none cursor-pointer"
                      >
                        {!voiceDevices?.devices?.length && (
                          <>
                            <option value="default">System Default Microphone</option>
                            <option value="browser">Browser Microphone (Web Audio)</option>
                          </>
                        )}
                        {voiceDevices?.devices?.map((dev) => (
                          <option key={dev.id} value={dev.id}>
                            {dev.name} ({dev.transport === 'browser' ? 'Browser' : `${dev.sample_rate} Hz`})
                          </option>
                        ))}
                        {voiceDevices?.devices?.length &&
                          !voiceDevices.devices.some((d) => d.id === draft.voice.selectedDeviceId) && (
                            <option value={draft.voice.selectedDeviceId}>
                              {draft.voice.selectedDeviceId} (Saved selection)
                            </option>
                          )}
                      </select>
                    </div>

                    <div className="grid gap-4 sm:grid-cols-2">
                      <div>
                        <label
                          htmlFor="voice-language-mode"
                          className="block text-xs font-semibold text-zinc-700 dark:text-zinc-300"
                        >
                          Recognition Language Mode
                        </label>
                        <select
                          id="voice-language-mode"
                          value={draft.voice.languageMode}
                          onChange={(e) => {
                            setTabFeedback(SettingsTab.SPEECH_TO_TEXT, null);
                            onUpdateDraft((prev) => ({
                              ...prev,
                              voice: {
                                ...prev.voice,
                                languageMode: e.target.value as 'auto' | 'ur' | 'en',
                              },
                            }));
                          }}
                          className="mt-1.5 w-full rounded-xl border border-zinc-300 dark:border-zinc-700 bg-white dark:bg-[#0d0d11] px-3.5 py-2.5 text-sm text-zinc-900 dark:text-zinc-100 focus:border-[#c6f432] focus:outline-none cursor-pointer"
                        >
                          <option value="auto">Auto (Urdu + Roman Urdu + English)</option>
                          <option value="ur">Urdu Focus (ur)</option>
                          <option value="en">English Focus (en)</option>
                        </select>
                      </div>

                      <div>
                        <label
                          htmlFor="voice-wake-sensitivity"
                          className="block text-xs font-semibold text-zinc-700 dark:text-zinc-300"
                        >
                          Wake Word Sensitivity
                        </label>
                        <select
                          id="voice-wake-sensitivity"
                          value={draft.voice.wakeSensitivity}
                          onChange={(e) => {
                            setTabFeedback(SettingsTab.SPEECH_TO_TEXT, null);
                            onUpdateDraft((prev) => ({
                              ...prev,
                              voice: {
                                ...prev.voice,
                                wakeSensitivity: e.target.value as 'low' | 'balanced' | 'high',
                              },
                            }));
                          }}
                          className="mt-1.5 w-full rounded-xl border border-zinc-300 dark:border-zinc-700 bg-white dark:bg-[#0d0d11] px-3.5 py-2.5 text-sm text-zinc-900 dark:text-zinc-100 focus:border-[#c6f432] focus:outline-none cursor-pointer"
                        >
                          <option value="low">Low (Fewer false triggers)</option>
                          <option value="balanced">Balanced (Recommended)</option>
                          <option value="high">High (Easier wake detection)</option>
                        </select>
                      </div>
                    </div>

                    <div className="grid gap-4 sm:grid-cols-2">
                      <div>
                        <label
                          htmlFor="voice-silence-ms"
                          className="block text-xs font-semibold text-zinc-700 dark:text-zinc-300"
                        >
                          Silence Cutoff (ms)
                        </label>
                        <BoundedNumberInput
                          id="voice-silence-ms"
                          min={400}
                          max={4000}
                          step={100}
                          fallback={1200}
                          value={draft.voice.silenceDurationMs}
                          onCommit={(val) =>
                            onUpdateDraft((prev) => ({
                              ...prev,
                              voice: { ...prev.voice, silenceDurationMs: val },
                            }))
                          }
                        />
                      </div>

                      <div>
                        <label
                          htmlFor="voice-listening-timeout"
                          className="block text-xs font-semibold text-zinc-700 dark:text-zinc-300"
                        >
                          Listening Timeout (sec)
                        </label>
                        <BoundedNumberInput
                          id="voice-listening-timeout"
                          min={3}
                          max={45}
                          fallback={12}
                          value={draft.voice.listeningTimeoutSeconds}
                          onCommit={(val) =>
                            onUpdateDraft((prev) => ({
                              ...prev,
                              voice: { ...prev.voice, listeningTimeoutSeconds: val },
                            }))
                          }
                        />
                      </div>
                    </div>

                    <div>
                      <label
                        htmlFor="voice-activation-response"
                        className="block text-xs font-semibold text-zinc-700 dark:text-zinc-300"
                      >
                        Activation Response (Phase 5 TTS Hook)
                      </label>
                      <input
                        id="voice-activation-response"
                        type="text"
                        maxLength={120}
                        value={draft.voice.activationResponse}
                        onChange={(e) => {
                          setTabFeedback(SettingsTab.SPEECH_TO_TEXT, null);
                          onUpdateDraft((prev) => ({
                            ...prev,
                            voice: { ...prev.voice, activationResponse: e.target.value },
                          }));
                        }}
                        placeholder="Yes, I'm listening."
                        className="mt-1.5 w-full rounded-xl border border-zinc-300 dark:border-zinc-700 bg-white dark:bg-[#0d0d11] px-3.5 py-2.5 text-sm text-zinc-900 dark:text-zinc-100 focus:border-[#c6f432] focus:outline-none"
                      />
                    </div>

                    <div className="divide-y divide-zinc-200/80 dark:divide-zinc-800/80">
                      <ToggleRow
                        id="toggle-voice-wake-word"
                        label='Local wake word detection ("Hey Buddy" / "Hello Buddy")'
                        description="Detects wake phrases locally offline without sending standby audio to Groq cloud."
                        checked={draft.voice.wakeWordEnabled}
                        onChange={(v) =>
                          onUpdateDraft((p) => ({
                            ...p,
                            voice: { ...p.voice, wakeWordEnabled: v },
                          }))
                        }
                      />
                      <ToggleRow
                        id="toggle-voice-standby"
                        label="Continuous standby listening when Mic is ON"
                        description="Keep microphone standby active to detect wake words automatically."
                        checked={draft.voice.standbyListeningEnabled}
                        onChange={(v) =>
                          onUpdateDraft((p) => ({
                            ...p,
                            voice: { ...p.voice, standbyListeningEnabled: v },
                          }))
                        }
                      />
                      <ToggleRow
                        id="toggle-voice-noise-suppression"
                        label="Browser noise suppression"
                        description="Filter ambient background noise during Web Audio microphone capture."
                        checked={draft.voice.noiseSuppression}
                        onChange={(v) =>
                          onUpdateDraft((p) => ({
                            ...p,
                            voice: { ...p.voice, noiseSuppression: v },
                          }))
                        }
                      />
                      <ToggleRow
                        id="toggle-voice-agc"
                        label="Automatic gain control"
                        description="Normalize microphone input levels during capture."
                        checked={draft.voice.autoGainControl}
                        onChange={(v) =>
                          onUpdateDraft((p) => ({
                            ...p,
                            voice: { ...p.voice, autoGainControl: v },
                          }))
                        }
                      />
                    </div>
                  </div>

                  <FeedbackBanner feedback={feedbackByTab[SettingsTab.SPEECH_TO_TEXT] || null} />

                  <div className="flex flex-wrap items-center gap-3 border-t border-zinc-200 dark:border-zinc-800 pt-5">
                    <button
                      type="button"
                      disabled={!backendConnected || busyAction !== null}
                      onClick={async () => {
                        if (isSectionDirty(SettingsTab.SPEECH_TO_TEXT)) {
                          setTabFeedback(SettingsTab.SPEECH_TO_TEXT, {
                            type: 'warning',
                            message:
                              'You have unsaved Speech-to-Text or Voice changes, or a typed API key. Save Settings first so the backend tests your updated configuration.',
                          });
                          return;
                        }
                        if (!validateStt(true)) {
                          setTabFeedback(SettingsTab.SPEECH_TO_TEXT, {
                            type: 'error',
                            message: 'Please store a valid Groq API key before testing the connection.',
                          });
                          return;
                        }
                        setBusyAction('test:stt');
                        try {
                          const res = await onTestProvider('groq');
                          setTabFeedback(SettingsTab.SPEECH_TO_TEXT, {
                            type: res.connected ? 'info' : 'error',
                            message: res.message,
                          });
                        } catch (err) {
                          setTabFeedback(SettingsTab.SPEECH_TO_TEXT, {
                            type: 'error',
                            message: err instanceof Error ? err.message : 'Backend connection test failed.',
                          });
                        } finally {
                          setBusyAction(null);
                        }
                      }}
                      className="inline-flex items-center gap-2 rounded-xl border border-zinc-300 dark:border-zinc-700 bg-white dark:bg-[#0e0e12] px-4 py-2.5 text-sm font-semibold text-zinc-800 dark:text-zinc-200 hover:bg-zinc-100 dark:hover:bg-zinc-800 disabled:opacity-50 disabled:cursor-not-allowed transition-colors cursor-pointer"
                    >
                      {busyAction === 'test:stt' ? 'Testing...' : 'Test Connection'}
                    </button>

                    <button
                      type="button"
                      disabled={!backendConnected || busyAction !== null}
                      onClick={async () => {
                        if (!validateStt(false)) {
                          setTabFeedback(SettingsTab.SPEECH_TO_TEXT, {
                            type: 'error',
                            message: 'Please fix the Groq API key field before saving.',
                          });
                          return;
                        }
                        setBusyAction('save:stt');
                        try {
                          const cred = draft.stt.groqApiKey.trim()
                            ? {
                                provider: 'groq' as CredentialProviderKey,
                                apiKey: draft.stt.groqApiKey.trim(),
                              }
                            : undefined;
                          await onSaveSection('stt', 'Speech-to-Text & Voice Settings', cred, 'voice');
                          setTabFeedback(SettingsTab.SPEECH_TO_TEXT, {
                            type: 'info',
                            message: cred
                              ? 'Speech-to-Text & Voice preferences persisted to SQLite and Groq credential saved in secure backend storage. Test Connection to verify the live Groq API.'
                              : 'Speech-to-Text & Voice preferences persisted to SQLite.',
                          });
                        } catch (err) {
                          setTabFeedback(SettingsTab.SPEECH_TO_TEXT, {
                            type: 'error',
                            message: err instanceof Error ? err.message : 'Failed to save Speech-to-Text & Voice settings.',
                          });
                        } finally {
                          setBusyAction(null);
                        }
                      }}
                      className="inline-flex items-center gap-2 rounded-xl bg-[#c6f432] px-5 py-2.5 text-sm font-semibold text-black hover:bg-[#b5e424] disabled:opacity-50 disabled:cursor-not-allowed transition-colors cursor-pointer"
                    >
                      <Save className="h-4 w-4" aria-hidden="true" />
                      {busyAction === 'save:stt' ? 'Saving...' : 'Save Settings'}
                    </button>
                  </div>
                </div>
              </div>
            )}

            {/* C. TEXT-TO-SPEECH SETTINGS */}
            {activeTab === SettingsTab.TEXT_TO_SPEECH && (
              <div>
                <div className="flex flex-wrap items-start justify-between gap-3 border-b border-zinc-200 dark:border-zinc-800 pb-4">
                  <div>
                    <h2 className="text-lg font-semibold text-zinc-900 dark:text-zinc-50">
                      Text-to-Speech Settings
                    </h2>
                    <p className="mt-1 text-xs text-zinc-500 dark:text-zinc-400">
                      Configure real AI voice synthesis and playback output. Switching TTS providers operates
                      independently of your AI Brain and Speech-to-Text settings.
                    </p>
                  </div>
                  <ConnectionStatusReadout
                    configured={ttsConfigured}
                    backendConnected={backendConnected}
                    providerStatus={
                      saved.tts.provider === TtsProvider.AZURE
                        ? backendHealth?.providers?.azure_tts
                        : backendHealth?.providers?.elevenlabs
                    }
                  />
                </div>

                <div className="mt-5 space-y-5">
                  <div>
                    <span
                      id="tts-provider-label"
                      className="block text-xs font-semibold text-zinc-700 dark:text-zinc-300"
                    >
                      Voice Synthesis Provider
                    </span>
                    <div
                      role="group"
                      aria-labelledby="tts-provider-label"
                      className="mt-2 grid gap-3 sm:grid-cols-2"
                    >
                      <button
                        type="button"
                        onClick={() => {
                          setTabFeedback(SettingsTab.TEXT_TO_SPEECH, null);
                          onUpdateDraft((prev) => ({
                            ...prev,
                            tts: { ...prev.tts, provider: TtsProvider.AZURE },
                          }));
                        }}
                        aria-pressed={draft.tts.provider === TtsProvider.AZURE}
                        className={`rounded-xl border p-4 text-left transition-colors cursor-pointer ${
                          draft.tts.provider === TtsProvider.AZURE
                            ? 'border-[#c6f432] bg-[#c6f432]/10'
                            : 'border-zinc-200 dark:border-zinc-800 bg-white dark:bg-[#0e0e12] hover:border-zinc-300 dark:hover:border-zinc-700'
                        }`}
                      >
                        <div className="text-sm font-semibold text-zinc-900 dark:text-zinc-100">
                          Microsoft Azure AI Speech
                        </div>
                        <div className="mt-0.5 text-xs text-zinc-500 dark:text-zinc-400">
                          Neural voices including Pakistani Urdu (Asad & Uzma) and expressive English
                        </div>
                      </button>

                      <button
                        type="button"
                        onClick={() => {
                          setTabFeedback(SettingsTab.TEXT_TO_SPEECH, null);
                          onUpdateDraft((prev) => ({
                            ...prev,
                            tts: { ...prev.tts, provider: TtsProvider.ELEVENLABS },
                          }));
                        }}
                        aria-pressed={draft.tts.provider === TtsProvider.ELEVENLABS}
                        className={`rounded-xl border p-4 text-left transition-colors cursor-pointer ${
                          draft.tts.provider === TtsProvider.ELEVENLABS
                            ? 'border-[#c6f432] bg-[#c6f432]/10'
                            : 'border-zinc-200 dark:border-zinc-800 bg-white dark:bg-[#0e0e12] hover:border-zinc-300 dark:hover:border-zinc-700'
                        }`}
                      >
                        <div className="text-sm font-semibold text-zinc-900 dark:text-zinc-100">
                          ElevenLabs
                        </div>
                        <div className="mt-0.5 text-xs text-zinc-500 dark:text-zinc-400">
                          Expressive multilingual, turbo & custom Voice IDs
                        </div>
                      </button>
                    </div>
                  </div>

                  {draft.tts.provider === TtsProvider.AZURE ? (
                    <div className="space-y-4">
                      <ApiKeyInput
                        id="azure-tts-key"
                        label="Azure AI Speech API Key"
                        value={draft.tts.azure.apiKey}
                        placeholder="Enter Azure Speech subscription key"
                        credentialStatus={credentials.azure_tts}
                        error={errors.azureApiKey}
                        busy={busyAction !== null}
                        onDeleteStored={() =>
                          handleDeleteProviderCredential(
                            SettingsTab.TEXT_TO_SPEECH,
                            'azure_tts',
                            'Azure AI Speech API Key'
                          )
                        }
                        onChange={(val) => {
                          clearFieldError('azureApiKey');
                          setTabFeedback(SettingsTab.TEXT_TO_SPEECH, null);
                          onUpdateDraft((prev) => ({
                            ...prev,
                            tts: { ...prev.tts, azure: { ...prev.tts.azure, apiKey: val } },
                          }));
                        }}
                      />

                      <div className="grid gap-4 sm:grid-cols-2">
                        <div>
                          <label
                            htmlFor="azure-region"
                            className="block text-xs font-semibold text-zinc-700 dark:text-zinc-300"
                          >
                            Azure Region
                          </label>
                          {(() => {
                            const isCustomRegion = !AZURE_REGION_PRESETS.some(
                              (preset) => preset.value === draft.tts.azure.region
                            );
                            return (
                              <>
                                <select
                                  id="azure-region"
                                  value={isCustomRegion ? '__custom__' : draft.tts.azure.region}
                                  onChange={(e) => {
                                    const selected = e.target.value;
                                    clearFieldError('azureRegion');
                                    setTabFeedback(SettingsTab.TEXT_TO_SPEECH, null);
                                    onUpdateDraft((prev) => ({
                                      ...prev,
                                      tts: {
                                        ...prev.tts,
                                        azure: {
                                          ...prev.tts.azure,
                                          region: selected === '__custom__' ? '' : selected,
                                        },
                                      },
                                    }));
                                  }}
                                  className="mt-1.5 w-full rounded-xl border border-zinc-300 dark:border-zinc-700 bg-white dark:bg-[#0d0d11] px-3.5 py-2.5 text-sm text-zinc-900 dark:text-zinc-100 focus:border-[#c6f432] focus:outline-none cursor-pointer"
                                >
                                  {AZURE_REGION_PRESETS.map((preset) => (
                                    <option key={preset.value} value={preset.value}>
                                      {preset.label}
                                    </option>
                                  ))}
                                  <option value="__custom__">Custom region...</option>
                                </select>
                                {isCustomRegion && (
                                  <input
                                    id="azure-region-custom"
                                    type="text"
                                    aria-label="Custom Azure region"
                                    value={draft.tts.azure.region}
                                    onChange={(e) => {
                                      clearFieldError('azureRegion');
                                      setTabFeedback(SettingsTab.TEXT_TO_SPEECH, null);
                                      onUpdateDraft((prev) => ({
                                        ...prev,
                                        tts: {
                                          ...prev.tts,
                                          azure: { ...prev.tts.azure, region: e.target.value },
                                        },
                                      }));
                                    }}
                                    placeholder="e.g., eastasia, uksouth, qatarcentral"
                                    spellCheck={false}
                                    className={`mt-2 w-full rounded-xl border bg-white dark:bg-[#0d0d11] px-3.5 py-2.5 font-mono-tabular text-sm text-zinc-900 dark:text-zinc-100 placeholder:text-zinc-400 focus:outline-none ${
                                      errors.azureRegion
                                        ? 'border-rose-500'
                                        : 'border-zinc-300 dark:border-zinc-700 focus:border-[#c6f432]'
                                    }`}
                                  />
                                )}
                              </>
                            );
                          })()}
                          {errors.azureRegion && (
                            <p className="mt-1.5 text-xs font-medium text-rose-600 dark:text-rose-400">
                              {errors.azureRegion}
                            </p>
                          )}
                        </div>

                        <div>
                          <div className="flex items-center justify-between gap-2">
                            <label
                              htmlFor="azure-voice"
                              className="block text-xs font-semibold text-zinc-700 dark:text-zinc-300"
                            >
                              Voice Selection
                            </label>
                            <button
                              type="button"
                              disabled={!backendConnected || busyAction !== null}
                              onClick={async () => {
                                setBusyAction('voices:azure');
                                try {
                                  const res = await backendClient.getTtsVoices('azure_tts');
                                  const prioritized = res.voices.filter(
                                    (v) =>
                                      v.locale.startsWith('ur-') ||
                                      v.locale === 'en-US' ||
                                      v.locale === 'en-GB' ||
                                      v.is_preset ||
                                      v.voice_id === draft.tts.azure.voice
                                  );
                                  setAzureVoices(
                                    prioritized.length > 0 ? prioritized : AZURE_VOICE_FALLBACKS
                                  );
                                  setTabFeedback(SettingsTab.TEXT_TO_SPEECH, {
                                    type: 'info',
                                    message: `Loaded ${prioritized.length || res.voices.length} Azure Speech voices and expressive style capabilities.`,
                                  });
                                } catch (err) {
                                  setTabFeedback(SettingsTab.TEXT_TO_SPEECH, {
                                    type: 'error',
                                    message:
                                      err instanceof Error
                                        ? err.message
                                        : 'Unable to fetch live Azure voices.',
                                  });
                                } finally {
                                  setBusyAction(null);
                                }
                              }}
                              className="inline-flex items-center gap-1 rounded-lg border border-zinc-300 dark:border-zinc-700 px-2 py-0.5 text-[11px] font-medium text-zinc-700 dark:text-zinc-300 hover:border-[#c6f432] disabled:opacity-50 cursor-pointer"
                            >
                              <RefreshCw className="h-3 w-3" />
                              Refresh Voices
                            </button>
                          </div>
                          <select
                            id="azure-voice"
                            value={draft.tts.azure.voice}
                            onChange={(e) => {
                              setTabFeedback(SettingsTab.TEXT_TO_SPEECH, null);
                              onUpdateDraft((prev) => ({
                                ...prev,
                                tts: {
                                  ...prev.tts,
                                  azure: { ...prev.tts.azure, voice: e.target.value },
                                },
                              }));
                            }}
                            className="mt-1.5 w-full rounded-xl border border-zinc-300 dark:border-zinc-700 bg-white dark:bg-[#0d0d11] px-3.5 py-2.5 text-sm text-zinc-900 dark:text-zinc-100 focus:border-[#c6f432] focus:outline-none cursor-pointer"
                          >
                            {!azureVoices.some((v) => v.voice_id === draft.tts.azure.voice) && (
                              <option value={draft.tts.azure.voice}>{draft.tts.azure.voice}</option>
                            )}
                            {azureVoices.map((v) => (
                              <option key={v.voice_id} value={v.voice_id}>
                                {v.display_name}
                              </option>
                            ))}
                          </select>
                        </div>
                      </div>

                      {(() => {
                        const activeAzureMeta = azureVoices.find(
                          (v) => v.voice_id === draft.tts.azure.voice
                        );
                        const voiceSupportsStyles = Boolean(activeAzureMeta?.supports_styles);
                        return (
                          <div className="grid gap-4 rounded-xl border border-zinc-200 dark:border-zinc-800 bg-zinc-50/70 dark:bg-[#0c0c10] p-4 sm:grid-cols-3">
                            <div>
                              <label
                                htmlFor="azure-speaking-rate"
                                className="flex items-center justify-between text-xs font-semibold text-zinc-700 dark:text-zinc-300"
                              >
                                <span>Speaking Speed</span>
                                <span className="font-mono-tabular">
                                  {draft.tts.azure.speakingRate.toFixed(2)}x
                                </span>
                              </label>
                              <input
                                id="azure-speaking-rate"
                                type="range"
                                min={0.6}
                                max={1.6}
                                step={0.05}
                                value={draft.tts.azure.speakingRate}
                                onChange={(e) => {
                                  const val = Number(e.target.value);
                                  onUpdateDraft((prev) => ({
                                    ...prev,
                                    tts: {
                                      ...prev.tts,
                                      azure: { ...prev.tts.azure, speakingRate: val },
                                    },
                                  }));
                                }}
                                className="mt-2.5 w-full accent-[#c6f432] cursor-pointer"
                              />
                            </div>

                            <div>
                              <label
                                htmlFor="azure-pitch-percent"
                                className="flex items-center justify-between text-xs font-semibold text-zinc-700 dark:text-zinc-300"
                              >
                                <span>Voice Pitch</span>
                                <span className="font-mono-tabular">
                                  {draft.tts.azure.pitchPercent > 0
                                    ? `+${draft.tts.azure.pitchPercent}%`
                                    : `${draft.tts.azure.pitchPercent}%`}
                                </span>
                              </label>
                              <input
                                id="azure-pitch-percent"
                                type="range"
                                min={-20}
                                max={20}
                                step={2}
                                value={draft.tts.azure.pitchPercent}
                                onChange={(e) => {
                                  const val = Math.round(Number(e.target.value));
                                  onUpdateDraft((prev) => ({
                                    ...prev,
                                    tts: {
                                      ...prev.tts,
                                      azure: { ...prev.tts.azure, pitchPercent: val },
                                    },
                                  }));
                                }}
                                className="mt-2.5 w-full accent-[#c6f432] cursor-pointer"
                              />
                            </div>

                            <div>
                              <label
                                htmlFor="azure-expressive-style"
                                className="block text-xs font-semibold text-zinc-700 dark:text-zinc-300"
                              >
                                Expressive Tone
                              </label>
                              <select
                                id="azure-expressive-style"
                                disabled={!voiceSupportsStyles}
                                value={
                                  voiceSupportsStyles ? draft.tts.azure.expressiveStyle : 'neutral'
                                }
                                onChange={(e) => {
                                  onUpdateDraft((prev) => ({
                                    ...prev,
                                    tts: {
                                      ...prev.tts,
                                      azure: { ...prev.tts.azure, expressiveStyle: e.target.value },
                                    },
                                  }));
                                }}
                                className="mt-1.5 w-full rounded-xl border border-zinc-300 dark:border-zinc-700 bg-white dark:bg-[#0d0d11] px-3 py-2 text-xs text-zinc-900 dark:text-zinc-100 focus:border-[#c6f432] focus:outline-none disabled:opacity-60 cursor-pointer"
                              >
                                {AZURE_STYLE_OPTIONS.map((opt) => (
                                  <option key={opt.value} value={opt.value}>
                                    {opt.label}
                                  </option>
                                ))}
                              </select>
                              <p className="mt-1 text-[11px] text-zinc-500 dark:text-zinc-400">
                                {voiceSupportsStyles
                                  ? `Verified styles: ${(activeAzureMeta?.styles || []).slice(0, 4).join(', ')}`
                                  : 'Selected voice uses rate & pitch prosody (Azure styles apply to supported English neural voices).'}
                              </p>
                            </div>
                          </div>
                        );
                      })()}
                    </div>
                  ) : (
                    <div className="space-y-4">
                      <ApiKeyInput
                        id="elevenlabs-api-key"
                        label="ElevenLabs API Key"
                        value={draft.tts.elevenlabs.apiKey}
                        placeholder="Enter ElevenLabs API key"
                        credentialStatus={credentials.elevenlabs}
                        error={errors.elevenlabsApiKey}
                        busy={busyAction !== null}
                        onDeleteStored={() =>
                          handleDeleteProviderCredential(
                            SettingsTab.TEXT_TO_SPEECH,
                            'elevenlabs',
                            'ElevenLabs API Key'
                          )
                        }
                        onChange={(val) => {
                          clearFieldError('elevenlabsApiKey');
                          setTabFeedback(SettingsTab.TEXT_TO_SPEECH, null);
                          onUpdateDraft((prev) => ({
                            ...prev,
                            tts: {
                              ...prev.tts,
                              elevenlabs: { ...prev.tts.elevenlabs, apiKey: val },
                            },
                          }));
                        }}
                      />

                      <div className="grid gap-4 sm:grid-cols-2">
                        <div>
                          <div className="flex items-center justify-between gap-2">
                            <label
                              htmlFor="elevenlabs-voice"
                              className="block text-xs font-semibold text-zinc-700 dark:text-zinc-300"
                            >
                              Voice Selection
                            </label>
                            <button
                              type="button"
                              disabled={!backendConnected || busyAction !== null}
                              onClick={async () => {
                                setBusyAction('voices:elevenlabs');
                                try {
                                  const res = await backendClient.getTtsVoices('elevenlabs');
                                  setElevenVoices(res.voices);
                                  setTabFeedback(SettingsTab.TEXT_TO_SPEECH, {
                                    type: 'info',
                                    message: `Loaded ${res.voices.length} ElevenLabs account & library voices.`,
                                  });
                                } catch (err) {
                                  setTabFeedback(SettingsTab.TEXT_TO_SPEECH, {
                                    type: 'error',
                                    message:
                                      err instanceof Error
                                        ? err.message
                                        : 'Unable to fetch ElevenLabs voices.',
                                  });
                                } finally {
                                  setBusyAction(null);
                                }
                              }}
                              className="inline-flex items-center gap-1 rounded-lg border border-zinc-300 dark:border-zinc-700 px-2 py-0.5 text-[11px] font-medium text-zinc-700 dark:text-zinc-300 hover:border-[#c6f432] disabled:opacity-50 cursor-pointer"
                            >
                              <RefreshCw className="h-3 w-3" />
                              Refresh Voices
                            </button>
                          </div>
                          {(() => {
                            const combinedOptions = [
                              ...ELEVENLABS_VOICE_PRESETS.map((p) => ({
                                value: p.value,
                                label: p.label,
                              })),
                              ...elevenVoices
                                .filter(
                                  (ev) =>
                                    !ELEVENLABS_VOICE_PRESETS.some(
                                      (p) =>
                                        p.value === ev.voice_id ||
                                        ev.display_name.toLowerCase().startsWith(p.value.toLowerCase())
                                    )
                                )
                                .map((ev) => ({
                                  value: ev.voice_id,
                                  label: `${ev.display_name} (${ev.voice_id.slice(0, 8)}...)`,
                                })),
                            ];
                            const isCustomVoice = !combinedOptions.some(
                              (preset) => preset.value === draft.tts.elevenlabs.voice
                            );
                            return (
                              <>
                                <select
                                  id="elevenlabs-voice"
                                  value={isCustomVoice ? '__custom__' : draft.tts.elevenlabs.voice}
                                  onChange={(e) => {
                                    const selected = e.target.value;
                                    clearFieldError('elevenlabsVoice');
                                    setTabFeedback(SettingsTab.TEXT_TO_SPEECH, null);
                                    onUpdateDraft((prev) => ({
                                      ...prev,
                                      tts: {
                                        ...prev.tts,
                                        elevenlabs: {
                                          ...prev.tts.elevenlabs,
                                          voice: selected === '__custom__' ? '' : selected,
                                        },
                                      },
                                    }));
                                  }}
                                  className="mt-1.5 w-full rounded-xl border border-zinc-300 dark:border-zinc-700 bg-white dark:bg-[#0d0d11] px-3.5 py-2.5 text-sm text-zinc-900 dark:text-zinc-100 focus:border-[#c6f432] focus:outline-none cursor-pointer"
                                >
                                  {combinedOptions.map((preset) => (
                                    <option key={preset.value} value={preset.value}>
                                      {preset.label}
                                    </option>
                                  ))}
                                  <option value="__custom__">Custom Voice ID...</option>
                                </select>
                                {isCustomVoice && (
                                  <input
                                    id="elevenlabs-voice-custom"
                                    type="text"
                                    aria-label="Custom ElevenLabs Voice ID"
                                    value={draft.tts.elevenlabs.voice}
                                    onChange={(e) => {
                                      clearFieldError('elevenlabsVoice');
                                      setTabFeedback(SettingsTab.TEXT_TO_SPEECH, null);
                                      onUpdateDraft((prev) => ({
                                        ...prev,
                                        tts: {
                                          ...prev.tts,
                                          elevenlabs: {
                                            ...prev.tts.elevenlabs,
                                            voice: e.target.value,
                                          },
                                        },
                                      }));
                                    }}
                                    placeholder="Enter ElevenLabs Voice ID (e.g., 21m00Tcm4TlvDq8ikWAM)"
                                    spellCheck={false}
                                    className={`mt-2 w-full rounded-xl border bg-white dark:bg-[#0d0d11] px-3.5 py-2.5 font-mono-tabular text-sm text-zinc-900 dark:text-zinc-100 placeholder:text-zinc-400 focus:outline-none ${
                                      errors.elevenlabsVoice
                                        ? 'border-rose-500'
                                        : 'border-zinc-300 dark:border-zinc-700 focus:border-[#c6f432]'
                                    }`}
                                  />
                                )}
                              </>
                            );
                          })()}
                          {errors.elevenlabsVoice && (
                            <p className="mt-1.5 text-xs font-medium text-rose-600 dark:text-rose-400">
                              {errors.elevenlabsVoice}
                            </p>
                          )}
                        </div>

                        <div>
                          <label
                            htmlFor="elevenlabs-model"
                            className="block text-xs font-semibold text-zinc-700 dark:text-zinc-300"
                          >
                            Model Selection
                          </label>
                          <select
                            id="elevenlabs-model"
                            value={draft.tts.elevenlabs.model}
                            onChange={(e) => {
                              setTabFeedback(SettingsTab.TEXT_TO_SPEECH, null);
                              onUpdateDraft((prev) => ({
                                ...prev,
                                tts: {
                                  ...prev.tts,
                                  elevenlabs: { ...prev.tts.elevenlabs, model: e.target.value },
                                },
                              }));
                            }}
                            className="mt-1.5 w-full rounded-xl border border-zinc-300 dark:border-zinc-700 bg-white dark:bg-[#0d0d11] px-3.5 py-2.5 text-sm text-zinc-900 dark:text-zinc-100 focus:border-[#c6f432] focus:outline-none cursor-pointer"
                          >
                            <option value="eleven_multilingual_v2">
                              eleven_multilingual_v2 (Best multilingual & Urdu)
                            </option>
                            <option value="eleven_turbo_v2_5">
                              eleven_turbo_v2_5 (Low-latency balanced)
                            </option>
                            <option value="eleven_flash_v2_5">
                              eleven_flash_v2_5 (Ultra-fast real-time)
                            </option>
                            <option value="eleven_monolingual_v1">
                              eleven_monolingual_v1 (English only)
                            </option>
                          </select>
                          {draft.tts.elevenlabs.model === 'eleven_monolingual_v1' && (
                            <p className="mt-1 text-[11px] text-amber-600 dark:text-amber-400">
                              English-only model: switch to eleven_multilingual_v2 or Azure Speech for Urdu.
                            </p>
                          )}
                        </div>
                      </div>

                      <div className="grid gap-4 rounded-xl border border-zinc-200 dark:border-zinc-800 bg-zinc-50/70 dark:bg-[#0c0c10] p-4 sm:grid-cols-2 lg:grid-cols-4">
                        <div>
                          <label
                            htmlFor="el-stability"
                            className="flex items-center justify-between text-xs font-semibold text-zinc-700 dark:text-zinc-300"
                          >
                            <span>Stability</span>
                            <span className="font-mono-tabular">
                              {draft.tts.elevenlabs.stability.toFixed(2)}
                            </span>
                          </label>
                          <input
                            id="el-stability"
                            type="range"
                            min={0}
                            max={1}
                            step={0.05}
                            value={draft.tts.elevenlabs.stability}
                            onChange={(e) => {
                              const val = Number(e.target.value);
                              onUpdateDraft((prev) => ({
                                ...prev,
                                tts: {
                                  ...prev.tts,
                                  elevenlabs: { ...prev.tts.elevenlabs, stability: val },
                                },
                              }));
                            }}
                            className="mt-2.5 w-full accent-[#c6f432] cursor-pointer"
                          />
                        </div>

                        <div>
                          <label
                            htmlFor="el-similarity"
                            className="flex items-center justify-between text-xs font-semibold text-zinc-700 dark:text-zinc-300"
                          >
                            <span>Similarity</span>
                            <span className="font-mono-tabular">
                              {draft.tts.elevenlabs.similarityBoost.toFixed(2)}
                            </span>
                          </label>
                          <input
                            id="el-similarity"
                            type="range"
                            min={0}
                            max={1}
                            step={0.05}
                            value={draft.tts.elevenlabs.similarityBoost}
                            onChange={(e) => {
                              const val = Number(e.target.value);
                              onUpdateDraft((prev) => ({
                                ...prev,
                                tts: {
                                  ...prev.tts,
                                  elevenlabs: { ...prev.tts.elevenlabs, similarityBoost: val },
                                },
                              }));
                            }}
                            className="mt-2.5 w-full accent-[#c6f432] cursor-pointer"
                          />
                        </div>

                        <div>
                          <label
                            htmlFor="el-style"
                            className="flex items-center justify-between text-xs font-semibold text-zinc-700 dark:text-zinc-300"
                          >
                            <span>Style</span>
                            <span className="font-mono-tabular">
                              {draft.tts.elevenlabs.style.toFixed(2)}
                            </span>
                          </label>
                          <input
                            id="el-style"
                            type="range"
                            min={0}
                            max={1}
                            step={0.05}
                            value={draft.tts.elevenlabs.style}
                            onChange={(e) => {
                              const val = Number(e.target.value);
                              onUpdateDraft((prev) => ({
                                ...prev,
                                tts: {
                                  ...prev.tts,
                                  elevenlabs: { ...prev.tts.elevenlabs, style: val },
                                },
                              }));
                            }}
                            className="mt-2.5 w-full accent-[#c6f432] cursor-pointer"
                          />
                        </div>

                        <div>
                          <label
                            htmlFor="el-speed"
                            className="flex items-center justify-between text-xs font-semibold text-zinc-700 dark:text-zinc-300"
                          >
                            <span>Speed</span>
                            <span className="font-mono-tabular">
                              {draft.tts.elevenlabs.speed.toFixed(2)}x
                            </span>
                          </label>
                          <input
                            id="el-speed"
                            type="range"
                            min={0.7}
                            max={1.2}
                            step={0.05}
                            value={draft.tts.elevenlabs.speed}
                            onChange={(e) => {
                              const val = Number(e.target.value);
                              onUpdateDraft((prev) => ({
                                ...prev,
                                tts: {
                                  ...prev.tts,
                                  elevenlabs: { ...prev.tts.elevenlabs, speed: val },
                                },
                              }));
                            }}
                            className="mt-2.5 w-full accent-[#c6f432] cursor-pointer"
                          />
                        </div>
                      </div>

                      <ToggleRow
                        id="toggle-el-speaker-boost"
                        label="ElevenLabs Speaker Boost"
                        description="Enhances similarity and clarity toward the selected voice (slightly increases synthesis latency)."
                        checked={draft.tts.elevenlabs.useSpeakerBoost}
                        onChange={(v) =>
                          onUpdateDraft((p) => ({
                            ...p,
                            tts: {
                              ...p.tts,
                              elevenlabs: { ...p.tts.elevenlabs, useSpeakerBoost: v },
                            },
                          }))
                        }
                      />
                    </div>
                  )}

                  {/* Audio Output Device, Auto-Speak & Explicit Fallback */}
                  <div className="space-y-4 rounded-2xl border border-zinc-200 dark:border-zinc-800 bg-zinc-50/70 dark:bg-[#0e0e13] p-4">
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <div>
                        <h3 className="text-sm font-semibold text-zinc-900 dark:text-zinc-100">
                          Audio Output & Playback Controls
                        </h3>
                        <p className="text-xs text-zinc-500 dark:text-zinc-400">
                          Choose desktop speaker or browser audio output. Fallback is disabled unless explicitly enabled.
                        </p>
                      </div>
                      <div className="flex items-center gap-2">
                        {ttsStatus && (
                          <span className="rounded-lg border border-zinc-300 dark:border-zinc-700 px-2.5 py-1 text-[11px] font-medium text-zinc-700 dark:text-zinc-300">
                            Output: {ttsStatus.output_device_label || ttsStatus.output_transport}
                          </span>
                        )}
                        {onRefreshTtsDevices && (
                          <button
                            type="button"
                            disabled={!backendConnected}
                            onClick={onRefreshTtsDevices}
                            className="inline-flex items-center gap-1.5 rounded-lg border border-zinc-300 dark:border-zinc-700 px-2.5 py-1 text-xs font-medium text-zinc-700 dark:text-zinc-300 hover:border-[#c6f432] disabled:opacity-50 cursor-pointer"
                          >
                            <RefreshCw className="h-3 w-3" />
                            Refresh Speakers
                          </button>
                        )}
                      </div>
                    </div>

                    <div className="grid gap-4 sm:grid-cols-2">
                      <div>
                        <label
                          htmlFor="tts-output-device"
                          className="block text-xs font-semibold text-zinc-700 dark:text-zinc-300"
                        >
                          Output Audio Device
                        </label>
                        <select
                          id="tts-output-device"
                          value={draft.tts.outputDeviceId}
                          onChange={(e) => {
                            setTabFeedback(SettingsTab.TEXT_TO_SPEECH, null);
                            onUpdateDraft((prev) => ({
                              ...prev,
                              tts: { ...prev.tts, outputDeviceId: e.target.value },
                            }));
                          }}
                          className="mt-1.5 w-full rounded-xl border border-zinc-300 dark:border-zinc-700 bg-white dark:bg-[#0d0d11] px-3.5 py-2.5 text-sm text-zinc-900 dark:text-zinc-100 focus:border-[#c6f432] focus:outline-none cursor-pointer"
                        >
                          {!ttsDevices?.devices?.length && (
                            <option value="default">Default (Auto: Speaker or Browser Audio)</option>
                          )}
                          {ttsDevices?.devices?.map((dev) => (
                            <option key={dev.id} value={dev.id}>
                              {dev.name} ({dev.transport})
                            </option>
                          ))}
                        </select>
                      </div>

                      <div>
                        <label
                          htmlFor="tts-fallback-provider"
                          className="block text-xs font-semibold text-zinc-700 dark:text-zinc-300"
                        >
                          Explicit Fallback TTS Provider
                        </label>
                        <select
                          id="tts-fallback-provider"
                          disabled={!draft.tts.autoFallbackEnabled}
                          value={draft.tts.fallbackProvider || ''}
                          onChange={(e) => {
                            const val = e.target.value;
                            onUpdateDraft((prev) => ({
                              ...prev,
                              tts: {
                                ...prev.tts,
                                fallbackProvider: val ? (val as TtsProvider) : null,
                              },
                            }));
                          }}
                          className="mt-1.5 w-full rounded-xl border border-zinc-300 dark:border-zinc-700 bg-white dark:bg-[#0d0d11] px-3.5 py-2.5 text-sm text-zinc-900 dark:text-zinc-100 focus:border-[#c6f432] focus:outline-none disabled:opacity-50 cursor-pointer"
                        >
                          <option value="">None (Fail transparently)</option>
                          {draft.tts.provider !== TtsProvider.AZURE && (
                            <option value={TtsProvider.AZURE}>Microsoft Azure AI Speech</option>
                          )}
                          {draft.tts.provider !== TtsProvider.ELEVENLABS && (
                            <option value={TtsProvider.ELEVENLABS}>ElevenLabs</option>
                          )}
                        </select>
                      </div>
                    </div>

                    <div className="divide-y divide-zinc-200/80 dark:divide-zinc-800/80">
                      <ToggleRow
                        id="toggle-tts-auto-voice"
                        label="Automatically speak voice-initiated replies"
                        description="Speak Buddy's wake responses and AI answers automatically when interacting via microphone."
                        checked={draft.tts.autoSpeakVoiceReplies}
                        onChange={(v) =>
                          onUpdateDraft((p) => ({
                            ...p,
                            tts: { ...p.tts, autoSpeakVoiceReplies: v },
                          }))
                        }
                      />
                      <ToggleRow
                        id="toggle-tts-auto-chat"
                        label="Automatically speak typed chat replies"
                        description="Read Gemini / Custom API replies aloud even when submitted via the keyboard chat input."
                        checked={draft.tts.autoSpeakChatReplies}
                        onChange={(v) =>
                          onUpdateDraft((p) => ({
                            ...p,
                            tts: { ...p.tts, autoSpeakChatReplies: v },
                          }))
                        }
                      />
                      <ToggleRow
                        id="toggle-tts-fallback"
                        label="Explicit automatic TTS provider fallback"
                        description="Off by default. When enabled, falls back to your selected secondary TTS provider with an explicit notice if primary synthesis fails."
                        checked={draft.tts.autoFallbackEnabled}
                        onChange={(v) =>
                          onUpdateDraft((p) => ({
                            ...p,
                            tts: {
                              ...p.tts,
                              autoFallbackEnabled: v,
                              fallbackProvider:
                                v && !p.tts.fallbackProvider
                                  ? p.tts.provider === TtsProvider.AZURE
                                    ? TtsProvider.ELEVENLABS
                                    : TtsProvider.AZURE
                                  : v
                                    ? p.tts.fallbackProvider
                                    : null,
                            },
                          }))
                        }
                      />
                    </div>
                  </div>

                  {/* Isolated Voice Preview Box */}
                  <div className="space-y-3 rounded-2xl border border-zinc-200 dark:border-zinc-800 bg-zinc-50/70 dark:bg-[#0e0e13] p-4">
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <div>
                        <h3 className="text-sm font-semibold text-zinc-900 dark:text-zinc-100">
                          Voice Preview
                        </h3>
                        <p className="text-xs text-zinc-500 dark:text-zinc-400">
                          Plays using your stored API key and selected voice without modifying active conversations.
                        </p>
                      </div>
                      <div className="flex flex-wrap gap-1.5">
                        <button
                          type="button"
                          onClick={() =>
                            setPreviewText(
                              "Hello! I'm Buddy, your AI assistant. Let's get things done."
                            )
                          }
                          className="rounded-lg border border-zinc-300 dark:border-zinc-700 px-2 py-1 text-[11px] font-medium text-zinc-700 dark:text-zinc-300 hover:border-[#c6f432] cursor-pointer"
                        >
                          English Sample
                        </button>
                        <button
                          type="button"
                          onClick={() =>
                            setPreviewText('السلام علیکم! میں بڈی ہوں، آپ کا AI اسسٹنٹ۔')
                          }
                          className="rounded-lg border border-zinc-300 dark:border-zinc-700 px-2 py-1 text-[11px] font-medium text-zinc-700 dark:text-zinc-300 hover:border-[#c6f432] cursor-pointer"
                        >
                          اردو Sample
                        </button>
                        <button
                          type="button"
                          onClick={() =>
                            setPreviewText(
                              'Assalam o Alaikum! Main Buddy hoon, aap ki FastAPI aur Python help ke liye ready hoon.'
                            )
                          }
                          className="rounded-lg border border-zinc-300 dark:border-zinc-700 px-2 py-1 text-[11px] font-medium text-zinc-700 dark:text-zinc-300 hover:border-[#c6f432] cursor-pointer"
                        >
                          Roman Urdu Sample
                        </button>
                      </div>
                    </div>

                    <textarea
                      id="tts-preview-text"
                      dir="auto"
                      rows={2}
                      maxLength={500}
                      value={previewText}
                      onChange={(e) => setPreviewText(e.target.value)}
                      placeholder="Enter text in English, Urdu, or Roman Urdu to preview voice output..."
                      className="w-full rounded-xl border border-zinc-300 dark:border-zinc-700 bg-white dark:bg-[#0d0d11] px-3.5 py-2.5 text-sm text-zinc-900 dark:text-zinc-100 placeholder:text-zinc-400 focus:border-[#c6f432] focus:outline-none"
                    />
                  </div>

                  <FeedbackBanner feedback={feedbackByTab[SettingsTab.TEXT_TO_SPEECH] || null} />

                  <div className="flex flex-wrap items-center gap-3 border-t border-zinc-200 dark:border-zinc-800 pt-5">
                    {previewPlaying ? (
                      <button
                        type="button"
                        disabled={!backendConnected}
                        onClick={async () => {
                          try {
                            await onStopPreviewSpeech?.();
                          } finally {
                            setPreviewPlaying(false);
                          }
                        }}
                        className="inline-flex items-center gap-2 rounded-xl border border-rose-500/40 bg-rose-500/10 px-4 py-2.5 text-sm font-semibold text-rose-700 dark:text-rose-300 hover:bg-rose-500/20 disabled:opacity-50 cursor-pointer transition-colors"
                      >
                        <Square className="h-3.5 w-3.5 fill-current" />
                        Stop Preview
                      </button>
                    ) : (
                      <button
                        type="button"
                        disabled={!backendConnected || busyAction !== null || !previewText.trim()}
                        onClick={async () => {
                          if (!validateTts(true)) {
                            setTabFeedback(SettingsTab.TEXT_TO_SPEECH, {
                              type: 'error',
                              message:
                                'Store and save a valid API key for the selected TTS provider before previewing.',
                            });
                            return;
                          }
                          if (draft.tts.provider === TtsProvider.AZURE && draft.tts.azure.apiKey.trim()) {
                            setTabFeedback(SettingsTab.TEXT_TO_SPEECH, {
                              type: 'warning',
                              message:
                                'Save Settings first so your newly entered Azure API key is stored securely on the backend.',
                            });
                            return;
                          }
                          if (
                            draft.tts.provider === TtsProvider.ELEVENLABS &&
                            draft.tts.elevenlabs.apiKey.trim()
                          ) {
                            setTabFeedback(SettingsTab.TEXT_TO_SPEECH, {
                              type: 'warning',
                              message:
                                'Save Settings first so your newly entered ElevenLabs API key is stored securely on the backend.',
                            });
                            return;
                          }
                          setPreviewPlaying(true);
                          setBusyAction('preview:tts');
                          setTabFeedback(SettingsTab.TEXT_TO_SPEECH, null);
                          try {
                            const res = await onPreviewSpeech?.({
                              text: previewText.trim(),
                              provider: draft.tts.provider,
                              voice:
                                draft.tts.provider === TtsProvider.AZURE
                                  ? draft.tts.azure.voice
                                  : draft.tts.elevenlabs.voice,
                              region:
                                draft.tts.provider === TtsProvider.AZURE
                                  ? draft.tts.azure.region
                                  : undefined,
                              model:
                                draft.tts.provider === TtsProvider.ELEVENLABS
                                  ? draft.tts.elevenlabs.model
                                  : undefined,
                              speaking_rate:
                                draft.tts.provider === TtsProvider.AZURE
                                  ? draft.tts.azure.speakingRate
                                  : undefined,
                              pitch_percent:
                                draft.tts.provider === TtsProvider.AZURE
                                  ? draft.tts.azure.pitchPercent
                                  : undefined,
                              expressive_style:
                                draft.tts.provider === TtsProvider.AZURE
                                  ? draft.tts.azure.expressiveStyle
                                  : undefined,
                            });
                            if (res && res.ok === false) {
                              setTabFeedback(SettingsTab.TEXT_TO_SPEECH, {
                                type: 'error',
                                message: String(
                                  res.error || 'Voice preview failed. Check credentials and audio output.'
                                ),
                              });
                            } else if (res?.compatibility_warning) {
                              setTabFeedback(SettingsTab.TEXT_TO_SPEECH, {
                                type: 'warning',
                                message: String(res.compatibility_warning),
                              });
                            } else {
                              setTabFeedback(SettingsTab.TEXT_TO_SPEECH, {
                                type: 'info',
                                message: String(
                                  res?.message || 'Voice preview completed cleanly.'
                                ),
                              });
                            }
                          } catch (err) {
                            setTabFeedback(SettingsTab.TEXT_TO_SPEECH, {
                              type: 'error',
                              message:
                                err instanceof Error ? err.message : 'Voice preview failed.',
                            });
                          } finally {
                            setPreviewPlaying(false);
                            setBusyAction(null);
                          }
                        }}
                        className="inline-flex items-center gap-2 rounded-xl border border-zinc-300 dark:border-zinc-700 bg-white dark:bg-[#0e0e12] px-4 py-2.5 text-sm font-semibold text-zinc-800 dark:text-zinc-200 hover:bg-zinc-100 dark:hover:bg-zinc-800 disabled:opacity-50 disabled:cursor-not-allowed transition-colors cursor-pointer"
                      >
                        <Play className="h-3.5 w-3.5" />
                        Preview Speech
                      </button>
                    )}

                    <button
                      type="button"
                      disabled={!backendConnected || busyAction !== null}
                      onClick={async () => {
                        if (isSectionDirty(SettingsTab.TEXT_TO_SPEECH)) {
                          setTabFeedback(SettingsTab.TEXT_TO_SPEECH, {
                            type: 'warning',
                            message:
                              'You have unsaved Text-to-Speech changes or a typed API key. Save Settings first so the backend tests your updated configuration.',
                          });
                          return;
                        }
                        if (!validateTts(true)) {
                          setTabFeedback(SettingsTab.TEXT_TO_SPEECH, {
                            type: 'error',
                            message: 'Please complete and store required TTS credentials before testing.',
                          });
                          return;
                        }
                        const providerKey =
                          draft.tts.provider === TtsProvider.AZURE ? 'azure_tts' : 'elevenlabs';
                        setBusyAction('test:tts');
                        try {
                          const res = await onTestProvider(providerKey);
                          setTabFeedback(SettingsTab.TEXT_TO_SPEECH, {
                            type: res.connected ? 'info' : 'error',
                            message: res.message,
                          });
                        } catch (err) {
                          setTabFeedback(SettingsTab.TEXT_TO_SPEECH, {
                            type: 'error',
                            message: err instanceof Error ? err.message : 'Backend connection test failed.',
                          });
                        } finally {
                          setBusyAction(null);
                        }
                      }}
                      className="inline-flex items-center gap-2 rounded-xl border border-zinc-300 dark:border-zinc-700 bg-white dark:bg-[#0e0e12] px-4 py-2.5 text-sm font-semibold text-zinc-800 dark:text-zinc-200 hover:bg-zinc-100 dark:hover:bg-zinc-800 disabled:opacity-50 disabled:cursor-not-allowed transition-colors cursor-pointer"
                    >
                      {busyAction === 'test:tts' ? 'Testing...' : 'Test Connection'}
                    </button>

                    <button
                      type="button"
                      disabled={!backendConnected || busyAction !== null}
                      onClick={async () => {
                        if (!validateTts(false)) {
                          setTabFeedback(SettingsTab.TEXT_TO_SPEECH, {
                            type: 'error',
                            message: 'Please fix the highlighted TTS fields before saving.',
                          });
                          return;
                        }
                        setBusyAction('save:tts');
                        try {
                          let cred: { provider: CredentialProviderKey; apiKey: string } | undefined;
                          if (
                            draft.tts.provider === TtsProvider.AZURE &&
                            draft.tts.azure.apiKey.trim()
                          ) {
                            cred = {
                              provider: 'azure_tts',
                              apiKey: draft.tts.azure.apiKey.trim(),
                            };
                          } else if (
                            draft.tts.provider === TtsProvider.ELEVENLABS &&
                            draft.tts.elevenlabs.apiKey.trim()
                          ) {
                            cred = {
                              provider: 'elevenlabs',
                              apiKey: draft.tts.elevenlabs.apiKey.trim(),
                            };
                          }
                          await onSaveSection('tts', 'Text-to-Speech Settings', cred);
                          setTabFeedback(SettingsTab.TEXT_TO_SPEECH, {
                            type: 'info',
                            message: cred
                              ? 'Text-to-Speech preferences saved to SQLite and credential stored securely. AI Brain provider was not modified.'
                              : 'Text-to-Speech preferences saved to SQLite. AI Brain provider was not modified.',
                          });
                        } catch (err) {
                          setTabFeedback(SettingsTab.TEXT_TO_SPEECH, {
                            type: 'error',
                            message: err instanceof Error ? err.message : 'Failed to save TTS settings.',
                          });
                        } finally {
                          setBusyAction(null);
                        }
                      }}
                      className="inline-flex items-center gap-2 rounded-xl bg-[#c6f432] px-5 py-2.5 text-sm font-semibold text-black hover:bg-[#b5e424] disabled:opacity-50 disabled:cursor-not-allowed transition-colors cursor-pointer"
                    >
                      <Save className="h-4 w-4" aria-hidden="true" />
                      {busyAction === 'save:tts' ? 'Saving...' : 'Save Settings'}
                    </button>
                  </div>
                </div>
              </div>
            )}

            {/* D. CUSTOM API SETTINGS */}
            {activeTab === SettingsTab.CUSTOM_API && (
              <div>
                <div className="flex flex-wrap items-start justify-between gap-3 border-b border-zinc-200 dark:border-zinc-800 pb-4">
                  <div>
                    <h2 className="text-lg font-semibold text-zinc-900 dark:text-zinc-50">
                      Custom API Settings
                    </h2>
                    <p className="mt-1 text-xs text-zinc-500 dark:text-zinc-400">
                      Configure any external REST-compatible inference endpoint cleanly without locking into a specific vendor.
                    </p>
                  </div>
                  <ConnectionStatusReadout
                    configured={customApiConfigured}
                    backendConnected={backendConnected}
                    providerStatus={backendHealth?.providers?.custom_api}
                  />
                </div>

                <div className="mt-5 space-y-4">
                  <div className="border-b border-zinc-200 dark:border-zinc-800 pb-2">
                    <ToggleRow
                      id="toggle-custom-api-enabled"
                      label="Enable Custom API provider"
                      description="When disabled, Buddy rejects requests targeting this custom endpoint without modifying saved credentials."
                      checked={draft.customApi.enabled}
                      onChange={(v) => {
                        setTabFeedback(SettingsTab.CUSTOM_API, null);
                        onUpdateDraft((prev) => ({
                          ...prev,
                          customApi: { ...prev.customApi, enabled: v },
                        }));
                      }}
                    />
                  </div>

                  <div className="grid gap-4 sm:grid-cols-2">
                    <div>
                      <label
                        htmlFor="custom-provider-name"
                        className="block text-xs font-semibold text-zinc-700 dark:text-zinc-300"
                      >
                        Provider Name
                      </label>
                      <input
                        id="custom-provider-name"
                        type="text"
                        value={draft.customApi.providerName}
                        onChange={(e) => {
                          clearFieldError('customProviderName');
                          setTabFeedback(SettingsTab.CUSTOM_API, null);
                          onUpdateDraft((prev) => ({
                            ...prev,
                            customApi: { ...prev.customApi, providerName: e.target.value },
                          }));
                        }}
                        placeholder="e.g., Team Gateway or External API"
                        className={`mt-1.5 w-full rounded-xl border bg-white dark:bg-[#0d0d11] px-3.5 py-2.5 text-sm text-zinc-900 dark:text-zinc-100 placeholder:text-zinc-400 focus:outline-none ${
                          errors.customProviderName
                            ? 'border-rose-500'
                            : 'border-zinc-300 dark:border-zinc-700 focus:border-[#c6f432]'
                        }`}
                      />
                      {errors.customProviderName && (
                        <p className="mt-1.5 text-xs font-medium text-rose-600 dark:text-rose-400">
                          {errors.customProviderName}
                        </p>
                      )}
                    </div>

                    <div>
                      <label
                        htmlFor="custom-model-id"
                        className="block text-xs font-semibold text-zinc-700 dark:text-zinc-300"
                      >
                        Model Identifier
                      </label>
                      <input
                        id="custom-model-id"
                        type="text"
                        value={draft.customApi.modelId}
                        onChange={(e) => {
                          clearFieldError('customModelId');
                          setTabFeedback(SettingsTab.CUSTOM_API, null);
                          onUpdateDraft((prev) => ({
                            ...prev,
                            customApi: { ...prev.customApi, modelId: e.target.value },
                          }));
                        }}
                        placeholder="e.g., model-identifier-v1"
                        className={`mt-1.5 w-full rounded-xl border bg-white dark:bg-[#0d0d11] px-3.5 py-2.5 font-mono-tabular text-sm text-zinc-900 dark:text-zinc-100 placeholder:text-zinc-400 focus:outline-none ${
                          errors.customModelId
                            ? 'border-rose-500'
                            : 'border-zinc-300 dark:border-zinc-700 focus:border-[#c6f432]'
                        }`}
                      />
                      {errors.customModelId && (
                        <p className="mt-1.5 text-xs font-medium text-rose-600 dark:text-rose-400">
                          {errors.customModelId}
                        </p>
                      )}
                    </div>
                  </div>

                  <div>
                    <label
                      htmlFor="custom-base-url"
                      className="block text-xs font-semibold text-zinc-700 dark:text-zinc-300"
                    >
                      Base URL / Endpoint
                    </label>
                    <input
                      id="custom-base-url"
                      type="url"
                      value={draft.customApi.baseUrl}
                      onChange={(e) => {
                        clearFieldError('customBaseUrl');
                        setTabFeedback(SettingsTab.CUSTOM_API, null);
                        onUpdateDraft((prev) => ({
                          ...prev,
                          customApi: { ...prev.customApi, baseUrl: e.target.value },
                        }));
                      }}
                      placeholder="https://api.example.com/v1/chat/completions"
                      className={`mt-1.5 w-full rounded-xl border bg-white dark:bg-[#0d0d11] px-3.5 py-2.5 font-mono-tabular text-sm text-zinc-900 dark:text-zinc-100 placeholder:text-zinc-400 focus:outline-none ${
                        errors.customBaseUrl
                          ? 'border-rose-500'
                          : 'border-zinc-300 dark:border-zinc-700 focus:border-[#c6f432]'
                      }`}
                    />
                    {errors.customBaseUrl && (
                      <p className="mt-1.5 text-xs font-medium text-rose-600 dark:text-rose-400">
                        {errors.customBaseUrl}
                      </p>
                    )}
                  </div>

                  <div className="grid gap-4 sm:grid-cols-2">
                    <div>
                      <label
                        htmlFor="custom-auth-type"
                        className="block text-xs font-semibold text-zinc-700 dark:text-zinc-300"
                      >
                        Authentication Configuration
                      </label>
                      <select
                        id="custom-auth-type"
                        value={draft.customApi.authType}
                        onChange={(e) => {
                          clearFieldError('customApiKey');
                          clearFieldError('customAuthHeader');
                          setTabFeedback(SettingsTab.CUSTOM_API, null);
                          onUpdateDraft((prev) => ({
                            ...prev,
                            customApi: {
                              ...prev.customApi,
                              authType: e.target.value as CustomAuthType,
                            },
                          }));
                        }}
                        className="mt-1.5 w-full rounded-xl border border-zinc-300 dark:border-zinc-700 bg-white dark:bg-[#0d0d11] px-3.5 py-2.5 text-sm text-zinc-900 dark:text-zinc-100 focus:border-[#c6f432] focus:outline-none cursor-pointer"
                      >
                        <option value={CustomAuthType.BEARER}>Bearer Token (Authorization)</option>
                        <option value={CustomAuthType.API_KEY_HEADER}>API Key Header (x-api-key)</option>
                        <option value={CustomAuthType.CUSTOM_HEADER}>Custom Header</option>
                        <option value={CustomAuthType.QUERY_PARAM}>Query Parameter</option>
                        <option value={CustomAuthType.NONE}>None (Unauthenticated / Local)</option>
                      </select>
                    </div>

                    {draft.customApi.authType === CustomAuthType.CUSTOM_HEADER && (
                      <div>
                        <label
                          htmlFor="custom-auth-header-name"
                          className="block text-xs font-semibold text-zinc-700 dark:text-zinc-300"
                        >
                          Custom Header Name
                        </label>
                        <input
                          id="custom-auth-header-name"
                          type="text"
                          value={draft.customApi.customAuthHeader}
                          onChange={(e) => {
                            clearFieldError('customAuthHeader');
                            onUpdateDraft((prev) => ({
                              ...prev,
                              customApi: { ...prev.customApi, customAuthHeader: e.target.value },
                            }));
                          }}
                          placeholder="X-API-Token"
                          className={`mt-1.5 w-full rounded-xl border bg-white dark:bg-[#0d0d11] px-3.5 py-2.5 font-mono-tabular text-sm text-zinc-900 dark:text-zinc-100 focus:outline-none ${
                            errors.customAuthHeader
                              ? 'border-rose-500'
                              : 'border-zinc-300 dark:border-zinc-700 focus:border-[#c6f432]'
                          }`}
                        />
                        {errors.customAuthHeader && (
                          <p className="mt-1.5 text-xs font-medium text-rose-600 dark:text-rose-400">
                            {errors.customAuthHeader}
                          </p>
                        )}
                      </div>
                    )}
                  </div>

                  {draft.customApi.authType !== CustomAuthType.NONE && (
                    <ApiKeyInput
                      id="custom-api-key"
                      label="Custom API Key / Token"
                      value={draft.customApi.apiKey}
                      placeholder="Enter endpoint credential"
                      credentialStatus={credentials.custom_api}
                      error={errors.customApiKey}
                      busy={busyAction !== null}
                      onDeleteStored={() =>
                        handleDeleteProviderCredential(
                          SettingsTab.CUSTOM_API,
                          'custom_api',
                          'Custom API Credential'
                        )
                      }
                      onChange={(val) => {
                        clearFieldError('customApiKey');
                        setTabFeedback(SettingsTab.CUSTOM_API, null);
                        onUpdateDraft((prev) => ({
                          ...prev,
                          customApi: { ...prev.customApi, apiKey: val },
                        }));
                      }}
                    />
                  )}

                  {/* Payload & Response Adapter Configuration */}
                  <div className="border-t border-zinc-200 dark:border-zinc-800 pt-4">
                    <h3 className="text-xs font-semibold uppercase tracking-wider text-zinc-500 dark:text-zinc-400">
                      Payload Format & Response Parsing
                    </h3>

                    <div className="mt-3 grid gap-4 sm:grid-cols-2">
                      <div>
                        <label
                          htmlFor="custom-request-format"
                          className="block text-xs font-semibold text-zinc-700 dark:text-zinc-300"
                        >
                          Request Payload Format
                        </label>
                        <select
                          id="custom-request-format"
                          value={draft.customApi.requestFormat}
                          onChange={(e) => {
                            setTabFeedback(SettingsTab.CUSTOM_API, null);
                            onUpdateDraft((prev) => ({
                              ...prev,
                              customApi: {
                                ...prev.customApi,
                                requestFormat: e.target.value as CustomRequestFormat,
                              },
                            }));
                          }}
                          className="mt-1.5 w-full rounded-xl border border-zinc-300 dark:border-zinc-700 bg-white dark:bg-[#0d0d11] px-3.5 py-2.5 text-sm text-zinc-900 dark:text-zinc-100 focus:border-[#c6f432] focus:outline-none cursor-pointer"
                        >
                          <option value={CustomRequestFormat.CHAT_COMPLETIONS}>
                            Standard Messages JSON (messages[])
                          </option>
                          <option value={CustomRequestFormat.PROMPT_JSON}>
                            Simple Prompt JSON (prompt + system)
                          </option>
                          <option value={CustomRequestFormat.GEMINI_COMPATIBLE}>
                            Gemini REST Format (contents[])
                          </option>
                        </select>
                      </div>

                      <div>
                        <label
                          htmlFor="custom-response-format"
                          className="block text-xs font-semibold text-zinc-700 dark:text-zinc-300"
                        >
                          Response Parsing Mode
                        </label>
                        <select
                          id="custom-response-format"
                          value={draft.customApi.responseFormat}
                          onChange={(e) => {
                            clearFieldError('customResponseJsonPath');
                            setTabFeedback(SettingsTab.CUSTOM_API, null);
                            onUpdateDraft((prev) => ({
                              ...prev,
                              customApi: {
                                ...prev.customApi,
                                responseFormat: e.target.value as CustomResponseFormat,
                              },
                            }));
                          }}
                          className="mt-1.5 w-full rounded-xl border border-zinc-300 dark:border-zinc-700 bg-white dark:bg-[#0d0d11] px-3.5 py-2.5 text-sm text-zinc-900 dark:text-zinc-100 focus:border-[#c6f432] focus:outline-none cursor-pointer"
                        >
                          <option value={CustomResponseFormat.AUTO}>
                            Auto-detect common JSON fields
                          </option>
                          <option value={CustomResponseFormat.JSON_PATH}>
                            Custom JSON Path expression
                          </option>
                          <option value={CustomResponseFormat.PLAIN_TEXT}>
                            Plain text response
                          </option>
                        </select>
                      </div>
                    </div>

                    {draft.customApi.responseFormat === CustomResponseFormat.JSON_PATH && (
                      <div className="mt-3">
                        <label
                          htmlFor="custom-response-json-path"
                          className="block text-xs font-semibold text-zinc-700 dark:text-zinc-300"
                        >
                          Response JSON Path
                        </label>
                        <input
                          id="custom-response-json-path"
                          type="text"
                          value={draft.customApi.responseJsonPath}
                          onChange={(e) => {
                            clearFieldError('customResponseJsonPath');
                            setTabFeedback(SettingsTab.CUSTOM_API, null);
                            onUpdateDraft((prev) => ({
                              ...prev,
                              customApi: { ...prev.customApi, responseJsonPath: e.target.value },
                            }));
                          }}
                          placeholder="e.g., data.output.text or choices[0].message.content"
                          className={`mt-1.5 w-full rounded-xl border bg-white dark:bg-[#0d0d11] px-3.5 py-2.5 font-mono-tabular text-sm text-zinc-900 dark:text-zinc-100 placeholder:text-zinc-400 focus:outline-none ${
                            errors.customResponseJsonPath
                              ? 'border-rose-500'
                              : 'border-zinc-300 dark:border-zinc-700 focus:border-[#c6f432]'
                          }`}
                        />
                        {errors.customResponseJsonPath && (
                          <p className="mt-1.5 text-xs font-medium text-rose-600 dark:text-rose-400">
                            {errors.customResponseJsonPath}
                          </p>
                        )}
                      </div>
                    )}

                    <div className="mt-3 grid gap-4 sm:grid-cols-3">
                      <div>
                        <label
                          htmlFor="custom-timeout-seconds"
                          className="block text-xs font-semibold text-zinc-700 dark:text-zinc-300"
                        >
                          Timeout (sec)
                        </label>
                        <BoundedNumberInput
                          id="custom-timeout-seconds"
                          min={5}
                          max={180}
                          fallback={45}
                          value={draft.customApi.timeoutSeconds}
                          onCommit={(val) =>
                            onUpdateDraft((prev) => ({
                              ...prev,
                              customApi: { ...prev.customApi, timeoutSeconds: val },
                            }))
                          }
                        />
                      </div>

                      <div>
                        <label
                          htmlFor="custom-max-tokens"
                          className="block text-xs font-semibold text-zinc-700 dark:text-zinc-300"
                        >
                          Max Tokens
                        </label>
                        <BoundedNumberInput
                          id="custom-max-tokens"
                          min={64}
                          max={8192}
                          step={64}
                          fallback={2048}
                          value={draft.customApi.maxTokens}
                          onCommit={(val) =>
                            onUpdateDraft((prev) => ({
                              ...prev,
                              customApi: { ...prev.customApi, maxTokens: val },
                            }))
                          }
                        />
                      </div>

                      <div>
                        <label
                          htmlFor="custom-temperature"
                          className="block text-xs font-semibold text-zinc-700 dark:text-zinc-300"
                        >
                          Temperature ({draft.customApi.temperature.toFixed(1)})
                        </label>
                        <input
                          id="custom-temperature"
                          type="range"
                          min={0}
                          max={2}
                          step={0.1}
                          value={draft.customApi.temperature}
                          onChange={(e) => {
                            const val = Number(e.target.value);
                            onUpdateDraft((prev) => ({
                              ...prev,
                              customApi: { ...prev.customApi, temperature: val },
                            }));
                          }}
                          className="mt-3 w-full accent-[#c6f432] cursor-pointer"
                        />
                      </div>
                    </div>

                    <div className="mt-2 divide-y divide-zinc-200/80 dark:divide-zinc-800/80">
                      <ToggleRow
                        id="toggle-custom-streaming"
                        label="Endpoint supports SSE / NDJSON streaming"
                        description="Stream partial tokens when enabled, or automatically fall back to standard JSON request/response."
                        checked={draft.customApi.streamingSupported}
                        onChange={(v) =>
                          onUpdateDraft((p) => ({
                            ...p,
                            customApi: { ...p.customApi, streamingSupported: v },
                          }))
                        }
                      />

                      <ToggleRow
                        id="toggle-custom-allow-local"
                        label="Allow localhost / private LAN endpoints"
                        description="Off by default for SSRF protection. Cloud metadata addresses (e.g., 169.254.169.254) remain strictly blocked."
                        checked={draft.customApi.allowLocalEndpoints}
                        onChange={(v) =>
                          onUpdateDraft((p) => ({
                            ...p,
                            customApi: { ...p.customApi, allowLocalEndpoints: v },
                          }))
                        }
                      />
                    </div>
                  </div>

                  <FeedbackBanner feedback={feedbackByTab[SettingsTab.CUSTOM_API] || null} />

                  <div className="flex flex-wrap items-center gap-3 border-t border-zinc-200 dark:border-zinc-800 pt-5">
                    <button
                      type="button"
                      disabled={!backendConnected || busyAction !== null}
                      onClick={async () => {
                        if (isSectionDirty(SettingsTab.CUSTOM_API)) {
                          setTabFeedback(SettingsTab.CUSTOM_API, {
                            type: 'warning',
                            message:
                              'You have unsaved Custom API changes or a typed credential. Save Configuration first so the backend tests your updated settings.',
                          });
                          return;
                        }
                        if (!validateCustomApi(true)) {
                          setTabFeedback(SettingsTab.CUSTOM_API, {
                            type: 'error',
                            message: 'Please fix the highlighted Custom API fields before testing.',
                          });
                          return;
                        }
                        setBusyAction('test:customApi');
                        try {
                          const res = await onTestProvider('custom_api');
                          setTabFeedback(SettingsTab.CUSTOM_API, {
                            type: res.connected ? 'info' : 'error',
                            message: res.message,
                          });
                        } catch (err) {
                          setTabFeedback(SettingsTab.CUSTOM_API, {
                            type: 'error',
                            message: err instanceof Error ? err.message : 'Backend connection test failed.',
                          });
                        } finally {
                          setBusyAction(null);
                        }
                      }}
                      className="inline-flex items-center gap-2 rounded-xl border border-zinc-300 dark:border-zinc-700 bg-white dark:bg-[#0e0e12] px-4 py-2.5 text-sm font-semibold text-zinc-800 dark:text-zinc-200 hover:bg-zinc-100 dark:hover:bg-zinc-800 disabled:opacity-50 disabled:cursor-not-allowed transition-colors cursor-pointer"
                    >
                      {busyAction === 'test:customApi' ? 'Testing...' : 'Test Connection'}
                    </button>

                    <button
                      type="button"
                      disabled={!backendConnected || busyAction !== null}
                      onClick={async () => {
                        if (!validateCustomApi(false)) {
                          setTabFeedback(SettingsTab.CUSTOM_API, {
                            type: 'error',
                            message: 'Please resolve all validation errors before saving.',
                          });
                          return;
                        }
                        setBusyAction('save:customApi');
                        try {
                          const cred =
                            draft.customApi.authType !== CustomAuthType.NONE &&
                            draft.customApi.apiKey.trim()
                              ? {
                                  provider: 'custom_api' as CredentialProviderKey,
                                  apiKey: draft.customApi.apiKey.trim(),
                                }
                              : undefined;
                          await onSaveSection('customApi', 'Custom API Configuration', cred);
                          setTabFeedback(SettingsTab.CUSTOM_API, {
                            type: 'info',
                            message: cred
                              ? 'Custom API settings persisted to SQLite and endpoint credential saved in secure backend storage. Test Connection to verify the live endpoint.'
                              : 'Custom API settings persisted to SQLite.',
                          });
                        } catch (err) {
                          setTabFeedback(SettingsTab.CUSTOM_API, {
                            type: 'error',
                            message: err instanceof Error ? err.message : 'Failed to save Custom API configuration.',
                          });
                        } finally {
                          setBusyAction(null);
                        }
                      }}
                      className="inline-flex items-center gap-2 rounded-xl bg-[#c6f432] px-5 py-2.5 text-sm font-semibold text-black hover:bg-[#b5e424] disabled:opacity-50 disabled:cursor-not-allowed transition-colors cursor-pointer"
                    >
                      <Save className="h-4 w-4" aria-hidden="true" />
                      {busyAction === 'save:customApi' ? 'Saving...' : 'Save Configuration'}
                    </button>
                  </div>
                </div>
              </div>
            )}

            {/* E. GENERAL SETTINGS */}
            {activeTab === SettingsTab.GENERAL && (
              <div>
                <div className="flex flex-wrap items-start justify-between gap-3 border-b border-zinc-200 dark:border-zinc-800 pb-4">
                  <div>
                    <h2 className="text-lg font-semibold text-zinc-900 dark:text-zinc-50">
                      General Settings
                    </h2>
                    <p className="mt-1 text-xs text-zinc-500 dark:text-zinc-400">
                      Customize dashboard theme, startup preferences, confirmations, and planned
                      memory controls.
                    </p>
                  </div>
                  <button
                    type="button"
                    onClick={() => setResetGeneralConfirmOpen(true)}
                    className="inline-flex items-center gap-1.5 rounded-xl border border-zinc-300 dark:border-zinc-700 px-3 py-1.5 text-xs font-medium text-zinc-700 dark:text-zinc-300 hover:bg-zinc-100 dark:hover:bg-zinc-800 transition-colors whitespace-nowrap shrink-0 cursor-pointer"
                  >
                    <RotateCcw className="h-3.5 w-3.5" />
                    Reset Defaults
                  </button>
                </div>

                <div className="mt-5 space-y-6">
                  {/* Theme Selection */}
                  <div>
                    <h3 className="text-xs font-semibold uppercase tracking-wider text-zinc-500 dark:text-zinc-400">
                      Appearance & Theme
                    </h3>
                    <div className="mt-2.5 grid gap-3 sm:grid-cols-2">
                      <button
                        type="button"
                        onClick={() => {
                          setTabFeedback(SettingsTab.GENERAL, null);
                          onUpdateDraft((prev) => ({
                            ...prev,
                            general: { ...prev.general, theme: ThemeMode.DARK },
                          }));
                        }}
                        aria-pressed={draft.general.theme === ThemeMode.DARK}
                        className={`rounded-xl border p-3.5 text-left transition-colors cursor-pointer ${
                          draft.general.theme === ThemeMode.DARK
                            ? 'border-[#c6f432] bg-[#c6f432]/10'
                            : 'border-zinc-200 dark:border-zinc-800 bg-white dark:bg-[#0e0e12]'
                        }`}
                      >
                        <div className="text-sm font-semibold text-zinc-900 dark:text-zinc-100">
                          Dark Obsidian
                        </div>
                        <div className="mt-0.5 text-xs text-zinc-500 dark:text-zinc-400">
                          Default high-contrast Buddy AI desktop surface
                        </div>
                      </button>

                      <button
                        type="button"
                        onClick={() => {
                          setTabFeedback(SettingsTab.GENERAL, null);
                          onUpdateDraft((prev) => ({
                            ...prev,
                            general: { ...prev.general, theme: ThemeMode.LIGHT },
                          }));
                        }}
                        aria-pressed={draft.general.theme === ThemeMode.LIGHT}
                        className={`rounded-xl border p-3.5 text-left transition-colors cursor-pointer ${
                          draft.general.theme === ThemeMode.LIGHT
                            ? 'border-[#c6f432] bg-[#c6f432]/15'
                            : 'border-zinc-200 dark:border-zinc-800 bg-white dark:bg-[#0e0e12]'
                        }`}
                      >
                        <div className="text-sm font-semibold text-zinc-900 dark:text-zinc-100">
                          Light Slate
                        </div>
                        <div className="mt-0.5 text-xs text-zinc-500 dark:text-zinc-400">
                          Daylight workspace surface with crisp contrast
                        </div>
                      </button>
                    </div>
                  </div>

                  {/* Startup Behavior */}
                  <div className="border-t border-zinc-200 dark:border-zinc-800 pt-5">
                    <h3 className="text-xs font-semibold uppercase tracking-wider text-zinc-500 dark:text-zinc-400">
                      Application Startup Behavior (Future Desktop Host)
                    </h3>
                    <div className="mt-2 divide-y divide-zinc-200/80 dark:divide-zinc-800/80">
                      <ToggleRow
                        id="toggle-startup"
                        label="Launch Buddy AI on system startup"
                        description="Automatically start the desktop assistant after OS login."
                        checked={draft.general.launchOnStartup}
                        onChange={(v) =>
                          onUpdateDraft((p) => ({
                            ...p,
                            general: { ...p.general, launchOnStartup: v },
                          }))
                        }
                      />
                      <ToggleRow
                        id="toggle-minimized"
                        label="Start minimized to system tray"
                        description="Keep the main dashboard window hidden until opened or woken."
                        checked={draft.general.startMinimized}
                        onChange={(v) =>
                          onUpdateDraft((p) => ({
                            ...p,
                            general: { ...p.general, startMinimized: v },
                          }))
                        }
                      />
                    </div>
                    <div className="mt-3">
                      <label
                        htmlFor="initial-state-select"
                        className="block text-xs font-semibold text-zinc-700 dark:text-zinc-300"
                      >
                        Initial Assistant State on Launch
                      </label>
                      <select
                        id="initial-state-select"
                        value={draft.general.initialState}
                        onChange={(e) =>
                          onUpdateDraft((p) => ({
                            ...p,
                            general: {
                              ...p.general,
                              initialState: e.target.value as 'standby' | 'mic_off',
                            },
                          }))
                        }
                        className="mt-1.5 w-full sm:w-72 rounded-xl border border-zinc-300 dark:border-zinc-700 bg-white dark:bg-[#0d0d11] px-3.5 py-2 text-sm text-zinc-900 dark:text-zinc-100 focus:border-[#c6f432] focus:outline-none cursor-pointer"
                      >
                        <option value="standby">Standby (Microphone ON)</option>
                        <option value="mic_off">Microphone OFF (Muted)</option>
                      </select>
                    </div>
                  </div>

                  {/* Dashboard & Voice Preferences */}
                  <div className="border-t border-zinc-200 dark:border-zinc-800 pt-5">
                    <h3 className="text-xs font-semibold uppercase tracking-wider text-zinc-500 dark:text-zinc-400">
                      Dashboard & Voice Preferences
                    </h3>
                    <div className="mt-2 divide-y divide-zinc-200/80 dark:divide-zinc-800/80">
                      <ToggleRow
                        id="toggle-reduced-motion"
                        label="Reduced motion orb visualization"
                        description="Calm particle and shader motion inside the central assistant orb."
                        checked={draft.general.reducedMotionOrb}
                        onChange={(v) =>
                          onUpdateDraft((p) => ({
                            ...p,
                            general: { ...p.general, reducedMotionOrb: v },
                          }))
                        }
                      />
                      <ToggleRow
                        id="toggle-compact-logs"
                        label="Compact Activity / Logs row density"
                        description="Use tighter vertical spacing inside the Activity / Logs table."
                        checked={draft.general.compactLogDensity}
                        onChange={(v) =>
                          onUpdateDraft((p) => ({
                            ...p,
                            general: { ...p.general, compactLogDensity: v },
                          }))
                        }
                      />
                    </div>

                    <div className="mt-3 grid gap-4 sm:grid-cols-2">
                      <div>
                        <label
                          htmlFor="voice-lang-select"
                          className="block text-xs font-semibold text-zinc-700 dark:text-zinc-300"
                        >
                          Default Voice Language
                        </label>
                        <select
                          id="voice-lang-select"
                          value={draft.general.defaultVoiceLanguage}
                          onChange={(e) =>
                            onUpdateDraft((p) => ({
                              ...p,
                              general: { ...p.general, defaultVoiceLanguage: e.target.value },
                            }))
                          }
                          className="mt-1.5 w-full rounded-xl border border-zinc-300 dark:border-zinc-700 bg-white dark:bg-[#0d0d11] px-3.5 py-2 text-sm text-zinc-900 dark:text-zinc-100 focus:border-[#c6f432] focus:outline-none cursor-pointer"
                        >
                          <option value="en-US">English (United States) — en-US</option>
                          <option value="en-GB">English (United Kingdom) — en-GB</option>
                          <option value="ur-PK">Urdu (Pakistan) — ur-PK</option>
                        </select>
                      </div>

                      <div>
                        <label
                          htmlFor="wake-sensitivity-select"
                          className="block text-xs font-semibold text-zinc-700 dark:text-zinc-300"
                        >
                          Wake Phrase Sensitivity (Future Phase)
                        </label>
                        <select
                          id="wake-sensitivity-select"
                          value={draft.general.wakePhraseSensitivity}
                          onChange={(e) =>
                            onUpdateDraft((p) => ({
                              ...p,
                              general: {
                                ...p.general,
                                wakePhraseSensitivity: e.target.value as
                                  | 'low'
                                  | 'balanced'
                                  | 'high',
                              },
                            }))
                          }
                          className="mt-1.5 w-full rounded-xl border border-zinc-300 dark:border-zinc-700 bg-white dark:bg-[#0d0d11] px-3.5 py-2 text-sm text-zinc-900 dark:text-zinc-100 focus:border-[#c6f432] focus:outline-none cursor-pointer"
                        >
                          <option value="low">Low (Fewer false triggers)</option>
                          <option value="balanced">Balanced (Recommended)</option>
                          <option value="high">High (Easier wake detection)</option>
                        </select>
                      </div>
                    </div>
                  </div>

                  {/* Confirmations & Future Memory Controls */}
                  <div className="border-t border-zinc-200 dark:border-zinc-800 pt-5">
                    <h3 className="text-xs font-semibold uppercase tracking-wider text-zinc-500 dark:text-zinc-400">
                      Confirmations & Future Memory Controls
                    </h3>
                    <div className="mt-2 divide-y divide-zinc-200/80 dark:divide-zinc-800/80">
                      <ToggleRow
                        id="toggle-confirm-logs"
                        label="Confirm before clearing Activity / Logs"
                        description="Show a confirmation dialog before deleting log entries."
                        checked={draft.general.confirmClearLogs}
                        onChange={(v) =>
                          onUpdateDraft((p) => ({
                            ...p,
                            general: { ...p.general, confirmClearLogs: v },
                          }))
                        }
                      />
                      <ToggleRow
                        id="toggle-confirm-rearm"
                        label="Confirm before rearming Emergency Stop"
                        description="Require explicit confirmation when resetting Emergency Stop."
                        checked={draft.general.confirmEmergencyRearm}
                        onChange={(v) =>
                          onUpdateDraft((p) => ({
                            ...p,
                            general: { ...p.general, confirmEmergencyRearm: v },
                          }))
                        }
                      />
                      <ToggleRow
                        id="toggle-future-memory"
                        label="Persistent conversation memory (Future Phase)"
                        description="Preference flag for cross-session memory once backend storage is built."
                        checked={draft.general.enableFutureMemory}
                        onChange={(v) =>
                          onUpdateDraft((p) => ({
                            ...p,
                            general: { ...p.general, enableFutureMemory: v },
                          }))
                        }
                      />
                    </div>

                    <div className="mt-3">
                      <label
                        htmlFor="memory-retention-select"
                        className="block text-xs font-semibold text-zinc-700 dark:text-zinc-300"
                      >
                        Future Memory Retention Window
                      </label>
                      <select
                        id="memory-retention-select"
                        value={draft.general.memoryRetention}
                        onChange={(e) =>
                          onUpdateDraft((p) => ({
                            ...p,
                            general: {
                              ...p.general,
                              memoryRetention: e.target.value as
                                | 'session'
                                | '30_days'
                                | 'indefinite',
                            },
                          }))
                        }
                        className="mt-1.5 w-full sm:w-72 rounded-xl border border-zinc-300 dark:border-zinc-700 bg-white dark:bg-[#0d0d11] px-3.5 py-2 text-sm text-zinc-900 dark:text-zinc-100 focus:border-[#c6f432] focus:outline-none cursor-pointer"
                      >
                        <option value="session">Current session only</option>
                        <option value="30_days">30 days (Future persistent storage)</option>
                        <option value="indefinite">Indefinite until cleared</option>
                      </select>
                    </div>
                  </div>

                  {/* Backend Foundation Health Summary */}
                  <div className="border-t border-zinc-200 dark:border-zinc-800 pt-5">
                    <h3 className="text-xs font-semibold uppercase tracking-wider text-zinc-500 dark:text-zinc-400">
                      Backend Health & Storage Diagnostics
                    </h3>
                    <div className="mt-3 grid gap-3 sm:grid-cols-2">
                      <div className="rounded-xl border border-zinc-200 dark:border-zinc-800 bg-white dark:bg-[#0e0e12] p-3.5">
                        <div className="flex items-center gap-2 text-xs font-semibold text-zinc-900 dark:text-zinc-100">
                          <Database className="h-3.5 w-3.5 text-[#c6f432]" />
                          SQLite Database
                        </div>
                        <p className="mt-1 text-xs text-zinc-500 dark:text-zinc-400">
                          {backendConnected && backendHealth?.database.available
                            ? `Connected · Schema v${backendHealth.database.schema_version}`
                            : backendHealth?.database.error || 'Disconnected / Unavailable'}
                        </p>
                      </div>
                      <div className="rounded-xl border border-zinc-200 dark:border-zinc-800 bg-white dark:bg-[#0e0e12] p-3.5">
                        <div className="flex items-center gap-2 text-xs font-semibold text-zinc-900 dark:text-zinc-100">
                          <ShieldCheck className="h-3.5 w-3.5 text-[#c6f432]" />
                          Secure Credential Storage
                        </div>
                        <p className="mt-1 text-xs text-zinc-500 dark:text-zinc-400">
                          {backendConnected && backendHealth?.credential_storage.available
                            ? `${backendHealth.credential_storage.backend}`
                            : backendHealth?.credential_storage.error || 'Unavailable'}
                        </p>
                      </div>
                    </div>
                  </div>

                  <FeedbackBanner feedback={feedbackByTab[SettingsTab.GENERAL] || null} />

                  <div className="flex flex-wrap items-center gap-3 border-t border-zinc-200 dark:border-zinc-800 pt-5">
                    <button
                      type="button"
                      disabled={!backendConnected || busyAction !== null}
                      onClick={async () => {
                        setBusyAction('save:general');
                        try {
                          await onSaveSection('general', 'General Settings');
                          setTabFeedback(SettingsTab.GENERAL, {
                            type: 'info',
                            message:
                              'General dashboard preferences saved to persistent SQLite storage.',
                          });
                        } catch (err) {
                          setTabFeedback(SettingsTab.GENERAL, {
                            type: 'error',
                            message:
                              err instanceof Error
                                ? err.message
                                : 'Failed to save General Settings.',
                          });
                        } finally {
                          setBusyAction(null);
                        }
                      }}
                      className="inline-flex items-center gap-2 rounded-xl bg-[#c6f432] px-5 py-2.5 text-sm font-semibold text-black hover:bg-[#b5e424] disabled:opacity-50 disabled:cursor-not-allowed transition-colors cursor-pointer"
                    >
                      <Save className="h-4 w-4" aria-hidden="true" />
                      {busyAction === 'save:general' ? 'Saving...' : 'Save General Settings'}
                    </button>
                  </div>
                </div>
              </div>
            )}
          </div>
        </div>
      </div>

      <ConfirmDialog
        open={resetGeneralConfirmOpen}
        title="Reset General Preferences?"
        description="This restores General dashboard, theme, voice, confirmation, and future memory preferences back to their defaults in SQLite."
        confirmLabel="Reset General Defaults"
        variant="primary"
        onConfirm={async () => {
          setResetGeneralConfirmOpen(false);
          setBusyAction('reset:general');
          try {
            await onResetSettings('general');
            setErrors({});
            setTabFeedback(SettingsTab.GENERAL, {
              type: 'info',
              message: 'General preferences reset to defaults and persisted.',
            });
          } catch (err) {
            setTabFeedback(SettingsTab.GENERAL, {
              type: 'error',
              message:
                err instanceof Error ? err.message : 'Failed to reset General preferences.',
            });
          } finally {
            setBusyAction(null);
          }
        }}
        onCancel={() => setResetGeneralConfirmOpen(false)}
      />

      <ConfirmDialog
        open={resetAllConfirmOpen}
        title="Reset All Preferences?"
        description="This resets all saved preference sections (AI Brain, Speech-to-Text, Text-to-Speech, Custom API endpoints, and General settings) in SQLite back to defaults. Stored API keys in Credential Manager are kept unless explicitly removed."
        confirmLabel="Reset All Preferences"
        variant="danger"
        onConfirm={async () => {
          setResetAllConfirmOpen(false);
          setBusyAction('reset:all');
          try {
            await onResetSettings();
            setErrors({});
            setTabFeedback(activeTab, {
              type: 'info',
              message: 'All non-secret settings preferences were reset to defaults in SQLite.',
            });
          } catch (err) {
            setTabFeedback(activeTab, {
              type: 'error',
              message: err instanceof Error ? err.message : 'Failed to reset settings.',
            });
          } finally {
            setBusyAction(null);
          }
        }}
        onCancel={() => setResetAllConfirmOpen(false)}
      />
    </div>
  );
}
