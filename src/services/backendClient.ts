import {
  ActivityLogEntry,
  AssistantStatus,
  BackendHealth,
  BackendStateSnapshot,
  BuddySettingsState,
  CaptureScope,
  ConversationDetail,
  ConversationSummary,
  CredentialProviderKey,
  CredentialStatus,
  CredentialStatusMap,
  DEFAULT_SETTINGS,
  LogCategory,
  LogStatus,
  ProviderReadinessMap,
  TtsDevicesResponse,
  TtsStatusSnapshot,
  TtsVoiceInfo,
  UsageSummary,
  VoiceDevicesResponse,
  VoiceStatusSnapshot,
} from '../types/buddy';

export class BackendApiError extends Error {
  status: number;
  code: string;

  constructor(message: string, status = 0, code = 'backend_error') {
    super(message);
    this.name = 'BackendApiError';
    this.status = status;
    this.code = code;
  }
}

export interface SettingsPayloadResponse {
  preferences: {
    aiBrain: Omit<BuddySettingsState['aiBrain'], 'geminiApiKey'>;
    stt: Omit<BuddySettingsState['stt'], 'groqApiKey'>;
    tts: {
      provider: BuddySettingsState['tts']['provider'];
      azure: Omit<BuddySettingsState['tts']['azure'], 'apiKey'>;
      elevenlabs: Omit<BuddySettingsState['tts']['elevenlabs'], 'apiKey'>;
      outputDeviceId?: string;
      autoSpeakVoiceReplies?: boolean;
      autoSpeakChatReplies?: boolean;
      autoFallbackEnabled?: boolean;
      fallbackProvider?: BuddySettingsState['tts']['fallbackProvider'];
    };
    customApi: Omit<BuddySettingsState['customApi'], 'apiKey'>;
    general: BuddySettingsState['general'];
    voice?: BuddySettingsState['voice'];
  };
  credentials: CredentialStatusMap;
  providers: ProviderReadinessMap;
  config_valid: boolean;
  config_issues: string[];
  warnings?: string[];
  log?: ActivityLogEntry;
}

export interface ProviderTestResult {
  provider: string;
  connected: boolean;
  implemented: boolean;
  config_valid: boolean;
  credentials_stored: boolean;
  status: string;
  model?: string;
  latency_ms?: number | null;
  error_category?: string | null;
  message: string;
  log?: ActivityLogEntry;
}

export interface ChatStreamCallbacks {
  signal?: AbortSignal;
  onStart?: (data: { request_id: string; conversation_id: string }) => void;
  onDelta?: (delta: string, event: any) => void;
  onDone?: (event: any) => void;
  onCancelled?: (event: any) => void;
  onError?: (event: any) => void;
}

export function mergePreferencesIntoSettingsState(
  prefs: SettingsPayloadResponse['preferences'],
  existing?: BuddySettingsState
): BuddySettingsState {
  return {
    aiBrain: {
      ...DEFAULT_SETTINGS.aiBrain,
      ...prefs.aiBrain,
      geminiApiKey: existing?.aiBrain.geminiApiKey ?? '',
    },
    stt: {
      ...DEFAULT_SETTINGS.stt,
      ...prefs.stt,
      groqApiKey: existing?.stt.groqApiKey ?? '',
    },
    tts: {
      ...DEFAULT_SETTINGS.tts,
      ...prefs.tts,
      provider: prefs.tts.provider,
      azure: {
        ...DEFAULT_SETTINGS.tts.azure,
        ...prefs.tts.azure,
        apiKey: existing?.tts.azure.apiKey ?? '',
      },
      elevenlabs: {
        ...DEFAULT_SETTINGS.tts.elevenlabs,
        ...prefs.tts.elevenlabs,
        apiKey: existing?.tts.elevenlabs.apiKey ?? '',
      },
    },
    customApi: {
      ...DEFAULT_SETTINGS.customApi,
      ...prefs.customApi,
      apiKey: existing?.customApi.apiKey ?? '',
    },
    general: {
      ...DEFAULT_SETTINGS.general,
      ...prefs.general,
    },
    voice: {
      ...DEFAULT_SETTINGS.voice,
      ...(prefs.voice || {}),
    },
  };
}

async function requestJson<T>(url: string, init?: RequestInit): Promise<T> {
  let response: Response;
  try {
    response = await fetch(url, {
      ...init,
      headers: {
        'Content-Type': 'application/json',
        ...(init?.headers || {}),
      },
    });
  } catch (err) {
    throw new BackendApiError(
      err instanceof Error ? `Backend unreachable: ${err.message}` : 'Backend unreachable.',
      0,
      'network_error'
    );
  }

  let body: any = null;
  try {
    body = await response.json();
  } catch {
    body = null;
  }

  if (!response.ok) {
    const detail =
      body?.detail ||
      body?.message ||
      `Backend request failed with HTTP ${response.status}.`;
    const code = body?.error || 'http_error';
    throw new BackendApiError(detail, response.status, code);
  }

  return body as T;
}

async function readSseStream(
  url: string,
  payload: Record<string, unknown>,
  callbacks: ChatStreamCallbacks
): Promise<void> {
  let response: Response;
  try {
    response = await fetch(url, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
      signal: callbacks.signal,
    });
  } catch (err) {
    if (err instanceof DOMException && err.name === 'AbortError') {
      callbacks.onCancelled?.({ reason: 'Request cancelled.' });
      return;
    }
    throw new BackendApiError(
      err instanceof Error ? `Backend unreachable: ${err.message}` : 'Backend unreachable.',
      0,
      'network_error'
    );
  }

  if (!response.ok) {
    const body = await response.json().catch(() => ({}));
    throw new BackendApiError(
      body?.detail || body?.message || `Chat request failed with HTTP ${response.status}.`,
      response.status,
      body?.error || 'http_error'
    );
  }

  const ctype = (response.headers.get('content-type') || '').toLowerCase();
  if (!ctype.includes('text/event-stream') || !response.body) {
    const jsonBody = await response.json().catch(() => null);
    if (jsonBody?.ok) {
      callbacks.onDone?.(jsonBody);
    } else if (jsonBody?.cancelled) {
      callbacks.onCancelled?.(jsonBody);
    } else {
      callbacks.onError?.(jsonBody || { error: 'Malformed server response.' });
    }
    return;
  }

  const reader = response.body.getReader();
  const decoder = new TextDecoder('utf-8');
  let buffer = '';
  let receivedTerminal = false;
  let wasAborted = false;

  const dispatchSseBlock = (rawBlock: string) => {
    for (const line of rawBlock.split('\n')) {
      if (!line.startsWith('data:')) continue;
      const rawJson = line.slice(5).trim();
      if (!rawJson) continue;
      let evt: any = null;
      try {
        evt = JSON.parse(rawJson);
      } catch {
        continue;
      }
      if (evt.type === 'start') {
        callbacks.onStart?.(evt);
      } else if (evt.type === 'delta') {
        callbacks.onDelta?.(evt.delta || '', evt);
      } else if (evt.type === 'done') {
        receivedTerminal = true;
        callbacks.onDone?.(evt);
      } else if (evt.type === 'cancelled') {
        receivedTerminal = true;
        callbacks.onCancelled?.(evt);
      } else if (evt.type === 'error') {
        receivedTerminal = true;
        callbacks.onError?.(evt);
      }
    }
  };

  try {
    while (true) {
      const { value, done } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });

      let sepIdx = buffer.indexOf('\n\n');
      while (sepIdx !== -1) {
        const rawBlock = buffer.slice(0, sepIdx);
        buffer = buffer.slice(sepIdx + 2);
        dispatchSseBlock(rawBlock);
        sepIdx = buffer.indexOf('\n\n');
      }
    }

    buffer += decoder.decode();
    let sepIdx = buffer.indexOf('\n\n');
    while (sepIdx !== -1) {
      const rawBlock = buffer.slice(0, sepIdx);
      buffer = buffer.slice(sepIdx + 2);
      dispatchSseBlock(rawBlock);
      sepIdx = buffer.indexOf('\n\n');
    }
    if (buffer.trim()) {
      dispatchSseBlock(buffer);
    }

    if (!receivedTerminal && !wasAborted) {
      callbacks.onError?.({
        error_code: 'stream_interrupted',
        error: 'Response stream ended unexpectedly before completion.',
      });
    }
  } catch (err) {
    if (err instanceof DOMException && err.name === 'AbortError') {
      wasAborted = true;
      callbacks.onCancelled?.({ reason: 'Request cancelled.' });
      return;
    }
    throw err;
  } finally {
    reader.releaseLock();
  }
}

export const backendClient = {
  getHealth(): Promise<BackendHealth> {
    return requestJson<BackendHealth>('/api/health');
  },

  getState(): Promise<BackendStateSnapshot> {
    return requestJson<BackendStateSnapshot>('/api/state');
  },

  transitionState(targetState: AssistantStatus, reason?: string): Promise<BackendStateSnapshot> {
    return requestJson<BackendStateSnapshot>('/api/state/transition', {
      method: 'POST',
      body: JSON.stringify({ target_state: targetState, reason }),
    });
  },

  setMicEnabled(enabled: boolean): Promise<BackendStateSnapshot> {
    return requestJson<BackendStateSnapshot>('/api/state/mic', {
      method: 'POST',
      body: JSON.stringify({ enabled }),
    });
  },

  triggerEmergencyStop(reason?: string): Promise<BackendStateSnapshot> {
    return requestJson<BackendStateSnapshot>('/api/state/emergency-stop', {
      method: 'POST',
      body: JSON.stringify({ reason }),
    });
  },

  rearmEmergencyStop(confirmed = true): Promise<BackendStateSnapshot> {
    return requestJson<BackendStateSnapshot>('/api/state/rearm', {
      method: 'POST',
      body: JSON.stringify({ confirmed }),
    });
  },

  // Phase 3 Conversations & AI Chat
  listConversations(limit = 40): Promise<ConversationSummary[]> {
    return requestJson<ConversationSummary[]>(`/api/conversations?limit=${limit}`);
  },

  createConversation(title?: string): Promise<ConversationSummary> {
    return requestJson<ConversationSummary>('/api/conversations', {
      method: 'POST',
      body: JSON.stringify(title ? { title } : {}),
    });
  },

  getConversation(conversationId: string): Promise<ConversationDetail> {
    return requestJson<ConversationDetail>(`/api/conversations/${conversationId}`);
  },

  clearConversation(conversationId: string): Promise<{ conversation_id: string; deleted: number }> {
    return requestJson<{ conversation_id: string; deleted: number }>(
      `/api/conversations/${conversationId}/clear`,
      {
        method: 'POST',
        body: JSON.stringify({}),
      }
    );
  },

  deleteConversation(conversationId: string): Promise<{ deleted: boolean }> {
    return requestJson<{ deleted: boolean }>(`/api/conversations/${conversationId}`, {
      method: 'DELETE',
    });
  },

  streamChatMessage(
    params: {
      conversation_id?: string | null;
      message: string;
      request_id: string;
      stream?: boolean;
    },
    callbacks: ChatStreamCallbacks
  ): Promise<void> {
    return readSseStream(
      '/api/chat/send',
      {
        conversation_id: params.conversation_id || null,
        message: params.message,
        request_id: params.request_id,
        stream: params.stream ?? true,
      },
      callbacks
    );
  },

  retryChatMessage(
    params: {
      conversation_id: string;
      message_id?: number;
      request_id: string;
      stream?: boolean;
    },
    callbacks: ChatStreamCallbacks
  ): Promise<void> {
    return readSseStream(
      '/api/chat/retry',
      {
        conversation_id: params.conversation_id,
        message_id: params.message_id ?? null,
        request_id: params.request_id,
        stream: params.stream ?? true,
      },
      callbacks
    );
  },

  cancelChatRequest(requestId?: string | null, conversationId?: string | null): Promise<{ cancelled: boolean }> {
    return requestJson<{ cancelled: boolean }>('/api/chat/cancel', {
      method: 'POST',
      body: JSON.stringify({
        request_id: requestId || null,
        conversation_id: conversationId || null,
      }),
    });
  },

  getUsageSummary(): Promise<UsageSummary> {
    return requestJson<UsageSummary>('/api/usage');
  },

  // Settings & Credentials
  getSettings(): Promise<SettingsPayloadResponse> {
    return requestJson<SettingsPayloadResponse>('/api/settings');
  },

  saveSettingsSection(
    section: 'aiBrain' | 'stt' | 'tts' | 'customApi' | 'general' | 'voice',
    draft: BuddySettingsState
  ): Promise<SettingsPayloadResponse> {
    const payload: Record<string, unknown> = { section };
    if (section === 'aiBrain') {
      payload.aiBrain = {
        provider: draft.aiBrain.provider,
        geminiModel: draft.aiBrain.geminiModel,
        temperature: draft.aiBrain.temperature,
        maxOutputTokens: draft.aiBrain.maxOutputTokens,
        requestTimeoutSeconds: draft.aiBrain.requestTimeoutSeconds,
        streamingEnabled: draft.aiBrain.streamingEnabled,
        autoFallbackEnabled: draft.aiBrain.autoFallbackEnabled,
        fallbackProvider: draft.aiBrain.fallbackProvider,
      };
    } else if (section === 'stt') {
      payload.stt = {
        provider: draft.stt.provider,
        whisperModel: draft.stt.whisperModel,
      };
    } else if (section === 'tts') {
      payload.tts = {
        provider: draft.tts.provider,
        azure: {
          region: draft.tts.azure.region,
          voice: draft.tts.azure.voice,
          speakingRate: draft.tts.azure.speakingRate,
          pitchPercent: draft.tts.azure.pitchPercent,
          expressiveStyle: draft.tts.azure.expressiveStyle,
          styleDegree: draft.tts.azure.styleDegree,
        },
        elevenlabs: {
          voice: draft.tts.elevenlabs.voice,
          model: draft.tts.elevenlabs.model,
          stability: draft.tts.elevenlabs.stability,
          similarityBoost: draft.tts.elevenlabs.similarityBoost,
          style: draft.tts.elevenlabs.style,
          useSpeakerBoost: draft.tts.elevenlabs.useSpeakerBoost,
          speed: draft.tts.elevenlabs.speed,
        },
        outputDeviceId: draft.tts.outputDeviceId,
        autoSpeakVoiceReplies: draft.tts.autoSpeakVoiceReplies,
        autoSpeakChatReplies: draft.tts.autoSpeakChatReplies,
        autoFallbackEnabled: draft.tts.autoFallbackEnabled,
        fallbackProvider: draft.tts.fallbackProvider,
      };
    } else if (section === 'customApi') {
      payload.customApi = {
        enabled: draft.customApi.enabled,
        providerName: draft.customApi.providerName,
        baseUrl: draft.customApi.baseUrl,
        modelId: draft.customApi.modelId,
        authType: draft.customApi.authType,
        customAuthHeader: draft.customApi.customAuthHeader,
        requestFormat: draft.customApi.requestFormat,
        responseFormat: draft.customApi.responseFormat,
        responseJsonPath: draft.customApi.responseJsonPath,
        streamingSupported: draft.customApi.streamingSupported,
        timeoutSeconds: draft.customApi.timeoutSeconds,
        temperature: draft.customApi.temperature,
        maxTokens: draft.customApi.maxTokens,
        allowLocalEndpoints: draft.customApi.allowLocalEndpoints,
      };
    } else if (section === 'general') {
      payload.general = draft.general;
    } else if (section === 'voice') {
      payload.voice = draft.voice;
    }

    return requestJson<SettingsPayloadResponse>('/api/settings', {
      method: 'PUT',
      body: JSON.stringify(payload),
    });
  },

  resetSettings(
    section?: 'aiBrain' | 'stt' | 'tts' | 'customApi' | 'general' | 'voice'
  ): Promise<SettingsPayloadResponse> {
    return requestJson<SettingsPayloadResponse>('/api/settings/reset', {
      method: 'POST',
      body: JSON.stringify(section ? { section } : {}),
    });
  },

  // Phase 4 Voice Recognition & Control
  getVoiceStatus(): Promise<VoiceStatusSnapshot> {
    return requestJson<VoiceStatusSnapshot>('/api/voice/status');
  },

  getVoiceDevices(): Promise<VoiceDevicesResponse> {
    return requestJson<VoiceDevicesResponse>('/api/voice/devices');
  },

  startVoiceListening(
    conversationId?: string | null,
    wakePhrase?: string
  ): Promise<VoiceStatusSnapshot> {
    return requestJson<VoiceStatusSnapshot>('/api/voice/listen/start', {
      method: 'POST',
      body: JSON.stringify({
        conversation_id: conversationId || null,
        wake_phrase: wakePhrase || null,
      }),
    });
  },

  finalizeVoiceListening(): Promise<Record<string, unknown>> {
    return requestJson<Record<string, unknown>>('/api/voice/listen/finalize', {
      method: 'POST',
      body: JSON.stringify({}),
    });
  },

  stopVoiceListening(returnToStandby = false, reason?: string): Promise<VoiceStatusSnapshot> {
    return requestJson<VoiceStatusSnapshot>('/api/voice/listen/stop', {
      method: 'POST',
      body: JSON.stringify({
        return_to_standby: returnToStandby,
        reason: reason || null,
      }),
    });
  },

  pauseVoice(): Promise<VoiceStatusSnapshot> {
    return requestJson<VoiceStatusSnapshot>('/api/voice/pause', {
      method: 'POST',
      body: JSON.stringify({}),
    });
  },

  resumeVoice(): Promise<VoiceStatusSnapshot> {
    return requestJson<VoiceStatusSnapshot>('/api/voice/resume', {
      method: 'POST',
      body: JSON.stringify({}),
    });
  },

  standbyVoice(): Promise<VoiceStatusSnapshot> {
    return requestJson<VoiceStatusSnapshot>('/api/voice/standby', {
      method: 'POST',
      body: JSON.stringify({}),
    });
  },

  // Phase 5 Natural AI Voice Output & Text-to-Speech
  getTtsStatus(): Promise<TtsStatusSnapshot> {
    return requestJson<TtsStatusSnapshot>('/api/tts/status');
  },

  getTtsDevices(): Promise<TtsDevicesResponse> {
    return requestJson<TtsDevicesResponse>('/api/tts/devices');
  },

  getTtsVoices(provider: 'azure_tts' | 'elevenlabs'): Promise<{ provider: string; voices: TtsVoiceInfo[] }> {
    return requestJson<{ provider: string; voices: TtsVoiceInfo[] }>(`/api/tts/voices/${provider}`);
  },

  speakTts(params: {
    text: string;
    source?: 'manual' | 'ai_response' | 'activation_response' | 'task_announcement';
    language_hint?: string | null;
    conversation_id?: string | null;
    wait?: boolean;
  }): Promise<Record<string, unknown>> {
    return requestJson<Record<string, unknown>>('/api/tts/speak', {
      method: 'POST',
      body: JSON.stringify({
        text: params.text,
        source: params.source || 'manual',
        language_hint: params.language_hint || null,
        conversation_id: params.conversation_id || null,
        wait: params.wait ?? false,
      }),
    });
  },

  stopTts(returnToStandby = true, reason?: string): Promise<TtsStatusSnapshot> {
    return requestJson<TtsStatusSnapshot>('/api/tts/stop', {
      method: 'POST',
      body: JSON.stringify({
        return_to_standby: returnToStandby,
        reason: reason || null,
      }),
    });
  },

  pauseTts(): Promise<TtsStatusSnapshot> {
    return requestJson<TtsStatusSnapshot>('/api/tts/pause', {
      method: 'POST',
      body: JSON.stringify({}),
    });
  },

  resumeTts(): Promise<Record<string, unknown>> {
    return requestJson<Record<string, unknown>>('/api/tts/resume', {
      method: 'POST',
      body: JSON.stringify({}),
    });
  },

  previewTts(params: {
    text: string;
    provider?: 'azure' | 'elevenlabs';
    voice?: string;
    region?: string;
    model?: string;
    speaking_rate?: number;
    pitch_percent?: number;
    expressive_style?: string;
  }): Promise<Record<string, unknown>> {
    return requestJson<Record<string, unknown>>('/api/tts/preview', {
      method: 'POST',
      body: JSON.stringify(params),
    });
  },

  stopPreviewTts(): Promise<Record<string, unknown>> {
    return requestJson<Record<string, unknown>>('/api/tts/preview/stop', {
      method: 'POST',
      body: JSON.stringify({}),
    });
  },

  ackTtsPlayback(
    clipId: string,
    status: 'started' | 'completed' | 'error' | 'stopped',
    errorDetail?: string
  ): Promise<Record<string, unknown>> {
    return requestJson<Record<string, unknown>>('/api/tts/playback-ack', {
      method: 'POST',
      body: JSON.stringify({
        clip_id: clipId,
        status,
        error_detail: errorDetail || null,
      }),
    });
  },

  saveCredential(provider: CredentialProviderKey, apiKey: string): Promise<CredentialStatus> {
    return requestJson<CredentialStatus>(`/api/credentials/${provider}`, {
      method: 'PUT',
      body: JSON.stringify({ api_key: apiKey }),
    });
  },

  deleteCredential(provider: CredentialProviderKey): Promise<CredentialStatus> {
    return requestJson<CredentialStatus>(`/api/credentials/${provider}`, {
      method: 'DELETE',
    });
  },

  testProviderConnection(provider: string): Promise<ProviderTestResult> {
    return requestJson<ProviderTestResult>(`/api/providers/${provider}/test`, {
      method: 'POST',
      body: JSON.stringify({}),
    });
  },

  listLogs(limit = 200): Promise<ActivityLogEntry[]> {
    return requestJson<ActivityLogEntry[]>(`/api/logs?limit=${limit}`);
  },

  createLog(category: LogCategory, message: string, status: LogStatus = LogStatus.INFO): Promise<ActivityLogEntry> {
    return requestJson<ActivityLogEntry>('/api/logs', {
      method: 'POST',
      body: JSON.stringify({ category, message, status }),
    });
  },

  clearLogs(): Promise<{ deleted: number }> {
    return requestJson<{ deleted: number }>('/api/logs?confirm=true', {
      method: 'DELETE',
    });
  },

  async requestScreenAnalyze(scope: CaptureScope, windowLabel?: string): Promise<{
    detail: string;
    log?: ActivityLogEntry;
  }> {
    const response = await fetch('/api/screen-analyze', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ scope, window_label: windowLabel || null }),
    });
    const data = await response.json().catch(() => ({}));
    if (response.status === 501) {
      return {
        detail: data?.detail || 'Screen analysis integration is pending a future phase.',
        log: data?.log,
      };
    }
    if (!response.ok) {
      throw new BackendApiError(
        data?.detail || `Screen analysis request failed (${response.status}).`,
        response.status,
        data?.error || 'http_error'
      );
    }
    return data;
  },
};

export interface StateWebSocketHandlers {
  onOpen: () => void;
  onClose: () => void;
  onEvent: (event: { type: string; payload: any }) => void;
}

export function connectStateWebSocket(handlers: StateWebSocketHandlers): () => void {
  let closedByCaller = false;
  let ws: WebSocket | null = null;
  let reconnectTimer: number | null = null;
  let pingTimer: number | null = null;
  let attempt = 0;

  const cleanupTimers = () => {
    if (reconnectTimer !== null) {
      window.clearTimeout(reconnectTimer);
      reconnectTimer = null;
    }
    if (pingTimer !== null) {
      window.clearInterval(pingTimer);
      pingTimer = null;
    }
  };

  const openSocket = () => {
    if (closedByCaller) return;
    const protocol = window.location.protocol === 'https:' ? 'wss:' : 'ws:';
    const url = `${protocol}//${window.location.host}/ws/state`;

    try {
      ws = new WebSocket(url);
    } catch {
      handlers.onClose();
      scheduleReconnect();
      return;
    }

    ws.onopen = () => {
      attempt = 0;
      handlers.onOpen();
      pingTimer = window.setInterval(() => {
        if (ws && ws.readyState === WebSocket.OPEN) {
          ws.send('ping');
        }
      }, 20000);
    };

    ws.onmessage = (msg) => {
      try {
        const parsed = JSON.parse(msg.data);
        if (parsed && typeof parsed.type === 'string') {
          handlers.onEvent(parsed);
        }
      } catch {
        // Ignore malformed frame
      }
    };

    ws.onerror = () => {
      // onclose fires immediately after
    };

    ws.onclose = () => {
      if (pingTimer !== null) {
        window.clearInterval(pingTimer);
        pingTimer = null;
      }
      if (!closedByCaller) {
        handlers.onClose();
        scheduleReconnect();
      }
    };
  };

  const scheduleReconnect = () => {
    if (closedByCaller) return;
    const delay = Math.min(8000, 1000 * Math.pow(1.5, Math.min(attempt, 5)));
    attempt += 1;
    reconnectTimer = window.setTimeout(openSocket, delay);
  };

  openSocket();

  return () => {
    closedByCaller = true;
    cleanupTimers();
    if (ws) {
      try {
        ws.close();
      } catch {
        // Ignore close errors
      }
      ws = null;
    }
  };
}
