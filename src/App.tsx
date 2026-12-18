import { Suspense, lazy, useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  ActivityLogEntry,
  AiBrainProvider,
  AssistantStatus,
  BackendHealth,
  BackendStateSnapshot,
  BuddySettingsState,
  CaptureScope,
  ConversationMessage,
  ConversationSummary,
  CredentialProviderKey,
  CredentialStatusMap,
  DashboardSection,
  DEFAULT_CREDENTIAL_STATUSES,
  DEFAULT_SETTINGS,
  LogCategory,
  LogStatus,
  ScreenAnalysisStatus,
  SettingsTab,
  ThemeMode,
  TtsDevicesResponse,
  TtsPlayClipEvent,
  TtsStatusSnapshot,
  UsageSummary,
  VoiceDevicesResponse,
  VoiceStatusSnapshot,
} from './types/buddy';
import {
  backendClient,
  connectStateWebSocket,
  mergePreferencesIntoSettingsState,
  type ProviderTestResult,
} from './services/backendClient';
import { AudioOutputPlayer } from './services/audioOutputPlayer';
import {
  checkBrowserMicPermission,
  hasConfiguredMicPermissions,
  markMicPermissionsConfigured,
  VoiceAudioCaptureController,
} from './services/voiceAudioCapture';
import { MainDashboard } from './components/MainDashboard';
import { ConfirmDialog } from './components/ConfirmDialog';
import {
  MicPermissionDialog,
  type MicPermissionDialogMode,
  type MicPermissionSelection,
} from './components/MicPermissionDialog';

const ScreenAnalyzeView = lazy(() =>
  import('./components/ScreenAnalyzeView').then((m) => ({ default: m.ScreenAnalyzeView }))
);
const ActivityLogsView = lazy(() =>
  import('./components/ActivityLogsView').then((m) => ({ default: m.ActivityLogsView }))
);
const SettingsView = lazy(() =>
  import('./components/SettingsView').then((m) => ({ default: m.SettingsView }))
);

function makeRequestId(): string {
  if (typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function') {
    return crypto.randomUUID();
  }
  return `req-${Date.now()}-${Math.random().toString(36).slice(2, 10)}`;
}

export default function App() {
  const [activeSection, setActiveSection] = useState<DashboardSection>(DashboardSection.MAIN);
  const [menuOpen, setMenuOpen] = useState(false);

  // Real-time backend synchronization state
  const [backendConnected, setBackendConnected] = useState(false);
  const [backendHealth, setBackendHealth] = useState<BackendHealth | null>(null);
  const [micEnabled, setMicEnabled] = useState(true);
  const [assistantStatus, setAssistantStatus] = useState<AssistantStatus>(AssistantStatus.STANDBY);
  const [statusMessage, setStatusMessage] = useState('Connecting to Buddy AI backend...');
  const [rearmConfirmOpen, setRearmConfirmOpen] = useState(false);
  const assistantStatusRef = useRef<AssistantStatus>(assistantStatus);

  useEffect(() => {
    assistantStatusRef.current = assistantStatus;
  }, [assistantStatus]);

  // Phase 3 Conversations, Streaming Chat & Usage Monitoring
  const [conversations, setConversations] = useState<ConversationSummary[]>([]);
  const [activeConversationId, setActiveConversationId] = useState<string | null>(null);
  const [messages, setMessages] = useState<ConversationMessage[]>([]);
  const [isGenerating, setIsGenerating] = useState(false);
  const [activeRequestId, setActiveRequestId] = useState<string | null>(null);
  const [fallbackNotice, setFallbackNotice] = useState<string | null>(null);
  const [usageSummary, setUsageSummary] = useState<UsageSummary | null>(null);
  const streamAbortRef = useRef<AbortController | null>(null);
  const activeConversationIdRef = useRef<string | null>(null);

  useEffect(() => {
    activeConversationIdRef.current = activeConversationId;
  }, [activeConversationId]);

  // Screen Analyze state
  const [captureScope, setCaptureScope] = useState<CaptureScope>(CaptureScope.FULL_SCREEN);
  const [selectedWindowLabel, setSelectedWindowLabel] = useState('');
  const [screenAnalysisStatus, setScreenAnalysisStatus] = useState<ScreenAnalysisStatus>(
    ScreenAnalysisStatus.IDLE
  );
  const [screenErrorMessage, setScreenErrorMessage] = useState<string | null>(null);

  // Settings & masked credential metadata
  const [activeSettingsTab, setActiveSettingsTab] = useState<SettingsTab>(SettingsTab.AI_BRAIN);
  const [draftSettings, setDraftSettings] = useState<BuddySettingsState>(DEFAULT_SETTINGS);
  const [savedSettings, setSavedSettings] = useState<BuddySettingsState>(DEFAULT_SETTINGS);
  const [credentials, setCredentials] = useState<CredentialStatusMap>(DEFAULT_CREDENTIAL_STATUSES);

  // Persistent SQLite activity logs
  const [logs, setLogs] = useState<ActivityLogEntry[]>([]);

  // Phase 4 Voice Recognition, Wake Word & Browser Mic Capture State
  const [voiceStatus, setVoiceStatus] = useState<VoiceStatusSnapshot | null>(null);
  const [voiceDevices, setVoiceDevices] = useState<VoiceDevicesResponse | null>(null);
  const [voiceCaptureError, setVoiceCaptureError] = useState<string | null>(null);
  const [micPermissionOpen, setMicPermissionOpen] = useState(false);
  const [micPermissionMode, setMicPermissionMode] = useState<MicPermissionDialogMode>('prompt');
  const [micPermissionErrorDetail, setMicPermissionErrorDetail] = useState<string | null>(null);
  const [micPermissionRequesting, setMicPermissionRequesting] = useState(false);
  const [micPermissionAction, setMicPermissionAction] = useState<
    'start_listening' | 'mic_power_on' | 'resume_voice'
  >('start_listening');
  const voiceCaptureRef = useRef<VoiceAudioCaptureController | null>(null);
  const voiceStatusRef = useRef<VoiceStatusSnapshot | null>(null);
  const lastCaptureErrorRef = useRef<{ code: string; message: string } | null>(null);

  // Phase 5 Natural Voice Output & Browser Audio Playback State
  const [ttsStatus, setTtsStatus] = useState<TtsStatusSnapshot | null>(null);
  const [ttsDevices, setTtsDevices] = useState<TtsDevicesResponse | null>(null);
  const audioPlayerRef = useRef<AudioOutputPlayer | null>(null);

  useEffect(() => {
    voiceStatusRef.current = voiceStatus;
  }, [voiceStatus]);

  useEffect(() => {
    const player = new AudioOutputPlayer({
      onPlaybackError: (msg) => {
        setStatusMessage(msg);
      },
    });
    audioPlayerRef.current = player;
    return () => {
      player.stop(false);
      audioPlayerRef.current = null;
    };
  }, []);

  const applySnapshot = useCallback((snapshot: BackendStateSnapshot) => {
    setAssistantStatus(snapshot.state);
    setMicEnabled(snapshot.mic_enabled);
    setStatusMessage(snapshot.status_message);
  }, []);

  const appendLogUnique = useCallback((entry: ActivityLogEntry) => {
    setLogs((prev) => {
      if (prev.some((item) => item.id === entry.id)) return prev;
      return [entry, ...prev].slice(0, 200);
    });
  }, []);

  const refreshUsageAndConversations = useCallback(async () => {
    try {
      const [convList, usage] = await Promise.all([
        backendClient.listConversations(40),
        backendClient.getUsageSummary(),
      ]);
      setConversations(convList);
      setUsageSummary(usage);
    } catch {
      // Handled gracefully by offline indicator
    }
  }, []);

  const refreshVoiceDevices = useCallback(async () => {
    try {
      const devices = await backendClient.getVoiceDevices();
      setVoiceDevices(devices);
    } catch {
      // Handled gracefully if backend offline
    }
  }, []);

  const refreshTtsDevices = useCallback(async () => {
    try {
      const devices = await backendClient.getTtsDevices();
      setTtsDevices(devices);
    } catch {
      // Handled gracefully if backend offline
    }
  }, []);

  const refreshBackendData = useCallback(async () => {
    const [
      healthRes,
      stateRes,
      settingsRes,
      logsRes,
      convList,
      usageRes,
      vStatus,
      vDevices,
      tStatus,
      tDevices,
    ] = await Promise.all([
      backendClient.getHealth(),
      backendClient.getState(),
      backendClient.getSettings(),
      backendClient.listLogs(200),
      backendClient.listConversations(40),
      backendClient.getUsageSummary(),
      backendClient.getVoiceStatus().catch(() => null),
      backendClient.getVoiceDevices().catch(() => null),
      backendClient.getTtsStatus().catch(() => null),
      backendClient.getTtsDevices().catch(() => null),
    ]);

    setBackendHealth(healthRes);
    setBackendConnected(true);
    applySnapshot(stateRes);
    if (vStatus) setVoiceStatus(vStatus);
    if (vDevices) setVoiceDevices(vDevices);
    if (tStatus) setTtsStatus(tStatus);
    if (tDevices) setTtsDevices(tDevices);

    const hydrated = mergePreferencesIntoSettingsState(settingsRes.preferences);
    setSavedSettings(hydrated);
    setDraftSettings((prev) => mergePreferencesIntoSettingsState(settingsRes.preferences, prev));
    setCredentials(settingsRes.credentials);
    setLogs(logsRes);
    setConversations(convList);
    setUsageSummary(usageRes);
  }, [applySnapshot]);

  // Initial hydration + real-time WebSocket subscription
  useEffect(() => {
    let active = true;

    refreshBackendData().catch((err) => {
      if (!active) return;
      setBackendConnected(false);
      setAssistantStatus(AssistantStatus.BACKEND_ERROR);
      setStatusMessage(
        err instanceof Error
          ? `Backend unavailable: ${err.message}`
          : 'Unable to reach Buddy AI Python backend.'
      );
    });

    const disconnect = connectStateWebSocket({
      onOpen: () => {
        if (!active) return;
        setBackendConnected(true);
        refreshBackendData().catch(() => {});
      },
      onClose: () => {
        if (!active) return;
        setBackendConnected(false);
        setStatusMessage((prev) =>
          assistantStatusRef.current === AssistantStatus.EMERGENCY_STOPPED
            ? prev
            : 'Backend connection lost. Attempting to reconnect...'
        );
      },
      onEvent: (event) => {
        if (!active) return;
        switch (event.type) {
          case 'snapshot': {
            if (event.payload?.state) {
              applySnapshot(event.payload.state as BackendStateSnapshot);
            }
            if (event.payload?.health) {
              setBackendHealth(event.payload.health as BackendHealth);
            }
            break;
          }
          case 'state_changed': {
            applySnapshot(event.payload as BackendStateSnapshot);
            backendClient.getHealth().then(setBackendHealth).catch(() => {});
            break;
          }
          case 'log_added': {
            appendLogUnique(event.payload as ActivityLogEntry);
            break;
          }
          case 'logs_cleared': {
            setLogs([]);
            break;
          }
          case 'settings_updated': {
            if (event.payload?.preferences) {
              const nextSaved = mergePreferencesIntoSettingsState(event.payload.preferences);
              setSavedSettings(nextSaved);
              setDraftSettings((prev) =>
                mergePreferencesIntoSettingsState(event.payload.preferences, prev)
              );
            }
            if (event.payload?.credentials) {
              setCredentials(event.payload.credentials as CredentialStatusMap);
            }
            backendClient.getHealth().then(setBackendHealth).catch(() => {});
            break;
          }
          case 'credentials_updated': {
            if (event.payload) {
              setCredentials(event.payload as CredentialStatusMap);
            }
            backendClient.getHealth().then(setBackendHealth).catch(() => {});
            break;
          }
          case 'providers_updated': {
            backendClient.getHealth().then(setBackendHealth).catch(() => {});
            break;
          }
          case 'voice_state': {
            const vs = event.payload as VoiceStatusSnapshot;
            setVoiceStatus(vs);
            if (vs.voice_stage !== 'audio_error') {
              setVoiceCaptureError(null);
            } else if (vs.last_error) {
              setVoiceCaptureError(vs.last_error);
            }
            break;
          }
          case 'voice_mic_power': {
            if (event.payload && event.payload.enabled === false) {
              voiceCaptureRef.current?.stop();
            }
            break;
          }
          case 'voice_wake_detected': {
            const phrase = event.payload?.phrase || 'Hey Buddy';
            const ack = event.payload?.activation_response || "Yes, I'm listening.";
            setStatusMessage(`Wake word '${phrase}' detected — ${ack}`);
            break;
          }
          case 'voice_transcript': {
            if (event.payload?.text) {
              setStatusMessage(`Heard: "${event.payload.text}"`);
            }
            break;
          }
          case 'voice_conversation_started': {
            const cid = event.payload?.conversation_id;
            if (cid && !activeConversationIdRef.current) {
              setActiveConversationId(cid);
            }
            void refreshUsageAndConversations();
            break;
          }
          case 'voice_speech_output_ready': {
            const targetConv =
              event.payload?.conversation_id || activeConversationIdRef.current;
            if (targetConv) {
              backendClient
                .getConversation(targetConv)
                .then((detail) => {
                  if (!active) return;
                  setActiveConversationId(detail.conversation.id);
                  setMessages(detail.messages);
                })
                .catch(() => {});
            }
            void refreshUsageAndConversations();
            break;
          }
          case 'voice_error': {
            const errMsg = event.payload?.message || 'Voice processing error.';
            setVoiceCaptureError(errMsg);
            setStatusMessage(errMsg);
            void refreshUsageAndConversations();
            break;
          }
          case 'tts_state': {
            const ts = event.payload as TtsStatusSnapshot;
            setTtsStatus(ts);
            if (ts.fallback_notice) {
              setFallbackNotice(ts.fallback_notice);
            }
            break;
          }
          case 'tts_play_clip': {
            const clipEvt = event.payload as TtsPlayClipEvent;
            void audioPlayerRef.current?.playClip(clipEvt);
            break;
          }
          case 'tts_stop_playback': {
            audioPlayerRef.current?.stop(Boolean(event.payload?.preview_only));
            break;
          }
          case 'tts_pause_playback': {
            audioPlayerRef.current?.pause();
            break;
          }
          case 'tts_error': {
            if (event.payload?.message) {
              setStatusMessage(event.payload.message);
            }
            void refreshUsageAndConversations();
            break;
          }
        }
      },
    });

    return () => {
      active = false;
      disconnect();
      voiceCaptureRef.current?.stop();
    };
  }, [applySnapshot, appendLogUnique, refreshBackendData, refreshUsageAndConversations]);

  // Recover automatically if Python backend finishes starting shortly after page load
  useEffect(() => {
    if (backendConnected) return;
    let cancelled = false;
    const timer = window.setInterval(() => {
      if (cancelled) return;
      refreshBackendData().catch(() => {});
    }, 2500);
    return () => {
      cancelled = true;
      window.clearInterval(timer);
    };
  }, [backendConnected, refreshBackendData]);

  // Sync theme mode on root <html>
  useEffect(() => {
    const isDark = draftSettings.general.theme === ThemeMode.DARK;
    document.documentElement.classList.toggle('dark', isDark);
  }, [draftSettings.general.theme]);

  // Manage Browser Web Audio capture controller safely without duplicate streams
  const ensureBrowserCaptureStarted = useCallback(async (): Promise<boolean> => {
    const currentStatus = voiceStatusRef.current;
    if (currentStatus && currentStatus.transport === 'portaudio') {
      return true;
    }
    lastCaptureErrorRef.current = null;
    if (!voiceCaptureRef.current) {
      voiceCaptureRef.current = new VoiceAudioCaptureController({
        noiseSuppression: savedSettings.voice.noiseSuppression,
        autoGainControl: savedSettings.voice.autoGainControl,
        conversationId: activeConversationIdRef.current,
        onVoiceState: (snap) => {
          setVoiceStatus(snap);
        },
        onError: (code, msg) => {
          lastCaptureErrorRef.current = { code, message: msg };
          setVoiceCaptureError(msg);
          setStatusMessage(msg);
        },
      });
    } else {
      voiceCaptureRef.current.updateOptions({
        noiseSuppression: savedSettings.voice.noiseSuppression,
        autoGainControl: savedSettings.voice.autoGainControl,
        conversationId: activeConversationIdRef.current,
      });
    }
    const ok = await voiceCaptureRef.current.start();
    if (ok) {
      lastCaptureErrorRef.current = null;
      setVoiceCaptureError(null);
    }
    return ok;
  }, [savedSettings.voice.autoGainControl, savedSettings.voice.noiseSuppression]);

  // Stop capture cleanly on Mic OFF, Emergency Stop, Backend Disconnect, or switch to OS PortAudio mic
  useEffect(() => {
    const shouldStop =
      !backendConnected ||
      !micEnabled ||
      assistantStatus === AssistantStatus.EMERGENCY_STOPPED ||
      voiceStatus?.transport === 'portaudio';

    if (shouldStop) {
      voiceCaptureRef.current?.stop();
      return;
    }

    // Auto-connect browser PCM stream if mic permission is already granted & standby listening is active
    if (
      voiceStatus?.transport === 'browser' &&
      savedSettings.voice.wakeWordEnabled &&
      savedSettings.voice.standbyListeningEnabled &&
      !voiceCaptureRef.current?.isActive()
    ) {
      const perms = navigator.permissions;
      if (perms?.query) {
        perms
          .query({ name: 'microphone' as PermissionName })
          .then((res) => {
            if (res.state === 'granted') {
              void ensureBrowserCaptureStarted();
            }
          })
          .catch(() => {});
      }
    }
  }, [
    assistantStatus,
    backendConnected,
    ensureBrowserCaptureStarted,
    micEnabled,
    savedSettings.voice.standbyListeningEnabled,
    savedSettings.voice.wakeWordEnabled,
    voiceStatus?.transport,
  ]);

  useEffect(() => {
    voiceCaptureRef.current?.setConversationId(activeConversationId);
  }, [activeConversationId]);

  const hasUnsavedSettings = useMemo(
    () => JSON.stringify(draftSettings) !== JSON.stringify(savedSettings),
    [draftSettings, savedSettings]
  );

  const activeAiInfo = useMemo(() => {
    const isGemini = savedSettings.aiBrain.provider === AiBrainProvider.GOOGLE_GEMINI;
    const providerKey = isGemini ? 'gemini' : 'custom_api';
    const providerReadiness = backendHealth?.providers?.[providerKey];
    const label = isGemini
      ? 'Google Gemini'
      : savedSettings.customApi.providerName.trim() || 'Custom API';
    const model = isGemini
      ? savedSettings.aiBrain.geminiModel
      : savedSettings.customApi.modelId || 'Unconfigured';
    return {
      providerKey,
      label,
      model,
      connected: Boolean(providerReadiness?.connected),
      credentialsStored: Boolean(providerReadiness?.credentials_stored),
    };
  }, [backendHealth?.providers, savedSettings]);

  const handleLogEvent = useCallback(
    (category: LogCategory, message: string, status: LogStatus) => {
      backendClient
        .createLog(category, message, status)
        .then(appendLogUnique)
        .catch(() => {});
    },
    [appendLogUnique]
  );

  const handleSelectSection = (section: DashboardSection) => {
    setActiveSection(section);
    setMenuOpen(false);
    if (section === DashboardSection.SETTINGS) {
      backendClient.getUsageSummary().then(setUsageSummary).catch(() => {});
    }
    if (section !== DashboardSection.MAIN) {
      const names: Record<DashboardSection, string> = {
        [DashboardSection.MAIN]: 'Main Dashboard',
        [DashboardSection.SCREEN_ANALYZE]: 'Screen Analyze',
        [DashboardSection.ACTIVITY_LOGS]: 'Activity / Logs',
        [DashboardSection.SETTINGS]: 'Settings',
      };
      handleLogEvent(LogCategory.NAVIGATION, `Opened ${names[section]}`, LogStatus.INFO);
    }
  };

  const openMicPermissionPrompt = useCallback(
    (
      action: 'start_listening' | 'mic_power_on' | 'resume_voice',
      mode: MicPermissionDialogMode,
      detail: string | null = null
    ) => {
      setMicPermissionAction(action);
      setMicPermissionMode(mode);
      setMicPermissionErrorDetail(detail);
      setMicPermissionOpen(true);
    },
    []
  );

  const openDirectMicPermissionsFromControl = useCallback(
    async (action: 'start_listening' | 'mic_power_on' | 'resume_voice') => {
      if (voiceStatus?.transport === 'portaudio') {
        openMicPermissionPrompt(action, 'granted', null);
        return;
      }
      const perm = await checkBrowserMicPermission();
      const mode: MicPermissionDialogMode =
        perm === 'granted'
          ? 'granted'
          : perm === 'denied'
            ? 'denied'
            : perm === 'unavailable'
              ? 'error'
              : 'prompt';
      const detail =
        perm === 'unavailable'
          ? 'Browser microphone access is unavailable in this environment.'
          : null;
      openMicPermissionPrompt(action, mode, detail);
    },
    [openMicPermissionPrompt, voiceStatus?.transport]
  );

  const handleApplyMicPermissions = async (selection: MicPermissionSelection) => {
    audioPlayerRef.current?.unlockAudio();
    setMicPermissionRequesting(true);
    setMicPermissionErrorDetail(null);
    try {
      // Persist user's Enable/Disable voice permission toggles cleanly to SQLite
      const nextVoice = {
        ...savedSettings.voice,
        wakeWordEnabled: selection.wakeWordEnabled,
        standbyListeningEnabled: selection.standbyListeningEnabled,
        noiseSuppression: selection.noiseSuppression,
        autoGainControl: selection.autoGainControl,
        selectedDeviceId: selection.selectedDeviceId,
      };
      const nextStateForSave: BuddySettingsState = {
        ...savedSettings,
        voice: nextVoice,
      };
      const voiceChanged = JSON.stringify(nextVoice) !== JSON.stringify(savedSettings.voice);
      if (voiceChanged) {
        const res = await backendClient.saveSettingsSection('voice', nextStateForSave);
        const merged = mergePreferencesIntoSettingsState(res.preferences);
        setSavedSettings(merged);
        setDraftSettings((prev) => mergePreferencesIntoSettingsState(res.preferences, prev));
        setCredentials(res.credentials);
      }

      if (!selection.micEnabled) {
        markMicPermissionsConfigured();
        voiceCaptureRef.current?.stop();
        const snapshot = await backendClient.setMicEnabled(false);
        applySnapshot(snapshot);
        const updatedVoice = await backendClient.getVoiceStatus().catch(() => null);
        if (updatedVoice) setVoiceStatus(updatedVoice);
        setMicPermissionOpen(false);
        setVoiceCaptureError(null);
        return;
      }

      if (voiceStatus?.transport !== 'portaudio') {
        if (voiceCaptureRef.current) {
          voiceCaptureRef.current.updateOptions({
            noiseSuppression: selection.noiseSuppression,
            autoGainControl: selection.autoGainControl,
            conversationId: activeConversationIdRef.current,
          });
        }
        const ok = await ensureBrowserCaptureStarted();
        if (!ok) {
          const capErr = lastCaptureErrorRef.current;
          if (capErr?.code === 'microphone_permission_denied') {
            setMicPermissionMode('denied');
            setMicPermissionErrorDetail(capErr.message);
          } else {
            setMicPermissionMode('error');
            setMicPermissionErrorDetail(
              capErr?.message || 'Unable to access microphone input device.'
            );
          }
          return;
        }
      }

      markMicPermissionsConfigured();
      setMicPermissionOpen(false);
      setVoiceCaptureError(null);

      // Ensure backend mic power is ON
      if (!micEnabled || micPermissionAction === 'mic_power_on') {
        const snapshot = await backendClient.setMicEnabled(true);
        applySnapshot(snapshot);
        const updatedVoice = await backendClient.getVoiceStatus().catch(() => null);
        if (updatedVoice) setVoiceStatus(updatedVoice);
        if (micPermissionAction === 'mic_power_on') {
          return;
        }
      }

      if (micPermissionAction === 'resume_voice') {
        const vs = await backendClient.resumeVoice();
        setVoiceStatus(vs);
        const st = await backendClient.getState();
        applySnapshot(st);
        return;
      }

      const vs = await backendClient.startVoiceListening(activeConversationIdRef.current);
      setVoiceStatus(vs);
      const st = await backendClient.getState();
      applySnapshot(st);
    } catch (err) {
      const msg = err instanceof Error ? err.message : 'Failed to apply microphone permissions.';
      setMicPermissionMode('error');
      setMicPermissionErrorDetail(msg);
      setStatusMessage(msg);
    } finally {
      setMicPermissionRequesting(false);
    }
  };

  const handleToggleMicPower = async () => {
    if (assistantStatus === AssistantStatus.EMERGENCY_STOPPED) return;
    audioPlayerRef.current?.unlockAudio();
    const nextEnabled = !micEnabled;
    if (nextEnabled && voiceStatus?.transport !== 'portaudio') {
      const perm = await checkBrowserMicPermission();
      if (perm !== 'granted' || !hasConfiguredMicPermissions()) {
        await openDirectMicPermissionsFromControl('mic_power_on');
        return;
      }
    }
    try {
      if (!nextEnabled) {
        voiceCaptureRef.current?.stop();
        audioPlayerRef.current?.stop(false);
        await backendClient.stopTts(false, 'Microphone turned OFF.').catch(() => {});
      }
      const snapshot = await backendClient.setMicEnabled(nextEnabled);
      applySnapshot(snapshot);
      const updatedVoice = await backendClient.getVoiceStatus().catch(() => null);
      if (updatedVoice) setVoiceStatus(updatedVoice);
      if (nextEnabled) {
        setVoiceCaptureError(null);
        if (updatedVoice?.transport === 'browser') {
          const ok = await ensureBrowserCaptureStarted();
          if (!ok && lastCaptureErrorRef.current) {
            const capErr = lastCaptureErrorRef.current;
            openMicPermissionPrompt(
              'mic_power_on',
              capErr.code === 'microphone_permission_denied' ? 'denied' : 'error',
              capErr.message
            );
          }
        }
      }
    } catch (err) {
      setStatusMessage(err instanceof Error ? err.message : 'Failed to toggle microphone state.');
    }
  };

  const handleToggleVoiceListening = async () => {
    if (assistantStatus === AssistantStatus.EMERGENCY_STOPPED) return;
    audioPlayerRef.current?.unlockAudio();
    try {
      if (ttsStatus?.is_speaking || ttsStatus?.tts_stage === 'generating_speech') {
        audioPlayerRef.current?.stop(false);
        await backendClient.stopTts(false, 'Interrupted by voice tap.');
      }
      if (!micEnabled) {
        await openDirectMicPermissionsFromControl('mic_power_on');
        return;
      }

      const stage = voiceStatus?.voice_stage;
      if (stage === 'listening') {
        await backendClient.finalizeVoiceListening();
        return;
      }
      if (stage === 'processing' || isGenerating) {
        await handleCancelGeneration();
        await backendClient.stopVoiceListening(true, 'Cancelled active request.');
        return;
      }

      const needsBrowserPerm = !voiceStatus || voiceStatus.transport !== 'portaudio';
      if (needsBrowserPerm) {
        const perm = await checkBrowserMicPermission();
        if (perm !== 'granted' || !hasConfiguredMicPermissions()) {
          await openDirectMicPermissionsFromControl(
            assistantStatus === AssistantStatus.PAUSED ? 'resume_voice' : 'start_listening'
          );
          return;
        }
      }

      if (assistantStatus === AssistantStatus.PAUSED) {
        const vs = await backendClient.resumeVoice();
        setVoiceStatus(vs);
        const st = await backendClient.getState();
        applySnapshot(st);
        if (vs.transport === 'browser') {
          const micOk = await ensureBrowserCaptureStarted();
          if (!micOk && lastCaptureErrorRef.current) {
            const capErr = lastCaptureErrorRef.current;
            openMicPermissionPrompt(
              'resume_voice',
              capErr.code === 'microphone_permission_denied' ? 'denied' : 'error',
              capErr.message
            );
          }
        }
        return;
      }
      if (!voiceStatus || voiceStatus.transport === 'browser') {
        const micOk = await ensureBrowserCaptureStarted();
        if (!micOk) {
          if (lastCaptureErrorRef.current) {
            const capErr = lastCaptureErrorRef.current;
            openMicPermissionPrompt(
              'start_listening',
              capErr.code === 'microphone_permission_denied' ? 'denied' : 'error',
              capErr.message
            );
          }
          return;
        }
      }
      const vs = await backendClient.startVoiceListening(activeConversationIdRef.current);
      setVoiceStatus(vs);
      const st = await backendClient.getState();
      applySnapshot(st);
    } catch (err) {
      const msg = err instanceof Error ? err.message : 'Failed to control voice listening.';
      setVoiceCaptureError(msg);
      setStatusMessage(msg);
    }
  };

  const handleResetToStandby = async () => {
    if (assistantStatus === AssistantStatus.EMERGENCY_STOPPED) return;
    audioPlayerRef.current?.stop(false);
    if (
      ttsStatus?.is_speaking ||
      ttsStatus?.is_paused ||
      ttsStatus?.tts_stage === 'generating_speech'
    ) {
      const nextTts = await backendClient.stopTts(true, 'Returned to Standby.').catch(() => null);
      if (nextTts) setTtsStatus(nextTts);
    }
    if (isGenerating) {
      await handleCancelGeneration();
      await backendClient.stopVoiceListening(true, 'Returned to Standby.').catch(() => {});
      return;
    }
    if (!micEnabled) {
      const snap = await backendClient.getState().catch(() => null);
      if (snap) applySnapshot(snap);
      else setStatusMessage('Microphone is off. Turn Mic ON to enable listening.');
      return;
    }
    try {
      const vs = await backendClient.stopVoiceListening(true, 'Returned to Standby.');
      setVoiceStatus(vs);
      const snapshot = await backendClient.getState();
      applySnapshot(snapshot);
    } catch (err) {
      setStatusMessage(err instanceof Error ? err.message : 'Failed to return to Standby.');
    }
  };

  const handleSpeakMessage = async (text: string) => {
    if (assistantStatus === AssistantStatus.EMERGENCY_STOPPED || !text.trim()) return;
    audioPlayerRef.current?.unlockAudio();
    try {
      await backendClient.speakTts({
        text,
        source: 'manual',
        conversation_id: activeConversationIdRef.current,
        wait: false,
      });
    } catch (err) {
      setStatusMessage(err instanceof Error ? err.message : 'Failed to start speech playback.');
    }
  };

  const handlePauseSpeech = async () => {
    try {
      audioPlayerRef.current?.pause();
      const next = await backendClient.pauseTts();
      setTtsStatus(next);
    } catch (err) {
      setStatusMessage(err instanceof Error ? err.message : 'Failed to pause speech.');
    }
  };

  const handleResumeSpeech = async () => {
    audioPlayerRef.current?.unlockAudio();
    try {
      await backendClient.resumeTts();
      const next = await backendClient.getTtsStatus();
      setTtsStatus(next);
    } catch (err) {
      setStatusMessage(err instanceof Error ? err.message : 'Failed to resume speech.');
    }
  };

  const handleStopSpeech = async () => {
    audioPlayerRef.current?.stop(false);
    try {
      const next = await backendClient.stopTts(true, 'Speech stopped by user.');
      setTtsStatus(next);
      const st = await backendClient.getState();
      applySnapshot(st);
    } catch (err) {
      setStatusMessage(err instanceof Error ? err.message : 'Failed to stop speech.');
    }
  };

  // Phase 3 Real AI Chat Streaming & Conversation Controls

  const handleSelectConversation = async (conversationId: string) => {
    if (isGenerating) return;
    try {
      const detail = await backendClient.getConversation(conversationId);
      setActiveConversationId(detail.conversation.id);
      setMessages(detail.messages);
      setFallbackNotice(null);
    } catch (err) {
      setStatusMessage(err instanceof Error ? err.message : 'Failed to load conversation.');
    }
  };

  const handleNewConversation = async () => {
    if (isGenerating) return;
    setFallbackNotice(null);
    try {
      const created = await backendClient.createConversation('New Conversation');
      setActiveConversationId(created.id);
      setMessages([]);
      setConversations((prev) => [created, ...prev]);
      setStatusMessage('Started a new conversation.');
    } catch {
      setActiveConversationId(null);
      setMessages([]);
    }
  };

  const handleClearConversation = async () => {
    if (isGenerating || !activeConversationId) {
      setMessages([]);
      return;
    }
    try {
      await backendClient.clearConversation(activeConversationId);
      setMessages([]);
      setFallbackNotice(null);
      setStatusMessage('Conversation cleared.');
      void refreshUsageAndConversations();
    } catch (err) {
      setStatusMessage(err instanceof Error ? err.message : 'Failed to clear conversation.');
    }
  };

  const handleCancelGeneration = async () => {
    const reqId = activeRequestId;
    const convId = activeConversationIdRef.current;
    try {
      await backendClient.cancelChatRequest(reqId, convId);
    } catch {
      // Fallback to aborting client stream
    }
    streamAbortRef.current?.abort();
  };

  const handleSendMessage = async (rawText: string) => {
    const text = rawText.trim();
    if (!text || isGenerating || assistantStatus === AssistantStatus.EMERGENCY_STOPPED) return;

    audioPlayerRef.current?.unlockAudio();
    if (ttsStatus?.is_speaking || ttsStatus?.tts_stage === 'generating_speech') {
      audioPlayerRef.current?.stop(false);
      await backendClient.stopTts(false, 'Interrupted by new message.').catch(() => {});
    }

    setFallbackNotice(null);
    const reqId = makeRequestId();
    const tempUserId = `temp-user-${reqId}`;
    const tempAssistId = `temp-assist-${reqId}`;
    const nowIso = new Date().toISOString();

    let convId = activeConversationIdRef.current;
    if (!convId) {
      try {
        const created = await backendClient.createConversation('New Conversation');
        convId = created.id;
        setActiveConversationId(convId);
        activeConversationIdRef.current = convId;
      } catch (err) {
        setStatusMessage(err instanceof Error ? err.message : 'Unable to start conversation.');
        return;
      }
    }

    const optimisticUser: ConversationMessage = {
      id: tempUserId,
      message_uid: tempUserId,
      conversation_id: convId,
      role: 'user',
      content: text,
      status: 'completed',
      created_at: nowIso,
    };
    const optimisticAssistant: ConversationMessage = {
      id: tempAssistId,
      message_uid: tempAssistId,
      conversation_id: convId,
      role: 'assistant',
      content: '',
      provider: activeAiInfo.providerKey,
      model: activeAiInfo.model,
      status: 'streaming',
      created_at: nowIso,
    };

    setMessages((prev) => [...prev, optimisticUser, optimisticAssistant]);
    setIsGenerating(true);
    setActiveRequestId(reqId);

    const controller = new AbortController();
    streamAbortRef.current = controller;

    try {
      await backendClient.streamChatMessage(
        {
          conversation_id: convId,
          message: text,
          request_id: reqId,
          stream: savedSettings.aiBrain.streamingEnabled,
        },
        {
          signal: controller.signal,
          onStart: (evt) => {
            if (evt.conversation_id && !activeConversationIdRef.current) {
              setActiveConversationId(evt.conversation_id);
            }
          },
          onDelta: (delta) => {
            setMessages((prev) =>
              prev.map((m) =>
                m.message_uid === tempAssistId ? { ...m, content: m.content + delta } : m
              )
            );
          },
          onDone: async (evt) => {
            if (evt.fallback_notice) {
              setFallbackNotice(evt.fallback_notice);
            }
            const targetConv = evt.conversation_id || convId;
            if (targetConv) {
              try {
                const detail = await backendClient.getConversation(targetConv);
                setMessages(detail.messages);
              } catch {
                // Keep streamed text if refresh fails
              }
            }
          },
          onCancelled: async (evt) => {
            const targetConv = evt.conversation_id || convId;
            if (targetConv) {
              try {
                const detail = await backendClient.getConversation(targetConv);
                setMessages(detail.messages);
                return;
              } catch {
                // Fallback update below
              }
            }
            setMessages((prev) =>
              prev.map((m) =>
                m.message_uid === tempAssistId
                  ? {
                      ...m,
                      status: 'cancelled',
                      error_detail: evt?.reason || 'Cancelled by user.',
                    }
                  : m
              )
            );
          },
          onError: async (evt) => {
            const errMsg = evt?.error || 'AI request failed.';
            setStatusMessage(errMsg);
            const targetConv = evt?.conversation_id || convId;
            if (targetConv) {
              try {
                const detail = await backendClient.getConversation(targetConv);
                setMessages(detail.messages);
                return;
              } catch {
                // Fallback update below
              }
            }
            setMessages((prev) =>
              prev.map((m) =>
                m.message_uid === tempAssistId
                  ? {
                      ...m,
                      status: 'error',
                      error_code: evt?.error_code || 'error',
                      error_detail: errMsg,
                    }
                  : m
              )
            );
          },
        }
      );
    } catch (err) {
      const msg = err instanceof Error ? err.message : 'Failed to communicate with AI backend.';
      setStatusMessage(msg);
      setMessages((prev) =>
        prev.map((m) =>
          m.message_uid === tempAssistId
            ? { ...m, status: 'error', error_code: 'network_error', error_detail: msg }
            : m
        )
      );
    } finally {
      streamAbortRef.current = null;
      setIsGenerating(false);
      setActiveRequestId(null);
      void refreshUsageAndConversations();
    }
  };

  const handleRetryMessage = async (messageId?: number | string) => {
    const convId = activeConversationIdRef.current;
    if (!convId || isGenerating || assistantStatus === AssistantStatus.EMERGENCY_STOPPED) return;

    setFallbackNotice(null);
    const reqId = makeRequestId();
    const tempAssistId = `temp-retry-${reqId}`;
    const numericId = typeof messageId === 'number' ? messageId : undefined;

    setMessages((prev) => [
      ...prev,
      {
        id: tempAssistId,
        message_uid: tempAssistId,
        conversation_id: convId,
        role: 'assistant',
        content: '',
        provider: activeAiInfo.providerKey,
        model: activeAiInfo.model,
        status: 'streaming',
        created_at: new Date().toISOString(),
      },
    ]);
    setIsGenerating(true);
    setActiveRequestId(reqId);

    const controller = new AbortController();
    streamAbortRef.current = controller;

    try {
      await backendClient.retryChatMessage(
        {
          conversation_id: convId,
          message_id: numericId,
          request_id: reqId,
          stream: savedSettings.aiBrain.streamingEnabled,
        },
        {
          signal: controller.signal,
          onDelta: (delta) => {
            setMessages((prev) =>
              prev.map((m) =>
                m.message_uid === tempAssistId ? { ...m, content: m.content + delta } : m
              )
            );
          },
          onDone: async () => {
            const detail = await backendClient.getConversation(convId);
            setMessages(detail.messages);
          },
          onCancelled: async () => {
            const detail = await backendClient.getConversation(convId);
            setMessages(detail.messages);
          },
          onError: async (evt) => {
            setStatusMessage(evt?.error || 'Retry failed.');
            const detail = await backendClient.getConversation(convId);
            setMessages(detail.messages);
          },
        }
      );
    } catch (err) {
      const msg = err instanceof Error ? err.message : 'Retry failed.';
      setStatusMessage(msg);
    } finally {
      streamAbortRef.current = null;
      setIsGenerating(false);
      setActiveRequestId(null);
      void refreshUsageAndConversations();
    }
  };

  const handleEmergencyStop = async () => {
    voiceCaptureRef.current?.stop();
    audioPlayerRef.current?.stop(false);
    streamAbortRef.current?.abort();
    try {
      const snapshot = await backendClient.triggerEmergencyStop('User activated Emergency Stop');
      applySnapshot(snapshot);
      backendClient.getVoiceStatus().then(setVoiceStatus).catch(() => {});
      backendClient.getTtsStatus().then(setTtsStatus).catch(() => {});
    } catch (err) {
      setAssistantStatus(AssistantStatus.BACKEND_ERROR);
      setStatusMessage(
        err instanceof Error
          ? `Emergency Stop failed to reach backend: ${err.message}`
          : 'Emergency Stop failed to reach backend.'
      );
    }
  };

  const performRearm = async () => {
    try {
      const snapshot = await backendClient.rearmEmergencyStop(true);
      applySnapshot(snapshot);
    } catch (err) {
      setStatusMessage(err instanceof Error ? err.message : 'Failed to rearm Emergency Stop.');
    }
  };

  const handleRearmRequest = () => {
    if (draftSettings.general.confirmEmergencyRearm) {
      setRearmConfirmOpen(true);
    } else {
      void performRearm();
    }
  };

  const handleAnalyzeScreen = async () => {
    setScreenAnalysisStatus(ScreenAnalysisStatus.ERROR_PENDING);
    try {
      const res = await backendClient.requestScreenAnalyze(
        captureScope,
        selectedWindowLabel.trim()
      );
      setScreenErrorMessage(res.detail);
      if (res.log) appendLogUnique(res.log);
    } catch (err) {
      setScreenErrorMessage(
        err instanceof Error ? err.message : 'Screen analysis backend request failed.'
      );
    }
  };

  const handleResetScreenAnalyze = () => {
    setScreenAnalysisStatus(ScreenAnalysisStatus.IDLE);
    setScreenErrorMessage(null);
  };

  const handleSaveSettingsSection = async (
    section: 'aiBrain' | 'stt' | 'tts' | 'customApi' | 'general' | 'voice',
    _sectionLabel: string,
    credentialToSave?: { provider: CredentialProviderKey; apiKey: string },
    secondarySection?: 'voice'
  ) => {
    let res = await backendClient.saveSettingsSection(section, draftSettings);
    if (secondarySection) {
      res = await backendClient.saveSettingsSection(secondarySection, draftSettings);
    }
    const nextSaved = mergePreferencesIntoSettingsState(res.preferences);
    setSavedSettings(nextSaved);
    setCredentials(res.credentials);

    if (credentialToSave && credentialToSave.apiKey.trim()) {
      const credRes = await backendClient.saveCredential(
        credentialToSave.provider,
        credentialToSave.apiKey
      );
      setCredentials((prev) => ({
        ...prev,
        [credentialToSave.provider]: credRes,
      }));
    }

    setDraftSettings((prev) => {
      const updated = mergePreferencesIntoSettingsState(res.preferences, prev);
      if (credentialToSave) {
        if (credentialToSave.provider === 'gemini') updated.aiBrain.geminiApiKey = '';
        if (credentialToSave.provider === 'groq') updated.stt.groqApiKey = '';
        if (credentialToSave.provider === 'azure_tts') updated.tts.azure.apiKey = '';
        if (credentialToSave.provider === 'elevenlabs') updated.tts.elevenlabs.apiKey = '';
        if (credentialToSave.provider === 'custom_api') updated.customApi.apiKey = '';
      }
      return updated;
    });

    backendClient.getHealth().then(setBackendHealth).catch(() => {});
    backendClient.getVoiceStatus().then(setVoiceStatus).catch(() => {});
  };

  const handleDeleteCredential = async (provider: CredentialProviderKey) => {
    const statusObj = await backendClient.deleteCredential(provider);
    setCredentials((prev) => ({
      ...prev,
      [provider]: statusObj,
    }));
    setDraftSettings((prev) => {
      const copy = {
        ...prev,
        aiBrain: { ...prev.aiBrain },
        stt: { ...prev.stt },
        tts: {
          ...prev.tts,
          azure: { ...prev.tts.azure },
          elevenlabs: { ...prev.tts.elevenlabs },
        },
        customApi: { ...prev.customApi },
        general: { ...prev.general },
        voice: { ...prev.voice },
      };
      if (provider === 'gemini') copy.aiBrain.geminiApiKey = '';
      if (provider === 'groq') copy.stt.groqApiKey = '';
      if (provider === 'azure_tts') copy.tts.azure.apiKey = '';
      if (provider === 'elevenlabs') copy.tts.elevenlabs.apiKey = '';
      if (provider === 'custom_api') copy.customApi.apiKey = '';
      return copy;
    });
    backendClient.getHealth().then(setBackendHealth).catch(() => {});
  };

  const handleTestProvider = async (provider: string): Promise<ProviderTestResult> => {
    const res = await backendClient.testProviderConnection(provider);
    if (res.log) appendLogUnique(res.log);
    backendClient.getHealth().then(setBackendHealth).catch(() => {});
    backendClient.getUsageSummary().then(setUsageSummary).catch(() => {});
    return res;
  };

  const handleResetSettings = async (
    section?: 'aiBrain' | 'stt' | 'tts' | 'customApi' | 'general' | 'voice'
  ) => {
    const res = await backendClient.resetSettings(section);
    const nextSaved = mergePreferencesIntoSettingsState(res.preferences);
    setSavedSettings(nextSaved);
    setDraftSettings((prev) =>
      section
        ? mergePreferencesIntoSettingsState(res.preferences, prev)
        : nextSaved
    );
    setCredentials(res.credentials);
    backendClient.getHealth().then(setBackendHealth).catch(() => {});
    backendClient.getVoiceStatus().then(setVoiceStatus).catch(() => {});
  };

  const handleClearLogs = async () => {
    try {
      await backendClient.clearLogs();
      setLogs([]);
    } catch (err) {
      setStatusMessage(err instanceof Error ? err.message : 'Failed to clear backend logs.');
    }
  };

  return (
    <div className="min-h-screen w-full bg-zinc-50 text-zinc-900 dark:bg-black dark:text-white transition-colors duration-150">
      {activeSection === DashboardSection.MAIN && (
        <MainDashboard
          status={assistantStatus}
          micEnabled={micEnabled}
          backendConnected={backendConnected}
          backendHealth={backendHealth}
          reducedMotionOrb={draftSettings.general.reducedMotionOrb}
          theme={draftSettings.general.theme}
          statusMessage={statusMessage}
          menuOpen={menuOpen}
          hasUnsavedSettings={hasUnsavedSettings}
          activeAiInfo={activeAiInfo}
          voiceStatus={voiceStatus}
          voiceCaptureError={voiceCaptureError}
          ttsStatus={ttsStatus}
          conversations={conversations}
          activeConversationId={activeConversationId}
          messages={messages}
          isGenerating={isGenerating}
          fallbackNotice={fallbackNotice}
          onToggleMicPower={() => {
            void handleToggleMicPower();
          }}
          onToggleListeningPreview={() => {
            void handleToggleVoiceListening();
          }}
          onResetToStandby={() => {
            void handleResetToStandby();
          }}
          onSpeakMessage={(text) => {
            void handleSpeakMessage(text);
          }}
          onPauseSpeech={() => {
            void handlePauseSpeech();
          }}
          onResumeSpeech={() => {
            void handleResumeSpeech();
          }}
          onStopSpeech={() => {
            void handleStopSpeech();
          }}
          onSendMessage={(text) => {
            void handleSendMessage(text);
          }}
          onCancelGeneration={() => {
            void handleCancelGeneration();
          }}
          onRetryMessage={(msgId) => {
            void handleRetryMessage(msgId);
          }}
          onNewConversation={() => {
            void handleNewConversation();
          }}
          onSelectConversation={(id) => {
            void handleSelectConversation(id);
          }}
          onClearConversation={() => {
            void handleClearConversation();
          }}
          onEmergencyStop={() => {
            void handleEmergencyStop();
          }}
          onRearmRequest={handleRearmRequest}
          onToggleMenu={() => setMenuOpen((prev) => !prev)}
          onSelectSection={handleSelectSection}
        />
      )}

      <Suspense
        fallback={
          <div className="flex min-h-[50vh] w-full items-center justify-center text-sm text-zinc-500 dark:text-zinc-400">
            Loading view...
          </div>
        }
      >
        {activeSection === DashboardSection.SCREEN_ANALYZE && (
          <ScreenAnalyzeView
            scope={captureScope}
            selectedWindowLabel={selectedWindowLabel}
            analysisStatus={screenAnalysisStatus}
            errorMessage={screenErrorMessage}
            backendConnected={backendConnected}
            isEmergency={assistantStatus === AssistantStatus.EMERGENCY_STOPPED}
            onChangeScope={setCaptureScope}
            onChangeWindowLabel={setSelectedWindowLabel}
            onAnalyzeRequest={() => {
              void handleAnalyzeScreen();
            }}
            onResetState={handleResetScreenAnalyze}
            onBackToDashboard={() => handleSelectSection(DashboardSection.MAIN)}
            onOpenSettings={() => {
              setActiveSettingsTab(SettingsTab.AI_BRAIN);
              handleSelectSection(DashboardSection.SETTINGS);
            }}
          />
        )}

        {activeSection === DashboardSection.ACTIVITY_LOGS && (
          <ActivityLogsView
            logs={logs}
            backendConnected={backendConnected}
            compactDensity={draftSettings.general.compactLogDensity}
            confirmBeforeClear={draftSettings.general.confirmClearLogs}
            onClearLogs={() => {
              void handleClearLogs();
            }}
            onBackToDashboard={() => handleSelectSection(DashboardSection.MAIN)}
          />
        )}

        {activeSection === DashboardSection.SETTINGS && (
          <SettingsView
            activeTab={activeSettingsTab}
            draft={draftSettings}
            saved={savedSettings}
            credentials={credentials}
            backendConnected={backendConnected}
            backendHealth={backendHealth}
            usageSummary={usageSummary}
            voiceDevices={voiceDevices}
            ttsDevices={ttsDevices}
            ttsStatus={ttsStatus}
            onRefreshVoiceDevices={() => {
              void refreshVoiceDevices();
            }}
            onRefreshTtsDevices={() => {
              void refreshTtsDevices();
            }}
            onPreviewSpeech={async (params) => {
              audioPlayerRef.current?.unlockAudio();
              return backendClient.previewTts(params);
            }}
            onStopPreviewSpeech={async () => {
              audioPlayerRef.current?.stop(true);
              return backendClient.stopPreviewTts();
            }}
            onOpenMicPermissions={() => {
              void openDirectMicPermissionsFromControl('mic_power_on');
            }}
            onRefreshUsage={() => {
              backendClient.getUsageSummary().then(setUsageSummary).catch(() => {});
            }}
            onChangeTab={setActiveSettingsTab}
            onUpdateDraft={setDraftSettings}
            onSaveSection={handleSaveSettingsSection}
            onDeleteCredential={handleDeleteCredential}
            onTestProvider={handleTestProvider}
            onResetSettings={handleResetSettings}
            onLogEvent={handleLogEvent}
            onBackToDashboard={() => handleSelectSection(DashboardSection.MAIN)}
          />
        )}
      </Suspense>

      <ConfirmDialog
        open={rearmConfirmOpen}
        title="Rearm AI Buddy?"
        description="Resetting Emergency Stop will unlock the backend assistant state and microphone interface controls. Confirm that you want to rearm the assistant."
        confirmLabel="Rearm Assistant"
        variant="primary"
        onConfirm={() => {
          setRearmConfirmOpen(false);
          void performRearm();
        }}
        onCancel={() => setRearmConfirmOpen(false)}
      />

      <MicPermissionDialog
        open={micPermissionOpen}
        mode={micPermissionMode}
        initialSelection={{
          micEnabled: micPermissionAction === 'mic_power_on' ? true : micEnabled,
          wakeWordEnabled: savedSettings.voice.wakeWordEnabled,
          standbyListeningEnabled: savedSettings.voice.standbyListeningEnabled,
          noiseSuppression: savedSettings.voice.noiseSuppression,
          autoGainControl: savedSettings.voice.autoGainControl,
          selectedDeviceId: savedSettings.voice.selectedDeviceId,
        }}
        devices={voiceDevices?.devices}
        isPortAudio={voiceStatus?.transport === 'portaudio'}
        actionKind={micPermissionAction}
        errorMessage={micPermissionErrorDetail}
        requesting={micPermissionRequesting}
        onApply={(sel) => {
          void handleApplyMicPermissions(sel);
        }}
        onCancel={() => {
          setMicPermissionOpen(false);
        }}
      />
    </div>
  );
}
