from __future__ import annotations

import json
import re
import sqlite3
import threading
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator, Optional

from pydantic import ValidationError

from .models import (
    ActivityLogEntry,
    AiBrainPreferences,
    AssistantState,
    AutomationPreferences,
    BuddyPreferences,
    ConversationDetail,
    ConversationMessageRecord,
    ConversationSummary,
    CredentialProviderKey,
    CustomApiPreferences,
    DatabaseHealth,
    GeneralPreferences,
    LogCategory,
    LogStatus,
    SttPreferences,
    TtsPreferences,
    UsageEventRecord,
    UsageProviderStats,
    UsageSummaryResponse,
    VoicePreferences,
)

SCHEMA_VERSION = 2

_SECRET_PATTERNS = [
    re.compile(r"(AIza[0-9A-Za-z_\-]{10,})"),
    re.compile(r"(sk-[0-9A-Za-z_\-]{8,})"),
    re.compile(r"(gsk_[0-9A-Za-z_\-]{8,})"),
    re.compile(r"(xi-[0-9A-Za-z_\-]{8,})"),
    re.compile(r"(?i)(Bearer\s+)([A-Za-z0-9\-._~+/]+=*)"),
    re.compile(r"(?i)([?&](?:api[_-]?key|key|token|secret)=)([^&\s\"']+)"),
    re.compile(r"(?i)((?:x-api-key|xi-api-key|ocp-apim-subscription-key|api[_-]?key|token|secret|password|authorization)\s*[=:]\s*)([^\s,;\"']+)"),
]


def redact_secrets(text: Optional[str]) -> Optional[str]:
    """Scrub token/key-like substrings before storing logs or error messages."""
    if text is None:
        return None
    cleaned = text
    for pattern in _SECRET_PATTERNS:
        if pattern.groups == 2:
            cleaned = pattern.sub(r"\1[REDACTED]", cleaned)
        else:
            cleaned = pattern.sub("[REDACTED_CREDENTIAL]", cleaned)
    return cleaned


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def format_display_time(dt: Optional[datetime] = None) -> str:
    target = dt or datetime.now()
    return target.strftime("%H:%M:%S")


class DatabaseError(RuntimeError):
    """Raised when persistent SQLite storage encounters an operational failure."""


class DatabaseManager:
    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path
        self._lock = threading.RLock()
        self._initialized = False
        self._init_error: Optional[str] = None

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        with self._lock:
            self.db_path.parent.mkdir(parents=True, exist_ok=True)
            conn = sqlite3.connect(
                str(self.db_path),
                timeout=10.0,
                isolation_level=None,
                check_same_thread=False,
            )
            conn.row_factory = sqlite3.Row
            try:
                conn.execute("PRAGMA foreign_keys=ON;")
                conn.execute("PRAGMA busy_timeout=5000;")
                yield conn
            finally:
                conn.close()

    @contextmanager
    def _transaction(self) -> Iterator[sqlite3.Connection]:
        with self._connect() as conn:
            conn.execute("BEGIN")
            try:
                yield conn
                conn.execute("COMMIT")
            except Exception:
                try:
                    conn.execute("ROLLBACK")
                except sqlite3.Error:
                    pass
                raise

    def _table_columns(self, conn: sqlite3.Connection, table_name: str) -> set[str]:
        rows = conn.execute(f"PRAGMA table_info({table_name})").fetchall()
        return {str(r["name"]) for r in rows}

    def initialize(self) -> None:
        """Create/migrate SQLite schema safely up to SCHEMA_VERSION = 2."""
        try:
            with self._connect() as init_conn:
                init_conn.execute("PRAGMA journal_mode=WAL;")
            with self._transaction() as conn:
                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS schema_migrations (
                        version INTEGER PRIMARY KEY,
                        applied_at TEXT NOT NULL,
                        description TEXT NOT NULL
                    )
                    """
                )
                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS app_preferences (
                        section TEXT PRIMARY KEY,
                        payload_json TEXT NOT NULL,
                        updated_at TEXT NOT NULL
                    )
                    """
                )
                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS activity_logs (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        entry_uid TEXT NOT NULL UNIQUE,
                        timestamp_iso TEXT NOT NULL,
                        timestamp_display TEXT NOT NULL,
                        category TEXT NOT NULL,
                        message TEXT NOT NULL,
                        status TEXT NOT NULL,
                        error_detail TEXT
                    )
                    """
                )
                conn.execute(
                    """
                    CREATE INDEX IF NOT EXISTS idx_activity_logs_id_desc
                    ON activity_logs(id DESC)
                    """
                )
                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS assistant_runtime_state (
                        id INTEGER PRIMARY KEY CHECK (id = 1),
                        state TEXT NOT NULL,
                        mic_enabled INTEGER NOT NULL,
                        emergency_stopped INTEGER NOT NULL,
                        status_message TEXT NOT NULL,
                        emergency_reason TEXT,
                        updated_at TEXT NOT NULL
                    )
                    """
                )
                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS config_metadata (
                        provider_key TEXT PRIMARY KEY,
                        configured INTEGER NOT NULL DEFAULT 0,
                        masked_preview TEXT,
                        last_tested_at TEXT,
                        last_test_status TEXT,
                        last_test_detail TEXT,
                        updated_at TEXT NOT NULL
                    )
                    """
                )
                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS conversations (
                        id TEXT PRIMARY KEY,
                        title TEXT NOT NULL,
                        provider TEXT,
                        model TEXT,
                        summary TEXT,
                        summary_upto_msg_id INTEGER NOT NULL DEFAULT 0,
                        created_at TEXT NOT NULL,
                        updated_at TEXT NOT NULL
                    )
                    """
                )
                # Migrate Phase 2 v1 conversations table if needed
                conv_cols = self._table_columns(conn, "conversations")
                if "model" not in conv_cols:
                    conn.execute("ALTER TABLE conversations ADD COLUMN model TEXT")
                if "summary" not in conv_cols:
                    conn.execute("ALTER TABLE conversations ADD COLUMN summary TEXT")
                if "summary_upto_msg_id" not in conv_cols:
                    conn.execute(
                        "ALTER TABLE conversations ADD COLUMN summary_upto_msg_id INTEGER NOT NULL DEFAULT 0"
                    )

                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS conversation_messages (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        message_uid TEXT,
                        conversation_id TEXT NOT NULL,
                        role TEXT NOT NULL,
                        content TEXT NOT NULL,
                        provider TEXT,
                        model TEXT,
                        status TEXT NOT NULL DEFAULT 'completed',
                        error_code TEXT,
                        error_detail TEXT,
                        input_tokens INTEGER,
                        output_tokens INTEGER,
                        total_tokens INTEGER,
                        latency_ms INTEGER,
                        created_at TEXT NOT NULL,
                        FOREIGN KEY(conversation_id) REFERENCES conversations(id) ON DELETE CASCADE
                    )
                    """
                )
                # Migrate Phase 2 v1 conversation_messages table if needed
                msg_cols = self._table_columns(conn, "conversation_messages")
                for col_name, col_def in (
                    ("message_uid", "TEXT"),
                    ("provider", "TEXT"),
                    ("model", "TEXT"),
                    ("status", "TEXT NOT NULL DEFAULT 'completed'"),
                    ("error_code", "TEXT"),
                    ("error_detail", "TEXT"),
                    ("input_tokens", "INTEGER"),
                    ("output_tokens", "INTEGER"),
                    ("total_tokens", "INTEGER"),
                    ("latency_ms", "INTEGER"),
                ):
                    if col_name not in msg_cols:
                        conn.execute(
                            f"ALTER TABLE conversation_messages ADD COLUMN {col_name} {col_def}"
                        )

                conn.execute(
                    """
                    CREATE INDEX IF NOT EXISTS idx_conv_messages_conv_id
                    ON conversation_messages(conversation_id, id ASC)
                    """
                )
                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS memory_records (
                        id TEXT PRIMARY KEY,
                        category TEXT NOT NULL,
                        content TEXT NOT NULL,
                        user_approved INTEGER NOT NULL DEFAULT 0,
                        source TEXT NOT NULL DEFAULT 'manual',
                        created_at TEXT NOT NULL,
                        updated_at TEXT NOT NULL
                    )
                    """
                )
                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS usage_events (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        event_uid TEXT NOT NULL UNIQUE,
                        request_id TEXT NOT NULL,
                        conversation_id TEXT,
                        provider TEXT NOT NULL,
                        model TEXT,
                        operation TEXT NOT NULL,
                        status TEXT NOT NULL,
                        error_category TEXT,
                        input_tokens INTEGER,
                        output_tokens INTEGER,
                        total_tokens INTEGER,
                        latency_ms INTEGER,
                        created_at TEXT NOT NULL
                    )
                    """
                )
                conn.execute(
                    """
                    CREATE INDEX IF NOT EXISTS idx_usage_events_id_desc
                    ON usage_events(id DESC)
                    """
                )
                conn.execute(
                    """
                    CREATE INDEX IF NOT EXISTS idx_conversations_updated_desc
                    ON conversations(updated_at DESC)
                    """
                )

                for ver, desc in (
                    (
                        1,
                        "Phase 2 foundation schema (preferences, logs, runtime state, metadata, conversation/memory foundations)",
                    ),
                    (
                        2,
                        "Phase 3 AI Brain schema (conversation summaries, rich message metadata, usage events)",
                    ),
                ):
                    row = conn.execute(
                        "SELECT version FROM schema_migrations WHERE version = ?",
                        (ver,),
                    ).fetchone()
                    if row is None:
                        conn.execute(
                            """
                            INSERT INTO schema_migrations (version, applied_at, description)
                            VALUES (?, ?, ?)
                            """,
                            (ver, utc_now_iso(), desc),
                        )
                conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
            self._initialized = True
            self._init_error = None
        except sqlite3.Error as exc:
            self._initialized = False
            self._init_error = str(exc)
            raise DatabaseError(f"SQLite initialization failed: {exc}") from exc

    def check_health(self) -> DatabaseHealth:
        try:
            with self._connect() as conn:
                conn.execute("SELECT 1").fetchone()
                version_row = conn.execute("PRAGMA user_version").fetchone()
                version = int(version_row[0]) if version_row else 0
                return DatabaseHealth(
                    available=True,
                    schema_version=version,
                    path=str(self.db_path),
                    error=None,
                )
        except Exception as exc:
            return DatabaseHealth(
                available=False,
                schema_version=0,
                path=str(self.db_path),
                error=redact_secrets(str(exc)),
            )

    def load_preferences(self) -> tuple[BuddyPreferences, list[str]]:
        """Load non-secret settings per section, safely recovering from corrupted rows."""
        defaults = BuddyPreferences()
        warnings: list[str] = []
        section_models: dict[str, Any] = {
            "aiBrain": AiBrainPreferences,
            "stt": SttPreferences,
            "tts": TtsPreferences,
            "customApi": CustomApiPreferences,
            "general": GeneralPreferences,
            "voice": VoicePreferences,
            "automation": AutomationPreferences,
        }
        resolved: dict[str, Any] = {
            "aiBrain": defaults.aiBrain,
            "stt": defaults.stt,
            "tts": defaults.tts,
            "customApi": defaults.customApi,
            "general": defaults.general,
            "voice": defaults.voice,
            "automation": defaults.automation,
        }

        try:
            with self._connect() as conn:
                rows = conn.execute(
                    "SELECT section, payload_json FROM app_preferences"
                ).fetchall()
        except sqlite3.Error as exc:
            raise DatabaseError(f"Failed to read preferences from SQLite: {exc}") from exc

        for row in rows:
            section = str(row["section"])
            if section not in section_models:
                continue
            model_cls = section_models[section]
            try:
                raw_obj = json.loads(row["payload_json"])
                if not isinstance(raw_obj, dict):
                    raise ValueError("Preference payload is not a JSON object.")
                for forbidden in ("apiKey", "geminiApiKey", "groqApiKey", "api_key"):
                    raw_obj.pop(forbidden, None)
                if section == "aiBrain" and raw_obj.get("geminiModel") in (
                    "gemini-2.5-flash",
                    "gemini-2.0-flash",
                    "gemini-2.5-pro",
                ):
                    raw_obj["geminiModel"] = "gemini-3.5-flash-lite"
                resolved[section] = model_cls.model_validate(raw_obj)
            except (json.JSONDecodeError, ValidationError, ValueError, TypeError) as exc:
                warnings.append(
                    f"Corrupted settings detected in '{section}'; restored section defaults ({exc})."
                )

        return BuddyPreferences(**resolved), warnings

    def save_preferences_section(self, section: str, payload: dict[str, Any]) -> None:
        clean_payload = dict(payload)
        for forbidden in ("apiKey", "geminiApiKey", "groqApiKey", "api_key"):
            clean_payload.pop(forbidden, None)
        now = utc_now_iso()
        serialized = json.dumps(clean_payload, separators=(",", ":"))
        try:
            with self._transaction() as conn:
                conn.execute(
                    """
                    INSERT INTO app_preferences (section, payload_json, updated_at)
                    VALUES (?, ?, ?)
                    ON CONFLICT(section) DO UPDATE SET
                        payload_json = excluded.payload_json,
                        updated_at = excluded.updated_at
                    """,
                    (section, serialized, now),
                )
        except sqlite3.Error as exc:
            raise DatabaseError(f"Failed to save settings section '{section}': {exc}") from exc

    def save_all_preferences(self, prefs: BuddyPreferences) -> None:
        sections = {
            "aiBrain": prefs.aiBrain.model_dump(mode="json"),
            "stt": prefs.stt.model_dump(mode="json"),
            "tts": prefs.tts.model_dump(mode="json"),
            "customApi": prefs.customApi.model_dump(mode="json"),
            "general": prefs.general.model_dump(mode="json"),
            "voice": prefs.voice.model_dump(mode="json"),
            "automation": prefs.automation.model_dump(mode="json"),
        }
        now = utc_now_iso()
        try:
            with self._transaction() as conn:
                for section, payload in sections.items():
                    conn.execute(
                        """
                        INSERT INTO app_preferences (section, payload_json, updated_at)
                        VALUES (?, ?, ?)
                        ON CONFLICT(section) DO UPDATE SET
                            payload_json = excluded.payload_json,
                            updated_at = excluded.updated_at
                        """,
                        (section, json.dumps(payload, separators=(",", ":")), now),
                    )
        except sqlite3.Error as exc:
            raise DatabaseError(f"Failed to save preferences: {exc}") from exc

    def reset_preferences(self) -> BuddyPreferences:
        defaults = BuddyPreferences()
        self.save_all_preferences(defaults)
        return defaults

    def get_runtime_state(self) -> Optional[dict[str, Any]]:
        try:
            with self._connect() as conn:
                row = conn.execute(
                    """
                    SELECT state, mic_enabled, emergency_stopped, status_message, emergency_reason, updated_at
                    FROM assistant_runtime_state WHERE id = 1
                    """
                ).fetchone()
                if row is None:
                    return None
                return {
                    "state": str(row["state"]),
                    "mic_enabled": bool(row["mic_enabled"]),
                    "emergency_stopped": bool(row["emergency_stopped"]),
                    "status_message": str(row["status_message"]),
                    "emergency_reason": row["emergency_reason"],
                    "updated_at": str(row["updated_at"]),
                }
        except sqlite3.Error as exc:
            raise DatabaseError(f"Failed to read runtime state: {exc}") from exc

    def save_runtime_state(
        self,
        *,
        state: AssistantState,
        mic_enabled: bool,
        emergency_stopped: bool,
        status_message: str,
        emergency_reason: Optional[str],
        updated_at: str,
    ) -> None:
        try:
            with self._transaction() as conn:
                conn.execute(
                    """
                    INSERT INTO assistant_runtime_state (
                        id, state, mic_enabled, emergency_stopped, status_message, emergency_reason, updated_at
                    ) VALUES (1, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(id) DO UPDATE SET
                        state = excluded.state,
                        mic_enabled = excluded.mic_enabled,
                        emergency_stopped = excluded.emergency_stopped,
                        status_message = excluded.status_message,
                        emergency_reason = excluded.emergency_reason,
                        updated_at = excluded.updated_at
                    """,
                    (
                        state.value,
                        1 if mic_enabled else 0,
                        1 if emergency_stopped else 0,
                        redact_secrets(status_message) or "",
                        redact_secrets(emergency_reason),
                        updated_at,
                    ),
                )
        except sqlite3.Error as exc:
            raise DatabaseError(f"Failed to persist runtime state: {exc}") from exc

    def add_log(
        self,
        *,
        category: LogCategory,
        message: str,
        status: LogStatus = LogStatus.INFO,
        error_detail: Optional[str] = None,
    ) -> ActivityLogEntry:
        entry_uid = str(uuid.uuid4())
        now_dt = datetime.now()
        ts_iso = utc_now_iso()
        ts_disp = format_display_time(now_dt)
        safe_message = redact_secrets(message) or ""
        safe_error = redact_secrets(error_detail)

        try:
            with self._transaction() as conn:
                conn.execute(
                    """
                    INSERT INTO activity_logs (
                        entry_uid, timestamp_iso, timestamp_display, category, message, status, error_detail
                    ) VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        entry_uid,
                        ts_iso,
                        ts_disp,
                        category.value,
                        safe_message,
                        status.value,
                        safe_error,
                    ),
                )
                conn.execute(
                    """
                    DELETE FROM activity_logs
                    WHERE id <= (
                        SELECT id FROM activity_logs
                        ORDER BY id DESC
                        LIMIT 1 OFFSET 2000
                    )
                    """
                )
        except sqlite3.Error as exc:
            raise DatabaseError(f"Failed to write activity log: {exc}") from exc

        return ActivityLogEntry(
            id=entry_uid,
            timestamp=ts_disp,
            timestamp_iso=ts_iso,
            category=category,
            message=safe_message,
            status=status,
            error_detail=safe_error,
        )

    def list_logs(
        self,
        *,
        limit: int = 200,
        category: Optional[LogCategory] = None,
        status: Optional[LogStatus] = None,
        search: Optional[str] = None,
    ) -> list[ActivityLogEntry]:
        clauses: list[str] = []
        params: list[Any] = []
        if category is not None:
            clauses.append("category = ?")
            params.append(category.value)
        if status is not None:
            clauses.append("status = ?")
            params.append(status.value)
        if search and search.strip():
            q = f"%{search.strip()}%"
            clauses.append("(message LIKE ? OR COALESCE(error_detail, '') LIKE ? OR category LIKE ?)")
            params.extend([q, q, q])

        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        safe_limit = max(1, min(limit, 500))
        params.append(safe_limit)

        try:
            with self._connect() as conn:
                rows = conn.execute(
                    f"""
                    SELECT entry_uid, timestamp_iso, timestamp_display, category, message, status, error_detail
                    FROM activity_logs
                    {where_sql}
                    ORDER BY id DESC
                    LIMIT ?
                    """,
                    params,
                ).fetchall()
        except sqlite3.Error as exc:
            raise DatabaseError(f"Failed to query activity logs: {exc}") from exc

        entries: list[ActivityLogEntry] = []
        for row in rows:
            try:
                cat = LogCategory(row["category"])
            except ValueError:
                cat = LogCategory.SYSTEM
            try:
                st = LogStatus(row["status"])
            except ValueError:
                st = LogStatus.INFO
            entries.append(
                ActivityLogEntry(
                    id=str(row["entry_uid"]),
                    timestamp=str(row["timestamp_display"]),
                    timestamp_iso=str(row["timestamp_iso"]),
                    category=cat,
                    message=str(row["message"]),
                    status=st,
                    error_detail=row["error_detail"],
                )
            )
        return entries

    def clear_logs(self) -> int:
        try:
            with self._transaction() as conn:
                cursor = conn.execute("DELETE FROM activity_logs")
                deleted = cursor.rowcount if cursor.rowcount is not None else 0
                return deleted
        except sqlite3.Error as exc:
            raise DatabaseError(f"Failed to clear activity logs: {exc}") from exc

    def set_credential_metadata(
        self,
        *,
        provider: CredentialProviderKey,
        configured: bool,
        masked_preview: Optional[str],
    ) -> None:
        now = utc_now_iso()
        try:
            with self._transaction() as conn:
                conn.execute(
                    """
                    INSERT INTO config_metadata (
                        provider_key, configured, masked_preview, last_tested_at, last_test_status, last_test_detail, updated_at
                    ) VALUES (?, ?, ?, NULL, NULL, NULL, ?)
                    ON CONFLICT(provider_key) DO UPDATE SET
                        configured = excluded.configured,
                        masked_preview = excluded.masked_preview,
                        last_tested_at = NULL,
                        last_test_status = NULL,
                        last_test_detail = NULL,
                        updated_at = excluded.updated_at
                    """,
                    (provider.value, 1 if configured else 0, masked_preview, now),
                )
        except sqlite3.Error as exc:
            raise DatabaseError(f"Failed to update credential metadata: {exc}") from exc

    def get_all_credential_metadata(self) -> dict[str, dict[str, Any]]:
        try:
            with self._connect() as conn:
                rows = conn.execute(
                    """
                    SELECT provider_key, configured, masked_preview, last_tested_at, last_test_status, last_test_detail, updated_at
                    FROM config_metadata
                    """
                ).fetchall()
                return {
                    str(row["provider_key"]): {
                        "configured": bool(row["configured"]),
                        "masked_preview": row["masked_preview"],
                        "last_tested_at": row["last_tested_at"],
                        "last_test_status": row["last_test_status"],
                        "last_test_detail": row["last_test_detail"],
                        "updated_at": row["updated_at"],
                    }
                    for row in rows
                }
        except sqlite3.Error as exc:
            raise DatabaseError(f"Failed to load credential metadata: {exc}") from exc

    def record_provider_test_metadata(
        self,
        *,
        provider_key: str,
        status: str,
        detail: str,
    ) -> None:
        now = utc_now_iso()
        safe_detail = redact_secrets(detail) or ""
        try:
            with self._transaction() as conn:
                conn.execute(
                    """
                    INSERT INTO config_metadata (
                        provider_key, configured, last_tested_at, last_test_status, last_test_detail, updated_at
                    ) VALUES (?, 0, ?, ?, ?, ?)
                    ON CONFLICT(provider_key) DO UPDATE SET
                        last_tested_at = excluded.last_tested_at,
                        last_test_status = excluded.last_test_status,
                        last_test_detail = excluded.last_test_detail,
                        updated_at = excluded.updated_at
                    """,
                    (provider_key, now, status, safe_detail, now),
                )
        except sqlite3.Error as exc:
            raise DatabaseError(f"Failed to record provider check metadata: {exc}") from exc

    def invalidate_provider_test_metadata(self, provider_key: str) -> None:
        now = utc_now_iso()
        try:
            with self._transaction() as conn:
                conn.execute(
                    """
                    UPDATE config_metadata
                    SET last_test_status = NULL, last_test_detail = NULL, updated_at = ?
                    WHERE provider_key = ?
                    """,
                    (now, provider_key),
                )
        except sqlite3.Error as exc:
            raise DatabaseError(f"Failed to invalidate provider test status: {exc}") from exc

    # ---------------- Phase 3 Conversations & Messages ----------------

    def create_conversation(
        self,
        *,
        title: str = "New Conversation",
        provider: Optional[str] = None,
        model: Optional[str] = None,
    ) -> ConversationSummary:
        conv_id = str(uuid.uuid4())
        now = utc_now_iso()
        clean_title = (title or "New Conversation").strip()[:120] or "New Conversation"
        try:
            with self._transaction() as conn:
                conn.execute(
                    """
                    INSERT INTO conversations (id, title, provider, model, summary, summary_upto_msg_id, created_at, updated_at)
                    VALUES (?, ?, ?, ?, NULL, 0, ?, ?)
                    """,
                    (conv_id, clean_title, provider, model, now, now),
                )
        except sqlite3.Error as exc:
            raise DatabaseError(f"Failed to create conversation: {exc}") from exc
        return ConversationSummary(
            id=conv_id,
            title=clean_title,
            provider=provider,
            model=model,
            message_count=0,
            has_summary=False,
            created_at=now,
            updated_at=now,
        )

    def list_conversations(self, limit: int = 40) -> list[ConversationSummary]:
        safe_limit = max(1, min(limit, 100))
        try:
            with self._connect() as conn:
                rows = conn.execute(
                    """
                    SELECT
                        c.id,
                        c.title,
                        c.provider,
                        c.model,
                        c.summary,
                        c.created_at,
                        c.updated_at,
                        COUNT(m.id) AS message_count
                    FROM conversations c
                    LEFT JOIN conversation_messages m ON m.conversation_id = c.id
                    GROUP BY c.id
                    ORDER BY c.updated_at DESC
                    LIMIT ?
                    """,
                    (safe_limit,),
                ).fetchall()
        except sqlite3.Error as exc:
            raise DatabaseError(f"Failed to list conversations: {exc}") from exc

        return [
            ConversationSummary(
                id=str(row["id"]),
                title=str(row["title"]),
                provider=row["provider"],
                model=row["model"],
                message_count=int(row["message_count"] or 0),
                has_summary=bool(row["summary"]),
                created_at=str(row["created_at"]),
                updated_at=str(row["updated_at"]),
            )
            for row in rows
        ]

    def get_conversation_detail(self, conversation_id: str) -> Optional[ConversationDetail]:
        try:
            with self._connect() as conn:
                c_row = conn.execute(
                    """
                    SELECT id, title, provider, model, summary, summary_upto_msg_id, created_at, updated_at
                    FROM conversations
                    WHERE id = ?
                    """,
                    (conversation_id,),
                ).fetchone()
                if c_row is None:
                    return None
                m_rows = conn.execute(
                    """
                    SELECT id, message_uid, conversation_id, role, content, provider, model, status,
                           error_code, error_detail, input_tokens, output_tokens, total_tokens, latency_ms, created_at
                    FROM conversation_messages
                    WHERE conversation_id = ?
                    ORDER BY id ASC
                    """,
                    (conversation_id,),
                ).fetchall()
        except sqlite3.Error as exc:
            raise DatabaseError(f"Failed to load conversation '{conversation_id}': {exc}") from exc

        messages = [
            ConversationMessageRecord(
                id=int(r["id"]),
                message_uid=str(r["message_uid"] or f"msg-{r['id']}"),
                conversation_id=str(r["conversation_id"]),
                role="assistant" if r["role"] == "assistant" else "user",
                content=str(r["content"]),
                provider=r["provider"],
                model=r["model"],
                status=r["status"] if r["status"] in ("completed", "streaming", "cancelled", "error") else "completed",
                error_code=r["error_code"],
                error_detail=r["error_detail"],
                input_tokens=r["input_tokens"],
                output_tokens=r["output_tokens"],
                total_tokens=r["total_tokens"],
                latency_ms=r["latency_ms"],
                created_at=str(r["created_at"]),
            )
            for r in m_rows
        ]
        summary = ConversationSummary(
            id=str(c_row["id"]),
            title=str(c_row["title"]),
            provider=c_row["provider"],
            model=c_row["model"],
            message_count=len(messages),
            has_summary=bool(c_row["summary"]),
            created_at=str(c_row["created_at"]),
            updated_at=str(c_row["updated_at"]),
        )
        return ConversationDetail(
            conversation=summary,
            messages=messages,
            context_summary=c_row["summary"],
        )

    def get_conversation_summary_state(self, conversation_id: str) -> tuple[Optional[str], int]:
        try:
            with self._connect() as conn:
                row = conn.execute(
                    "SELECT summary, summary_upto_msg_id FROM conversations WHERE id = ?",
                    (conversation_id,),
                ).fetchone()
                if row is None:
                    return None, 0
                return row["summary"], int(row["summary_upto_msg_id"] or 0)
        except sqlite3.Error as exc:
            raise DatabaseError(f"Failed to read conversation summary: {exc}") from exc

    def update_conversation_summary(
        self,
        *,
        conversation_id: str,
        summary_text: str,
        upto_msg_id: int,
    ) -> None:
        now = utc_now_iso()
        try:
            with self._transaction() as conn:
                conn.execute(
                    """
                    UPDATE conversations
                    SET summary = ?, summary_upto_msg_id = ?, updated_at = ?
                    WHERE id = ?
                    """,
                    (redact_secrets(summary_text), upto_msg_id, now, conversation_id),
                )
        except sqlite3.Error as exc:
            raise DatabaseError(f"Failed to update conversation summary: {exc}") from exc

    def update_conversation_meta(
        self,
        *,
        conversation_id: str,
        title: Optional[str] = None,
        provider: Optional[str] = None,
        model: Optional[str] = None,
    ) -> None:
        now = utc_now_iso()
        try:
            with self._transaction() as conn:
                if title is not None:
                    conn.execute(
                        "UPDATE conversations SET title = ?, provider = COALESCE(?, provider), model = COALESCE(?, model), updated_at = ? WHERE id = ?",
                        (title.strip()[:120] or "Conversation", provider, model, now, conversation_id),
                    )
                else:
                    conn.execute(
                        "UPDATE conversations SET provider = COALESCE(?, provider), model = COALESCE(?, model), updated_at = ? WHERE id = ?",
                        (provider, model, now, conversation_id),
                    )
        except sqlite3.Error as exc:
            raise DatabaseError(f"Failed to update conversation metadata: {exc}") from exc

    def add_conversation_message(
        self,
        *,
        conversation_id: str,
        role: str,
        content: str,
        provider: Optional[str] = None,
        model: Optional[str] = None,
        status: str = "completed",
        error_code: Optional[str] = None,
        error_detail: Optional[str] = None,
        input_tokens: Optional[int] = None,
        output_tokens: Optional[int] = None,
        total_tokens: Optional[int] = None,
        latency_ms: Optional[int] = None,
    ) -> ConversationMessageRecord:
        msg_uid = str(uuid.uuid4())
        now = utc_now_iso()
        safe_content = redact_secrets(content) if role == "assistant" and status == "error" else content
        safe_err = redact_secrets(error_detail)
        try:
            with self._transaction() as conn:
                cursor = conn.execute(
                    """
                    INSERT INTO conversation_messages (
                        message_uid, conversation_id, role, content, provider, model, status,
                        error_code, error_detail, input_tokens, output_tokens, total_tokens, latency_ms, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        msg_uid,
                        conversation_id,
                        role,
                        safe_content or "",
                        provider,
                        model,
                        status,
                        error_code,
                        safe_err,
                        input_tokens,
                        output_tokens,
                        total_tokens,
                        latency_ms,
                        now,
                    ),
                )
                row_id = int(cursor.lastrowid or 0)
                conn.execute(
                    "UPDATE conversations SET updated_at = ? WHERE id = ?",
                    (now, conversation_id),
                )
        except sqlite3.Error as exc:
            raise DatabaseError(f"Failed to store conversation message: {exc}") from exc

        return ConversationMessageRecord(
            id=row_id,
            message_uid=msg_uid,
            conversation_id=conversation_id,
            role="assistant" if role == "assistant" else "user",
            content=safe_content or "",
            provider=provider,
            model=model,
            status=status if status in ("completed", "streaming", "cancelled", "error") else "completed",
            error_code=error_code,
            error_detail=safe_err,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            total_tokens=total_tokens,
            latency_ms=latency_ms,
            created_at=now,
        )

    def update_conversation_message(
        self,
        *,
        message_id: int,
        content: str,
        status: str,
        provider: Optional[str] = None,
        model: Optional[str] = None,
        error_code: Optional[str] = None,
        error_detail: Optional[str] = None,
        input_tokens: Optional[int] = None,
        output_tokens: Optional[int] = None,
        total_tokens: Optional[int] = None,
        latency_ms: Optional[int] = None,
    ) -> None:
        safe_err = redact_secrets(error_detail)
        now = utc_now_iso()
        try:
            with self._transaction() as conn:
                conn.execute(
                    """
                    UPDATE conversation_messages
                    SET content = ?,
                        status = ?,
                        provider = COALESCE(?, provider),
                        model = COALESCE(?, model),
                        error_code = ?,
                        error_detail = ?,
                        input_tokens = COALESCE(?, input_tokens),
                        output_tokens = COALESCE(?, output_tokens),
                        total_tokens = COALESCE(?, total_tokens),
                        latency_ms = COALESCE(?, latency_ms)
                    WHERE id = ?
                    """,
                    (
                        content,
                        status,
                        provider,
                        model,
                        error_code,
                        safe_err,
                        input_tokens,
                        output_tokens,
                        total_tokens,
                        latency_ms,
                        message_id,
                    ),
                )
                conn.execute(
                    """
                    UPDATE conversations
                    SET updated_at = ?
                    WHERE id = (SELECT conversation_id FROM conversation_messages WHERE id = ?)
                    """,
                    (now, message_id),
                )
        except sqlite3.Error as exc:
            raise DatabaseError(f"Failed to update conversation message: {exc}") from exc

    def clear_conversation(self, conversation_id: str) -> int:
        now = utc_now_iso()
        try:
            with self._transaction() as conn:
                cursor = conn.execute(
                    "DELETE FROM conversation_messages WHERE conversation_id = ?",
                    (conversation_id,),
                )
                deleted = cursor.rowcount if cursor.rowcount is not None else 0
                conn.execute(
                    """
                    UPDATE conversations
                    SET summary = NULL, summary_upto_msg_id = 0, title = 'New Conversation', updated_at = ?
                    WHERE id = ?
                    """,
                    (now, conversation_id),
                )
                return deleted
        except sqlite3.Error as exc:
            raise DatabaseError(f"Failed to clear conversation '{conversation_id}': {exc}") from exc

    def delete_conversation(self, conversation_id: str) -> bool:
        try:
            with self._transaction() as conn:
                cursor = conn.execute(
                    "DELETE FROM conversations WHERE id = ?",
                    (conversation_id,),
                )
                return bool(cursor.rowcount and cursor.rowcount > 0)
        except sqlite3.Error as exc:
            raise DatabaseError(f"Failed to delete conversation '{conversation_id}': {exc}") from exc

    # ---------------- Phase 3 AI Usage Monitoring ----------------

    def record_usage_event(
        self,
        *,
        request_id: str,
        conversation_id: Optional[str],
        provider: str,
        model: Optional[str],
        operation: str,
        status: str,
        error_category: Optional[str] = None,
        input_tokens: Optional[int] = None,
        output_tokens: Optional[int] = None,
        total_tokens: Optional[int] = None,
        latency_ms: Optional[int] = None,
    ) -> UsageEventRecord:
        event_uid = str(uuid.uuid4())
        now = utc_now_iso()
        try:
            with self._transaction() as conn:
                conn.execute(
                    """
                    INSERT INTO usage_events (
                        event_uid, request_id, conversation_id, provider, model, operation,
                        status, error_category, input_tokens, output_tokens, total_tokens, latency_ms, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        event_uid,
                        request_id,
                        conversation_id,
                        provider,
                        model,
                        operation,
                        status,
                        error_category,
                        input_tokens,
                        output_tokens,
                        total_tokens,
                        latency_ms,
                        now,
                    ),
                )
        except sqlite3.Error as exc:
            raise DatabaseError(f"Failed to record AI usage event: {exc}") from exc

        return UsageEventRecord(
            event_uid=event_uid,
            request_id=request_id,
            conversation_id=conversation_id,
            provider=provider,
            model=model,
            operation=operation,
            status=status,
            error_category=error_category,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            total_tokens=total_tokens,
            latency_ms=latency_ms,
            created_at=now,
        )

    def get_usage_summary(self, active_requests: int = 0) -> UsageSummaryResponse:
        try:
            with self._connect() as conn:
                provider_rows = conn.execute(
                    """
                    SELECT
                        provider,
                        COUNT(*) AS total_requests,
                        SUM(CASE WHEN status = 'success' THEN 1 ELSE 0 END) AS succeeded,
                        SUM(CASE WHEN status = 'cancelled' THEN 1 ELSE 0 END) AS cancelled,
                        SUM(CASE WHEN status NOT IN ('success', 'cancelled') THEN 1 ELSE 0 END) AS failed,
                        SUM(COALESCE(input_tokens, 0)) AS input_tokens,
                        SUM(COALESCE(output_tokens, 0)) AS output_tokens,
                        SUM(
                            CASE
                                WHEN total_tokens IS NOT NULL THEN total_tokens
                                ELSE COALESCE(input_tokens, 0) + COALESCE(output_tokens, 0)
                            END
                        ) AS total_tokens,
                        SUM(
                            CASE
                                WHEN input_tokens IS NOT NULL OR output_tokens IS NOT NULL OR total_tokens IS NOT NULL
                                THEN 1 ELSE 0
                            END
                        ) AS tokens_reported_count
                    FROM usage_events
                    GROUP BY provider
                    """
                ).fetchall()

                latest_rows = conn.execute(
                    """
                    SELECT provider, model, created_at
                    FROM usage_events
                    WHERE id IN (SELECT MAX(id) FROM usage_events GROUP BY provider)
                    """
                ).fetchall()

                error_rows = conn.execute(
                    """
                    SELECT error_category, COUNT(*) AS cnt
                    FROM usage_events
                    WHERE status NOT IN ('success', 'cancelled')
                      AND error_category IS NOT NULL
                      AND error_category != ''
                    GROUP BY error_category
                    """
                ).fetchall()

                recent_rows = conn.execute(
                    """
                    SELECT event_uid, request_id, conversation_id, provider, model, operation,
                           status, error_category, input_tokens, output_tokens, total_tokens, latency_ms, created_at
                    FROM usage_events
                    ORDER BY id DESC
                    LIMIT 20
                    """
                ).fetchall()
        except sqlite3.Error as exc:
            raise DatabaseError(f"Failed to read usage metrics: {exc}") from exc

        latest_by_provider = {
            str(r["provider"]): (r["model"], str(r["created_at"]))
            for r in latest_rows
        }

        by_provider: dict[str, UsageProviderStats] = {}
        total_requests = 0
        succeeded = 0
        failed = 0
        cancelled = 0
        input_tokens_sum = 0
        output_tokens_sum = 0
        total_tokens_sum = 0
        tokens_reported_count = 0

        for row in provider_rows:
            prov = str(row["provider"])
            req_cnt = int(row["total_requests"] or 0)
            ok_cnt = int(row["succeeded"] or 0)
            can_cnt = int(row["cancelled"] or 0)
            err_cnt = int(row["failed"] or 0)
            in_sum = int(row["input_tokens"] or 0)
            out_sum = int(row["output_tokens"] or 0)
            tot_sum = int(row["total_tokens"] or 0)
            rep_cnt = int(row["tokens_reported_count"] or 0)
            last_model, last_ts = latest_by_provider.get(prov, (None, None))

            by_provider[prov] = UsageProviderStats(
                provider=prov,
                total_requests=req_cnt,
                succeeded=ok_cnt,
                failed=err_cnt,
                cancelled=can_cnt,
                input_tokens=in_sum,
                output_tokens=out_sum,
                total_tokens=tot_sum,
                tokens_reported_count=rep_cnt,
                last_request_at=last_ts,
                last_model=last_model,
            )

            total_requests += req_cnt
            succeeded += ok_cnt
            cancelled += can_cnt
            failed += err_cnt
            input_tokens_sum += in_sum
            output_tokens_sum += out_sum
            total_tokens_sum += tot_sum
            tokens_reported_count += rep_cnt

        recent_errors: dict[str, int] = {
            str(r["error_category"]): int(r["cnt"] or 0)
            for r in error_rows
        }

        recent_events: list[UsageEventRecord] = [
            UsageEventRecord(
                event_uid=str(row["event_uid"]),
                request_id=str(row["request_id"]),
                conversation_id=row["conversation_id"],
                provider=str(row["provider"]),
                model=row["model"],
                operation=str(row["operation"]),
                status=str(row["status"]),
                error_category=row["error_category"],
                input_tokens=row["input_tokens"],
                output_tokens=row["output_tokens"],
                total_tokens=row["total_tokens"],
                latency_ms=row["latency_ms"],
                created_at=str(row["created_at"]),
            )
            for row in recent_rows
        ]
        last_request_at = recent_events[0].created_at if recent_events else None

        return UsageSummaryResponse(
            total_requests=total_requests,
            succeeded=succeeded,
            failed=failed,
            cancelled=cancelled,
            active_requests=active_requests,
            input_tokens=input_tokens_sum,
            output_tokens=output_tokens_sum,
            total_tokens=total_tokens_sum,
            tokens_reported_count=tokens_reported_count,
            last_request_at=last_request_at,
            by_provider=by_provider,
            recent_errors=recent_errors,
            recent_events=recent_events,
        )
