import { useEffect, useRef, useState, type FormEvent } from 'react';
import {
  AssistantStatus,
  BackendHealth,
  ConversationMessage,
  ConversationSummary,
  DashboardSection,
  ThemeMode,
  TtsStatusSnapshot,
  VoiceStatusSnapshot,
} from '../types/buddy';
import { FluidOrbCanvas } from './FluidOrbCanvas';
import { MicButtonWithRings } from './MicButtonWithRings';

interface ActiveAiInfo {
  providerKey: string;
  label: string;
  model: string;
  connected: boolean;
  credentialsStored: boolean;
}

interface MainDashboardProps {
  status: AssistantStatus;
  micEnabled: boolean;
  backendConnected: boolean;
  backendHealth: BackendHealth | null;
  reducedMotionOrb: boolean;
  theme: ThemeMode;
  statusMessage: string;
  menuOpen: boolean;
  hasUnsavedSettings: boolean;
  activeAiInfo: ActiveAiInfo;
  voiceStatus?: VoiceStatusSnapshot | null;
  voiceCaptureError?: string | null;
  ttsStatus?: TtsStatusSnapshot | null;
  conversations: ConversationSummary[];
  activeConversationId: string | null;
  messages: ConversationMessage[];
  isGenerating: boolean;
  fallbackNotice: string | null;
  onToggleMicPower: () => void;
  onToggleListeningPreview: () => void;
  onResetToStandby: () => void;
  onSpeakMessage?: (text: string) => void;
  onPauseSpeech?: () => void;
  onResumeSpeech?: () => void;
  onStopSpeech?: () => void;
  onSendMessage: (text: string) => void;
  onCancelGeneration: () => void;
  onRetryMessage: (messageId?: number | string) => void;
  onNewConversation: () => void;
  onSelectConversation: (conversationId: string) => void;
  onClearConversation: () => void;
  onEmergencyStop: () => void;
  onRearmRequest: () => void;
  onToggleMenu: () => void;
  onSelectSection: (section: DashboardSection) => void;
}

export function MainDashboard({
  status,
  micEnabled,
  backendConnected,
  backendHealth,
  reducedMotionOrb,
  theme,
  statusMessage,
  menuOpen,
  hasUnsavedSettings,
  activeAiInfo,
  voiceStatus,
  voiceCaptureError,
  ttsStatus,
  conversations,
  activeConversationId,
  messages,
  isGenerating,
  fallbackNotice,
  onToggleMicPower,
  onToggleListeningPreview,
  onResetToStandby,
  onSpeakMessage,
  onPauseSpeech,
  onResumeSpeech,
  onStopSpeech,
  onSendMessage,
  onCancelGeneration,
  onRetryMessage,
  onNewConversation,
  onSelectConversation,
  onClearConversation,
  onEmergencyStop,
  onRearmRequest,
  onToggleMenu,
  onSelectSection,
}: MainDashboardProps) {
  const [typingMode, setTypingMode] = useState(false);
  const [inputText, setInputText] = useState('');
  const [historyOpen, setHistoryOpen] = useState(false);
  const chatScrollRef = useRef<HTMLDivElement>(null);

  const isEmergency = status === AssistantStatus.EMERGENCY_STOPPED;
  const isListening = status === AssistantStatus.LISTENING;
  const isMicOff =
    !micEnabled || status === AssistantStatus.MIC_OFF || status === AssistantStatus.PAUSED;
  const isBackendError = !backendConnected || status === AssistantStatus.BACKEND_ERROR;
  const isMicHardDisabled = isEmergency || !backendConnected;
  const hasMessages = messages.length > 0;

  useEffect(() => {
    if (isEmergency || isBackendError) {
      setTypingMode(false);
      setHistoryOpen(false);
    }
  }, [isEmergency, isBackendError]);

  useEffect(() => {
    if (!historyOpen) return;
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Escape') setHistoryOpen(false);
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [historyOpen]);

  useEffect(() => {
    if (chatScrollRef.current) {
      chatScrollRef.current.scrollTop = chatScrollRef.current.scrollHeight;
    }
  }, [messages, isGenerating]);

  const isSpeechGenerating = ttsStatus?.tts_stage === 'generating_speech';
  const isSpeakingNow = status === AssistantStatus.SPEAKING || ttsStatus?.tts_stage === 'speaking';
  const isSpeechPaused = Boolean(ttsStatus?.is_paused && ttsStatus?.can_resume);
  const isSpeechBusy = isSpeechGenerating || isSpeakingNow || isSpeechPaused;

  const statusDisplay = (() => {
    if (!backendConnected) {
      return { label: 'Backend Disconnected', dotColor: '#ff6670' };
    }
    if (status === AssistantStatus.EMERGENCY_STOPPED) {
      return { label: 'Emergency Stop — Halted', dotColor: '#ff6670' };
    }
    if (status === AssistantStatus.BACKEND_ERROR) {
      return { label: 'Backend Error', dotColor: '#f59e0b' };
    }
    if (isSpeakingNow) {
      const prov = ttsStatus?.active_provider === 'elevenlabs' ? 'ElevenLabs' : 'Azure Speech';
      return { label: `Speaking · ${prov}`, dotColor: '#c6f432' };
    }
    if (isSpeechGenerating) {
      return { label: 'Generating Speech...', dotColor: '#60a5fa' };
    }
    if (isSpeechPaused) {
      return { label: 'Speech Paused', dotColor: '#f59e0b' };
    }
    if (!micEnabled || voiceStatus?.voice_stage === 'mic_off') {
      return { label: 'Microphone OFF · Text Ready', dotColor: '#777777' };
    }
    if (voiceCaptureError || voiceStatus?.voice_stage === 'audio_error') {
      return { label: 'Audio Error', dotColor: '#ff6670' };
    }
    if (voiceStatus?.voice_stage === 'wake_word_detected') {
      return { label: 'Wake Word Detected', dotColor: '#c6f432' };
    }
    if (status === AssistantStatus.LISTENING || voiceStatus?.voice_stage === 'listening') {
      return { label: 'Listening · Speak Now', dotColor: '#c6f432' };
    }
    if (voiceStatus?.voice_stage === 'transcribing') {
      return { label: 'Transcribing · Groq Whisper', dotColor: '#60a5fa' };
    }
    if (status === AssistantStatus.PROCESSING || voiceStatus?.voice_stage === 'processing') {
      return { label: `Processing · ${activeAiInfo.label}`, dotColor: '#60a5fa' };
    }
    if (status === AssistantStatus.PAUSED || voiceStatus?.voice_stage === 'paused') {
      return { label: 'Paused', dotColor: '#f59e0b' };
    }
    if (voiceStatus?.voice_stage === 'stopped') {
      return { label: 'Stopped', dotColor: '#777777' };
    }
    if (voiceStatus?.voice_stage === 'mic_on') {
      return { label: 'Microphone ON', dotColor: '#c6f432' };
    }
    if (status === AssistantStatus.READY) {
      return { label: 'Ready · Backend Online', dotColor: '#c6f432' };
    }
    return {
      label: voiceStatus?.capture_active ? 'Standby · Wake Word Ready' : 'Standby · Mic ON',
      dotColor: '#c6f432',
    };
  })();

  const healthSummary = (() => {
    if (!backendConnected) {
      return {
        dot: '#ff6670',
        text: 'Backend offline — reconnecting...',
      };
    }
    if (!backendHealth) {
      return {
        dot: '#f59e0b',
        text: 'Connecting to backend...',
      };
    }
    if (backendHealth.status === 'error') {
      return {
        dot: '#ff6670',
        text: backendHealth.database.available
          ? 'Credential vault error'
          : 'SQLite database error',
      };
    }
    const sttProv = backendHealth.providers?.groq;
    const sttTag = sttProv?.connected ? 'Groq STT Connected' : 'Groq STT Ready';
    const aiTag = activeAiInfo.connected
      ? `${activeAiInfo.label} (${activeAiInfo.model}) · Connected`
      : activeAiInfo.credentialsStored
        ? `${activeAiInfo.label} (${activeAiInfo.model}) · Untested`
        : `${activeAiInfo.label} · Key Required`;
    if (voiceCaptureError || voiceStatus?.voice_stage === 'audio_error') {
      return {
        dot: '#ff6670',
        text: voiceCaptureError || voiceStatus?.last_error || 'Microphone or transcription error',
      };
    }
    return {
      dot: activeAiInfo.connected ? '#34d399' : '#f59e0b',
      text: sttProv?.connected ? `${aiTag} · ${sttTag}` : aiTag,
    };
  })();

  const handleFormSubmit = (e: FormEvent) => {
    e.preventDefault();
    if (isGenerating) return;
    const trimmed = inputText.trim();
    if (!trimmed) return;
    setInputText('');
    onSendMessage(trimmed);
  };

  return (
    <main
      id="app"
      className="mx-auto flex h-dvh w-full max-w-[520px] flex-col items-center px-5 py-4 overflow-hidden"
    >
      {/* Exact Lime Pill Header */}
      <h1 className="m-0 rounded-[30px] bg-[#c6f432] px-[26px] py-[10px] text-[16px] font-semibold text-black leading-none shrink-0 select-none">
        AI Buddy
      </h1>

      {/* Status Indicator */}
      <div
        id="status"
        aria-live="polite"
        className="mt-2 flex items-center gap-2 text-[14px] text-zinc-600 dark:text-[#999] shrink-0 select-none"
      >
        <span
          aria-hidden="true"
          className="inline-block text-[10px] leading-none"
          style={{ color: statusDisplay.dotColor }}
        >
          ●
        </span>
        <span>{statusDisplay.label}</span>
      </div>

      {/* Real Backend & Active AI Provider Readout */}
      <div
        aria-live="polite"
        className="mt-1 flex max-w-full items-center gap-1.5 px-2 text-[11px] text-zinc-500 dark:text-[#777] text-center shrink-0 select-none"
      >
        <span
          aria-hidden="true"
          className="inline-block h-1.5 w-1.5 rounded-full shrink-0"
          style={{ backgroundColor: healthSummary.dot }}
        />
        <span className="truncate max-w-full">{healthSummary.text}</span>
      </div>

      {/* Active Voice Output Playback Controls (only visible during speech generation/playback/pause) */}
      {isSpeechBusy && !isEmergency && backendConnected && (
        <div
          aria-label="Voice playback controls"
          className="mt-1.5 flex items-center gap-2 text-[11px] shrink-0"
        >
          {(isSpeakingNow || isSpeechGenerating) && onPauseSpeech && (
            <button
              type="button"
              onClick={onPauseSpeech}
              className="rounded-lg border border-amber-500/40 bg-amber-500/10 px-2.5 py-0.5 font-semibold text-amber-700 dark:text-amber-300 hover:bg-amber-500/20 cursor-pointer transition-colors"
            >
              ⏸ Pause Speech
            </button>
          )}
          {isSpeechPaused && onResumeSpeech && (
            <button
              type="button"
              onClick={onResumeSpeech}
              className="rounded-lg border border-[#c6f432]/60 bg-[#c6f432]/15 px-2.5 py-0.5 font-semibold text-lime-800 dark:text-[#c6f432] hover:bg-[#c6f432]/25 cursor-pointer transition-colors"
            >
              ▶ Resume Speech
            </button>
          )}
          {onStopSpeech && (
            <button
              type="button"
              onClick={onStopSpeech}
              className="rounded-lg border border-rose-500/40 bg-rose-500/10 px-2.5 py-0.5 font-semibold text-rose-700 dark:text-rose-300 hover:bg-rose-500/20 cursor-pointer transition-colors"
            >
              ⏹ Stop Speech
            </button>
          )}
        </div>
      )}

      {/* Central Fluid Orb & Particles (compacts smoothly when conversation has messages) */}
      <div className={hasMessages ? 'h-[125px] sm:h-[140px] w-full shrink-0 flex' : 'flex-1 min-h-[150px] w-full flex'}>
        <FluidOrbCanvas
          status={!backendConnected ? AssistantStatus.BACKEND_ERROR : isSpeakingNow ? AssistantStatus.SPEAKING : status}
          reducedMotion={reducedMotionOrb}
          theme={theme}
        />
      </div>

      {/* Subtle Conversation Controls Bar (shown when chatting or history available) */}
      {(hasMessages || conversations.length > 0) && (
        <div className="mb-2 flex w-full items-center justify-between gap-2 text-[11px] shrink-0">
          <div className="flex items-center gap-1.5">
            <button
              type="button"
              disabled={!backendConnected || isGenerating}
              onClick={() => {
                setHistoryOpen(false);
                onNewConversation();
              }}
              className="rounded-lg border border-zinc-300 dark:border-[#2e2e36] bg-white/80 dark:bg-[#141418] px-2.5 py-1 font-medium text-zinc-700 dark:text-zinc-300 hover:border-[#c6f432] disabled:opacity-45 cursor-pointer transition-colors"
            >
              + New Chat
            </button>
            {conversations.length > 0 && (
              <button
                type="button"
                disabled={!backendConnected || isGenerating}
                onClick={() => setHistoryOpen((prev) => !prev)}
                aria-expanded={historyOpen}
                className="rounded-lg border border-zinc-300 dark:border-[#2e2e36] bg-white/80 dark:bg-[#141418] px-2.5 py-1 font-medium text-zinc-700 dark:text-zinc-300 hover:border-[#c6f432] disabled:opacity-45 cursor-pointer transition-colors"
              >
                {historyOpen ? 'Close History' : `History (${conversations.length})`}
              </button>
            )}
          </div>

          {hasMessages && (
            <button
              type="button"
              disabled={!backendConnected || isGenerating}
              onClick={onClearConversation}
              className="rounded-lg border border-zinc-300 dark:border-[#2e2e36] bg-white/80 dark:bg-[#141418] px-2.5 py-1 font-medium text-zinc-600 dark:text-zinc-400 hover:border-rose-400 hover:text-rose-500 disabled:opacity-45 cursor-pointer transition-colors"
            >
              Clear
            </button>
          )}
        </div>
      )}

      {/* History Drawer */}
      {historyOpen && (
        <div
          aria-label="Conversation history"
          className="mb-2 max-h-[140px] w-full overflow-y-auto rounded-2xl border border-zinc-200 dark:border-[#2d2b36] bg-white/95 dark:bg-[#121216] p-2 shrink-0"
        >
          {conversations.length === 0 ? (
            <p className="px-2 py-2 text-center text-xs text-zinc-500">No saved conversations yet.</p>
          ) : (
            <div className="space-y-1">
              {conversations.map((conv) => {
                const isSelected = conv.id === activeConversationId;
                return (
                  <button
                    key={conv.id}
                    type="button"
                    onClick={() => {
                      setHistoryOpen(false);
                      onSelectConversation(conv.id);
                    }}
                    className={`flex w-full items-center justify-between gap-2 rounded-xl px-2.5 py-1.5 text-left text-xs transition-colors cursor-pointer ${
                      isSelected
                        ? 'bg-[#c6f432]/15 text-zinc-950 dark:text-[#c6f432] font-semibold'
                        : 'text-zinc-700 dark:text-zinc-300 hover:bg-zinc-100 dark:hover:bg-zinc-800/70'
                    }`}
                  >
                    <span className="truncate">{conv.title}</span>
                    <span className="shrink-0 text-[10px] text-zinc-500 tabular-nums">
                      {conv.message_count} msg
                    </span>
                  </button>
                );
              })}
            </div>
          )}
        </div>
      )}

      {/* Conversation Thread OR Exact Phase 1 Standby Status Message */}
      {hasMessages ? (
        <div
          ref={chatScrollRef}
          aria-live="polite"
          aria-label="Conversation messages"
          className="mb-2.5 flex-1 min-h-0 w-full overflow-y-auto space-y-2.5 pr-1"
        >
          {fallbackNotice && (
            <div className="rounded-xl border border-amber-500/40 bg-amber-500/10 px-3 py-2 text-[11px] text-amber-700 dark:text-amber-300">
              {fallbackNotice}
            </div>
          )}

          {messages.map((msg) => {
            const isUser = msg.role === 'user';
            const isErr = msg.status === 'error';
            const isCancelled = msg.status === 'cancelled';
            const isStreamingMsg = msg.status === 'streaming';

            return (
              <div
                key={msg.message_uid}
                className={`flex flex-col ${isUser ? 'items-end' : 'items-start'}`}
              >
                <div
                  dir="auto"
                  className={`max-w-[88%] rounded-2xl px-3.5 py-2.5 text-[14px] leading-[1.5] whitespace-pre-wrap break-words ${
                    isUser
                      ? 'bg-[#5e4f7e] text-white'
                      : isErr
                        ? 'border border-rose-500/40 bg-rose-500/10 text-rose-800 dark:text-rose-200'
                        : 'border border-zinc-200 dark:border-[#2a2932] bg-white dark:bg-[#141418] text-zinc-800 dark:text-zinc-100'
                  }`}
                >
                  {msg.content ? (
                    <span>{msg.content}</span>
                  ) : isStreamingMsg ? (
                    <span className="text-zinc-400 italic">Thinking...</span>
                  ) : isErr ? (
                    <span>{msg.error_detail || 'Unable to generate response.'}</span>
                  ) : isCancelled ? (
                    <span className="text-zinc-400 italic">Cancelled before output arrived.</span>
                  ) : null}

                  {isStreamingMsg && msg.content && (
                    <span className="ml-1 inline-block h-3.5 w-1.5 animate-pulse bg-[#c6f432] align-middle" />
                  )}
                </div>

                {!isUser && (isErr || isCancelled) && (
                  <div className="mt-1 flex items-center gap-2 px-1">
                    {isErr && msg.content && msg.error_detail && (
                      <span className="text-[11px] text-rose-500">{msg.error_detail}</span>
                    )}
                    {isCancelled && (
                      <span className="text-[11px] text-amber-500">Generation stopped</span>
                    )}
                    <button
                      type="button"
                      disabled={isGenerating || isEmergency || !backendConnected}
                      onClick={() => onRetryMessage(msg.id)}
                      className="rounded-md border border-zinc-300 dark:border-zinc-700 px-2 py-0.5 text-[11px] font-semibold text-zinc-700 dark:text-zinc-200 hover:border-[#c6f432] disabled:opacity-40 cursor-pointer"
                    >
                      ↻ Retry
                    </button>
                  </div>
                )}

                {!isUser && msg.status === 'completed' && (msg.model || msg.content) && (
                  <div className="mt-1 flex items-center gap-2 px-1 text-[10px] text-zinc-400 dark:text-zinc-600">
                    {msg.model && (
                      <span>
                        {msg.provider === 'custom_api' ? 'Custom API' : 'Gemini'} · {msg.model}
                        {typeof msg.latency_ms === 'number' ? ` · ${(msg.latency_ms / 1000).toFixed(1)}s` : ''}
                      </span>
                    )}
                    {msg.content && onSpeakMessage && backendConnected && !isEmergency && (
                      <button
                        type="button"
                        onClick={() => onSpeakMessage(msg.content)}
                        aria-label="Speak response aloud"
                        className="rounded-md border border-zinc-300/80 dark:border-zinc-700/80 px-1.5 py-0.5 text-[10px] font-medium text-zinc-600 dark:text-zinc-300 hover:border-[#c6f432] hover:text-zinc-900 dark:hover:text-[#c6f432] cursor-pointer transition-colors"
                      >
                        🔊 Listen
                      </button>
                    )}
                  </div>
                )}
              </div>
            );
          })}
        </div>
      ) : (
        <p
          id="text"
          aria-live="polite"
          className="mb-3 max-h-[26%] min-h-[60px] w-full overflow-auto text-center text-[19px] sm:text-[21px] leading-[1.45] text-zinc-600 dark:text-[#999] whitespace-pre-wrap shrink-0"
        >
          {statusMessage}
        </p>
      )}

      {/* Primary Nav Row or Typing Form */}
      {typingMode && !isEmergency && !isBackendError ? (
        <form onSubmit={handleFormSubmit} className="flex w-full items-center gap-2 py-1.5 shrink-0">
          <button
            type="button"
            onClick={() => setTypingMode(false)}
            aria-label="Back to voice controls"
            title="Show voice controls"
            className="grid h-12 w-12 shrink-0 place-items-center rounded-full border border-zinc-300 dark:border-[#333] bg-zinc-100 dark:bg-[#171717] text-zinc-700 dark:text-zinc-300 hover:border-[#c6f432] cursor-pointer"
          >
            <svg viewBox="0 0 24 24" className="h-5 w-5 fill-none stroke-current" strokeWidth={2} strokeLinecap="round">
              <path d="M12 3a3 3 0 0 0-3 3v6a3 3 0 0 0 6 0V6a3 3 0 0 0-3-3z" />
              <path d="M19 10v2a7 7 0 0 1-14 0v-2M12 19v3" />
            </svg>
          </button>
          <input
            type="text"
            value={inputText}
            onChange={(e) => setInputText(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === 'Escape' && !inputText.trim()) {
                setTypingMode(false);
              }
            }}
            autoFocus
            disabled={isGenerating}
            placeholder={
              isGenerating
                ? 'Buddy is responding...'
                : 'Ask Buddy anything (English, اردو, Roman Urdu)...'
            }
            aria-label="Type your message"
            autoComplete="off"
            className="min-w-0 flex-1 rounded-[28px] border border-zinc-300 dark:border-[#333] bg-white dark:bg-[#171717] px-[18px] py-3 text-[15px] text-zinc-900 dark:text-white placeholder:text-zinc-400 focus:outline-2 focus:outline-zinc-900 dark:focus:outline-white disabled:opacity-60"
          />
          {isGenerating ? (
            <button
              type="button"
              onClick={onCancelGeneration}
              aria-label="Stop generating"
              title="Stop generating"
              className="grid h-12 w-12 shrink-0 place-items-center rounded-full bg-rose-600 text-white hover:bg-rose-700 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-white cursor-pointer"
            >
              <svg viewBox="0 0 24 24" className="h-5 w-5 fill-current">
                <rect x="6" y="6" width="12" height="12" rx="2" />
              </svg>
            </button>
          ) : (
            <button
              type="submit"
              disabled={!inputText.trim()}
              aria-label="Send"
              className="grid h-12 w-12 shrink-0 place-items-center rounded-full bg-[#c6f432] text-black hover:bg-[#b5e424] disabled:opacity-50 disabled:cursor-not-allowed focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-zinc-900 dark:focus-visible:outline-white cursor-pointer"
            >
              <svg viewBox="0 0 24 24" className="h-[24px] w-[24px] fill-none stroke-current" strokeWidth={2} strokeLinecap="round">
                <path d="M12 19V5M6 11l6-6 6 6" />
              </svg>
            </button>
          )}
        </form>
      ) : (
        <nav
          aria-label="Primary assistant controls"
          className="flex w-full items-center justify-between shrink-0"
        >
          {/* Keyboard Button */}
          <button
            id="kb"
            type="button"
            disabled={isEmergency || isBackendError}
            onClick={() => setTypingMode(true)}
            aria-label="Type instead"
            className={`grid h-14 w-14 place-items-center rounded-full border-0 transition-opacity focus-visible:outline-2 focus-visible:outline-offset-3 focus-visible:outline-zinc-900 dark:focus-visible:outline-white ${
              isEmergency || isBackendError
                ? 'cursor-not-allowed bg-zinc-200 dark:bg-[#1c1c1f] text-zinc-400 dark:text-[#555]'
                : 'cursor-pointer bg-[#5e4f7e] text-white hover:opacity-90'
            }`}
          >
            <svg viewBox="0 0 24 24" className="h-[26px] w-[26px] fill-none stroke-current" strokeWidth={2} strokeLinecap="round">
              <rect x="3" y="5" width="18" height="14" rx="3" />
              <path d="M7 9h0M12 9h0M17 9h0M8 15h8" />
            </svg>
          </button>

          {/* Center 108px Lime Mic Button with Animated Rings */}
          <MicButtonWithRings
            status={!backendConnected ? AssistantStatus.BACKEND_ERROR : status}
            disabled={isMicHardDisabled}
            micOff={!micEnabled}
            reducedMotion={reducedMotionOrb}
            onClick={onToggleListeningPreview}
          />

          {/* Right Stop / Reset Button */}
          <button
            id="x"
            type="button"
            disabled={!backendConnected}
            onClick={isEmergency ? onRearmRequest : onResetToStandby}
            aria-label={
              isEmergency
                ? 'Rearm assistant'
                : isGenerating
                  ? 'Stop generating'
                  : 'Return to Standby'
            }
            title={
              isEmergency
                ? 'Rearm assistant'
                : isGenerating
                  ? 'Stop generating'
                  : 'Return to Standby'
            }
            className={`grid h-14 w-14 place-items-center rounded-full border-0 focus-visible:outline-2 focus-visible:outline-offset-3 focus-visible:outline-zinc-900 dark:focus-visible:outline-white transition-colors ${
              !backendConnected
                ? 'cursor-not-allowed bg-zinc-200 dark:bg-[#141416] text-zinc-400 dark:text-[#555]'
                : isGenerating
                  ? 'cursor-pointer bg-rose-600 text-white hover:bg-rose-700'
                  : 'cursor-pointer bg-zinc-200 dark:bg-[#171717] text-zinc-700 dark:text-[#bbb] hover:bg-zinc-300 dark:hover:bg-[#232327]'
            }`}
          >
            <svg viewBox="0 0 24 24" className="h-[26px] w-[26px] fill-none stroke-current" strokeWidth={2} strokeLinecap="round">
              <path d="M7 7l10 10M17 7L7 17" />
            </svg>
          </button>
        </nav>
      )}

      {/* Control Bar: Mic ON/OFF, Emergency Stop / Rearm, More */}
      <div
        id="controlbar"
        aria-label="Buddy controls"
        className="mt-2 flex w-full flex-wrap items-center justify-center gap-2.5 shrink-0"
      >
        <button
          id="micToggle"
          type="button"
          disabled={isEmergency || isBackendError}
          aria-pressed={micEnabled}
          onClick={onToggleMicPower}
          className={`inline-flex min-h-[42px] items-center justify-center gap-2 rounded-[24px] border px-[15px] py-2.5 text-[13px] font-semibold transition-colors focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-zinc-900 dark:focus-visible:outline-white whitespace-nowrap shrink-0 ${
            isEmergency || isBackendError
              ? 'cursor-not-allowed border-zinc-300 dark:border-[#2a2a2e] bg-zinc-200 dark:bg-[#141416] text-zinc-400 dark:text-[#555]'
              : micEnabled
                ? 'cursor-pointer border-[#c6f432] bg-zinc-100 dark:bg-[#171717] text-lime-700 dark:text-[#c6f432]'
                : 'cursor-pointer border-zinc-300 dark:border-[#303030] bg-zinc-200 dark:bg-[#171717] text-zinc-600 dark:text-[#999]'
          }`}
        >
          <span>{micEnabled ? '🎙 Mic ON' : '🔇 Mic OFF'}</span>
        </button>

        {isEmergency ? (
          <button
            id="emergencyRearm"
            type="button"
            disabled={!backendConnected}
            onClick={onRearmRequest}
            className="inline-flex min-h-[42px] cursor-pointer disabled:opacity-50 disabled:cursor-not-allowed items-center justify-center gap-2 rounded-[24px] border border-[#ff777d] bg-rose-600 px-[15px] py-2.5 text-[13px] font-semibold text-white hover:bg-rose-700 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-zinc-900 dark:focus-visible:outline-white whitespace-nowrap shrink-0 transition-colors"
          >
            <span>↻ Rearm</span>
          </button>
        ) : (
          <button
            id="emergency"
            type="button"
            onClick={onEmergencyStop}
            className="inline-flex min-h-[42px] cursor-pointer items-center justify-center gap-2 rounded-[24px] border border-rose-400/60 dark:border-[#77343a] bg-rose-500/15 dark:bg-[#351316] px-[15px] py-2.5 text-[13px] font-semibold text-rose-700 dark:text-[#ff777d] hover:bg-rose-500/25 dark:hover:bg-[#49191e] focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-zinc-900 dark:focus-visible:outline-white whitespace-nowrap shrink-0 transition-colors"
          >
            <span>⛔ Emergency Stop</span>
          </button>
        )}

        <button
          id="more"
          type="button"
          onClick={onToggleMenu}
          aria-expanded={menuOpen}
          aria-controls="toolsPanel"
          className="inline-flex min-h-[42px] cursor-pointer items-center justify-center gap-2 rounded-[24px] border border-purple-300 dark:border-[#303030] bg-purple-100 dark:bg-[#252033] px-[15px] py-2.5 text-[13px] font-semibold text-purple-900 dark:text-[#e1d3ff] hover:opacity-90 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-zinc-900 dark:focus-visible:outline-white whitespace-nowrap shrink-0 transition-colors"
        >
          <span>{menuOpen ? '✕ Close' : '☷ More'}</span>
        </button>
      </div>

      {/* Hidden Expandable Menu (#toolsPanel) — Smooth Open/Close, No Wakeup Text */}
      <div
        id="toolsPanel"
        aria-label="Additional controls"
        aria-hidden={!menuOpen}
        className={`w-full overflow-hidden transition-all duration-200 ease-out shrink-0 ${
          menuOpen ? 'mt-3 max-h-48 opacity-100' : 'mt-0 max-h-0 opacity-0 pointer-events-none'
        }`}
      >
        <div className="flex w-full flex-wrap justify-center gap-[9px] rounded-[20px] border border-zinc-300 dark:border-[#34303f] bg-white/95 dark:bg-[rgba(24,22,31,0.96)] p-[14px]">
          <button
            id="screenAnalyze"
            type="button"
            tabIndex={menuOpen ? 0 : -1}
            onClick={() => onSelectSection(DashboardSection.SCREEN_ANALYZE)}
            className="inline-flex min-h-[42px] flex-1 basis-[125px] cursor-pointer items-center justify-center gap-2 rounded-[24px] border border-zinc-300 dark:border-[#303030] bg-zinc-100 dark:bg-[#171717] px-[15px] py-2.5 text-[13px] font-semibold text-zinc-900 dark:text-[#ddd] hover:border-[#c6f432] dark:hover:text-[#c6f432] focus-visible:outline-2 focus-visible:outline-zinc-900 dark:focus-visible:outline-white whitespace-nowrap transition-colors"
          >
            <span>▣ Screen Analyze</span>
          </button>

          <button
            id="activityLogs"
            type="button"
            tabIndex={menuOpen ? 0 : -1}
            onClick={() => onSelectSection(DashboardSection.ACTIVITY_LOGS)}
            className="inline-flex min-h-[42px] flex-1 basis-[125px] cursor-pointer items-center justify-center gap-2 rounded-[24px] border border-zinc-300 dark:border-[#303030] bg-zinc-100 dark:bg-[#171717] px-[15px] py-2.5 text-[13px] font-semibold text-zinc-900 dark:text-[#ddd] hover:border-[#c6f432] dark:hover:text-[#c6f432] focus-visible:outline-2 focus-visible:outline-zinc-900 dark:focus-visible:outline-white whitespace-nowrap transition-colors"
          >
            <span>≡ Activity / Logs</span>
          </button>

          <button
            id="settingsBtn"
            type="button"
            tabIndex={menuOpen ? 0 : -1}
            onClick={() => onSelectSection(DashboardSection.SETTINGS)}
            className="inline-flex min-h-[42px] flex-1 basis-[125px] cursor-pointer items-center justify-center gap-2 rounded-[24px] border border-zinc-300 dark:border-[#303030] bg-zinc-100 dark:bg-[#171717] px-[15px] py-2.5 text-[13px] font-semibold text-zinc-900 dark:text-[#ddd] hover:border-[#c6f432] dark:hover:text-[#c6f432] focus-visible:outline-2 focus-visible:outline-zinc-900 dark:focus-visible:outline-white whitespace-nowrap transition-colors"
          >
            <span>⚙ Settings{hasUnsavedSettings ? ' •' : ''}</span>
          </button>
        </div>
      </div>

      {/* Subtle status cue when Mic is OFF or Listening */}
      <span className="sr-only">
        {isListening ? 'Listening state active' : isMicOff ? 'Microphone disabled' : ''}
      </span>
    </main>
  );
}
