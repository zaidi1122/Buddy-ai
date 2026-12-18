from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from backend.app import create_app
from backend.config import BackendConfig
from backend.database import DatabaseManager
from backend.models import LogCategory, LogStatus
from backend.tests.test_phase3_ai import (
    FakeGeminiClient,
    FakeGenResp,
    FakeUsageMeta,
    InMemoryKeyringAdapter,
)


def _cfg(tmp_path: Path, **kwargs: Any) -> BackendConfig:
    return BackendConfig(
        data_dir=tmp_path / "audit_data",
        keyring_service="BuddyAI.Audit.Test",
        allow_vault_fallback=True,
        **kwargs,
    )


def test_usage_summary_sql_aggregation_parity(tmp_path: Path) -> None:
    db = DatabaseManager(tmp_path / "usage.sqlite3")
    db.initialize()

    # Empty state check
    empty_summary = db.get_usage_summary(active_requests=1)
    assert empty_summary.total_requests == 0
    assert empty_summary.active_requests == 1
    assert empty_summary.by_provider == {}
    assert empty_summary.recent_events == []
    assert empty_summary.last_request_at is None

    # Populate 25 mixed events across providers (including NULL totals and errors)
    for i in range(25):
        if i % 5 == 0:
            db.record_usage_event(
                request_id=f"req-err-{i}",
                conversation_id=None,
                provider="custom_api",
                model=f"custom-m{i}",
                operation="chat",
                status="error",
                error_category="timeout" if i % 10 == 0 else "auth_failed",
                input_tokens=None,
                output_tokens=None,
                total_tokens=None,
                latency_ms=100,
            )
        elif i % 4 == 0:
            db.record_usage_event(
                request_id=f"req-can-{i}",
                conversation_id=None,
                provider="gemini",
                model="gemini-4-hydrogen",
                operation="chat",
                status="cancelled",
                input_tokens=10,
                output_tokens=2,
                total_tokens=None,  # fallback to 10 + 2 = 12
                latency_ms=50,
            )
        else:
            db.record_usage_event(
                request_id=f"req-ok-{i}",
                conversation_id=None,
                provider="gemini" if i % 2 == 0 else "custom_api",
                model="gemini-4-neon" if i % 2 == 0 else "custom-v2",
                operation="chat",
                status="success",
                input_tokens=15,
                output_tokens=5,
                total_tokens=20,
                latency_ms=80,
            )

    summary = db.get_usage_summary(active_requests=0)
    assert summary.total_requests == 25
    assert summary.failed == 5
    assert summary.cancelled == 5
    assert summary.succeeded == 15
    assert summary.recent_errors == {"timeout": 3, "auth_failed": 2}
    assert len(summary.recent_events) == 20
    assert summary.recent_events[0].request_id == "req-can-24"
    assert summary.tokens_reported_count == 20
    assert summary.total_tokens == (15 * 20) + (5 * 12)
    assert summary.by_provider["gemini"].last_model == "gemini-4-hydrogen"
    assert summary.by_provider["custom_api"].last_model == "custom-v2"


def test_activity_log_retention_pruning(tmp_path: Path) -> None:
    db = DatabaseManager(tmp_path / "logs.sqlite3")
    db.initialize()

    for idx in range(2015):
        db.add_log(
            category=LogCategory.SYSTEM,
            message=f"Audit log line {idx}",
            status=LogStatus.INFO,
        )

    with sqlite3.connect(str(db.db_path)) as conn:
        count = conn.execute("SELECT COUNT(*) FROM activity_logs").fetchone()[0]
    assert count == 2000

    recent = db.list_logs(limit=5)
    assert recent[0].message == "Audit log line 2014"


def test_repeated_provider_tests_emit_unique_usage_request_ids(tmp_path: Path) -> None:
    cfg = _cfg(tmp_path)
    kr = InMemoryKeyringAdapter()

    async def ok_handler(mode: str, model: str, contents: Any, config: Any) -> Any:
        return FakeGenResp(text="OK", usage_metadata=FakeUsageMeta(5, 2, 7))

    app = create_app(
        cfg,
        keyring_backend=kr,
        gemini_client_factory=lambda _k, _t: FakeGeminiClient(ok_handler),
    )

    with TestClient(app) as client:
        client.put("/api/credentials/gemini", json={"api_key": "AIzaSyAuditTestKey1234"})
        for _ in range(3):
            res = client.post("/api/providers/gemini/test", json={})
            assert res.status_code == 200
            assert res.json()["connected"] is True

        usage = client.get("/api/usage").json()
        test_request_ids = [
            ev["request_id"]
            for ev in usage["recent_events"]
            if ev["operation"] == "connection_test"
        ]
        assert len(test_request_ids) == 3
        assert len(set(test_request_ids)) == 3


def test_settings_put_blocks_ssrf_urls_and_reserved_headers(tmp_path: Path) -> None:
    cfg = _cfg(tmp_path)
    app = create_app(cfg, keyring_backend=InMemoryKeyringAdapter())

    with TestClient(app) as client:
        for bad_url in (
            "http://169.254.169.254/latest/meta-data",
            "http://metadata.google.internal/computeMetadata/v1/",
            "https://user:pass@api.example.com/v1",
            "file:///etc/passwd",
            "http://127.0.0.1:8080/v1",
        ):
            res = client.put(
                "/api/settings",
                json={
                    "customApi": {
                        "enabled": True,
                        "providerName": "BadEndpoint",
                        "baseUrl": bad_url,
                        "modelId": "model-1",
                        "allowLocalEndpoints": False,
                    }
                },
            )
            assert res.status_code == 422, f"Expected 422 for {bad_url}, got {res.status_code}"

        for bad_header in ("Host", "Cookie", "Content-Length", "X-Bad\r\nHeader"):
            res = client.put(
                "/api/settings",
                json={
                    "customApi": {
                        "enabled": True,
                        "providerName": "BadHeader",
                        "baseUrl": "https://api.gateway.example/v1/chat",
                        "modelId": "model-1",
                        "authType": "custom_header",
                        "customAuthHeader": bad_header,
                    }
                },
            )
            assert res.status_code == 422, f"Expected 422 for header {bad_header}"

        # Explicit local endpoint opt-in works cleanly
        ok_res = client.put(
            "/api/settings",
            json={
                "customApi": {
                    "enabled": True,
                    "providerName": "LocalGateway",
                    "baseUrl": "http://127.0.0.1:8080/v1",
                    "modelId": "local-m1",
                    "allowLocalEndpoints": True,
                }
            },
        )
        assert ok_res.status_code == 200
        assert ok_res.json()["preferences"]["customApi"]["baseUrl"] == "http://127.0.0.1:8080/v1"


def test_security_headers_and_iframe_compatibility(tmp_path: Path) -> None:
    app = create_app(_cfg(tmp_path), keyring_backend=InMemoryKeyringAdapter())
    with TestClient(app) as client:
        res = client.get("/api/health")
        assert res.status_code == 200
        assert res.headers.get("x-content-type-options") == "nosniff"
        assert res.headers.get("referrer-policy") == "strict-origin-when-cross-origin"
        assert "x-frame-options" not in {k.lower() for k in res.headers.keys()}


def test_websocket_origin_enforcement(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("APP_URL", "https://buddy-preview.example.com/app")
    cfg = _cfg(tmp_path)
    app = create_app(cfg, keyring_backend=InMemoryKeyringAdapter())

    with TestClient(app) as client:
        # Allowed configured local origin succeeds
        with client.websocket_connect("/ws/state", headers={"Origin": "http://localhost:3000"}) as ws:
            snap = ws.receive_json()
            assert snap["type"] == "snapshot"

        # Allowed APP_URL origin succeeds
        with client.websocket_connect(
            "/ws/state", headers={"Origin": "https://buddy-preview.example.com"}
        ) as ws:
            snap = ws.receive_json()
            assert snap["type"] == "snapshot"

        # Untrusted cross-site origin must be rejected
        with pytest.raises(WebSocketDisconnect) as exc_info:
            with client.websocket_connect("/ws/state", headers={"Origin": "https://evil.example"}):
                pass
        assert exc_info.value.code == 1008
