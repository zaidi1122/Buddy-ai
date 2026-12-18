# Security Summary

**Reviewed Files**: 26
**Issues Resolved**: 4

### Issues Resolved
| Area | File | Line | What Was Happening | Impact | Status | How It Was Fixed |
|---|---|---|---|---|---|---|
| Cross-Site WebSocket Access | `server.ts`, `backend/app.py` | 355, 907 | WebSocket upgrades to `/ws/state` did not verify the browser `Origin` header, allowing untrusted external websites to subscribe to live assistant state and logs if reachable locally. | High | Fixed | Added `isWebSocketOriginAllowed` in the Node proxy (`403 Forbidden`) and normalized `Origin` validation in FastAPI (`1008` policy close) against `BUDDY_ALLOW_ORIGINS`, `APP_URL`, and same-host origins. |
| Save-Time Endpoint & Header Validation | `backend/app.py`, `backend/ai/security.py` | 658, 118 | Custom API endpoint URLs and custom auth header names were checked when sending requests, so blocked metadata/private addresses or reserved HTTP headers could still be saved in Settings first. | Medium | Fixed | Enforced `validate_custom_endpoint_url(..., resolve_dns=False)` and `validate_custom_header_name(...)` inside `PUT /api/settings`, returning HTTP `422` immediately before writing preferences. |
| Missing HTTP Hardening Headers | `server.ts`, `backend/app.py` | 253, 204 | Express exposed `X-Powered-By`, and responses lacked baseline MIME-sniffing and referrer protections. | Low | Fixed | Disabled `X-Powered-By` and added `X-Content-Type-Options: nosniff`, `Referrer-Policy: strict-origin-when-cross-origin`, and `Permissions-Policy` while keeping iframe embedding compatible. |
| Colliding Usage Request IDs | `backend/providers.py` | 234, 301 | Connection tests generated `request_id` strings from millisecond latency (`test-gemini-<ms>`), risking duplicate request identifiers across repeated tests. | Low | Fixed | Replaced latency-based IDs with unique UUID fragments (`uuid.uuid4().hex[:12]`). |

### Safeguards Verified
| Area | File | How It's Protected |
|---|---|---|
| Credential Storage & Masking | `backend/credentials.py`, `backend/database.py` | API keys are stored in the OS credential manager or Fernet-encrypted local vault (`0600` permissions), never in plain `localStorage` or preference rows, and scrubbed via `redact_secrets` before logs or error payloads are saved. |
| Outbound Request Safety | `backend/ai/security.py`, `backend/ai/custom_provider.py` | Outbound custom endpoints restrict schemes to `http`/`https`, strip embedded URL credentials, block loopback/private/cloud-metadata IP ranges unless local endpoints are explicitly enabled, and block redirects to private targets. |
| SQLite Queries & Retention | `backend/database.py` | All queries use parameterized `?` placeholders, schema migrations run transactionally, and `activity_logs` prunes old records automatically past 2,000 entries. |
| UI Rendering & Error Handling | `src/components/MainDashboard.tsx`, `src/components/ErrorBoundary.tsx` | All assistant replies and error messages render through React's text bindings without raw HTML injection, guarded by a root `ErrorBoundary`. |
| Package Dependencies | `package.json`, `bun.lock` | `bun audit` verified 0 known vulnerabilities across 258 installed packages. |

---

## PoC Verification

### 1. Cross-Site WebSocket Origin Rejection

#### Summary
| Field | Value |
|---|---|
| Issue Type | Cross-Site WebSocket Access |
| Impact | High |
| Affected File | `server.ts:355` and `backend/app.py:907` |
| Test Scenario | Opening `/ws/state` with `Origin: https://evil.example` vs legitimate `Origin: http://localhost:3000` |

#### How It Was Fixed
Both the Express upgrade proxy (`isWebSocketOriginAllowed`) and the FastAPI `/ws/state` handler parse and normalize the `Origin` header, rejecting untrusted third-party origins while permitting configured local/preview origins (`BUDDY_ALLOW_ORIGINS`, `APP_URL`, or matching `Host`).

#### Step-by-Step Trace
| Step | What Happens in the Code | Outcome |
|---|---|---|
| 1 | WebSocket upgrade request reaches `server.ts:373` with `Origin: https://evil.example` | `isWebSocketOriginAllowed(req)` evaluates origin against allowed list |
| 2 | Origin is neither in `configuredOrigins`, nor matching `req.headers.host`, nor `localhost`/`127.0.0.1` | Node proxy writes `HTTP/1.1 403 Forbidden` and destroys socket (`server.ts:380`) |
| 3 | Direct FastAPI connection in unit tests with `Origin: https://evil.example` hits `backend/app.py:908` | Rejected with WebSocket close code `1008`; valid `http://localhost:3000` receives `101 Switching Protocols` and `snapshot` |

#### Conclusion
**Fix Verified** - Verified via `test_websocket_origin_enforcement` (`pytest`) and live port `3000` socket test (`101 Switching Protocols` for `http://localhost:3000`, `403 Forbidden` for `https://evil.example`).

---

### 2. Blocked Metadata URLs & Reserved Headers on Settings Save

#### Summary
| Field | Value |
|---|---|
| Issue Type | Unvalidated Outbound Endpoint & Reserved Header Configuration |
| Impact | Medium |
| Affected File | `backend/app.py:658` and `backend/ai/security.py:118` |
| Test Scenario | `PUT /api/settings` with `baseUrl: "http://169.254.169.254/latest/meta-data/"` and `customAuthHeader: "Cookie"` |

#### How It Was Fixed
`update_settings` invokes `validate_custom_endpoint_url(..., resolve_dns=False)` and `validate_custom_header_name(...)` before persisting settings to SQLite.

#### Step-by-Step Trace
| Step | What Happens in the Code | Outcome |
|---|---|---|
| 1 | `PUT /api/settings` receives `customApi` payload at `backend/app.py:638` | Request schema validated |
| 2 | `backend/app.py:661` calls `validate_custom_endpoint_url` / `backend/app.py:673` calls `validate_custom_header_name` | Link-local metadata IPs, embedded credentials, non-HTTP schemes, and reserved headers raise `AIProviderError` |
| 3 | FastAPI converts error to HTTP `422` at `backend/app.py:667` / `675` before `db.save_preferences_section` runs | Unsafe configuration rejected cleanly without touching SQLite |

#### Conclusion
**Fix Verified** - Verified via `test_settings_put_blocks_ssrf_urls_and_reserved_headers` (`pytest`) and live port `3000` `PUT /api/settings` requests returning `422` for both `http://169.254.169.254/latest/meta-data/` and `Cookie`.
