import { useState } from 'react';
import {
  Monitor,
  AppWindow,
  ScanSearch,
  AlertCircle,
  RotateCcw,
  Settings,
  ArrowLeft,
  Info,
} from 'lucide-react';
import { CaptureScope, ScreenAnalysisStatus } from '../types/buddy';

interface ScreenAnalyzeViewProps {
  scope: CaptureScope;
  selectedWindowLabel: string;
  analysisStatus: ScreenAnalysisStatus;
  errorMessage: string | null;
  backendConnected: boolean;
  isEmergency: boolean;
  onChangeScope: (scope: CaptureScope) => void;
  onChangeWindowLabel: (label: string) => void;
  onAnalyzeRequest: () => void;
  onResetState: () => void;
  onBackToDashboard: () => void;
  onOpenSettings: () => void;
}

export function ScreenAnalyzeView({
  scope,
  selectedWindowLabel,
  analysisStatus,
  errorMessage,
  backendConnected,
  isEmergency,
  onChangeScope,
  onChangeWindowLabel,
  onAnalyzeRequest,
  onResetState,
  onBackToDashboard,
  onOpenSettings,
}: ScreenAnalyzeViewProps) {
  const [validationError, setValidationError] = useState<string | null>(null);
  const analyzeBlocked = !backendConnected || isEmergency;

  const handleAnalyzeClick = () => {
    if (scope === CaptureScope.SELECTED_WINDOW && !selectedWindowLabel.trim()) {
      setValidationError('Please enter a target window title or application name before analyzing.');
      return;
    }
    setValidationError(null);
    onAnalyzeRequest();
  };

  const isErrorState = analysisStatus === ScreenAnalysisStatus.ERROR_PENDING;

  return (
    <div className="mx-auto w-full max-w-[1100px] px-4 py-6 sm:px-6 lg:py-8 animate-panel-enter">
      <div className="rounded-[24px] border border-zinc-200 dark:border-[#34303f] bg-white dark:bg-[#111115] p-6 sm:p-8">
        {/* Header */}
        <div className="flex flex-col gap-4 border-b border-zinc-200/80 dark:border-[#2a2832] pb-6 sm:flex-row sm:items-start sm:justify-between">
          <div>
            <div className="flex items-center gap-3">
              <h1 className="text-2xl font-semibold tracking-tight text-zinc-900 dark:text-zinc-50">
                Screen Analyze
              </h1>
            </div>
            <p className="mt-1.5 max-w-2xl text-sm leading-relaxed text-zinc-600 dark:text-zinc-400">
              Prepare a screen capture target for inspection by a vision-capable AI model. Actual
              desktop screen capture and AI vision analysis will be connected in a future phase.
            </p>
          </div>

          <div className="flex items-center gap-3 shrink-0">
            <div
              aria-live="polite"
              className={`inline-flex items-center gap-2 rounded-xl border px-3.5 py-2 text-xs font-semibold whitespace-nowrap ${
                isErrorState
                  ? 'border-amber-500/40 bg-amber-500/10 text-amber-700 dark:text-amber-300'
                  : 'border-zinc-200 dark:border-zinc-700 bg-zinc-100 dark:bg-zinc-900 text-zinc-700 dark:text-zinc-300'
              }`}
            >
              {isErrorState ? (
                <AlertCircle className="h-3.5 w-3.5 shrink-0" />
              ) : (
                <Info className="h-3.5 w-3.5 shrink-0" />
              )}
              <span>
                {isErrorState ? 'Integration Pending / Unavailable' : 'Idle · Ready to Configure'}
              </span>
            </div>

            <button
              type="button"
              onClick={onBackToDashboard}
              className="inline-flex items-center gap-1.5 rounded-xl border border-zinc-200 dark:border-zinc-800 px-3.5 py-2 text-xs font-medium text-zinc-700 dark:text-zinc-300 hover:bg-zinc-100 dark:hover:bg-zinc-800 transition-colors whitespace-nowrap shrink-0 cursor-pointer"
            >
              <ArrowLeft className="h-3.5 w-3.5" />
              Back to Dashboard
            </button>
          </div>
        </div>

        {/* Controls & Capture Target Selection */}
        <div className="mt-6 grid gap-6 lg:grid-cols-[360px_1fr] items-start">
          {/* Capture Source Configuration */}
          <div className="rounded-xl border border-zinc-200 dark:border-zinc-800 bg-zinc-50/70 dark:bg-[#16161b] p-5">
            <h2 className="text-sm font-semibold text-zinc-900 dark:text-zinc-100">
              Capture Target
            </h2>
            <p className="mt-1 text-xs text-zinc-500 dark:text-zinc-400">
              Select whether Buddy should inspect the full display or a specific application window.
            </p>

            <div className="mt-4 grid grid-cols-2 gap-2 rounded-xl bg-zinc-200/70 dark:bg-zinc-900 p-1">
              <button
                type="button"
                onClick={() => {
                  setValidationError(null);
                  onChangeScope(CaptureScope.FULL_SCREEN);
                }}
                aria-pressed={scope === CaptureScope.FULL_SCREEN}
                className={`flex items-center justify-center gap-2 rounded-lg px-3 py-2 text-xs font-semibold transition-colors whitespace-nowrap cursor-pointer ${
                  scope === CaptureScope.FULL_SCREEN
                    ? 'bg-white dark:bg-[#22222a] text-zinc-950 dark:text-[#c6f432] shadow-xs'
                    : 'text-zinc-600 dark:text-zinc-400 hover:text-zinc-900 dark:hover:text-zinc-200'
                }`}
              >
                <Monitor className="h-3.5 w-3.5 shrink-0" />
                Full Screen
              </button>
              <button
                type="button"
                onClick={() => {
                  setValidationError(null);
                  onChangeScope(CaptureScope.SELECTED_WINDOW);
                }}
                aria-pressed={scope === CaptureScope.SELECTED_WINDOW}
                className={`flex items-center justify-center gap-2 rounded-lg px-3 py-2 text-xs font-semibold transition-colors whitespace-nowrap cursor-pointer ${
                  scope === CaptureScope.SELECTED_WINDOW
                    ? 'bg-white dark:bg-[#22222a] text-zinc-950 dark:text-[#c6f432] shadow-xs'
                    : 'text-zinc-600 dark:text-zinc-400 hover:text-zinc-900 dark:hover:text-zinc-200'
                }`}
              >
                <AppWindow className="h-3.5 w-3.5 shrink-0" />
                Selected Window
              </button>
            </div>

            {scope === CaptureScope.SELECTED_WINDOW && (
              <div className="mt-4">
                <label
                  htmlFor="target-window-input"
                  className="block text-xs font-medium text-zinc-700 dark:text-zinc-300"
                >
                  Target Window / Application Name
                </label>
                <input
                  id="target-window-input"
                  type="text"
                  value={selectedWindowLabel}
                  aria-invalid={Boolean(validationError)}
                  aria-describedby={validationError ? 'target-window-error' : undefined}
                  onChange={(e) => {
                    setValidationError(null);
                    onChangeWindowLabel(e.target.value);
                  }}
                  onKeyDown={(e) => {
                    if (e.key === 'Enter' && !analyzeBlocked) {
                      e.preventDefault();
                      handleAnalyzeClick();
                    }
                  }}
                  placeholder="e.g., Visual Studio Code, Browser"
                  className={`mt-1.5 w-full rounded-xl border bg-white dark:bg-[#0e0e12] px-3.5 py-2.5 text-sm text-zinc-900 dark:text-zinc-100 placeholder:text-zinc-400 focus:outline-none ${
                    validationError
                      ? 'border-rose-500 focus:border-rose-500'
                      : 'border-zinc-300 dark:border-zinc-700 focus:border-[#c6f432]'
                  }`}
                />
                {validationError && (
                  <p
                    id="target-window-error"
                    role="alert"
                    className="mt-1.5 text-xs font-medium text-rose-600 dark:text-rose-400"
                  >
                    {validationError}
                  </p>
                )}
              </div>
            )}

            <div className="mt-5 flex flex-col gap-2.5">
              {analyzeBlocked && (
                <p className="rounded-xl border border-rose-500/30 bg-rose-500/10 px-3 py-2 text-xs text-rose-700 dark:text-rose-300">
                  {isEmergency
                    ? 'Emergency Stop is active. Rearm Buddy AI on the Main Dashboard before running checks.'
                    : 'Backend is currently offline. Reconnecting to Python backend...'}
                </p>
              )}
              <button
                type="button"
                disabled={analyzeBlocked}
                onClick={handleAnalyzeClick}
                className="inline-flex w-full items-center justify-center gap-2 rounded-xl bg-[#c6f432] px-4 py-2.5 text-sm font-semibold text-black hover:bg-[#b5e424] disabled:opacity-50 disabled:cursor-not-allowed focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[#c6f432] transition-colors cursor-pointer"
              >
                <ScanSearch className="h-4 w-4 shrink-0" />
                Analyze Screen
              </button>

              {isErrorState && (
                <button
                  type="button"
                  onClick={() => {
                    setValidationError(null);
                    onResetState();
                  }}
                  className="inline-flex w-full items-center justify-center gap-2 rounded-xl border border-zinc-300 dark:border-zinc-700 px-4 py-2 text-xs font-medium text-zinc-700 dark:text-zinc-300 hover:bg-zinc-100 dark:hover:bg-zinc-800 transition-colors cursor-pointer"
                >
                  <RotateCcw className="h-3.5 w-3.5" />
                  Clear Status & Return to Empty State
                </button>
              )}
            </div>
          </div>

          {/* Results Display Area */}
          <div className="flex min-h-[340px] flex-col justify-center rounded-xl border border-zinc-200 dark:border-zinc-800 bg-zinc-50/40 dark:bg-[#0d0d11] p-6 sm:p-8">
            {!isErrorState ? (
              <div className="mx-auto max-w-md text-center">
                <div className="mx-auto flex h-12 w-12 items-center justify-center rounded-2xl border border-zinc-200 dark:border-zinc-800 bg-white dark:bg-[#16161c] text-zinc-500 dark:text-zinc-400">
                  {scope === CaptureScope.FULL_SCREEN ? (
                    <Monitor className="h-6 w-6" />
                  ) : (
                    <AppWindow className="h-6 w-6" />
                  )}
                </div>
                <h2 className="mt-4 text-base font-semibold text-zinc-900 dark:text-zinc-100">
                  No screen analysis performed yet
                </h2>
                <p className="mt-2 text-sm leading-relaxed text-zinc-600 dark:text-zinc-400">
                  Selected target:{' '}
                  <span className="font-medium text-zinc-800 dark:text-zinc-200">
                    {scope === CaptureScope.FULL_SCREEN
                      ? 'Full Screen'
                      : selectedWindowLabel.trim() || 'Selected Window (not specified)'}
                  </span>
                  . Click <span className="font-medium">Analyze Screen</span> to verify integration
                  readiness. Vision results will appear here in a future phase.
                </p>
              </div>
            ) : (
              <div className="mx-auto max-w-lg rounded-2xl border border-rose-500/30 bg-rose-500/5 p-6">
                <div className="flex items-start gap-3.5">
                  <div className="flex h-10 w-10 shrink-0 items-center justify-center rounded-xl bg-rose-500/15 text-rose-600 dark:text-rose-400">
                    <AlertCircle className="h-5 w-5" />
                  </div>
                  <div>
                    <h2 className="text-base font-semibold text-rose-700 dark:text-rose-300">
                      Screen Analysis Integration Pending
                    </h2>
                    <p className="mt-1.5 text-sm leading-relaxed text-zinc-700 dark:text-zinc-300">
                      {errorMessage ||
                        'Actual screen capture and vision-capable AI model integration are pending a future development phase. No screen data was captured or analyzed.'}
                    </p>
                    <div className="mt-4 flex flex-wrap items-center gap-3">
                      <button
                        type="button"
                        onClick={onOpenSettings}
                        className="inline-flex items-center gap-1.5 rounded-xl border border-zinc-300 dark:border-zinc-700 bg-white dark:bg-[#16161c] px-3.5 py-2 text-xs font-semibold text-zinc-800 dark:text-zinc-200 hover:bg-zinc-100 dark:hover:bg-zinc-800 transition-colors cursor-pointer"
                      >
                        <Settings className="h-3.5 w-3.5" />
                        Review AI Brain Settings
                      </button>
                      <button
                        type="button"
                        onClick={onResetState}
                        className="inline-flex items-center gap-1.5 rounded-xl px-3 py-2 text-xs font-medium text-zinc-600 dark:text-zinc-400 hover:text-zinc-900 dark:hover:text-zinc-100 transition-colors cursor-pointer"
                      >
                        Reset View
                      </button>
                    </div>
                  </div>
                </div>
              </div>
            )}
          </div>
        </div>
      </div>
    </div>
  );
}
