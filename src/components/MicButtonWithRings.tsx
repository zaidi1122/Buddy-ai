import { useEffect, useRef } from 'react';
import { AssistantStatus } from '../types/buddy';

interface MicButtonWithRingsProps {
  status: AssistantStatus;
  disabled: boolean;
  micOff?: boolean;
  reducedMotion: boolean;
  onClick: () => void;
}

const RING_COLORS: Record<AssistantStatus, [number, number, number]> = {
  [AssistantStatus.READY]: [198, 244, 50],
  [AssistantStatus.STANDBY]: [198, 244, 50],
  [AssistantStatus.LISTENING]: [198, 244, 50],
  [AssistantStatus.PROCESSING]: [120, 220, 255],
  [AssistantStatus.SPEAKING]: [198, 244, 50],
  [AssistantStatus.PAUSED]: [105, 105, 115],
  [AssistantStatus.MIC_OFF]: [105, 105, 115],
  [AssistantStatus.EMERGENCY_STOPPED]: [255, 102, 112],
  [AssistantStatus.BACKEND_ERROR]: [245, 158, 11],
};

export function MicButtonWithRings({
  status,
  disabled,
  micOff = false,
  reducedMotion,
  onClick,
}: MicButtonWithRingsProps) {
  const ringCanvasRef = useRef<HTMLCanvasElement>(null);
  const buttonRef = useRef<HTMLButtonElement>(null);
  const statusRef = useRef<AssistantStatus>(status);
  const reducedRef = useRef<boolean>(reducedMotion);

  useEffect(() => {
    statusRef.current = status;
  }, [status]);

  useEffect(() => {
    reducedRef.current = reducedMotion;
  }, [reducedMotion]);

  useEffect(() => {
    const canvas = ringCanvasRef.current;
    if (!canvas) return;
    const ctx = canvas.getContext('2d');
    if (!ctx) return;

    const prefersReducedQuery = window.matchMedia('(prefers-reduced-motion: reduce)');
    let disposed = false;
    let rp = 0;
    let rl = performance.now() / 1000;
    let rc: [number, number, number] = [198, 244, 50];
    let rafId = 0;

    const draw = (now: number) => {
      if (disposed || document.hidden) {
        rafId = 0;
        return;
      }
      const curStatus = statusRef.current;
      const still = reducedRef.current || prefersReducedQuery.matches;
      const dpr = Math.min(window.devicePixelRatio || 1, 2);

      if (canvas.width !== 220 * dpr) {
        canvas.width = canvas.height = 220 * dpr;
      }

      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      ctx.clearRect(0, 0, 220, 220);

      const t = still ? 0 : now / 1000;
      const targetColor = RING_COLORS[curStatus] || [198, 244, 50];
      rc = rc.map((v, i) => v + (targetColor[i] - v) * 0.08) as [number, number, number];

      const speedMap: Record<AssistantStatus, number> = {
        [AssistantStatus.READY]: 0.3,
        [AssistantStatus.STANDBY]: 0.3,
        [AssistantStatus.LISTENING]: 0.9,
        [AssistantStatus.PROCESSING]: 0.7,
        [AssistantStatus.SPEAKING]: 0.65,
        [AssistantStatus.PAUSED]: 0.05,
        [AssistantStatus.MIC_OFF]: 0.05,
        [AssistantStatus.EMERGENCY_STOPPED]: 0.15,
        [AssistantStatus.BACKEND_ERROR]: 0.12,
      };

      const dt = Math.min(t - rl, 0.05);
      rp += still || dt < 0 ? 0 : dt * speedMap[curStatus];
      rl = t;

      const maxAlpha =
        curStatus === AssistantStatus.MIC_OFF
          ? 0.22
          : curStatus === AssistantStatus.EMERGENCY_STOPPED
            ? 0.5
            : 0.85;

      // Adapt ring inner radius dynamically to actual button size (88px mobile vs 108px desktop)
      const btnWidth = buttonRef.current?.offsetWidth || 108;
      const baseRadius = btnWidth / 2 + 2;
      const maxExpand = Math.max(24, 106 - baseRadius);

      for (let j = 0; j < 3; j++) {
        const k = still ? j / 3 + 0.1 : (rp + j / 3) % 1;
        const r = baseRadius + k * maxExpand;
        const a = maxAlpha * (1 - k);
        const col = `rgba(${rc.map(Math.round).join(',')},${a})`;
        ctx.strokeStyle = col;
        ctx.lineWidth = 1.8;
        ctx.shadowColor = col;
        ctx.shadowBlur = curStatus === AssistantStatus.MIC_OFF ? 0 : 8;
        ctx.beginPath();
        ctx.arc(110, 110, r, 0, Math.PI * 2);
        ctx.stroke();
      }

      if (!disposed && !document.hidden) {
        rafId = requestAnimationFrame(draw);
      } else {
        rafId = 0;
      }
    };

    const handleVisibilityChange = () => {
      if (disposed) return;
      if (document.hidden) {
        if (rafId) {
          cancelAnimationFrame(rafId);
          rafId = 0;
        }
      } else if (!rafId) {
        rl = performance.now() / 1000;
        rafId = requestAnimationFrame(draw);
      }
    };
    document.addEventListener('visibilitychange', handleVisibilityChange);

    if (!document.hidden) {
      rafId = requestAnimationFrame(draw);
    }
    return () => {
      disposed = true;
      document.removeEventListener('visibilitychange', handleVisibilityChange);
      if (rafId) cancelAnimationFrame(rafId);
    };
  }, []);

  const isListening = status === AssistantStatus.LISTENING;
  const isEmergency = status === AssistantStatus.EMERGENCY_STOPPED;
  const isMutedLook = disabled || micOff;

  return (
    <div className="relative flex items-center justify-center my-3 sm:my-5 select-none">
      <canvas
        ref={ringCanvasRef}
        aria-hidden="true"
        className="pointer-events-none absolute left-1/2 top-1/2 h-[220px] w-[220px] -translate-x-1/2 -translate-y-1/2"
      />
      <button
        ref={buttonRef}
        id="mic"
        type="button"
        disabled={disabled}
        onClick={onClick}
        aria-pressed={isListening}
        aria-label={
          disabled
            ? status === AssistantStatus.EMERGENCY_STOPPED
              ? 'Microphone disabled due to Emergency Stop'
              : 'Microphone disabled while backend is offline'
            : micOff
              ? 'Microphone is OFF, click to open microphone permissions'
              : isListening
                ? 'Listening active, click to process speech'
                : status === AssistantStatus.PROCESSING
                  ? 'Processing request, click to cancel'
                  : status === AssistantStatus.PAUSED
                    ? 'Paused, click to resume'
                    : 'Standby, click to start listening or configure mic permissions'
        }
        className={`relative z-10 grid h-[88px] w-[88px] sm:h-[108px] sm:w-[108px] place-items-center rounded-full border-0 transition-transform duration-150 focus-visible:outline-2 focus-visible:outline-offset-4 focus-visible:outline-zinc-900 dark:focus-visible:outline-white ${
          disabled
            ? isEmergency
              ? 'cursor-not-allowed bg-[#2b1215] text-[#ff777d]/60'
              : 'cursor-not-allowed bg-[#1c1c1f] text-[#666]'
            : micOff
              ? 'cursor-pointer bg-[#1c1c1f] text-[#888] hover:text-zinc-200 hover:ring-2 hover:ring-[#c6f432]/50'
              : isListening
                ? 'cursor-pointer bg-[#c6f432] text-black shadow-[0_0_34px_rgba(198,244,50,0.42)] scale-[0.97] hover:scale-100'
                : 'cursor-pointer bg-[#c6f432] text-black shadow-[0_0_28px_rgba(198,244,50,0.22)] hover:scale-[1.03]'
        }`}
      >
        <svg
          viewBox="0 0 24 24"
          className="h-9 w-9 sm:h-10 sm:w-10 fill-none stroke-current"
          strokeWidth={2}
          strokeLinecap="round"
        >
          {isMutedLook && !isEmergency ? (
            <>
              <rect x="9" y="3" width="6" height="11" rx="3" />
              <path d="M5 11a7 7 0 0 0 14 0M12 18v3M4 4l16 16" />
            </>
          ) : (
            <>
              <rect x="9" y="3" width="6" height="11" rx="3" />
              <path d="M5 11a7 7 0 0 0 14 0M12 18v3" />
            </>
          )}
        </svg>
      </button>
    </div>
  );
}
