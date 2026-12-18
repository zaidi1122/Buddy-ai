import type { VoiceStatusSnapshot } from '../types/buddy';

const TARGET_SAMPLE_RATE = 16000;
const FRAME_SAMPLES = 320; // 20 ms at 16 kHz

export type BrowserMicPermissionState = 'granted' | 'prompt' | 'denied' | 'unavailable';

const MIC_PERMISSION_STORAGE_KEY = 'buddy_mic_permission_granted';
const MIC_PERMISSIONS_CONFIGURED_KEY = 'buddy_mic_permissions_configured';

export function hasConfiguredMicPermissions(): boolean {
  if (typeof window === 'undefined') return false;
  return window.localStorage.getItem(MIC_PERMISSIONS_CONFIGURED_KEY) === '1';
}

export function markMicPermissionsConfigured(): void {
  if (typeof window === 'undefined') return;
  window.localStorage.setItem(MIC_PERMISSIONS_CONFIGURED_KEY, '1');
}

export async function checkBrowserMicPermission(): Promise<BrowserMicPermissionState> {
  if (typeof navigator === 'undefined' || !navigator.mediaDevices?.getUserMedia) {
    return 'unavailable';
  }
  if (navigator.permissions?.query) {
    try {
      const status = await navigator.permissions.query({
        name: 'microphone' as PermissionName,
      });
      if (status.state === 'granted' || status.state === 'prompt' || status.state === 'denied') {
        if (status.state === 'denied' && typeof window !== 'undefined') {
          window.localStorage.removeItem(MIC_PERMISSION_STORAGE_KEY);
        }
        return status.state;
      }
    } catch {
      // Some browsers (e.g., Safari) throw on querying 'microphone'
    }
  }
  if (
    typeof window !== 'undefined' &&
    window.localStorage.getItem(MIC_PERMISSION_STORAGE_KEY) === '1'
  ) {
    return 'granted';
  }
  return 'prompt';
}

export interface VoiceAudioCaptureOptions {
  noiseSuppression: boolean;
  autoGainControl: boolean;
  conversationId: string | null;
  onVoiceState?: (snapshot: VoiceStatusSnapshot) => void;
  onCaptureActiveChange?: (active: boolean) => void;
  onError?: (code: string, message: string) => void;
}

/**
 * Captures real microphone audio via Web Audio API, resamples linearly to 16 kHz
 * mono 16-bit little-endian PCM, and streams 20 ms frames over /ws/voice.
 * Safely releases all browser MediaStream tracks and AudioContext resources on stop.
 */
export class VoiceAudioCaptureController {
  private options: VoiceAudioCaptureOptions;
  private ws: WebSocket | null = null;
  private mediaStream: MediaStream | null = null;
  private audioCtx: AudioContext | null = null;
  private sourceNode: MediaStreamAudioSourceNode | null = null;
  private processorNode: ScriptProcessorNode | null = null;
  private muteGain: GainNode | null = null;
  private sampleBuffer: number[] = [];
  private running = false;
  private starting = false;

  constructor(options: VoiceAudioCaptureOptions) {
    this.options = options;
  }

  public isActive(): boolean {
    return this.running || this.starting;
  }

  public updateOptions(partial: Partial<VoiceAudioCaptureOptions>): void {
    this.options = { ...this.options, ...partial };
  }

  public setConversationId(conversationId: string | null): void {
    this.options.conversationId = conversationId;
    if (conversationId && this.ws && this.ws.readyState === WebSocket.OPEN) {
      try {
        this.ws.send(JSON.stringify({ type: 'set_conversation', conversation_id: conversationId }));
      } catch {
        // Ignore transient socket send failures
      }
    }
  }

  public async start(): Promise<boolean> {
    if (this.running || this.starting) {
      return true;
    }
    if (typeof navigator === 'undefined' || !navigator.mediaDevices?.getUserMedia) {
      this.options.onError?.(
        'microphone_unavailable',
        'Browser microphone API is unavailable in this environment.'
      );
      return false;
    }

    this.starting = true;
    try {
      this.mediaStream = await navigator.mediaDevices.getUserMedia({
        audio: {
          channelCount: 1,
          echoCancellation: true,
          noiseSuppression: this.options.noiseSuppression,
          autoGainControl: this.options.autoGainControl,
        },
        video: false,
      });
      if (typeof window !== 'undefined') {
        window.localStorage.setItem(MIC_PERMISSION_STORAGE_KEY, '1');
      }

      for (const track of this.mediaStream.getAudioTracks()) {
        track.onended = () => {
          if (this.running) {
            this.stop();
            this.options.onError?.(
              'device_disconnected',
              'Microphone stream ended or device was disconnected.'
            );
          }
        };
      }

      const AudioCtxCtor =
        window.AudioContext ||
        (window as unknown as { webkitAudioContext: typeof AudioContext }).webkitAudioContext;
      this.audioCtx = new AudioCtxCtor();
      if (this.audioCtx.state === 'suspended') {
        await this.audioCtx.resume();
      }

      const protocol = window.location.protocol === 'https:' ? 'wss:' : 'ws:';
      const wsUrl = `${protocol}//${window.location.host}/ws/voice`;
      this.ws = new WebSocket(wsUrl);
      this.ws.binaryType = 'arraybuffer';

      await new Promise<void>((resolve, reject) => {
        if (!this.ws) {
          reject(new Error('Voice WebSocket failed to initialize.'));
          return;
        }
        const timer = window.setTimeout(() => {
          reject(new Error('Timed out connecting voice audio stream.'));
        }, 6000);

        this.ws.onopen = () => {
          window.clearTimeout(timer);
          if (this.options.conversationId && this.ws?.readyState === WebSocket.OPEN) {
            this.ws.send(
              JSON.stringify({
                type: 'set_conversation',
                conversation_id: this.options.conversationId,
              })
            );
          }
          resolve();
        };
        this.ws.onerror = () => {
          window.clearTimeout(timer);
          reject(new Error('Voice WebSocket connection failed.'));
        };
      });

      this.ws.onmessage = (evt) => {
        if (typeof evt.data !== 'string') return;
        try {
          const msg = JSON.parse(evt.data);
          if (msg?.type === 'voice_state' && msg.payload) {
            this.options.onVoiceState?.(msg.payload as VoiceStatusSnapshot);
          }
        } catch {
          // Ignore malformed control payload
        }
      };

      this.ws.onclose = () => {
        if (this.running) {
          this.stop();
        }
      };

      this.sourceNode = this.audioCtx.createMediaStreamSource(this.mediaStream);
      this.processorNode = this.audioCtx.createScriptProcessor(2048, 1, 1);
      this.muteGain = this.audioCtx.createGain();
      this.muteGain.gain.value = 0;

      const sourceRate = this.audioCtx.sampleRate || 48000;
      this.processorNode.onaudioprocess = (event: AudioProcessingEvent) => {
        if (!this.running || !this.ws || this.ws.readyState !== WebSocket.OPEN) return;
        const input = event.inputBuffer.getChannelData(0);
        const resampled = resampleFloat32To16k(input, sourceRate);
        for (let i = 0; i < resampled.length; i += 1) {
          this.sampleBuffer.push(resampled[i]);
        }

        while (this.sampleBuffer.length >= FRAME_SAMPLES) {
          const frame = this.sampleBuffer.splice(0, FRAME_SAMPLES);
          const int16 = new Int16Array(FRAME_SAMPLES);
          for (let j = 0; j < FRAME_SAMPLES; j += 1) {
            const clamped = Math.max(-1, Math.min(1, frame[j]));
            int16[j] = clamped < 0 ? clamped * 0x8000 : clamped * 0x7fff;
          }
          try {
            this.ws.send(int16.buffer);
          } catch {
            break;
          }
        }
      };

      this.sourceNode.connect(this.processorNode);
      this.processorNode.connect(this.muteGain);
      this.muteGain.connect(this.audioCtx.destination);

      this.running = true;
      this.starting = false;
      this.options.onCaptureActiveChange?.(true);
      return true;
    } catch (err) {
      this.starting = false;
      this.stop();
      const classified = classifyBrowserMicError(err);
      if (
        classified.code === 'microphone_permission_denied' &&
        typeof window !== 'undefined'
      ) {
        window.localStorage.removeItem(MIC_PERMISSION_STORAGE_KEY);
      }
      this.options.onError?.(classified.code, classified.message);
      return false;
    }
  }

  public stop(): void {
    const wasActive = this.running || this.starting;
    this.running = false;
    this.starting = false;
    this.sampleBuffer = [];

    if (this.processorNode) {
      try {
        this.processorNode.onaudioprocess = null;
        this.processorNode.disconnect();
      } catch {
        // Ignore cleanup errors
      }
      this.processorNode = null;
    }

    if (this.sourceNode) {
      try {
        this.sourceNode.disconnect();
      } catch {
        // Ignore cleanup errors
      }
      this.sourceNode = null;
    }

    if (this.muteGain) {
      try {
        this.muteGain.disconnect();
      } catch {
        // Ignore cleanup errors
      }
      this.muteGain = null;
    }

    if (this.audioCtx) {
      try {
        void this.audioCtx.close();
      } catch {
        // Ignore close errors
      }
      this.audioCtx = null;
    }

    if (this.mediaStream) {
      for (const track of this.mediaStream.getTracks()) {
        try {
          track.stop();
        } catch {
          // Ignore track stop errors
        }
      }
      this.mediaStream = null;
    }

    if (this.ws) {
      try {
        this.ws.close();
      } catch {
        // Ignore close errors
      }
      this.ws = null;
    }

    if (wasActive) {
      this.options.onCaptureActiveChange?.(false);
    }
  }
}

function resampleFloat32To16k(input: Float32Array, sourceRate: number): number[] {
  if (sourceRate === TARGET_SAMPLE_RATE) {
    return Array.from(input);
  }
  const ratio = sourceRate / TARGET_SAMPLE_RATE;
  const outputLength = Math.max(1, Math.floor(input.length / ratio));
  const out = new Array<number>(outputLength);
  for (let i = 0; i < outputLength; i += 1) {
    const srcIdx = i * ratio;
    const low = Math.floor(srcIdx);
    const high = Math.min(input.length - 1, low + 1);
    const frac = srcIdx - low;
    out[i] = input[low] * (1 - frac) + input[high] * frac;
  }
  return out;
}

function classifyBrowserMicError(err: unknown): { code: string; message: string } {
  const name = err instanceof Error ? err.name : '';
  const raw = err instanceof Error ? err.message : String(err || 'Microphone access failed.');
  if (name === 'NotAllowedError' || name === 'PermissionDeniedError') {
    return {
      code: 'microphone_permission_denied',
      message: 'Microphone permission denied in browser. Allow microphone access to use voice.',
    };
  }
  if (name === 'NotFoundError' || name === 'DevicesNotFoundError') {
    return {
      code: 'microphone_not_found',
      message: 'No microphone hardware was detected by the browser.',
    };
  }
  if (name === 'NotReadableError' || name === 'TrackStartError') {
    return {
      code: 'microphone_busy',
      message: 'Microphone is busy or exclusively used by another application.',
    };
  }
  return {
    code: 'audio_capture_failure',
    message: raw,
  };
}
