# Changelog

## Audit & Hardening Pass (2026-12-18)

### Security & Reliability Fixes
- **WebSocket Origin Verification**: Enforced browser `Origin` validation on both Express `/ws/*` upgrade handling (`server.ts`) and FastAPI `/ws/state` (`backend/app.py`), blocking cross-site WebSocket requests while honoring `APP_URL`, `BUDDY_ALLOW_ORIGINS`, and same-host origins.
- **Save-Time Custom Endpoint & Header Validation**: `PUT /api/settings` now validates `customApi.baseUrl` and `customApi.customAuthHeader` before saving, returning HTTP `422` immediately for blocked private/metadata URLs, embedded credentials, non-HTTP schemes, or reserved HTTP headers.
- **Defense-in-Depth HTTP Headers**: Disabled `X-Powered-By` in Express and added `X-Content-Type-Options: nosniff`, `Referrer-Policy: strict-origin-when-cross-origin`, and `Permissions-Policy` while keeping embedded iframe compatibility intact.
- **SSE Stream Completion Guard**: Updated `readSseStream` (`src/services/backendClient.ts`) to flush trailing UTF-8 bytes/buffers on EOF and emit an explicit `stream_interrupted` error if a stream disconnects without a terminal event.
- **Unique Provider Test Request IDs**: Replaced latency-derived `request_id` values in `backend/providers.py` with UUIDs so repeated provider checks never collide.
- **Bounded Request Manager & Canvas Lifecycle**: Replaced bulk clearing of recent request IDs with a bounded FIFO `deque` (`backend/ai/request_manager.py`), added WebGL context-loss fallback and tab-visibility RAF throttling in `FluidOrbCanvas.tsx` and `MicButtonWithRings.tsx`, and added a root React `ErrorBoundary`.
- **Environment Template**: Documented optional server/backend variables cleanly in `.env.example` without hardcoded secrets.

### Performance, UX & Accessibility Improvements
- **SQLite Optimizations**: Moved `PRAGMA journal_mode=WAL` to initialization only, added an index on `conversations(updated_at DESC)`, capped `activity_logs` retention to the newest 2,000 rows, and pushed `get_usage_summary()` aggregation into SQL (`GROUP BY` + `LIMIT 20`).
- **Route Code-Splitting**: Lazy-loaded `SettingsView`, `ActivityLogsView`, and `ScreenAnalyzeView` in `src/App.tsx`.
- **UI & Accessibility Polish**: Added `BoundedNumberInput` for smooth numeric editing on settings inputs, accessible error states (`aria-invalid`, `aria-describedby`, `role="alert"`), `Escape`-to-close on the conversation drawer, `Enter`-to-submit on target window capture, offline guard on `Clear Logs`, and `scope="col"` table headers.
- **Tests & Docs**: Added `backend/tests/test_audit_hardening.py`, `README.md`, `CHANGELOG.md`, and `walkthrough.md`.

## Phase 3 — AI Brain & Custom API Integration
- Integrated official `google-genai` SDK (`GeminiProvider`), flexible custom REST adapter (`CustomAPIProvider`), per-conversation context compaction (`ContextManager`), active request/cancellation handling (`AIRequestManager`), SSE streaming chat, and real SQLite usage monitoring.

## Phase 2 — Backend Foundation
- Built FastAPI backend (`backend/app.py`), SQLite persistence (`backend/database.py`), OS keyring + Fernet encrypted vault (`backend/credentials.py`), state/Emergency Stop management (`backend/state_manager.py`), and Express dev/prod proxy (`server.ts`).

## Phase 1 — Dashboard UI
- Built dark-glass Buddy AI desktop interface (`MainDashboard`, `SettingsView`, `ActivityLogsView`, `ScreenAnalyzeView`) with fluid orb visualizer and microphone controls.
