import { backendClient } from './backendClient';
import type { TtsPlayClipEvent } from '../types/buddy';

/**
 * Browser Web Audio / HTMLAudioElement playback manager for Phase 5 TTS clips.
 * Streams ephemeral generated clips sequentially, fires real start/completion/error
 * acknowledgements back to the Python backend, and cleans up resources immediately
 * on stop, pause, interruption, or Emergency Stop.
 */
export class AudioOutputPlayer {
  private currentAudio: HTMLAudioElement | null = null;
  private currentClip: TtsPlayClipEvent | null = null;
  private currentObjectUrl: string | null = null;
  private abortFetch: AbortController | null = null;
  private unlocked = false;
  private onPlaybackError?: (message: string) => void;

  constructor(options?: { onPlaybackError?: (message: string) => void }) {
    this.onPlaybackError = options?.onPlaybackError;
  }

  /**
   * Call inside direct user gestures (Mic tap, Send click, Preview click) so
   * browsers allow subsequent async AI speech playback without autoplay blocks.
   */
  public unlockAudio(): void {
    if (this.unlocked || typeof window === 'undefined') return;
    try {
      const Ctx =
        window.AudioContext ||
        (window as unknown as { webkitAudioContext?: typeof AudioContext }).webkitAudioContext;
      if (Ctx) {
        const ctx = new Ctx();
        if (ctx.state === 'suspended') {
          void ctx.resume();
        }
        const buf = ctx.createBuffer(1, 1, 22050);
        const src = ctx.createBufferSource();
        src.buffer = buf;
        src.connect(ctx.destination);
        src.start(0);
        window.setTimeout(() => {
          void ctx.close().catch(() => {});
        }, 120);
      }
      this.unlocked = true;
    } catch {
      // Non-fatal; actual play() call handles autoplay rejection honestly
    }
  }

  public isPlaying(): boolean {
    return Boolean(this.currentAudio && !this.currentAudio.paused && !this.currentAudio.ended);
  }

  public async playClip(event: TtsPlayClipEvent): Promise<void> {
    // Stop any previous browser clip immediately to prevent overlapping playback
    this.cleanupCurrent('stopped', false);

    this.currentClip = event;
    const abort = new AbortController();
    this.abortFetch = abort;

    try {
      const response = await fetch(event.url, {
        cache: 'no-store',
        signal: abort.signal,
      });
      if (!response.ok) {
        throw new Error(`Audio stream fetch failed (HTTP ${response.status}).`);
      }
      const blob = await response.blob();
      if (abort.signal.aborted) {
        return;
      }

      const objectUrl = URL.createObjectURL(blob);
      this.currentObjectUrl = objectUrl;
      const audio = new Audio(objectUrl);
      audio.preload = 'auto';
      this.currentAudio = audio;

      let ackedStart = false;
      const sendAck = (
        status: 'started' | 'completed' | 'error' | 'stopped',
        detail?: string
      ) => {
        void backendClient.ackTtsPlayback(event.clip_id, status, detail).catch(() => {});
      };

      audio.onplay = () => {
        if (!ackedStart) {
          ackedStart = true;
          sendAck('started');
        }
      };

      audio.onended = () => {
        if (this.currentClip?.clip_id === event.clip_id) {
          sendAck('completed');
          this.releaseResources();
        }
      };

      audio.onerror = () => {
        const msg = 'Browser failed to decode or play generated speech audio.';
        if (this.currentClip?.clip_id === event.clip_id) {
          sendAck('error', msg);
          this.releaseResources();
          this.onPlaybackError?.(msg);
        }
      };

      await audio.play();
      if (!ackedStart) {
        ackedStart = true;
        sendAck('started');
      }
    } catch (err) {
      if (err instanceof DOMException && err.name === 'AbortError') {
        return;
      }
      const msg =
        err instanceof DOMException && err.name === 'NotAllowedError'
          ? 'Browser blocked automatic audio playback. Click anywhere on the dashboard or press Listen to enable audio.'
          : err instanceof Error
            ? err.message
            : 'Unable to play generated speech audio.';
      void backendClient.ackTtsPlayback(event.clip_id, 'error', msg).catch(() => {});
      this.releaseResources();
      this.onPlaybackError?.(msg);
    }
  }

  public pause(): void {
    const clip = this.currentClip;
    if (this.currentAudio && !this.currentAudio.paused) {
      this.currentAudio.pause();
    }
    if (clip) {
      void backendClient.ackTtsPlayback(clip.clip_id, 'stopped').catch(() => {});
    }
    this.releaseResources();
  }

  public stop(previewOnly = false): void {
    if (previewOnly && this.currentClip && !this.currentClip.is_preview) {
      return;
    }
    this.cleanupCurrent('stopped', true);
  }

  private cleanupCurrent(
    ackStatus: 'stopped' | 'error',
    notifyBackend: boolean
  ): void {
    if (this.abortFetch) {
      this.abortFetch.abort();
      this.abortFetch = null;
    }
    const prevClip = this.currentClip;
    if (notifyBackend && prevClip) {
      void backendClient.ackTtsPlayback(prevClip.clip_id, ackStatus).catch(() => {});
    }
    this.releaseResources();
  }

  private releaseResources(): void {
    if (this.currentAudio) {
      this.currentAudio.onplay = null;
      this.currentAudio.onended = null;
      this.currentAudio.onerror = null;
      try {
        this.currentAudio.pause();
        this.currentAudio.src = '';
      } catch {
        // Ignore cleanup errors
      }
      this.currentAudio = null;
    }
    if (this.currentObjectUrl) {
      try {
        URL.revokeObjectURL(this.currentObjectUrl);
      } catch {
        // Ignore cleanup errors
      }
      this.currentObjectUrl = null;
    }
    this.currentClip = null;
    this.abortFetch = null;
  }
}
