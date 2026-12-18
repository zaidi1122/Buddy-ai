import { useEffect, useRef } from 'react';
import { AssistantStatus, ThemeMode } from '../types/buddy';

const ORB_IMAGE_PATH = '/assets/aistudio/Screenshot_20261217-113636.Chrome_97725b42.png';

interface OrbCanvasProps {
  status: AssistantStatus;
  reducedMotion: boolean;
  theme: ThemeMode;
}

interface Particle {
  a: number;
  r: number;
  s: number;
  i: number;
  d: number;
  c: [number, number, number];
}

const TINT_MAP: Record<
  AssistantStatus,
  [[number, number, number], [number, number, number], [number, number, number]]
> = {
  [AssistantStatus.READY]: [
    [155, 185, 255],
    [110, 210, 255],
    [195, 175, 255],
  ],
  [AssistantStatus.STANDBY]: [
    [150, 130, 255],
    [90, 170, 255],
    [190, 150, 255],
  ],
  [AssistantStatus.LISTENING]: [
    [198, 244, 50],
    [120, 255, 170],
    [230, 255, 140],
  ],
  [AssistantStatus.PROCESSING]: [
    [120, 220, 255],
    [198, 244, 50],
    [175, 140, 255],
  ],
  [AssistantStatus.SPEAKING]: [
    [198, 244, 50],
    [110, 235, 215],
    [150, 170, 255],
  ],
  [AssistantStatus.PAUSED]: [
    [120, 120, 140],
    [95, 95, 112],
    [140, 140, 160],
  ],
  [AssistantStatus.MIC_OFF]: [
    [110, 110, 125],
    [85, 85, 98],
    [130, 130, 145],
  ],
  [AssistantStatus.EMERGENCY_STOPPED]: [
    [255, 102, 112],
    [225, 45, 72],
    [255, 140, 150],
  ],
  [AssistantStatus.BACKEND_ERROR]: [
    [245, 158, 11],
    [239, 68, 68],
    [251, 191, 36],
  ],
};

const SPIN_MAP: Record<AssistantStatus, number> = {
  [AssistantStatus.READY]: 0.14,
  [AssistantStatus.STANDBY]: 0.12,
  [AssistantStatus.LISTENING]: 0.04,
  [AssistantStatus.PROCESSING]: 0.24,
  [AssistantStatus.SPEAKING]: 0.16,
  [AssistantStatus.PAUSED]: 0.02,
  [AssistantStatus.MIC_OFF]: 0.02,
  [AssistantStatus.EMERGENCY_STOPPED]: 0.0,
  [AssistantStatus.BACKEND_ERROR]: 0.03,
};

/**
 * Crops and centers the fluid orb from the user's screenshot onto a 512x512 square canvas
 * with clamped source coordinates so browsers never clip or distort out-of-bounds draws.
 */
function buildCenteredSquareOrbCanvas(img: HTMLImageElement): HTMLCanvasElement {
  const probe = document.createElement('canvas');
  const pw = img.naturalWidth || img.width;
  const ph = img.naturalHeight || img.height;
  probe.width = pw;
  probe.height = ph;

  const pctx = probe.getContext('2d');
  const out = document.createElement('canvas');
  out.width = 512;
  out.height = 512;
  const octx = out.getContext('2d');

  if (!pctx || !octx || pw === 0 || ph === 0) {
    return out;
  }

  pctx.drawImage(img, 0, 0);
  const data = pctx.getImageData(0, 0, pw, ph).data;
  const bgR = data[0];
  const bgG = data[1];
  const bgB = data[2];

  let minX = pw;
  let minY = ph;
  let maxX = 0;
  let maxY = 0;

  for (let y = 0; y < ph; y += 2) {
    for (let x = 0; x < pw; x += 2) {
      const idx = (y * pw + x) * 4;
      const diff =
        Math.abs(data[idx] - bgR) +
        Math.abs(data[idx + 1] - bgG) +
        Math.abs(data[idx + 2] - bgB);
      if (diff > 22) {
        if (x < minX) minX = x;
        if (x > maxX) maxX = x;
        if (y < minY) minY = y;
        if (y > maxY) maxY = y;
      }
    }
  }

  octx.fillStyle = `rgb(${bgR},${bgG},${bgB})`;
  octx.fillRect(0, 0, 512, 512);

  if (maxX <= minX || maxY <= minY) {
    const scale = Math.min(512 / pw, 512 / ph);
    const dw = pw * scale;
    const dh = ph * scale;
    octx.drawImage(img, (512 - dw) / 2, (512 - dh) / 2, dw, dh);
    return out;
  }

  const cx = (minX + maxX) / 2;
  const cy = (minY + maxY) / 2;
  const boxSize = Math.max(maxX - minX, maxY - minY);
  const paddedSize = Math.max(1, boxSize * 1.18);

  const desiredSx = cx - paddedSize / 2;
  const desiredSy = cy - paddedSize / 2;
  const clampedSx = Math.max(0, desiredSx);
  const clampedSy = Math.max(0, desiredSy);
  const clampedEx = Math.min(pw, desiredSx + paddedSize);
  const clampedEy = Math.min(ph, desiredSy + paddedSize);

  const sw = Math.max(1, clampedEx - clampedSx);
  const sh = Math.max(1, clampedEy - clampedSy);
  const scale = 512 / paddedSize;
  const dx = (clampedSx - desiredSx) * scale;
  const dy = (clampedSy - desiredSy) * scale;
  const dw = sw * scale;
  const dh = sh * scale;

  octx.drawImage(img, clampedSx, clampedSy, sw, sh, dx, dy, dw, dh);
  return out;
}

export function FluidOrbCanvas({ status, reducedMotion, theme }: OrbCanvasProps) {
  const orbCanvasRef = useRef<HTMLCanvasElement>(null);
  const fxCanvasRef = useRef<HTMLCanvasElement>(null);

  const statusRef = useRef<AssistantStatus>(status);
  const reducedRef = useRef<boolean>(reducedMotion);
  const themeRef = useRef<ThemeMode>(theme);

  useEffect(() => {
    statusRef.current = status;
  }, [status]);

  useEffect(() => {
    reducedRef.current = reducedMotion;
  }, [reducedMotion]);

  useEffect(() => {
    themeRef.current = theme;
  }, [theme]);

  useEffect(() => {
    const oc = orbCanvasRef.current;
    const fx = fxCanvasRef.current;
    if (!oc || !fx) return;

    const gl = oc.getContext('webgl', { alpha: true, premultipliedAlpha: false });
    const ctx = fx.getContext('2d');
    if (!ctx) return;

    const uniforms: Record<string, WebGLUniformLocation | null> = {};
    let disposed = false;
    let program: WebGLProgram | null = null;
    let texture: WebGLTexture | null = null;
    let buffer: WebGLBuffer | null = null;
    let textureReady = false;
    let webglReady = false;
    let fallbackOrbCanvas: HTMLCanvasElement | null = null;

    const handleContextLost = (e: Event) => {
      e.preventDefault();
      webglReady = false;
      textureReady = false;
    };
    oc.addEventListener('webglcontextlost', handleContextLost);

    if (gl) {
      program = gl.createProgram();
      if (program) {
        const shaders: Array<[number, string]> = [
          [
            gl.VERTEX_SHADER,
            'attribute vec2 p;varying vec2 v;void main(){v=p;gl_Position=vec4(p,0,1);}',
          ],
          [
            gl.FRAGMENT_SHADER,
            `precision mediump float;varying vec2 v;uniform sampler2D s;uniform vec2 r;uniform float t,a,w,dim,light;
            void main(){
              vec2 q=v*r/min(r.x,r.y)*1.55;
              q/=1.+a*.09;
              float d=length(q),g=atan(q.y,q.x);
              q*=1.+(sin(g*3.+t*1.7)+sin(g*5.-t*2.3))*(.012+a*.035);
              float k=w*(1.-smoothstep(0.,.9,d)),cs=cos(k),sn=sin(k);
              q=mat2(cs,sn,-sn,cs)*q;
              q+=(.025+a*.05)*vec2(sin(q.y*5.+t*1.3),cos(q.x*5.-t));
              vec2 u=q*vec2(.5,-.5)+.5;
              vec3 rawCol=max(texture2D(s,u).rgb-.115,0.)*1.13;
              float mask=step(abs(u.x-.5),.5)*step(abs(u.y-.5),.5);
              float orbAlpha=smoothstep(0.015,0.16,length(rawCol));
              float glassFill=(1.-smoothstep(0.68,0.82,d))*light;
              vec3 col=mix(vec3(0.07,0.07,0.09),rawCol,orbAlpha);
              if(light<.5){col=rawCol;}
              float alpha=max(orbAlpha,glassFill)*mask*dim;
              gl_FragColor=vec4(col*mask*dim,alpha);
            }`,
          ],
        ];
        shaders.forEach(([type, src]) => {
          const s = gl.createShader(type);
          if (s && program) {
            gl.shaderSource(s, src);
            gl.compileShader(s);
            gl.attachShader(program, s);
            gl.deleteShader(s);
          }
        });
        gl.linkProgram(program);
        if (gl.getProgramParameter(program, gl.LINK_STATUS)) {
          gl.useProgram(program);
          buffer = gl.createBuffer();
          gl.bindBuffer(gl.ARRAY_BUFFER, buffer);
          gl.bufferData(
            gl.ARRAY_BUFFER,
            new Float32Array([-1, -1, 3, -1, -1, 3]),
            gl.STATIC_DRAW
          );
          gl.enableVertexAttribArray(0);
          gl.vertexAttribPointer(0, 2, gl.FLOAT, false, 0, 0);
          for (const n of ['r', 't', 'a', 'w', 'dim', 'light']) {
            uniforms[n] = gl.getUniformLocation(program, n);
          }
          webglReady = true;
        }
      }
    }

    const uploadOrbTexture = (source: HTMLCanvasElement) => {
      if (disposed) return;
      fallbackOrbCanvas = source;
      if (gl && webglReady && !gl.isContextLost()) {
        texture = gl.createTexture();
        gl.bindTexture(gl.TEXTURE_2D, texture);
        gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, gl.RGBA, gl.UNSIGNED_BYTE, source);
        gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE);
        gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE);
        gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.LINEAR);
        textureReady = true;
      }
    };

    const img = new Image();
    img.onload = () => {
      if (disposed) return;
      uploadOrbTexture(buildCenteredSquareOrbCanvas(img));
    };
    img.onerror = () => {
      if (disposed) return;
      const fb = document.createElement('canvas');
      fb.width = 512;
      fb.height = 512;
      const fctx = fb.getContext('2d');
      if (fctx) {
        const grad = fctx.createRadialGradient(210, 195, 30, 256, 256, 210);
        grad.addColorStop(0, 'rgba(180, 225, 255, 0.95)');
        grad.addColorStop(0.55, 'rgba(140, 110, 255, 0.85)');
        grad.addColorStop(1, 'rgba(18, 18, 22, 0.0)');
        fctx.fillStyle = grad;
        fctx.fillRect(0, 0, 512, 512);
      }
      uploadOrbTexture(fb);
    };
    img.src = ORB_IMAGE_PATH;

    const particles: Particle[] = Array.from({ length: 240 }, (_, i) => ({
      a: (i / 240) * Math.PI * 2,
      r: Math.random(),
      s: 0.6 + Math.random() * 0.8,
      i: i % 3,
      d: 0.8,
      c: [160, 140, 255],
    }));

    const prefersReducedQuery = window.matchMedia('(prefers-reduced-motion: reduce)');
    let level = 0;
    let timeAcc = 0;
    let warpAcc = 0;
    let listenBlend = 0;
    let lastTime = performance.now();
    let rafId = 0;

    const frame = (now: number) => {
      if (disposed || document.hidden) {
        rafId = 0;
        return;
      }
      const dt = Math.min((now - lastTime) / 1000, 0.05);
      lastTime = now;

      const curStatus = statusRef.current;
      const still = reducedRef.current || prefersReducedQuery.matches;
      const isLight = themeRef.current === ThemeMode.LIGHT;

      const busyMap: Record<AssistantStatus, number> = {
        [AssistantStatus.READY]: 0.09,
        [AssistantStatus.STANDBY]: 0.08,
        [AssistantStatus.LISTENING]: 0.45,
        [AssistantStatus.PROCESSING]: 0.35,
        [AssistantStatus.SPEAKING]: 0.38,
        [AssistantStatus.PAUSED]: 0.02,
        [AssistantStatus.MIC_OFF]: 0.02,
        [AssistantStatus.EMERGENCY_STOPPED]: 0.0,
        [AssistantStatus.BACKEND_ERROR]: 0.04,
      };

      const targetDim =
        curStatus === AssistantStatus.MIC_OFF || curStatus === AssistantStatus.PAUSED
          ? 0.42
          : curStatus === AssistantStatus.EMERGENCY_STOPPED ||
              curStatus === AssistantStatus.BACKEND_ERROR
            ? 0.55
            : 1.0;

      level += (busyMap[curStatus] - level) * 0.12;
      timeAcc +=
        dt * (still || curStatus === AssistantStatus.EMERGENCY_STOPPED ? 0.12 : 0.6 + level * 2);
      warpAcc += (0 - warpAcc) * 0.05;

      const dpr = Math.min(window.devicePixelRatio || 1, 2);
      const w = Math.max(1, Math.floor(fx.clientWidth * dpr));
      const h = Math.max(1, Math.floor(fx.clientHeight * dpr));

      if (fx.width !== w || fx.height !== h) {
        fx.width = oc.width = w;
        fx.height = oc.height = h;
      }

      if (gl && program && webglReady) {
        gl.viewport(0, 0, w, h);
        gl.clearColor(0, 0, 0, 0);
        gl.clear(gl.COLOR_BUFFER_BIT);
        if (textureReady) {
          gl.uniform2f(uniforms.r, w, h);
          gl.uniform1f(uniforms.t, timeAcc);
          gl.uniform1f(uniforms.a, still ? 0 : level);
          gl.uniform1f(uniforms.w, still ? 0 : warpAcc);
          gl.uniform1f(uniforms.dim, targetDim);
          gl.uniform1f(uniforms.light, isLight ? 1.0 : 0.0);
          gl.drawArrays(gl.TRIANGLES, 0, 3);
        }
      }

      ctx.clearRect(0, 0, w, h);

      // 2D Canvas Fallback if WebGL is unavailable on the host device
      if ((!gl || !webglReady) && fallbackOrbCanvas) {
        const orbSize = Math.min(w, h) * 0.65 * (1 + (still ? 0 : level * 0.08));
        ctx.save();
        ctx.globalAlpha = targetDim;
        ctx.beginPath();
        ctx.arc(w / 2, h / 2, orbSize * 0.46, 0, Math.PI * 2);
        ctx.clip();
        ctx.drawImage(
          fallbackOrbCanvas,
          w / 2 - orbSize / 2,
          h / 2 - orbSize / 2,
          orbSize,
          orbSize
        );
        ctx.restore();
      }

      const R = Math.min(w, h) / 2;
      const sec = now / 1000;
      const m = still ? 0 : 1;

      listenBlend += ((curStatus === AssistantStatus.LISTENING ? 1 : 0) - listenBlend) * 0.08;

      if (listenBlend > 0.02) {
        const voice = 0.35 + 0.65 * Math.abs(Math.sin(sec * 3.1) * Math.sin(sec * 1.7 + 1));
        for (let j = 0; j < 3; j++) {
          ctx.beginPath();
          for (let i = 0; i <= 180; i++) {
            const g = (i / 180) * Math.PI * 2;
            const n =
              Math.sin(g * 9 + sec * (7 + j * 2) + j) * 0.6 +
              Math.sin(g * 17 - sec * (11 + j) + j * 2) * 0.4;
            const rr = R * (0.74 + j * 0.015 + n * m * voice * (0.085 - j * 0.02) * listenBlend);
            const px = w / 2 + Math.cos(g) * rr;
            const py = h / 2 + Math.sin(g) * rr;
            if (i === 0) ctx.moveTo(px, py);
            else ctx.lineTo(px, py);
          }
          ctx.closePath();
          const strokeRgb = isLight
            ? ['95,140,12', '16,155,110', '35,130,190'][j]
            : ['198,244,50', '80,255,190', '90,210,255'][j];
          ctx.strokeStyle = `rgba(${strokeRgb},${listenBlend * (0.95 - j * 0.25)})`;
          ctx.lineWidth = dpr * (2.4 - j * 0.6);
          ctx.stroke();
        }
      }

      ctx.globalCompositeOperation = isLight ? 'source-over' : 'lighter';
      const palette = TINT_MAP[curStatus];

      for (const p of particles) {
        p.a += dt * SPIN_MAP[curStatus] * (still ? 0.2 : 1);
        let goal = 0.8 + p.r * 0.09;
        let shake = 0;

        if (curStatus === AssistantStatus.LISTENING) {
          goal = 0.65 + p.r * 0.08;
          shake = m * Math.sin(sec * 55 + p.r * 90) * 0.018;
        } else if (curStatus === AssistantStatus.MIC_OFF || curStatus === AssistantStatus.PAUSED) {
          goal = 0.72 + p.r * 0.05;
        } else if (
          curStatus === AssistantStatus.EMERGENCY_STOPPED ||
          curStatus === AssistantStatus.BACKEND_ERROR
        ) {
          goal = 0.66 + p.r * 0.06;
        }

        p.d += (goal - p.d) * 0.12;
        p.c = p.c.map((v, j) => v + (palette[p.i][j] - v) * 0.08) as [number, number, number];

        const k = (((p.r * 7 - sec * (0.55 + p.s * 0.35) * m) % 1) + 1) % 1;
        const rad = R * ((p.d + shake) * (1 - listenBlend) + (0.76 + k * 0.26) * listenBlend);
        const x = w / 2 + Math.cos(p.a) * rad;
        const y = h / 2 + Math.sin(p.a) * rad;
        const size = dpr * (0.8 + p.s * (0.4 + level));

        const alphaBase =
          curStatus === AssistantStatus.MIC_OFF || curStatus === AssistantStatus.PAUSED
            ? 0.18 + p.r * 0.25
            : 0.35 + p.r * 0.6;
        ctx.fillStyle = `rgba(${p.c.map(Math.round).join(',')},${alphaBase})`;
        ctx.globalAlpha = 1 - k * listenBlend;
        ctx.beginPath();
        ctx.arc(x, y, size, 0, Math.PI * 2);
        ctx.fill();
        ctx.globalAlpha = 1;
      }

      ctx.globalCompositeOperation = 'source-over';
      if (!disposed && !document.hidden) {
        rafId = requestAnimationFrame(frame);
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
        lastTime = performance.now();
        rafId = requestAnimationFrame(frame);
      }
    };
    document.addEventListener('visibilitychange', handleVisibilityChange);

    if (!document.hidden) {
      rafId = requestAnimationFrame(frame);
    }

    return () => {
      disposed = true;
      document.removeEventListener('visibilitychange', handleVisibilityChange);
      oc.removeEventListener('webglcontextlost', handleContextLost);
      if (rafId) cancelAnimationFrame(rafId);
      if (gl && !gl.isContextLost()) {
        if (texture) gl.deleteTexture(texture);
        if (buffer) gl.deleteBuffer(buffer);
        if (program) gl.deleteProgram(program);
      }
    };
  }, []);

  return (
    <div id="stage" className="relative flex-1 min-h-[160px] w-full select-none" aria-hidden="true">
      <canvas ref={orbCanvasRef} className="absolute inset-0 h-full w-full" />
      <canvas ref={fxCanvasRef} className="absolute inset-0 h-full w-full pointer-events-none" />
    </div>
  );
}
