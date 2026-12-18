import { useEffect, useState } from 'react';
import {
  AlertCircle,
  CheckCircle2,
  Mic,
  MicOff,
  ShieldAlert,
  ShieldCheck,
  X,
} from 'lucide-react';
import type { VoiceDeviceInfo } from '../types/buddy';

export type MicPermissionDialogMode = 'prompt' | 'granted' | 'denied' | 'error';

export interface MicPermissionSelection {
  micEnabled: boolean;
  wakeWordEnabled: boolean;
  standbyListeningEnabled: boolean;
  noiseSuppression: boolean;
  autoGainControl: boolean;
  selectedDeviceId: string;
}

interface MicPermissionDialogProps {
  open: boolean;
  mode: MicPermissionDialogMode;
  initialSelection: MicPermissionSelection;
  devices?: VoiceDeviceInfo[];
  isPortAudio?: boolean;
  actionKind: 'start_listening' | 'mic_power_on' | 'resume_voice';
  errorMessage?: string | null;
  requesting: boolean;
  onApply: (selection: MicPermissionSelection) => void;
  onCancel: () => void;
}

function PermissionSwitch({
  id,
  label,
  description,
  checked,
  disabled = false,
  onChange,
}: {
  id: string;
  label: string;
  description: string;
  checked: boolean;
  disabled?: boolean;
  onChange: (next: boolean) => void;
}) {
  return (
    <div
      className={`flex items-center justify-between gap-3 py-2.5 ${
        disabled ? 'opacity-50' : ''
      }`}
    >
      <div className="min-w-0">
        <label
          htmlFor={id}
          className={`block text-xs font-semibold text-zinc-900 dark:text-zinc-100 ${
            disabled ? 'cursor-not-allowed' : 'cursor-pointer'
          }`}
        >
          {label}
        </label>
        <p className="mt-0.5 text-[11px] leading-snug text-zinc-500 dark:text-zinc-400">
          {description}
        </p>
      </div>
      <button
        id={id}
        type="button"
        role="switch"
        disabled={disabled}
        aria-checked={checked}
        onClick={() => onChange(!checked)}
        className={`relative inline-flex h-5 w-9 shrink-0 items-center rounded-full border transition-colors focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[#c6f432] ${
          disabled ? 'cursor-not-allowed' : 'cursor-pointer'
        } ${
          checked
            ? 'border-[#c6f432] bg-[#c6f432]'
            : 'border-zinc-300 dark:border-zinc-700 bg-zinc-200 dark:bg-zinc-800'
        }`}
      >
        <span
          className={`inline-block h-3.5 w-3.5 rounded-full transition-transform ${
            checked ? 'translate-x-4.5 bg-black' : 'translate-x-0.5 bg-white dark:bg-zinc-400'
          }`}
        />
      </button>
    </div>
  );
}

export function MicPermissionDialog({
  open,
  mode,
  initialSelection,
  devices = [],
  isPortAudio = false,
  actionKind,
  errorMessage,
  requesting,
  onApply,
  onCancel,
}: MicPermissionDialogProps) {
  const [selection, setSelection] = useState<MicPermissionSelection>(initialSelection);

  useEffect(() => {
    if (open) {
      setSelection(initialSelection);
    }
  }, [open, initialSelection]);

  useEffect(() => {
    if (!open) return;
    const handleKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Escape' && !requesting) {
        onCancel();
      }
    };
    window.addEventListener('keydown', handleKeyDown);
    return () => window.removeEventListener('keydown', handleKeyDown);
  }, [open, requesting, onCancel]);

  if (!open) return null;

  const isDenied = mode === 'denied';
  const isError = mode === 'error';
  const isGranted = mode === 'granted' || isPortAudio;

  const badgeLabel = isPortAudio
    ? 'Desktop Mic Ready'
    : isGranted
      ? 'Browser Permission Granted'
      : isDenied
        ? 'Blocked in Browser'
        : isError
          ? 'Device Unavailable'
          : 'Permission Not Enabled Yet';

  const badgeStyle = isGranted
    ? 'border-emerald-500/30 bg-emerald-500/10 text-emerald-700 dark:text-emerald-300'
    : isDenied
      ? 'border-amber-500/40 bg-amber-500/10 text-amber-700 dark:text-amber-300'
      : isError
        ? 'border-rose-500/30 bg-rose-500/10 text-rose-700 dark:text-rose-300'
        : 'border-zinc-300 dark:border-zinc-700 bg-zinc-100 dark:bg-zinc-900 text-zinc-700 dark:text-zinc-300';

  const primaryLabel = requesting
    ? 'Applying...'
    : !selection.micEnabled
      ? 'Disable Microphone'
      : isDenied || isError
        ? 'Enable & Retry Permission'
        : actionKind === 'mic_power_on'
          ? 'Enable Microphone'
          : actionKind === 'resume_voice'
            ? 'Enable & Resume Voice'
            : 'Enable & Start Listening';

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/65 backdrop-blur-xs p-4"
      role="dialog"
      aria-modal="true"
      aria-labelledby="mic-permission-dialog-title"
      aria-describedby="mic-permission-dialog-description"
      onClick={() => {
        if (!requesting) onCancel();
      }}
    >
      <div
        className="w-full max-w-md max-h-[90dvh] overflow-y-auto rounded-2xl border border-zinc-200 dark:border-zinc-800 bg-white dark:bg-[#141418] p-5 sm:p-6 shadow-2xl animate-panel-enter"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="flex items-start justify-between gap-3">
          <div className="flex items-center gap-3">
            <div
              className={`flex h-10 w-10 shrink-0 items-center justify-center rounded-xl border ${
                !selection.micEnabled
                  ? 'border-zinc-300 dark:border-zinc-700 bg-zinc-100 dark:bg-zinc-900 text-zinc-600 dark:text-zinc-400'
                  : isError
                    ? 'border-rose-500/30 bg-rose-500/10 text-rose-600 dark:text-rose-400'
                    : isDenied
                      ? 'border-amber-500/40 bg-amber-500/10 text-amber-600 dark:text-amber-400'
                      : 'border-[#c6f432]/40 bg-[#c6f432]/15 text-zinc-900 dark:text-[#c6f432]'
              }`}
            >
              {!selection.micEnabled ? (
                <MicOff className="h-5 w-5" />
              ) : isError ? (
                <AlertCircle className="h-5 w-5" />
              ) : isDenied ? (
                <ShieldAlert className="h-5 w-5" />
              ) : (
                <Mic className="h-5 w-5" />
              )}
            </div>
            <div>
              <h2
                id="mic-permission-dialog-title"
                className="text-base sm:text-lg font-semibold text-zinc-900 dark:text-zinc-100"
              >
                Microphone & Voice Permissions
              </h2>
              <span
                className={`mt-1 inline-flex items-center gap-1.5 rounded-lg border px-2 py-0.5 text-[11px] font-medium ${badgeStyle}`}
              >
                {isGranted ? (
                  <ShieldCheck className="h-3 w-3 shrink-0" />
                ) : (
                  <CheckCircle2 className="h-3 w-3 shrink-0" />
                )}
                {badgeLabel}
              </span>
            </div>
          </div>

          <button
            type="button"
            disabled={requesting}
            onClick={onCancel}
            aria-label="Close microphone permissions popup"
            className="rounded-lg p-1.5 text-zinc-500 hover:bg-zinc-100 hover:text-zinc-900 dark:text-zinc-400 dark:hover:bg-zinc-800 dark:hover:text-zinc-100 disabled:opacity-50 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[#c6f432] transition-colors cursor-pointer"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        <p
          id="mic-permission-dialog-description"
          className="mt-3 text-xs sm:text-sm leading-relaxed text-zinc-600 dark:text-zinc-400"
        >
          Enable or disable microphone access, wake-word detection, and audio capture controls
          before Buddy AI starts listening.
        </p>

        {/* Enable / Disable Controls */}
        <div className="mt-4 rounded-xl border border-zinc-200 dark:border-zinc-800 bg-zinc-50/70 dark:bg-[#0e0e12] px-3.5 py-1 divide-y divide-zinc-200/80 dark:divide-zinc-800/80">
          <PermissionSwitch
            id="perm-mic-enabled"
            label="Enable Microphone Access"
            description="Allow Buddy AI to capture speech via your microphone (prompts browser when first enabled)."
            checked={selection.micEnabled}
            onChange={(next) => setSelection((prev) => ({ ...prev, micEnabled: next }))}
          />
          <PermissionSwitch
            id="perm-wake-word"
            label='Wake Word Detection ("Hey Buddy" / "Hello Buddy")'
            description="Listen locally offline for wake phrases when Microphone is ON."
            checked={selection.wakeWordEnabled}
            disabled={!selection.micEnabled}
            onChange={(next) => setSelection((prev) => ({ ...prev, wakeWordEnabled: next }))}
          />
          <PermissionSwitch
            id="perm-standby-listening"
            label="Continuous Standby Listening"
            description="Keep voice standby active automatically without tapping Mic each time."
            checked={selection.standbyListeningEnabled}
            disabled={!selection.micEnabled}
            onChange={(next) =>
              setSelection((prev) => ({ ...prev, standbyListeningEnabled: next }))
            }
          />
          <PermissionSwitch
            id="perm-noise-suppression"
            label="Noise Suppression"
            description="Reduce background room noise during microphone capture."
            checked={selection.noiseSuppression}
            disabled={!selection.micEnabled}
            onChange={(next) => setSelection((prev) => ({ ...prev, noiseSuppression: next }))}
          />
          <PermissionSwitch
            id="perm-auto-gain"
            label="Automatic Gain Control"
            description="Automatically balance soft or loud microphone input."
            checked={selection.autoGainControl}
            disabled={!selection.micEnabled}
            onChange={(next) => setSelection((prev) => ({ ...prev, autoGainControl: next }))}
          />
        </div>

        {devices.length > 0 && selection.micEnabled && (
          <div className="mt-3.5">
            <label
              htmlFor="perm-mic-device"
              className="block text-xs font-semibold text-zinc-700 dark:text-zinc-300"
            >
              Microphone Device
            </label>
            <select
              id="perm-mic-device"
              value={selection.selectedDeviceId}
              onChange={(e) =>
                setSelection((prev) => ({ ...prev, selectedDeviceId: e.target.value }))
              }
              className="mt-1.5 w-full rounded-xl border border-zinc-300 dark:border-zinc-700 bg-white dark:bg-[#0d0d11] px-3 py-2 text-xs sm:text-sm text-zinc-900 dark:text-zinc-100 focus:border-[#c6f432] focus:outline-none cursor-pointer"
            >
              {devices.map((dev) => (
                <option key={dev.id} value={dev.id}>
                  {dev.name} ({dev.transport === 'browser' ? 'Browser' : `${dev.sample_rate} Hz`})
                </option>
              ))}
            </select>
          </div>
        )}

        {(isDenied || isError) && selection.micEnabled && (
          <div className="mt-3.5 space-y-1 rounded-xl border border-amber-500/35 bg-amber-500/10 p-3 text-xs leading-relaxed text-amber-800 dark:text-amber-200">
            <div className="font-semibold">
              {isDenied ? 'Browser Microphone Permission Blocked' : 'Microphone Error'}
            </div>
            {isDenied ? (
              <p>
                Click the lock/site-settings icon in your browser address bar, set Microphone to{' '}
                <strong>Allow</strong>, then click <strong>{primaryLabel}</strong> below.
              </p>
            ) : (
              <p>{errorMessage || 'Check that a microphone is connected and not in use.'}</p>
            )}
            {isDenied && errorMessage && (
              <p className="text-[11px] opacity-85">{errorMessage}</p>
            )}
          </div>
        )}

        <div className="mt-5 flex flex-wrap items-center justify-end gap-2.5">
          <button
            type="button"
            disabled={requesting}
            onClick={onCancel}
            className="rounded-xl border border-zinc-200 dark:border-zinc-700 bg-transparent px-4 py-2 text-xs sm:text-sm font-medium text-zinc-700 dark:text-zinc-300 hover:bg-zinc-100 dark:hover:bg-zinc-800 disabled:opacity-50 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-zinc-400 transition-colors whitespace-nowrap shrink-0 cursor-pointer"
          >
            Cancel
          </button>
          <button
            type="button"
            disabled={requesting}
            onClick={() => onApply(selection)}
            className={`inline-flex items-center gap-2 rounded-xl px-4 py-2 text-xs sm:text-sm font-semibold disabled:opacity-60 focus-visible:outline-2 focus-visible:outline-offset-2 transition-colors whitespace-nowrap shrink-0 cursor-pointer ${
              selection.micEnabled
                ? 'bg-[#c6f432] text-black hover:bg-[#b5e424] focus-visible:outline-[#c6f432]'
                : 'bg-zinc-800 text-white hover:bg-zinc-700 dark:bg-zinc-700 dark:hover:bg-zinc-600 focus-visible:outline-zinc-400'
            }`}
          >
            {selection.micEnabled ? <Mic className="h-4 w-4" /> : <MicOff className="h-4 w-4" />}
            {primaryLabel}
          </button>
        </div>
      </div>
    </div>
  );
}
