from __future__ import annotations

import asyncio
import json
import sqlite3
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional

import httpx
import pytest
from fastapi.testclient import TestClient
from google.genai import errors as genai_errors
from keyring.errors import PasswordDeleteError

from backend.ai.base import AIErrorCategory, AIProviderError, AIRequest, AITurn
from backend.ai.context_manager import ContextManager
from backend.ai.custom_provider import CustomAPIProvider, extract_json_path
from backend.ai.gemini_provider import GeminiProvider
from backend.ai.security import validate_custom_endpoint_url, validate_custom_header_name
from backend.app import create_app
from backend.config import BackendConfig
from backend.database import DatabaseManager
from backend.models import (
    AiBrainProvider,
    CustomApiPreferences,
    CustomAuthType,
    CustomRequestFormat,
    CustomResponseFormat,
)


class InMemoryKeyringAdapter:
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


def make_test_config(tmp_path: Path) -> BackendConfig:
    return BackendConfig(
        data_dir=tmp_path / "buddy_p3_data",
        keyring_service="BuddyAI.Phase3.Test",
        allow_vault_fallback=True,
    )


@dataclass
class FakeUsageMeta:
    prompt_token_count: int
    candidates_token_count: int
    total_token_count: int


@dataclass
class FakeGenResp:
    text: str
    usage_metadata: Optional[FakeUsageMeta] = None


class FakeGeminiModels:
    def __init__(self, handler: Any) -> None:
        self._handler = handler

    async def generate_content(self, *, model: str, contents: Any, config: Any) -> Any:
        return await self._handler("sync", model, contents, config)

    async def generate_content_stream(self, *, model: str, contents: Any, config: Any) -> Any:
        return await self._handler("stream", model, contents, config)


class FakeGeminiClient:
    def __init__(self, handler: Any) -> None:
        models = FakeGeminiModels(handler)

        class _Aio:
            def __init__(self) -> None:
                self.models = models

            async def aclose(self) -> None:
                return None

        self.aio = _Aio()


def _parse_sse(raw_text: str) -> list[dict[str, Any]]:
    events: list[dict[str, Any]] = []
    for line in raw_text.splitlines():
        if line.startswith("data: "):
            events.append(json.loads(line[6:]))
    return events


def test_sqlite_v1_to_v2_migration_preserves_data(tmp_path: Path) -> None:
    db_path = tmp_path / "legacy_v1.sqlite3"
    with sqlite3.connect(str(db_path)) as conn:
        conn.executescript(
            """
            CREATE TABLE schema_migrations (
                version INTEGER PRIMARY KEY,
                applied_at TEXT NOT NULL,
                description TEXT NOT NULL
            );
            INSERT INTO schema_migrations(version, applied_at, description)
            VALUES (1, '2026-01-01T00:00:00+00:00', 'Initial v1');
            CREATE TABLE conversations (
                id TEXT PRIMARY KEY,
                title TEXT NOT NULL,
                provider TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            CREATE TABLE conversation_messages (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                conversation_id TEXT NOT NULL,
                role TEXT NOT NULL,
                content TEXT NOT NULL,
                created_at TEXT NOT NULL
            );
            INSERT INTO conversations(id, title, provider, created_at, updated_at)
            VALUES ('conv-legacy', 'Old Chat', 'gemini', '2026-01-01T00:00:00+00:00', '2026-01-01T00:00:00+00:00');
            INSERT INTO conversation_messages(conversation_id, role, content, created_at)
            VALUES ('conv-legacy', 'user', 'Salaam Buddy', '2026-01-01T00:00:01+00:00');
            """
        )
        conn.commit()

    db = DatabaseManager(db_path)
    db.initialize()
    health = db.check_health()
    assert health.available is True
    assert health.schema_version == 2

    detail = db.get_conversation_detail("conv-legacy")
    assert detail is not None
    assert detail.conversation.title == "Old Chat"
    assert len(detail.messages) == 1
    assert detail.messages[0].content == "Salaam Buddy"
    assert detail.messages[0].status == "completed"


def test_gemini_adapter_success_streaming_temperature_guard_and_error_modes() -> None:
    async def _run() -> None:
        captured: dict[str, Any] = {}
        secret_key = "AIzaSySecretKeyNeverLeak123456"

        async def ok_handler(mode: str, model: str, contents: Any, config: Any) -> Any:
            captured["mode"] = mode
            captured["model"] = model
            captured["contents"] = contents
            captured["config"] = config
            if mode == "sync":
                return FakeGenResp(
                    text="OK",
                    usage_metadata=FakeUsageMeta(10, 2, 12),
                )

            async def _gen():
                yield FakeGenResp(text="Walaikum ")
                yield FakeGenResp(text="Assalam!", usage_metadata=FakeUsageMeta(18, 6, 24))

            return _gen()

        # Gemini 4 omits temperature
        prov = GeminiProvider(
            api_key=secret_key,
            model="gemini-4-hydrogen",
            client_factory=lambda _k, _t: FakeGeminiClient(ok_handler),
        )
        test_res = await prov.test_connection()
        assert test_res.connected is True
        assert test_res.status == "connected"

        events = []
        async for ev in prov.stream_generate(
            AIRequest(
                request_id="req-g1",
                model="gemini-4-hydrogen",
                system_instruction="Be helpful",
                messages=[AITurn(role="user", content="Assalamualaikum")],
                temperature=0.7,
            )
        ):
            events.append(ev)

        assert "".join(e.text for e in events if e.type == "delta") == "Walaikum Assalam!"
        done_ev = [e for e in events if e.type == "done"][0]
        assert done_ev.usage is not None
        assert done_ev.usage.total_tokens == 24
        assert getattr(captured["config"], "temperature", None) is None

        # Non-Gemini-4 keeps temperature
        prov_legacy = GeminiProvider(
            api_key=secret_key,
            model="gemini-2.5-flash-lite",
            client_factory=lambda _k, _t: FakeGeminiClient(ok_handler),
        )
        await prov_legacy.generate(
            AIRequest(
                request_id="req-g2",
                model="gemini-2.5-flash-lite",
                system_instruction="Sys",
                messages=[AITurn(role="user", content="Hi")],
                temperature=0.4,
            )
        )
        assert getattr(captured["config"], "temperature", None) == pytest.approx(0.4)

        # Missing credentials -> MISSING_CREDENTIALS
        prov_missing = GeminiProvider(api_key="", model="gemini-4-hydrogen")
        res_missing = await prov_missing.test_connection()
        assert res_missing.connected is False
        assert res_missing.error_category == AIErrorCategory.MISSING_CREDENTIALS

        # Error categories + secret scrubbing
        def make_api_err_handler(code: int, message: str):
            async def _err_handler(*_args: Any) -> Any:
                raise genai_errors.ClientError(
                    code,
                    {"error": {"code": code, "message": message, "status": "ERROR"}},
                )

            return _err_handler

        prov_bad_key = GeminiProvider(
            api_key=secret_key,
            model="gemini-4-hydrogen",
            client_factory=lambda _k, _t: FakeGeminiClient(
                make_api_err_handler(401, f"API_KEY invalid for {secret_key}")
            ),
        )
        r_bad = await prov_bad_key.test_connection()
        assert r_bad.connected is False
        assert r_bad.error_category == AIErrorCategory.INVALID_API_KEY
        assert secret_key not in (r_bad.detail or "")

        prov_not_found = GeminiProvider(
            api_key=secret_key,
            model="gemini-nonexistent",
            client_factory=lambda _k, _t: FakeGeminiClient(
                make_api_err_handler(404, "model not found")
            ),
        )
        r_nf = await prov_not_found.test_connection()
        assert r_nf.error_category == AIErrorCategory.INVALID_MODEL

        prov_quota = GeminiProvider(
            api_key=secret_key,
            model="gemini-4-hydrogen",
            client_factory=lambda _k, _t: FakeGeminiClient(
                make_api_err_handler(429, "Quota exceeded on billing tier")
            ),
        )
        r_q = await prov_quota.test_connection()
        assert r_q.error_category == AIErrorCategory.QUOTA_EXCEEDED

        prov_rate = GeminiProvider(
            api_key=secret_key,
            model="gemini-4-hydrogen",
            client_factory=lambda _k, _t: FakeGeminiClient(
                make_api_err_handler(429, "Too many requests per minute")
            ),
        )
        r_rl = await prov_rate.test_connection()
        assert r_rl.error_category == AIErrorCategory.RATE_LIMIT

        async def _timeout_handler(*_args: Any) -> Any:
            raise asyncio.TimeoutError("Request timed out")

        prov_to = GeminiProvider(
            api_key=secret_key,
            model="gemini-4-hydrogen",
            client_factory=lambda _k, _t: FakeGeminiClient(_timeout_handler),
        )
        r_to = await prov_to.test_connection()
        assert r_to.error_category == AIErrorCategory.TIMEOUT

        async def _empty_handler(*_args: Any) -> Any:
            return FakeGenResp(text="")

        prov_empty = GeminiProvider(
            api_key=secret_key,
            model="gemini-4-hydrogen",
            client_factory=lambda _k, _t: FakeGeminiClient(_empty_handler),
        )
        r_em = await prov_empty.test_connection()
        assert r_em.error_category == AIErrorCategory.MALFORMED_RESPONSE

    asyncio.run(_run())


def test_custom_api_ssrf_auth_formats_and_streaming() -> None:
    # SSRF validation checks
    with pytest.raises(AIProviderError) as exc_meta:
        validate_custom_endpoint_url("http://169.254.169.254/latest/meta-data", allow_local_endpoints=True)
    assert exc_meta.value.category == AIErrorCategory.INVALID_ENDPOINT

    with pytest.raises(AIProviderError):
        validate_custom_endpoint_url("http://127.0.0.1:8080/v1", allow_local_endpoints=False)

    # Localhost allowed ONLY when explicitly opted in
    assert (
        validate_custom_endpoint_url("http://127.0.0.1:8080/v1", allow_local_endpoints=True)
        == "http://127.0.0.1:8080/v1"
    )

    with pytest.raises(AIProviderError):
        validate_custom_endpoint_url("https://user:pass@api.example.com/v1")

    with pytest.raises(AIProviderError):
        validate_custom_header_name("X-Bad\r\nHeader")

    assert extract_json_path({"data": {"choices": [{"msg": "ok"}]}}, "data.choices[0].msg") == "ok"

    async def _run() -> None:
        recorded: list[httpx.Request] = []

        def transport_handler(request: httpx.Request) -> httpx.Response:
            recorded.append(request)
            body = json.loads(request.content.decode("utf-8"))
            if body.get("stream"):
                sse_bytes = (
                    b'data: {"choices":[{"delta":{"content":"Hello "}}]}\n\n'
                    b'data: {"choices":[{"delta":{"content":"Custom!"}}],"usage":{"prompt_tokens":5,"completion_tokens":2,"total_tokens":7}}\n\n'
                    b"data: [DONE]\n\n"
                )
                return httpx.Response(
                    200,
                    content=sse_bytes,
                    headers={"Content-Type": "text/event-stream"},
                )
            return httpx.Response(
                200,
                json={"nested": {"reply": "Custom JSON reply"}, "usage": {"input_tokens": 4, "output_tokens": 3, "total_tokens": 7}},
            )

        mock_transport = httpx.MockTransport(transport_handler)

        # Prompt JSON + custom header + JSON path parsing
        cfg_prompt = CustomApiPreferences(
            enabled=True,
            providerName="TestGateway",
            baseUrl="https://api.gateway.example/infer",
            modelId="custom-x1",
            authType=CustomAuthType.CUSTOM_HEADER,
            customAuthHeader="X-Gateway-Secret",
            requestFormat=CustomRequestFormat.PROMPT_JSON,
            responseFormat=CustomResponseFormat.JSON_PATH,
            responseJsonPath="nested.reply",
            streamingSupported=False,
        )
        prov = CustomAPIProvider(config=cfg_prompt, api_key="secret_tok_99", transport=mock_transport)
        resp = await prov.generate(
            AIRequest(
                request_id="c1",
                model="custom-x1",
                system_instruction="Be concise",
                messages=[AITurn(role="user", content="Explain FastAPI")],
                stream=False,
            )
        )
        assert resp.text == "Custom JSON reply"
        assert resp.usage and resp.usage.total_tokens == 7
        assert recorded[-1].headers.get("X-Gateway-Secret") == "secret_tok_99"
        sent_payload = json.loads(recorded[-1].content.decode("utf-8"))
        assert "prompt" in sent_payload and sent_payload["system"] == "Be concise"

        # Query param auth + SSE streaming
        cfg_stream = CustomApiPreferences(
            enabled=True,
            providerName="StreamGateway",
            baseUrl="https://api.gateway.example/chat",
            modelId="custom-stream-1",
            authType=CustomAuthType.QUERY_PARAM,
            requestFormat=CustomRequestFormat.CHAT_COMPLETIONS,
            responseFormat=CustomResponseFormat.AUTO,
            streamingSupported=True,
        )
        prov_s = CustomAPIProvider(config=cfg_stream, api_key="qp_key_123", transport=mock_transport)
        chunks: list[str] = []
        async for ev in prov_s.stream_generate(
            AIRequest(
                request_id="c2",
                model="custom-stream-1",
                system_instruction="Sys",
                messages=[AITurn(role="user", content="Hi")],
                stream=True,
            )
        ):
            if ev.type == "delta":
                chunks.append(ev.text)
        assert "".join(chunks) == "Hello Custom!"
        assert "api_key=qp_key_123" in str(recorded[-1].url)

        # Disabled provider
        cfg_off = CustomApiPreferences(enabled=False, providerName="Off", baseUrl="https://api.gateway.example/chat", modelId="m")
        res_off = await CustomAPIProvider(config=cfg_off, api_key=None).test_connection()
        assert res_off.error_category == AIErrorCategory.PROVIDER_DISABLED

        # 401 unauthorized handling
        err_transport = httpx.MockTransport(lambda _r: httpx.Response(401, json={"error": "bad token"}))
        res_401 = await CustomAPIProvider(config=cfg_prompt, api_key="bad", transport=err_transport).test_connection()
        assert res_401.connected is False
        assert res_401.error_category == AIErrorCategory.AUTH_FAILED

    asyncio.run(_run())


def test_context_isolation_summarization_and_multilingual_turns(tmp_path: Path) -> None:
    db = DatabaseManager(tmp_path / "ctx.sqlite3")
    db.initialize()
    c1 = db.create_conversation(title="Chat One")
    c2 = db.create_conversation(title="Chat Two")

    # Populate c1 beyond compaction threshold
    for i in range(10):
        db.add_conversation_message(
            conversation_id=c1.id,
            role="user" if i % 2 == 0 else "assistant",
            content=f"Turn {i}: Roman Urdu aur English mixed context token " + ("x" * 200),
            status="completed",
        )

    db.add_conversation_message(
        conversation_id=c2.id,
        role="user",
        content="آپ کیسے ہیں؟ اردو میں جواب دیں",
        status="completed",
    )

    async def _run() -> None:
        cm = ContextManager(db=db, max_recent_turns=4, max_recent_chars=600)
        sys1, turns1 = await cm.build_turns(conversation_id=c1.id, preferred_language="en-US")
        assert "Earlier conversation summary" in sys1
        assert len(turns1) < 10
        summary_text, upto = db.get_conversation_summary_state(c1.id)
        assert summary_text is not None and upto > 0

        # Ensure c2 never leaks turns or summary from c1
        sys2, turns2 = await cm.build_turns(conversation_id=c2.id, preferred_language="ur-PK")
        assert "Earlier conversation summary" not in sys2
        assert len(turns2) == 1
        assert "اردو" in turns2[0].content
        assert "Turn 0" not in sys2

    asyncio.run(_run())


def test_end_to_end_chat_streaming_retry_cancel_fallback_and_usage(tmp_path: Path) -> None:
    cfg = make_test_config(tmp_path)
    kr = InMemoryKeyringAdapter()

    state: dict[str, Any] = {
        "gemini_fail": False,
        "gemini_slow": False,
        "call_count": 0,
    }

    async def gemini_handler(mode: str, model: str, contents: Any, config: Any) -> Any:
        state["call_count"] += 1
        if state["gemini_fail"]:
            raise genai_errors.ClientError(
                429,
                {"error": {"code": 429, "message": "Quota exceeded", "status": "RESOURCE_EXHAUSTED"}},
            )
        if state["gemini_slow"]:
            async def _slow_gen():
                yield FakeGenResp(text="Start...")
                await asyncio.sleep(5)
                yield FakeGenResp(text="Never reached")

            return _slow_gen()

        if mode == "sync":
            return FakeGenResp(text="OK", usage_metadata=FakeUsageMeta(8, 2, 10))

        last_user = ""
        for c in contents:
            if getattr(c, "role", "") == "user":
                last_user = getattr(c.parts[0], "text", "")

        async def _stream_gen():
            yield FakeGenResp(text="Jawab: ")
            yield FakeGenResp(
                text=f"Received '{last_user}'",
                usage_metadata=FakeUsageMeta(20, 12, 32),
            )

        return _stream_gen()

    def custom_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"content": "Fallback Custom Response"}}],
                "usage": {"prompt_tokens": 11, "completion_tokens": 4, "total_tokens": 15},
            },
        )

    app = create_app(
        cfg,
        keyring_backend=kr,
        gemini_client_factory=lambda _k, _t: FakeGeminiClient(gemini_handler),
        custom_transport=httpx.MockTransport(custom_handler),
    )

    with TestClient(app) as client:
        # 1. Save Gemini key and verify connection test marks connected=True
        client.put("/api/credentials/gemini", json={"api_key": "AIzaSyLiveTestDouble9999"})
        test_ok = client.post("/api/providers/gemini/test", json={})
        assert test_ok.status_code == 200
        assert test_ok.json()["connected"] is True

        health_1 = client.get("/api/health").json()
        assert health_1["providers"]["gemini"]["connected"] is True

        # 2. Changing Gemini model invalidates connected status until re-tested
        client.put("/api/settings", json={"aiBrain": {"geminiModel": "gemini-4-neon"}})
        health_2 = client.get("/api/health").json()
        assert health_2["providers"]["gemini"]["connected"] is False
        assert client.post("/api/providers/gemini/test", json={}).json()["connected"] is True

        # 3. Streaming chat turn succeeds and persists history + real usage counts
        conv = client.post("/api/conversations", json={"title": "Test Chat"}).json()
        conv_id = conv["id"]

        res_stream = client.post(
            "/api/chat/send",
            json={
                "conversation_id": conv_id,
                "message": "Bhai Python list sort kaise hoti hai?",
                "request_id": "req-chat-1",
                "stream": True,
            },
        )
        assert res_stream.status_code == 200
        evts = _parse_sse(res_stream.text)
        assert any(e["type"] == "done" for e in evts)
        deltas = "".join(e["delta"] for e in evts if e["type"] == "delta")
        assert "Bhai Python list sort kaise hoti hai?" in deltas

        # Retry generates a fresh assistant response without duplicating the user turn
        res_retry = client.post(
            "/api/chat/retry",
            json={"conversation_id": conv_id, "request_id": "req-retry-1", "stream": False},
        )
        assert res_retry.status_code == 200
        assert res_retry.json()["ok"] is True

        detail = client.get(f"/api/conversations/{conv_id}").json()
        user_turns = [m for m in detail["messages"] if m["role"] == "user"]
        assistant_turns = [m for m in detail["messages"] if m["role"] == "assistant"]
        assert len(user_turns) == 1
        assert len(assistant_turns) == 2

        # 4. No silent fallback when Gemini fails and autoFallbackEnabled is False
        client.put(
            "/api/settings",
            json={
                "customApi": {
                    "enabled": True,
                    "providerName": "BackupCustom",
                    "baseUrl": "https://backup.example.com/v1/chat",
                    "modelId": "backup-v1",
                    "authType": "none",
                    "streamingSupported": False,
                },
                "aiBrain": {
                    "provider": "google_gemini",
                    "geminiModel": "gemini-4-neon",
                    "autoFallbackEnabled": False,
                    "fallbackProvider": "custom_api",
                },
            },
        )
        state["gemini_fail"] = True
        fail_res = client.post(
            "/api/chat/send",
            json={"conversation_id": conv_id, "message": "Should fail honestly", "stream": False},
        )
        assert fail_res.status_code == 200
        assert fail_res.json()["ok"] is False
        assert fail_res.json()["error_code"] == "quota_exceeded"

        # 5. Explicit fallback ONLY when user enables autoFallbackEnabled + fallbackProvider
        client.put(
            "/api/settings",
            json={
                "aiBrain": {
                    "provider": "google_gemini",
                    "geminiModel": "gemini-4-neon",
                    "autoFallbackEnabled": True,
                    "fallbackProvider": "custom_api",
                }
            },
        )
        fb_res = client.post(
            "/api/chat/send",
            json={"conversation_id": conv_id, "message": "Fallback allowed", "stream": False},
        )
        assert fb_res.status_code == 200
        fb_body = fb_res.json()
        assert fb_body["ok"] is True
        assert fb_body["assistant_message"]["content"] == "Fallback Custom Response"
        assert fb_body["fallback_notice"] is not None

        # 6. Works even when Mic is OFF (paused -> processing -> paused)
        state["gemini_fail"] = False
        client.post("/api/state/mic", json={"enabled": False})
        assert client.get("/api/state").json()["state"] == "paused"
        paused_chat = client.post(
            "/api/chat/send",
            json={"conversation_id": conv_id, "message": "Chat while mic off", "stream": False},
        )
        assert paused_chat.status_code == 200
        assert paused_chat.json()["ok"] is True
        assert client.get("/api/state").json()["state"] == "paused"

        # 7. Usage summary reports honest non-fabricated numbers
        usage = client.get("/api/usage").json()
        assert usage["total_requests"] >= 5
        assert usage["succeeded"] >= 4
        assert usage["failed"] >= 1
        assert usage["total_tokens"] > 0

        # 8. Emergency Stop blocks chat immediately
        client.post("/api/state/emergency-stop", json={"reason": "Safety abort"})
        blocked = client.post(
            "/api/chat/send",
            json={"conversation_id": conv_id, "message": "Blocked", "stream": False},
        )
        assert blocked.status_code == 423


def test_duplicate_request_guard_and_midstream_cancellation(tmp_path: Path) -> None:
    from backend.ai.request_manager import DuplicateRequestError

    cfg = make_test_config(tmp_path)
    kr = InMemoryKeyringAdapter()

    async def slow_handler(mode: str, model: str, contents: Any, config: Any) -> Any:
        if mode == "sync":
            await asyncio.sleep(2.0)
            return FakeGenResp(text="Delayed")

        async def _gen():
            yield FakeGenResp(text="Partial ")
            await asyncio.sleep(2.0)
            yield FakeGenResp(text="Tail")

        return _gen()

    app = create_app(
        cfg,
        keyring_backend=kr,
        gemini_client_factory=lambda _k, _t: FakeGeminiClient(slow_handler),
    )

    with TestClient(app) as client:
        client.put("/api/credentials/gemini", json={"api_key": "AIzaSyCancelTestKey1234"})
        conv = client.post("/api/conversations", json={"title": "Cancel Chat"}).json()
        conv_id = conv["id"]

        async def exercise() -> None:
            first_chunk_evt = asyncio.Event()

            async def on_chunk(_delta: str, _acc: str) -> None:
                first_chunk_evt.set()

            task = asyncio.create_task(
                app.state.ai_mgr.execute_chat_turn(
                    conversation_id=conv_id,
                    user_message="Stream this slowly",
                    request_id="req-slow-1",
                    stream=True,
                    on_chunk=on_chunk,
                )
            )
            await asyncio.wait_for(first_chunk_evt.wait(), timeout=2.0)

            # Concurrent duplicate request for same conversation must raise DuplicateRequestError
            with pytest.raises(DuplicateRequestError):
                await app.state.ai_mgr.execute_chat_turn(
                    conversation_id=conv_id,
                    user_message="Duplicate turn",
                    request_id="req-slow-2",
                    stream=True,
                )

            cancelled = await app.state.ai_mgr.cancel_request(
                request_id="req-slow-1", reason="User stopped generation"
            )
            assert cancelled is True
            res = await task
            assert res["ok"] is False
            assert res["cancelled"] is True
            assert "Partial " in res["partial_content"]

        assert client.portal is not None
        client.portal.call(exercise)

        usage = client.get("/api/usage").json()
        assert usage["cancelled"] >= 1

