from __future__ import annotations

import asyncio
import json
import sqlite3
from pathlib import Path
from typing import Optional

import httpx
import pytest
from fastapi.testclient import TestClient
from keyring.errors import PasswordDeleteError

from backend.app import create_app
from backend.config import BackendConfig
from backend.database import DatabaseManager
from backend.models import AssistantState, CredentialProviderKey


class InMemoryKeyringAdapter:
    """Isolated keyring test double simulating OS Credential Manager without touching real host data."""

    def __init__(self) -> None:
        self.store: dict[tuple[str, str], str] = {}

    def set_password(self, service: str, username: str, password: str) -> None:
        self.store[(service, username)] = password

    def get_password(self, service: str, username: str) -> Optional[str]:
        return self.store.get((service, username))

    def delete_password(self, service: str, username: str) -> None:
        if (service, username) not in self.store:
            raise PasswordDeleteError("Credential not found")
        del self.store[(service, username)]


def make_test_config(tmp_path: Path, allow_vault_fallback: bool = True) -> BackendConfig:
    data_dir = tmp_path / "buddy_test_data"
    return BackendConfig(
        data_dir=data_dir,
        keyring_service="BuddyAI.TestSuite",
        allow_vault_fallback=allow_vault_fallback,
    )


def test_startup_shutdown_and_database_initialization(tmp_path: Path) -> None:
    cfg = make_test_config(tmp_path)
    kr = InMemoryKeyringAdapter()
    app = create_app(cfg, keyring_backend=kr)

    with TestClient(app) as client:
        health = client.get("/api/health")
        assert health.status_code == 200
        data = health.json()
        assert data["ok"] is True
        assert data["backend_reachable"] is True
        assert data["database"]["available"] is True
        assert data["database"]["schema_version"] == 2
        assert data["credential_storage"]["available"] is True
        assert data["credential_storage"]["is_os_native"] is True
        # Providers must never falsely claim connected before verified connection tests
        for key, p in data["providers"].items():
            assert p["connected"] is False
            if key in ("gemini", "custom_api", "groq", "azure_tts", "elevenlabs"):
                assert p["implemented"] is True
            else:
                assert p["implemented"] is False

        logs_res = client.get("/api/logs")
        assert logs_res.status_code == 200
        messages = [entry["message"] for entry in logs_res.json()]
        assert any("started" in m.lower() for m in messages)

    # Shutdown hook must have written a shutdown log entry to SQLite
    with sqlite3.connect(str(cfg.db_path)) as conn:
        rows = conn.execute("SELECT message FROM activity_logs").fetchall()
        shutdown_msgs = [r[0] for r in rows]
        assert any("shutdown complete" in m.lower() for m in shutdown_msgs)

        tables = {
            r[0]
            for r in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            ).fetchall()
        }
        assert {
            "schema_migrations",
            "app_preferences",
            "activity_logs",
            "assistant_runtime_state",
            "config_metadata",
            "conversations",
            "conversation_messages",
            "usage_events",
            "memory_records",
        }.issubset(tables)


def test_settings_persistence_restoration_corruption_recovery_and_reset(tmp_path: Path) -> None:
    cfg = make_test_config(tmp_path)
    kr = InMemoryKeyringAdapter()

    # Session 1: save custom settings across all sections
    with TestClient(create_app(cfg, keyring_backend=kr)) as client:
        res = client.put(
            "/api/settings",
            json={
                "aiBrain": {"provider": "custom_api", "geminiModel": "gemini-2.5-pro"},
                "stt": {"provider": "groq", "whisperModel": "whisper-large-v3-turbo"},
                "tts": {
                    "provider": "elevenlabs",
                    "azure": {"region": "qatarcentral", "voice": "ur-PK-UzmaNeural"},
                    "elevenlabs": {"voice": "21m00Tcm4TlvDq8ikWAM", "model": "eleven_flash_v2_5"},
                },
                "customApi": {
                    "providerName": "LocalGateway",
                    "baseUrl": "https://api.example.com/v1",
                    "modelId": "custom-model-v2",
                    "authType": "custom_header",
                    "customAuthHeader": "X-Gateway-Key",
                },
                "general": {
                    "theme": "light",
                    "compactLogDensity": True,
                    "reducedMotionOrb": True,
                    "confirmEmergencyRearm": False,
                },
            },
        )
        assert res.status_code == 200
        body = res.json()
        assert body["preferences"]["aiBrain"]["provider"] == "custom_api"
        assert body["preferences"]["tts"]["azure"]["region"] == "qatarcentral"
        assert body["preferences"]["tts"]["elevenlabs"]["voice"] == "21m00Tcm4TlvDq8ikWAM"
        assert body["preferences"]["general"]["theme"] == "light"

    # Session 2: simulate restart and verify restoration from SQLite
    with TestClient(create_app(cfg, keyring_backend=kr)) as client:
        res = client.get("/api/settings")
        assert res.status_code == 200
        prefs = res.json()["preferences"]
        assert prefs["aiBrain"]["provider"] == "custom_api"
        assert prefs["stt"]["whisperModel"] == "whisper-large-v3-turbo"
        assert prefs["tts"]["azure"]["region"] == "qatarcentral"
        assert prefs["tts"]["elevenlabs"]["voice"] == "21m00Tcm4TlvDq8ikWAM"
        assert prefs["customApi"]["providerName"] == "LocalGateway"
        assert prefs["general"]["theme"] == "light"
        assert prefs["general"]["compactLogDensity"] is True

    # Inject corrupted JSON into app_preferences and confirm safe startup recovery
    with sqlite3.connect(str(cfg.db_path)) as conn:
        conn.execute(
            "UPDATE app_preferences SET payload_json = ? WHERE section = 'tts'",
            ("{CORRUPTED_JSON",),
        )
        conn.commit()

    with TestClient(create_app(cfg, keyring_backend=kr)) as client:
        settings_res = client.get("/api/settings")
        assert settings_res.status_code == 200
        data = settings_res.json()
        assert data["preferences"]["tts"]["provider"] == "azure"
        assert any("corrupted settings" in w.lower() for w in data["warnings"])

        # Reset all preferences cleanly
        reset_res = client.post("/api/settings/reset", json={})
        assert reset_res.status_code == 200
        assert reset_res.json()["preferences"]["general"]["theme"] == "dark"
        assert reset_res.json()["preferences"]["aiBrain"]["provider"] == "google_gemini"


def test_credential_storage_masking_retrieval_deletion_and_vault_fallback(tmp_path: Path) -> None:
    # 1. Test using isolated InMemoryKeyringAdapter (simulating Windows Credential Manager)
    cfg = make_test_config(tmp_path / "kr")
    kr = InMemoryKeyringAdapter()
    secret_value = "AIzaSyTestFakeSecretKey9876543210"
    azure_mock = httpx.MockTransport(
        lambda request: httpx.Response(401, json={"error": {"code": "401", "message": "Invalid key"}})
    )
    app = create_app(cfg, keyring_backend=kr, azure_transport=azure_mock)

    with TestClient(app) as client:
        put_res = client.put("/api/credentials/gemini", json={"api_key": secret_value})
        assert put_res.status_code == 200
        cred_json = put_res.json()
        assert cred_json["configured"] is True
        assert secret_value not in json.dumps(cred_json)
        assert cred_json["masked_preview"].startswith("AIza")
        assert cred_json["masked_preview"].endswith("3210")

        # Settings/Credentials list endpoints must NEVER expose plaintext secret
        list_res = client.get("/api/credentials")
        assert list_res.status_code == 200
        assert secret_value not in list_res.text

        settings_res = client.get("/api/settings")
        assert settings_res.status_code == 200
        assert secret_value not in settings_res.text

        # Internal backend retrieval returns exact stored secret only for backend use
        assert app.state.creds.get_secret_internal(CredentialProviderKey.GEMINI) == secret_value

        # Phase 5 voice output provider (Azure TTS) is implemented, stores credential, and reports real test result
        client.put("/api/credentials/azure_tts", json={"api_key": "az_test_fake_tts_key_12345"})
        test_res = client.post("/api/providers/azure_tts/test", json={})
        assert test_res.status_code == 200
        test_body = test_res.json()
        assert test_body["connected"] is False
        assert test_body["implemented"] is True
        assert test_body["credentials_stored"] is True
        assert test_body["status"] == "invalid_api_key"

        # Logs must NEVER contain the plaintext API key even if someone submits it in a log string
        client.post(
            "/api/logs",
            json={
                "category": "System",
                "message": f"Diagnostic error with {secret_value} attached",
                "status": "warning",
            },
        )
        logs_res = client.get("/api/logs")
        assert secret_value not in logs_res.text
        assert "[REDACTED_CREDENTIAL]" in logs_res.text

        # Delete credential
        del_res = client.delete("/api/credentials/gemini")
        assert del_res.status_code == 200
        assert del_res.json()["configured"] is False
        assert del_res.json()["masked_preview"] is None
        assert app.state.creds.get_secret_internal(CredentialProviderKey.GEMINI) is None

    # 2. Test real Fernet Encrypted Local Vault fallback (headless Linux path)
    vault_cfg = make_test_config(tmp_path / "vault", allow_vault_fallback=True)
    vault_app = create_app(vault_cfg)  # Uses container fail keyring -> Fernet vault
    with TestClient(vault_app) as client:
        res = client.put("/api/credentials/groq", json={"api_key": "gsk_vault_secret_12345678"})
        assert res.status_code == 200
        assert res.json()["configured"] is True
        assert "Encrypted Local Vault" in res.json()["backend_name"]
        # Vault ciphertext on disk must NOT contain plaintext secret
        raw_disk = vault_cfg.vault_path.read_text(encoding="utf-8", errors="ignore")
        assert "gsk_vault_secret_12345678" not in raw_disk
        assert vault_app.state.creds.get_secret_internal(CredentialProviderKey.GROQ) == "gsk_vault_secret_12345678"


def test_state_transitions_and_invalid_requests(tmp_path: Path) -> None:
    cfg = make_test_config(tmp_path)
    kr = InMemoryKeyringAdapter()

    with TestClient(create_app(cfg, keyring_backend=kr)) as client:
        # Initial state is Standby with mic enabled
        s0 = client.get("/api/state").json()
        assert s0["state"] == "standby"
        assert s0["mic_enabled"] is True

        # Valid transitions: standby -> listening -> processing -> speaking -> standby
        for target in ("listening", "processing", "speaking", "standby"):
            r = client.post("/api/state/transition", json={"target_state": target})
            assert r.status_code == 200
            assert r.json()["state"] == target

        # Turn Mic OFF -> state moves to paused, cannot enter listening
        mic_off = client.post("/api/state/mic", json={"enabled": False})
        assert mic_off.status_code == 200
        assert mic_off.json()["mic_enabled"] is False
        assert mic_off.json()["state"] == "paused"

        bad_listen = client.post("/api/state/transition", json={"target_state": "listening"})
        assert bad_listen.status_code == 409

        # Invalid state jump paused -> speaking rejected
        bad_speak = client.post("/api/state/transition", json={"target_state": "speaking"})
        assert bad_speak.status_code == 409

        # Invalid settings / credential inputs return 422
        assert client.put("/api/credentials/gemini", json={"api_key": "   "}).status_code == 422
        assert (
            client.put(
                "/api/settings",
                json={"customApi": {"baseUrl": "ftp://invalid-scheme.example"}},
            ).status_code
            == 422
        )
        assert (
            client.put(
                "/api/settings",
                json={"tts": {"provider": "azure", "azure": {"region": "bad region", "voice": "ur-PK-AsadNeural"}}},
            ).status_code
            == 422
        )


def test_emergency_stop_persistence_rearm_and_task_cancellation(tmp_path: Path) -> None:
    cfg = make_test_config(tmp_path)
    kr = InMemoryKeyringAdapter()
    app = create_app(cfg, keyring_backend=kr)

    with TestClient(app) as client:
        holder: dict[str, asyncio.Task[None]] = {}

        async def spawn_bg() -> None:
            async def dummy_bg() -> None:
                await asyncio.sleep(10)

            task = asyncio.create_task(dummy_bg())
            app.state.state_mgr.register_nonessential_task(task)
            holder["task"] = task

        assert client.portal is not None
        client.portal.call(spawn_bg)
        task = holder["task"]

        stop1 = client.post("/api/state/emergency-stop", json={"reason": "Safety test"})
        assert stop1.status_code == 200
        assert stop1.json()["state"] == AssistantState.EMERGENCY_STOPPED.value
        assert stop1.json()["emergency_stopped"] is True

        # Task must be cancelled
        assert client.portal.call(lambda: task.cancelled() or task.cancelling() > 0)

        # Repeated activation handled cleanly
        stop2 = client.post("/api/state/emergency-stop", json={})
        assert stop2.status_code == 200
        assert stop2.json()["emergency_stopped"] is True

        # All non-emergency operations blocked with 423 while Emergency Stop active
        assert client.post("/api/state/mic", json={"enabled": False}).status_code == 423
        assert client.post("/api/state/transition", json={"target_state": "standby"}).status_code == 423
        assert client.post("/api/providers/gemini/test", json={}).status_code == 423
        assert client.post("/api/assistant/preview-input", json={"text": "hello"}).status_code == 423
        assert client.post("/api/screen-analyze", json={"scope": "full_screen"}).status_code == 423

    # Restart simulation: Emergency Stop MUST remain active after restart without auto-resume!
    with TestClient(create_app(cfg, keyring_backend=kr)) as client:
        state_after_restart = client.get("/api/state").json()
        assert state_after_restart["state"] == "emergency_stopped"
        assert state_after_restart["emergency_stopped"] is True

        # Unconfirmed rearm rejected
        bad_rearm = client.post("/api/state/rearm", json={"confirmed": False})
        assert bad_rearm.status_code == 409

        # Explicit rearm unlocks assistant cleanly
        rearm = client.post("/api/state/rearm", json={"confirmed": True})
        assert rearm.status_code == 200
        assert rearm.json()["emergency_stopped"] is False
        assert rearm.json()["state"] == "standby"

        # Real Screen Analyze via Phase 6 Automation service
        sa = client.post("/api/screen-analyze", json={"scope": "full_screen"})
        assert sa.status_code in (200, 503, 400)
        sa_json = sa.json()
        assert "implemented" in sa_json


def test_logs_clear_confirmation_and_websocket_sync_and_error_recovery(tmp_path: Path) -> None:
    cfg = make_test_config(tmp_path)
    kr = InMemoryKeyringAdapter()

    with TestClient(create_app(cfg, keyring_backend=kr)) as client:
        # Unconfirmed log clear rejected
        assert client.delete("/api/logs").status_code == 400

        # WebSocket receives snapshot, responds to ping, and streams state_changed + log_added
        with client.websocket_connect("/ws/state") as ws:
            snap = ws.receive_json()
            assert snap["type"] == "snapshot"
            assert snap["payload"]["state"]["state"] == "standby"

            ws.send_text("ping")
            pong = ws.receive_json()
            assert pong["type"] == "pong"

            client.post("/api/state/mic", json={"enabled": False})
            ev1 = ws.receive_json()
            ev2 = ws.receive_json()
            types = {ev1["type"], ev2["type"]}
            assert types == {"state_changed", "log_added"}
            state_ev = ev1 if ev1["type"] == "state_changed" else ev2
            assert state_ev["payload"]["mic_enabled"] is False
            assert state_ev["payload"]["state"] == "paused"

        # Confirmed log clear succeeds
        cleared = client.delete("/api/logs?confirm=true")
        assert cleared.status_code == 200
        assert cleared.json()["deleted"] >= 1
        assert client.get("/api/logs").json() == []

    # Database error handling test: point DatabaseManager at a directory path (unwritable as SQLite file)
    bad_db = DatabaseManager(tmp_path)  # tmp_path is an existing directory, not a file
    bad_health = bad_db.check_health()
    assert bad_health.available is False
    assert bad_health.error is not None


def test_initial_state_mic_off_and_same_state_reason_update(tmp_path: Path) -> None:
    cfg = make_test_config(tmp_path)
    kr = InMemoryKeyringAdapter()

    # Boot once (persists runtime state with mic_enabled=True), then set initialState="mic_off"
    with TestClient(create_app(cfg, keyring_backend=kr)) as client:
        assert client.get("/api/state").json()["mic_enabled"] is True
        put_res = client.put("/api/settings", json={"general": {"initialState": "mic_off"}})
        assert put_res.status_code == 200

        # Same-state reset with new reason updates status_message cleanly
        reset_res = client.post(
            "/api/state/transition",
            json={"target_state": "standby", "reason": "Restored clean standby prompt"},
        )
        assert reset_res.status_code == 200
        assert reset_res.json()["status_message"] == "Restored clean standby prompt"

    # Restart: initialState='mic_off' must enforce paused / mic_enabled=False on startup
    with TestClient(create_app(cfg, keyring_backend=kr)) as client:
        st = client.get("/api/state").json()
        assert st["mic_enabled"] is False
        assert st["state"] == "paused"


def test_secret_redaction_edge_cases_and_credentials_ws_broadcast(tmp_path: Path) -> None:
    from backend.credentials import mask_secret
    from backend.database import redact_secrets

    assert mask_secret("12345678") == "••••"
    assert mask_secret("1234567890") == "••••890"
    assert mask_secret("AIza1234567890XY") == "AIza••••90XY"

    redacted_url = redact_secrets("GET https://example.com/v1?api_key=super_secret_token_99&foo=1")
    assert "super_secret_token_99" not in (redacted_url or "")
    redacted_header = redact_secrets("header x-api-key: my_header_secret_42 failed")
    assert "my_header_secret_42" not in (redacted_header or "")

    cfg = make_test_config(tmp_path)
    kr = InMemoryKeyringAdapter()
    with TestClient(create_app(cfg, keyring_backend=kr)) as client:
        with client.websocket_connect("/ws/state") as ws:
            snap = ws.receive_json()
            assert snap["type"] == "snapshot"

            client.put("/api/credentials/gemini", json={"api_key": "AIzaSyAuditBroadcastKey1234"})
            ev1 = ws.receive_json()
            ev2 = ws.receive_json()
            ev_types = {ev1["type"], ev2["type"]}
            assert ev_types == {"log_added", "credentials_updated"}
            creds_ev = ev1 if ev1["type"] == "credentials_updated" else ev2
            assert creds_ev["payload"]["gemini"]["configured"] is True

