# Buddy AI

A local desktop-oriented AI assistant featuring a dark-glass conversational dashboard (React 19 + Vite + Express) paired with a Python FastAPI backend for persistent SQLite storage, encrypted credential management, streaming Google Gemini intelligence, and customizable REST AI endpoints.

## Architecture Overview

- **Frontend (`src/`)**: React 19, TypeScript, Tailwind CSS v4, Lucide icons, and a WebGL/2D fallback `FluidOrbCanvas`. Views other than the main dashboard (`SettingsView`, `ActivityLogsView`, `ScreenAnalyzeView`) are code-split via `React.lazy`.
- **Node Web & Proxy Host (`server.ts`)**: Express server running on port `3000` (Vite middleware in development, static `dist/` in production). Streams `/api/*` requests and proxies `/ws/*` WebSocket upgrades to the FastAPI backend, spawns/recovers `backend/.venv` automatically, and enforces defense-in-depth HTTP headers and WebSocket origin verification.
- **Python FastAPI Backend (`backend/`)**:
  - `app.py`: REST endpoints, SSE chat streaming (`/api/chat/send`, `/api/chat/retry`), WebSocket state synchronization (`/ws/state`), and lifecycle management.
  - `database.py`: SQLite WAL persistence (`schema_migrations`, preferences, activity logs capped at 2,000 newest entries, runtime state, credential metadata, conversations/messages, memory foundations, and SQL-aggregated usage metrics).
  - `credentials.py`: Uses the OS Credential Manager (`keyring`) with an optional Fernet-encrypted local vault fallback (`credentials.vault.enc` / `credentials.vault.key`) protected by strict file permissions.
  - `ai/`: Official `google-genai` SDK integration (`gemini_provider.py`), flexible REST adapter (`custom_provider.py`), per-conversation context compaction (`context_manager.py`), duplicate/cancellation tracking (`request_manager.py`), and SSRF/header/URL validation (`security.py`).

## Prerequisites

- **Node.js 20+** (or compatible runtime with `npm` / `tsx`)
- **Python 3.11+**

## Environment Configuration

Copy `.env.example` to `.env` if you need custom ports, storage paths, or proxy origins (no secrets are required in `.env`; API keys are entered securely inside the app's **Settings** screen):

```bash
cp .env.example .env
```

Available variables in `.env.example`:

- `PORT`: Node/Express host port (default `3000`)
- `BUDDY_HOST` / `BUDDY_PORT`: Python FastAPI bind host/port (defaults `127.0.0.1` / `8001`)
- `BUDDY_DATA_DIR`: Overrides the local SQLite database and encrypted vault directory
- `BUDDY_ALLOW_ORIGINS`: Comma-separated allowed CORS and WebSocket origins
- `BUDDY_ALLOW_VAULT_FALLBACK`: Enable encrypted Fernet vault fallback when OS keyring is unavailable (`true` / `false`)
- `BUDDY_SKIP_SPAWN_PYTHON`: Set to `1` only when launching the Python backend manually

## Setup & Running Locally

1. **Install Node dependencies**:
   ```bash
   npm install
   ```
2. **Create and populate the Python backend virtual environment** (optional—`server.ts` also auto-bootstraps `backend/.venv` on first start):
   ```bash
   python3 -m venv backend/.venv
   backend/.venv/bin/pip install -r backend/requirements.txt
   ```
3. **Start the development server** (starts both Express + Vite on port `3000` and FastAPI on port `8001`):
   ```bash
   npm run dev
   ```
   Open `http://localhost:3000`.

## Running Tests & Quality Checks

- **Backend test suite (`pytest`)**:
  ```bash
  backend/.venv/bin/python -m pytest -v backend/tests/
  ```
- **TypeScript type-check**:
  ```bash
  npm run lint
  ```
- **Frontend production bundle**:
  ```bash
  npm run build
  ```

## Production Build & Start

```bash
npm run build
NODE_ENV=production npm start
```

Before deploying behind a reverse proxy or public URL, set `APP_URL` and/or `BUDDY_ALLOW_ORIGINS` to the exact origins allowed to access the API and WebSocket endpoints.
