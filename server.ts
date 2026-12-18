import 'dotenv/config';
import express from 'express';
import fs from 'fs';
import http from 'http';
import net from 'net';
import path from 'path';
import { spawn, spawnSync, type ChildProcess } from 'child_process';
import { fileURLToPath } from 'url';

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);

const SERVER_PORT = Number(process.env.PORT || 3000);
const PYTHON_HOST = process.env.BUDDY_HOST || '127.0.0.1';
const PYTHON_PORT = Number(process.env.BUDDY_PORT || 8001);
const IS_PROD = process.env.NODE_ENV === 'production';

function getVenvPythonPath(): string {
  return process.platform === 'win32'
    ? path.join(__dirname, 'backend', '.venv', 'Scripts', 'python.exe')
    : path.join(__dirname, 'backend', '.venv', 'bin', 'python');
}

function hasRequiredPythonModules(pyExe: string): boolean {
  const check = spawnSync(
    pyExe,
    ['-c', 'import fastapi, uvicorn, pydantic, keyring, cryptography, httpx, google.genai, vosk, numpy'],
    { cwd: __dirname, stdio: 'ignore', timeout: 8000 }
  );
  return check.status === 0;
}

function resolveSystemPython(): string {
  if (process.platform === 'win32') return 'python';
  for (const candidate of ['python3', 'python']) {
    const res = spawnSync(candidate, ['--version'], { stdio: 'ignore', timeout: 3000 });
    if (res.status === 0) return candidate;
  }
  return 'python3';
}

function resolveWorkingPythonExecutable(): string | null {
  const venvPy = getVenvPythonPath();
  if (fs.existsSync(venvPy) && hasRequiredPythonModules(venvPy)) {
    return venvPy;
  }
  const sysPy = resolveSystemPython();
  if (hasRequiredPythonModules(sysPy)) {
    return sysPy;
  }
  return null;
}

function runCommandAsync(
  exe: string,
  args: string[],
  label: string
): Promise<void> {
  return new Promise((resolve, reject) => {
    const child = spawn(exe, args, {
      cwd: __dirname,
      env: { ...process.env, PYTHONUNBUFFERED: '1' },
      stdio: ['ignore', 'pipe', 'pipe'],
    });
    child.stdout?.on('data', (d: Buffer) => process.stdout.write(`[python-setup:${label}] ${d.toString()}`));
    child.stderr?.on('data', (d: Buffer) => process.stderr.write(`[python-setup:${label}] ${d.toString()}`));
    child.on('error', reject);
    child.on('exit', (code) => {
      if (code === 0) resolve();
      else reject(new Error(`${label} exited with code ${code}`));
    });
  });
}

async function bootstrapPythonVenv(): Promise<string> {
  const sysPy = resolveSystemPython();
  const venvDir = path.join(__dirname, 'backend', '.venv');
  const venvPy = getVenvPythonPath();
  const reqPath = path.join(__dirname, 'backend', 'requirements.txt');

  if (!fs.existsSync(venvPy)) {
    console.log('[server] Creating Python virtual environment at backend/.venv...');
    try {
      await runCommandAsync(sysPy, ['-m', 'venv', venvDir], 'venv');
    } catch {
      await runCommandAsync(sysPy, ['-m', 'venv', '--without-pip', venvDir], 'venv-no-pip');
    }
  }

  const pipCheck = spawnSync(venvPy, ['-m', 'pip', '--version'], {
    cwd: __dirname,
    stdio: 'ignore',
    timeout: 5000,
  });
  if (pipCheck.status !== 0) {
    console.log('[server] Bootstrapping pip inside backend/.venv...');
    try {
      await runCommandAsync(venvPy, ['-m', 'ensurepip', '--upgrade'], 'ensurepip');
    } catch {
      await runCommandAsync(
        venvPy,
        [
          '-c',
          "import urllib.request, tempfile, subprocess, sys, pathlib; p = pathlib.Path(tempfile.gettempdir()) / 'get-pip.py'; urllib.request.urlretrieve('https://bootstrap.pypa.io/get-pip.py', p); subprocess.check_call([sys.executable, str(p)])",
        ],
        'get-pip'
      );
    }
  }

  console.log('[server] Installing backend Python dependencies from requirements.txt...');
  await runCommandAsync(venvPy, ['-m', 'pip', 'install', '-r', reqPath], 'pip-install');
  return venvPy;
}

let pythonProc: ChildProcess | null = null;
let shuttingDown = false;
let restartTimestamps: number[] = [];

function spawnUvicorn(pyExe: string): void {
  if (shuttingDown || process.env.BUDDY_SKIP_SPAWN_PYTHON === '1') {
    return;
  }

  pythonProc = spawn(
    pyExe,
    ['-m', 'uvicorn', 'backend.app:app', '--host', PYTHON_HOST, '--port', String(PYTHON_PORT)],
    {
      cwd: __dirname,
      env: {
        ...process.env,
        PYTHONUNBUFFERED: '1',
      },
      stdio: ['ignore', 'pipe', 'pipe'],
    }
  );

  pythonProc.stdout?.on('data', (chunk: Buffer) => {
    process.stdout.write(`[python-backend] ${chunk.toString()}`);
  });

  pythonProc.stderr?.on('data', (chunk: Buffer) => {
    process.stderr.write(`[python-backend] ${chunk.toString()}`);
  });

  pythonProc.on('exit', (code, signal) => {
    pythonProc = null;
    if (!shuttingDown) {
      console.error(
        `[server] Python backend exited unexpectedly (code=${code}, signal=${signal}).`
      );
      const now = Date.now();
      restartTimestamps = restartTimestamps.filter((t) => now - t < 60000);
      if (restartTimestamps.length < 3) {
        restartTimestamps.push(now);
        setTimeout(() => {
          const exe = resolveWorkingPythonExecutable();
          if (exe && !shuttingDown && !pythonProc) {
            console.log('[server] Attempting automatic Python backend recovery...');
            spawnUvicorn(exe);
          }
        }, 1500);
      }
    }
  });
}

function stopPythonBackend(): Promise<void> {
  shuttingDown = true;
  return new Promise((resolve) => {
    const proc = pythonProc;
    if (!proc) {
      resolve();
      return;
    }
    const timer = setTimeout(() => {
      try {
        proc.kill('SIGKILL');
      } catch {
        // Ignore if already exited
      }
      resolve();
    }, 3000);

    proc.once('exit', () => {
      clearTimeout(timer);
      resolve();
    });

    try {
      proc.kill('SIGTERM');
    } catch {
      clearTimeout(timer);
      resolve();
    }
  });
}

async function waitForPythonReady(timeoutMs = 10000): Promise<boolean> {
  const deadline = Date.now() + timeoutMs;
  while (Date.now() < deadline) {
    const ok = await new Promise<boolean>((resolve) => {
      const req = http.get(
        {
          host: PYTHON_HOST,
          port: PYTHON_PORT,
          path: '/api/health',
          timeout: 800,
        },
        (res) => {
          res.resume();
          resolve(res.statusCode !== undefined && res.statusCode < 500);
        }
      );
      req.on('error', () => resolve(false));
      req.on('timeout', () => {
        req.destroy();
        resolve(false);
      });
    });
    if (ok) return true;
    await new Promise((r) => setTimeout(r, 200));
  }
  return false;
}

async function bootstrap(): Promise<void> {
  const skipSpawn = process.env.BUDDY_SKIP_SPAWN_PYTHON === '1';
  const existingPy = skipSpawn ? null : resolveWorkingPythonExecutable();

  if (!skipSpawn && existingPy) {
    spawnUvicorn(existingPy);
    const ready = await waitForPythonReady(10000);
    if (!ready) {
      console.warn(
        `[server] Python backend on ${PYTHON_HOST}:${PYTHON_PORT} did not become ready within 10s; frontend will report live offline status.`
      );
    }
  } else if (!skipSpawn) {
    // Self-heal missing Python venv in background so port 3000 starts serving immediately
    void bootstrapPythonVenv()
      .then((exe) => {
        if (!shuttingDown) {
          spawnUvicorn(exe);
        }
      })
      .catch((err) => {
        console.error('[server] Automatic Python environment bootstrap failed:', err);
      });
  }

  const app = express();
  app.disable('x-powered-by');

  app.use((_req, res, next) => {
    res.setHeader('X-Content-Type-Options', 'nosniff');
    res.setHeader('Referrer-Policy', 'strict-origin-when-cross-origin');
    res.setHeader('Permissions-Policy', 'camera=(), geolocation=()');
    next();
  });

  const HOP_BY_HOP_HEADERS = new Set([
    'connection',
    'keep-alive',
    'proxy-authenticate',
    'proxy-authorization',
    'te',
    'trailers',
    'transfer-encoding',
    'upgrade',
  ]);

  // Stream /api/* directly to FastAPI before any Express body parser runs
  app.use('/api', (req, res) => {
    const targetPath = req.originalUrl;
    const forwardHeaders: Record<string, string | string[]> = {};
    for (const [key, value] of Object.entries(req.headers)) {
      const lower = key.toLowerCase();
      if (value !== undefined && !HOP_BY_HOP_HEADERS.has(lower)) {
        forwardHeaders[key] = value;
      }
    }
    forwardHeaders.host = `${PYTHON_HOST}:${PYTHON_PORT}`;

    const proxyReq = http.request(
      {
        host: PYTHON_HOST,
        port: PYTHON_PORT,
        method: req.method,
        path: targetPath,
        headers: forwardHeaders,
      },
      (proxyRes) => {
        res.status(proxyRes.statusCode || 502);
        for (const [key, value] of Object.entries(proxyRes.headers)) {
          if (value !== undefined && !HOP_BY_HOP_HEADERS.has(key.toLowerCase())) {
            res.setHeader(key, value);
          }
        }
        proxyRes.pipe(res, { end: true });
      }
    );

    proxyReq.on('error', (err) => {
      if (!res.headersSent) {
        res.status(503).json({
          error: 'backend_unreachable',
          detail: `Python backend is unavailable (${err.message}).`,
        });
      } else if (!res.writableEnded) {
        res.end();
      }
    });

    res.on('close', () => {
      if (!res.writableEnded && !proxyReq.destroyed) {
        proxyReq.destroy();
      }
    });

    req.pipe(proxyReq, { end: true });
  });

  if (IS_PROD) {
    const distDir = path.join(__dirname, 'dist');
    app.use(express.static(distDir));
    app.get('*', (_req, res) => {
      res.sendFile(path.join(distDir, 'index.html'));
    });
  } else {
    const { createServer: createViteServer } = await import('vite');
    const vite = await createViteServer({
      server: { middlewareMode: true },
      appType: 'spa',
    });
    app.use(vite.middlewares);
  }

  const server = http.createServer(app);

  const configuredOrigins = new Set<string>(
    (process.env.BUDDY_ALLOW_ORIGINS || '')
      .split(',')
      .map((s) => s.trim().toLowerCase())
      .filter(Boolean)
  );
  if (process.env.APP_URL) {
    try {
      configuredOrigins.add(new URL(process.env.APP_URL).origin.toLowerCase());
    } catch {
      // Ignore malformed APP_URL
    }
  }

  function isWebSocketOriginAllowed(req: http.IncomingMessage): boolean {
    const rawOrigin = req.headers.origin;
    if (!rawOrigin) return true;
    try {
      const parsed = new URL(rawOrigin);
      const originLower = parsed.origin.toLowerCase();
      if (configuredOrigins.has(originLower)) return true;
      const reqHost = (req.headers.host || '').toLowerCase();
      if (reqHost && parsed.host.toLowerCase() === reqHost) return true;
      const hostname = parsed.hostname.toLowerCase();
      if (hostname === 'localhost' || hostname === '127.0.0.1') return true;
      return false;
    } catch {
      return false;
    }
  }

  // Proxy WebSocket /ws/* upgrades directly to FastAPI
  server.on('upgrade', (req, socket, head) => {
    const url = req.url || '';
    if (!url.startsWith('/ws/')) {
      socket.destroy();
      return;
    }

    if (!isWebSocketOriginAllowed(req)) {
      try {
        socket.write('HTTP/1.1 403 Forbidden\r\nConnection: close\r\n\r\n');
      } catch {
        // Ignore socket write errors
      }
      socket.destroy();
      return;
    }

    const upstream = net.connect(PYTHON_PORT, PYTHON_HOST, () => {
      const headerLines: string[] = [`${req.method || 'GET'} ${url} HTTP/${req.httpVersion || '1.1'}`];
      const rawHeaders = req.rawHeaders;
      for (let i = 0; i < rawHeaders.length; i += 2) {
        const name = rawHeaders[i];
        const value = rawHeaders[i + 1];
        if (name.toLowerCase() === 'host') {
          headerLines.push(`Host: ${PYTHON_HOST}:${PYTHON_PORT}`);
        } else {
          headerLines.push(`${name}: ${value}`);
        }
      }
      headerLines.push('', '');
      upstream.write(headerLines.join('\r\n'));
      if (head && head.length > 0) {
        upstream.write(head);
      }
      socket.pipe(upstream);
      upstream.pipe(socket);
    });

    upstream.on('error', () => {
      try {
        socket.write('HTTP/1.1 503 Service Unavailable\r\nConnection: close\r\n\r\n');
      } catch {
        // Ignore socket write errors
      }
      socket.destroy();
    });

    upstream.on('close', () => {
      if (!socket.destroyed) socket.destroy();
    });

    socket.on('error', () => {
      if (!upstream.destroyed) upstream.destroy();
    });

    socket.on('close', () => {
      if (!upstream.destroyed) upstream.destroy();
    });
  });

  server.listen(SERVER_PORT, '0.0.0.0', () => {
    console.log(
      `[server] Buddy AI web host listening on http://0.0.0.0:${SERVER_PORT} (FastAPI upstream ${PYTHON_HOST}:${PYTHON_PORT})`
    );
  });

  const handleShutdown = async () => {
    await stopPythonBackend();
    server.close(() => {
      process.exit(0);
    });
  };

  process.once('SIGINT', handleShutdown);
  process.once('SIGTERM', handleShutdown);
}

bootstrap().catch(async (err) => {
  console.error('[server] Fatal startup error:', err);
  await stopPythonBackend();
  process.exit(1);
});
