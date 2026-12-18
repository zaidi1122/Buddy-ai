from __future__ import annotations

import asyncio
import json
import math
import struct
import threading
import time
from pathlib import Path
from typing import Any, Optional

import httpx
import numpy as np
import pytest
from fastapi.testclient import TestClient
from keyring.errors import PasswordDeleteError

from backend.app import create_app
from backend.config import BackendConfig
from backend.models import AssistantState, CredentialProviderKey
from backend.tts.audio_output import AudioOutputError, AudioOutputManager, decode_wav_to_pcm_array
from backend.tts.azure_provider import AzureTTSProvider, validate_azure_region
from backend.tts.base import SpeechToneStyle, TTSError, TTSErrorCategory
from backend.tts.elevenlabs_provider import ElevenLabsTTSProvider
from backend.tts.text_normalizer import (
    chunk_speech_text,
    detect_speech_language_profile,
    infer_speech_tone,
    normalize_for_tts,
    strip_markdown_for_speech,
)
from backend.voice.groq_stt import encode_pcm16_to_wav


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
        data_dir=tmp_path / "buddy_p5_data",
        keyring_service="BuddyAI.Phase5.Test",
        allow_vault_fallback=True,
    )


def make_test_wav(duration_ms: int = 120, sample_rate: int = 24000, freq_hz: float = 440.0) -> bytes:
    n_samples = int(sample_rate * duration_ms / 1000)
    frames = [
        int(8000 * math.sin(2.0 * math.pi * freq_hz * (i / sample_rate)))
        for i in range(n_samples)
    ]
    pcm = struct.pack(f"<{n_samples}h", *frames)
    return encode_pcm16_to_wav(pcm, sample_rate=sample_rate)


def make_test_pcm16(duration_ms: int = 120, sample_rate: int = 24000) -> bytes:
    n_samples = int(sample_rate * duration_ms / 1000)
    frames = [int(6000 * math.sin(2.0 * math.pi * 330.0 * (i / sample_rate))) for i in range(n_samples)]
    return struct.pack(f"<{n_samples}h", *frames)


class FakeOutputStream:
    def __init__(
        self,
        *,
        samplerate: int,
        channels: int,
        dtype: str,
        device: Any,
        blocksize: int,
        recorder: dict[str, Any],
        write_delay_s: float = 0.0,
    ) -> None:
        self.samplerate = samplerate
        self.channels = channels
        self.dtype = dtype
        self.device = device
        self.blocksize = blocksize
        self.recorder = recorder
        self.write_delay_s = write_delay_s
        self.started = False
        self.stopped = False
        self.aborted = False
        self.closed = False
        self.frames_written = 0
        recorder["streams"].append(self)

    def start(self) -> None:
        self.started = True
        self.recorder["active_count"] += 1
        ev = self.recorder.get("started_event")
        if isinstance(ev, threading.Event):
            ev.set()

    def write(self, chunk: np.ndarray) -> None:
        if self.write_delay_s > 0:
            time.sleep(self.write_delay_s)
        self.frames_written += len(chunk)
        self.recorder["total_frames"] += len(chunk)

    def abort(self) -> None:
        self.aborted = True

    def stop(self) -> None:
        self.stopped = True

    def close(self) -> None:
        self.closed = True
        self.recorder["active_count"] = max(0, self.recorder["active_count"] - 1)


class FakeSoundDevice:
    def __init__(self, *, write_delay_s: float = 0.0) -> None:
        self.write_delay_s = write_delay_s
        self.recorder: dict[str, Any] = {
            "streams": [],
            "total_frames": 0,
            "active_count": 0,
            "started_event": threading.Event(),
        }

        class _Default:
            device = (0, 1)

        self.default = _Default()

    def query_devices(self) -> list[dict[str, Any]]:
        return [
            {"name": "Built-in Mic", "max_input_channels": 2, "max_output_channels": 0, "default_samplerate": 48000},
            {"name": "Realtek Speakers", "max_input_channels": 0, "max_output_channels": 2, "default_samplerate": 48000},
            {"name": "Headphones USB", "max_input_channels": 0, "max_output_channels": 2, "default_samplerate": 44100},
        ]

    def OutputStream(
        self,
        *,
        samplerate: int,
        channels: int,
        dtype: str,
        device: Any,
        blocksize: int,
    ) -> FakeOutputStream:
        return FakeOutputStream(
            samplerate=samplerate,
            channels=channels,
            dtype=dtype,
            device=device,
            blocksize=blocksize,
            recorder=self.recorder,
            write_delay_s=self.write_delay_s,
        )


# ---------------------------------------------------------------------------
# 1. Text Normalization, Language Profile, Tone Inference & Chunking Tests
# ---------------------------------------------------------------------------


def test_text_normalizer_markdown_multilingual_and_chunking() -> None:
    md = (
        "## Server Ready\n"
        "- Check **FastAPI** docs at [API Reference](https://example.com/docs)\n"
        "- Call `GET /api/health` for status.\n\n"
        "```python\nprint('ok')\n```"
    )
    stripped = strip_markdown_for_speech(md)
    assert "##" not in stripped
    assert "**" not in stripped
    assert "https://example.com" not in stripped
    assert "API Reference" in stripped
    assert "FastAPI" in stripped

    # Roman Urdu conservative smoothing vs preserved technical terms
    roman = "Assalam-o-Alaikum, aaj kaam start karte hain. Shukriya!"
    assert detect_speech_language_profile(roman) == "roman_urdu_mixed"
    smoothed = normalize_for_tts(roman)
    assert "Assalaamu Alaikum" in smoothed
    assert "Shukriyaa" in smoothed

    mixed_tech = "Assalam-o-Alaikum, Python aur FastAPI JSON endpoint check karo."
    norm_mixed = normalize_for_tts(mixed_tech)
    assert "FastAPI" in norm_mixed
    assert "JSON" in norm_mixed
    assert "Python" in norm_mixed

    urdu = "السلام علیکم! آج موسم بہت اچھا ہے۔ کیا میں آپ کی مدد کر سکتا ہوں؟"
    assert detect_speech_language_profile(urdu) == "ur_script"
    ur_chunks = chunk_speech_text(urdu, max_chars=45)
    assert len(ur_chunks) >= 2
    assert any("السلام علیکم!" in c for c in ur_chunks)

    # Smart splitting preserves abbreviations and decimal numbers
    eng = "Dr. Smith checked version 3.14 today. Everything is working cleanly now! Are you ready?"
    chunks = chunk_speech_text(eng, max_chars=40)
    assert len(chunks) == 3
    assert "Dr. Smith" in chunks[0]
    assert "3.14" in chunks[0]

    # Context-aware tone inference
    assert infer_speech_tone("I'm sorry, I couldn't connect to that server.") == SpeechToneStyle.APOLOGETIC
    assert infer_speech_tone("Awesome! Great job completing the build!") == SpeechToneStyle.EXCITED
    assert infer_speech_tone("Warning: critical failure detected.", source="error") == SpeechToneStyle.SERIOUS
    assert infer_speech_tone("Hello!", configured_tone="calm") == SpeechToneStyle.CALM


# ---------------------------------------------------------------------------
# 2. Microsoft Azure AI Speech Provider Tests (MockTransport)
# ---------------------------------------------------------------------------


def test_azure_provider_ssml_synthesis_voices_and_error_handling() -> None:
    captured_ssml: list[str] = []
    captured_headers: list[dict[str, str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured_headers.append(dict(request.headers))
        if request.url.path.endswith("/cognitiveservices/voices/list"):
            return httpx.Response(
                200,
                json=[
                    {
                        "ShortName": "ur-PK-AsadNeural",
                        "LocalName": "Asad",
                        "Locale": "ur-PK",
                        "Gender": "Male",
                        "StyleList": [],
                    },
                    {
                        "ShortName": "en-US-JennyNeural",
                        "LocalName": "Jenny",
                        "Locale": "en-US",
                        "Gender": "Female",
                        "StyleList": ["friendly", "cheerful", "empathetic"],
                    },
                ],
            )
        if request.url.path.endswith("/cognitiveservices/v1"):
            body = request.content.decode("utf-8")
            captured_ssml.append(body)
            return httpx.Response(200, content=make_test_wav(150))
        return httpx.Response(404)

    transport = httpx.MockTransport(handler)

    # SSRF / region validation
    with pytest.raises(TTSError) as bad_reg:
        validate_azure_region("https://evil.example.com")
    assert bad_reg.value.category == TTSErrorCategory.INVALID_CONFIG

    async def _run() -> None:
        # 1. Urdu voice without StyleList -> must NOT emit <mstts:express-as>
        az_ur = AzureTTSProvider(
            api_key="az-secret-12345678",
            region="eastus",
            voice="ur-PK-AsadNeural",
            speaking_rate=1.1,
            pitch_percent=4,
            transport=transport,
        )
        test_ok = await az_ur.test_connection()
        assert test_ok.connected is True
        assert test_ok.selected_voice_verified is True
        assert test_ok.voice_count == 2

        res_ur = await az_ur.synthesize(
            text="Assalam-o-Alaikum & welcome <buddy>!",
            tone_style=SpeechToneStyle.FRIENDLY,
            prefer_wav=True,
        )
        assert res_ur.audio_format == "wav"
        assert res_ur.applied_style is None
        assert "<mstts:express-as" not in captured_ssml[-1]
        assert "<prosody rate='+10%' pitch='+4%'>" in captured_ssml[-1]
        assert "&amp; welcome &lt;buddy&gt;!" in captured_ssml[-1]
        assert any(h.get("ocp-apim-subscription-key") == "az-secret-12345678" for h in captured_headers)

        # 2. English voice WITH StyleList -> DOES emit <mstts:express-as style='friendly'>
        az_en = AzureTTSProvider(
            api_key="az-secret-12345678",
            region="eastus",
            voice="en-US-JennyNeural",
            style_degree=1.2,
            transport=transport,
        )
        await az_en.list_voices()
        res_en = await az_en.synthesize(
            text="Good morning! How can I help?",
            tone_style=SpeechToneStyle.FRIENDLY,
            prefer_wav=True,
        )
        assert res_en.applied_style == "friendly"
        assert "<mstts:express-as style='friendly' styledegree='1.2'>" in captured_ssml[-1]

        # 3. Error mappings (401, 429, timeout)
        err_401 = AzureTTSProvider(
            api_key="bad-key",
            region="eastus",
            voice="ur-PK-AsadNeural",
            transport=httpx.MockTransport(lambda req: httpx.Response(401, text="Unauthorized")),
        )
        t_401 = await err_401.test_connection()
        assert t_401.connected is False
        assert t_401.error_category == TTSErrorCategory.INVALID_API_KEY.value

        err_429 = AzureTTSProvider(
            api_key="key-ok",
            region="eastus",
            voice="ur-PK-AsadNeural",
            transport=httpx.MockTransport(lambda req: httpx.Response(429, text="Too many requests")),
        )
        with pytest.raises(TTSError) as exc_429:
            await err_429.synthesize(text="hello")
        assert exc_429.value.category == TTSErrorCategory.RATE_LIMIT

        def timeout_handler(req: httpx.Request) -> httpx.Response:
            raise httpx.ReadTimeout("timed out", request=req)

        err_to = AzureTTSProvider(
            api_key="key-ok",
            region="eastus",
            voice="ur-PK-AsadNeural",
            transport=httpx.MockTransport(timeout_handler),
        )
        with pytest.raises(TTSError) as exc_to:
            await err_to.synthesize(text="hello")
        assert exc_to.value.category == TTSErrorCategory.TIMEOUT

    asyncio.run(_run())


# ---------------------------------------------------------------------------
# 3. ElevenLabs Provider Tests (MockTransport)
# ---------------------------------------------------------------------------


def test_elevenlabs_provider_presets_custom_id_format_fallback_and_warnings() -> None:
    calls: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/v1/voices":
            return httpx.Response(
                200,
                json={
                    "voices": [
                        {
                            "voice_id": "21m00Tcm4TlvDq8ikWAM",
                            "name": "Rachel",
                            "category": "premade",
                            "labels": {"accent": "american", "gender": "female"},
                            "verified_languages": [{"language": "en"}, {"language": "ur"}],
                        },
                        {
                            "voice_id": "CustomVoice999",
                            "name": "Studio Custom",
                            "category": "cloned",
                            "labels": {"gender": "male"},
                            "verified_languages": [{"language": "en"}],
                        },
                    ]
                },
            )
        if request.url.path == "/v1/models":
            return httpx.Response(
                200,
                json=[
                    {
                        "model_id": "eleven_multilingual_v2",
                        "name": "Eleven Multilingual v2",
                        "can_do_text_to_speech": True,
                        "can_use_style": True,
                        "can_use_speaker_boost": True,
                        "languages": [{"language_id": "en"}, {"language_id": "ur"}],
                    },
                    {
                        "model_id": "eleven_monolingual_v1",
                        "name": "Eleven English v1",
                        "can_do_text_to_speech": True,
                        "can_use_style": False,
                        "can_use_speaker_boost": False,
                        "languages": [{"language_id": "en"}],
                    },
                ],
            )
        if request.url.path.startswith("/v1/text-to-speech/"):
            fmt = request.url.params.get("output_format")
            payload = json.loads(request.content.decode("utf-8"))
            calls.append({"path": request.url.path, "fmt": fmt, "payload": payload})
            # Simulate Free tier blocking pcm_24000 so ElevenLabs falls back cleanly to mp3
            if fmt == "pcm_24000" and request.headers.get("xi-api-key") == "el-free-key":
                return httpx.Response(
                    403,
                    json={"detail": {"status": "output_format_not_allowed", "message": "Upgrade plan for PCM"}},
                )
            if fmt == "pcm_24000":
                return httpx.Response(200, content=make_test_pcm16(150))
            return httpx.Response(200, content=b"ID3" + b"\xff\xfb\x90\x00" * 40)
        return httpx.Response(404)

    transport = httpx.MockTransport(handler)

    async def _run() -> None:
        # 1. Preset voice resolution + PCM -> WAV encoding
        el = ElevenLabsTTSProvider(
            api_key="el-pro-key-1234",
            voice="Rachel",
            model="eleven_multilingual_v2",
            stability=0.6,
            similarity_boost=0.8,
            style=0.15,
            speed=1.05,
            transport=transport,
        )
        t_res = await el.test_connection()
        assert t_res.connected is True
        assert t_res.selected_voice_verified is True

        res_wav = await el.synthesize(text="Hello from ElevenLabs!", prefer_wav=True)
        assert res_wav.audio_format == "wav"
        assert res_wav.voice_id == "21m00Tcm4TlvDq8ikWAM"
        assert calls[-1]["payload"]["voice_settings"]["speed"] == 1.05

        # 2. Free tier pcm_24000 HTTP 403 -> automatic retry as mp3_44100_128
        el_free = ElevenLabsTTSProvider(
            api_key="el-free-key",
            voice="CustomVoice999",
            model="eleven_monolingual_v1",
            transport=transport,
        )
        res_mp3 = await el_free.synthesize(text="سلام دوست", prefer_wav=True)
        assert res_mp3.audio_format == "mp3"
        assert res_mp3.voice_id == "CustomVoice999"
        assert res_mp3.compatibility_warning is not None
        assert "English-only" in res_mp3.compatibility_warning

        # 3. Quota exceeded error (429)
        el_quota = ElevenLabsTTSProvider(
            api_key="el-key",
            voice="Rachel",
            transport=httpx.MockTransport(
                lambda req: httpx.Response(429, json={"detail": {"status": "quota_exceeded", "message": "No credits"}})
            ),
        )
        with pytest.raises(TTSError) as exc_q:
            await el_quota.synthesize(text="hello")
        assert exc_q.value.category == TTSErrorCategory.QUOTA_EXCEEDED

    asyncio.run(_run())


# ---------------------------------------------------------------------------
# 4. AudioOutputManager Hardware Mock & Ephemeral Memory Clip Tests
# ---------------------------------------------------------------------------


def test_audio_output_manager_devices_streaming_stop_pause_and_ephemeral_clips() -> None:
    fake_sd = FakeSoundDevice(write_delay_s=0.015)
    audio_mgr = AudioOutputManager(sounddevice_module=fake_sd)

    dev_info = audio_mgr.list_output_devices()
    assert dev_info["host_output_available"] is True
    ids = [d["id"] for d in dev_info["devices"]]
    assert "default" in ids
    assert "portaudio:1" in ids
    assert "browser" in ids

    wav_bytes = make_test_wav(250, sample_rate=24000)
    samples, sr, ch = decode_wav_to_pcm_array(wav_bytes)
    assert sr == 24000
    assert ch == 1
    assert len(samples) > 1000

    # Normal playback completes and closes stream cleanly
    started_called = []
    outcome = audio_mgr.play_wav_blocking(
        wav_bytes=wav_bytes,
        device_index=1,
        on_started=lambda: started_called.append(True),
    )
    assert outcome == "completed"
    assert started_called == [True]
    assert fake_sd.recorder["total_frames"] == len(samples)
    assert fake_sd.recorder["active_count"] == 0
    assert fake_sd.recorder["streams"][-1].closed is True

    # Immediate Stop mid-stream
    long_wav = make_test_wav(600, sample_rate=24000)
    fake_sd.recorder["started_event"].clear()
    results: list[str] = []

    def _play_worker() -> None:
        results.append(audio_mgr.play_wav_blocking(wav_bytes=long_wav, device_index=1))

    t = threading.Thread(target=_play_worker)
    t.start()
    assert fake_sd.recorder["started_event"].wait(timeout=2.0)
    audio_mgr.request_stop()
    t.join(timeout=2.0)
    assert results == ["stopped"]
    assert fake_sd.recorder["active_count"] == 0

    # Ephemeral clip lifecycle
    clip = audio_mgr.store_ephemeral_clip(
        session_id="sess-1",
        chunk_index=0,
        total_chunks=1,
        audio_bytes=b"RIFF1234",
        mime_type="audio/wav",
        provider="azure",
        voice_id="ur-PK-AsadNeural",
        is_preview=False,
        text_preview="Hello",
    )
    assert audio_mgr.get_clip(clip.clip_id) is not None
    removed = audio_mgr.clear_session_clips("sess-1")
    assert removed == 1
    assert audio_mgr.get_clip(clip.clip_id) is None


# ---------------------------------------------------------------------------
# 5. Full End-to-End Phase 5 API, Fallback, Lifecycle, Controls & Security
# ---------------------------------------------------------------------------


def test_tts_provider_isolation_explicit_fallback_and_secret_redaction(tmp_path: Path) -> None:
    cfg = make_test_config(tmp_path)
    kr = InMemoryKeyringAdapter()
    fake_sd = FakeSoundDevice()
    audio_mgr = AudioOutputManager(sounddevice_module=fake_sd)

    azure_secret = "az_secret_key_should_never_leak_999"
    eleven_secret = "xi_secret_key_should_never_leak_888"

    def azure_fail_handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/voices/list"):
            return httpx.Response(200, json=[{"ShortName": "ur-PK-AsadNeural", "Locale": "ur-PK", "StyleList": []}])
        return httpx.Response(429, text=f"Rate limit hit with key {azure_secret}")

    def eleven_ok_handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/v1/voices":
            return httpx.Response(200, json={"voices": [{"voice_id": "21m00Tcm4TlvDq8ikWAM", "name": "Rachel"}]})
        if request.url.path == "/v1/models":
            return httpx.Response(200, json=[{"model_id": "eleven_multilingual_v2", "can_do_text_to_speech": True}])
        if request.url.path.startswith("/v1/text-to-speech/"):
            return httpx.Response(200, content=make_test_pcm16(100))
        return httpx.Response(404)

    app = create_app(
        cfg,
        keyring_backend=kr,
        azure_transport=httpx.MockTransport(azure_fail_handler),
        elevenlabs_transport=httpx.MockTransport(eleven_ok_handler),
        tts_audio_output=audio_mgr,
    )

    with TestClient(app) as client:
        client.put("/api/credentials/azure_tts", json={"api_key": azure_secret})
        client.put("/api/credentials/elevenlabs", json={"api_key": eleven_secret})

        # Switch TTS provider to ElevenLabs and back -> AI Brain & STT remain untouched!
        r1 = client.put("/api/settings", json={"tts": {"provider": "elevenlabs"}})
        assert r1.status_code == 200
        assert r1.json()["preferences"]["aiBrain"]["provider"] == "google_gemini"
        assert r1.json()["preferences"]["stt"]["provider"] == "groq"

        r2 = client.put(
            "/api/settings",
            json={"tts": {"provider": "azure", "autoFallbackEnabled": False}},
        )
        assert r2.status_code == 200

        # 1. With autoFallbackEnabled=False, Azure 429 must fail explicitly without calling ElevenLabs
        speak_fail = client.post("/api/tts/speak", json={"text": "Testing primary only.", "wait": True})
        assert speak_fail.status_code == 200
        assert speak_fail.json()["ok"] is False
        assert speak_fail.json()["error_code"] == "rate_limit"

        # Secret must NEVER appear in logs even if upstream echoed it
        logs_text = client.get("/api/logs").text
        assert azure_secret not in logs_text
        assert eleven_secret not in logs_text

        # 2. With autoFallbackEnabled=True, Azure failure falls back cleanly to ElevenLabs with notice
        client.put(
            "/api/settings",
            json={
                "tts": {
                    "provider": "azure",
                    "autoFallbackEnabled": True,
                    "fallbackProvider": "elevenlabs",
                }
            },
        )
        speak_fb = client.post("/api/tts/speak", json={"text": "Fallback works now.", "wait": True})
        assert speak_fb.status_code == 200
        body = speak_fb.json()
        assert body["ok"] is True
        assert body["provider"] == "elevenlabs"
        assert body["fallback_notice"] is not None
        assert "elevenlabs" in body["fallback_notice"].lower()


def test_multi_sentence_pause_resume_stop_preview_and_emergency_stop(tmp_path: Path) -> None:
    cfg = make_test_config(tmp_path)
    kr = InMemoryKeyringAdapter()
    fake_sd = FakeSoundDevice(write_delay_s=0.025)
    audio_mgr = AudioOutputManager(sounddevice_module=fake_sd)

    synthesized_texts: list[str] = []

    def azure_ok_handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/voices/list"):
            return httpx.Response(200, json=[{"ShortName": "en-US-JennyNeural", "Locale": "en-US", "StyleList": ["friendly"]}])
        if request.url.path.endswith("/cognitiveservices/v1"):
            synthesized_texts.append(request.content.decode("utf-8"))
            return httpx.Response(200, content=make_test_wav(320))
        return httpx.Response(404)

    app = create_app(
        cfg,
        keyring_backend=kr,
        azure_transport=httpx.MockTransport(azure_ok_handler),
        tts_audio_output=audio_mgr,
    )

    with TestClient(app) as client:
        client.put("/api/credentials/azure_tts", json={"api_key": "az-live-test-key"})
        client.put(
            "/api/settings",
            json={"tts": {"provider": "azure", "azure": {"voice": "en-US-JennyNeural"}}},
        )

        # Isolated Settings Preview does NOT mutate conversation history or state
        convs_before = client.get("/api/conversations").json()
        prev_res = client.post(
            "/api/tts/preview",
            json={"text": "Hello from voice preview!", "provider": "azure", "voice": "en-US-JennyNeural"},
        )
        assert prev_res.status_code == 200
        assert prev_res.json()["ok"] is True
        assert prev_res.json()["preview"] is True
        assert client.get("/api/conversations").json() == convs_before
        assert client.get("/api/state").json()["state"] == "standby"

        # Start multi-sentence speech asynchronously, verify SPEAKING state once playback starts, then Pause
        synthesized_texts.clear()
        fake_sd.recorder["started_event"].clear()
        long_text = (
            "First sentence is speaking right now. "
            "Second sentence follows smoothly! "
            "Third sentence finishes the reply."
        )
        start_res = client.post("/api/tts/speak", json={"text": long_text, "wait": False})
        assert start_res.status_code == 200
        assert fake_sd.recorder["started_event"].wait(timeout=2.0)

        # Wait briefly for event loop to process _mark_playback_started
        deadline = time.monotonic() + 2.0
        while time.monotonic() < deadline:
            if client.get("/api/state").json()["state"] == "speaking":
                break
            time.sleep(0.02)
        assert client.get("/api/state").json()["state"] == "speaking"

        # Pause mid-speech
        pause_res = client.post("/api/tts/pause")
        assert pause_res.status_code == 200
        assert pause_res.json()["tts_stage"] == "paused"
        assert pause_res.json()["can_resume"] is True

        # Resume -> finishes remaining sentences and returns cleanly to Standby
        resume_res = client.post("/api/tts/resume")
        assert resume_res.status_code == 200
        assert resume_res.json()["resumed"] is True

        deadline = time.monotonic() + 4.0
        while time.monotonic() < deadline:
            tts_st = client.get("/api/tts/status").json()
            if tts_st["tts_stage"] == "idle" and client.get("/api/state").json()["state"] == "standby":
                break
            time.sleep(0.04)
        assert client.get("/api/tts/status").json()["tts_stage"] == "idle"
        assert client.get("/api/state").json()["state"] == "standby"

        # Verify Emergency Stop immediately blocks & halts TTS
        fake_sd.recorder["started_event"].clear()
        client.post("/api/tts/speak", json={"text": "Sentence one. Sentence two.", "wait": False})
        assert fake_sd.recorder["started_event"].wait(timeout=2.0)

        em_res = client.post("/api/state/emergency-stop", json={"reason": "Immediate halt"})
        assert em_res.status_code == 200
        assert em_res.json()["emergency_stopped"] is True
        assert client.get("/api/tts/status").json()["tts_stage"] == "stopped"

        blocked = client.post("/api/tts/speak", json={"text": "Should be blocked."})
        assert blocked.status_code == 423


def test_browser_audio_delivery_and_voice_pipeline_coordination(tmp_path: Path) -> None:
    cfg = make_test_config(tmp_path)
    kr = InMemoryKeyringAdapter()
    # AudioOutputManager with NO sounddevice hardware -> uses browser clip delivery
    audio_mgr = AudioOutputManager(sounddevice_module=None)
    audio_mgr._load_sounddevice = lambda: None  # type: ignore[method-assign]

    def azure_ok_handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/cognitiveservices/v1"):
            return httpx.Response(200, content=make_test_wav(100))
        return httpx.Response(200, json=[])

    def groq_handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/audio/transcriptions"):
            return httpx.Response(200, json={"text": "Buddy pause", "language": "en"})
        return httpx.Response(200, json={"data": [{"id": "whisper-large-v3-turbo"}]})

    app = create_app(
        cfg,
        keyring_backend=kr,
        azure_transport=httpx.MockTransport(azure_ok_handler),
        groq_transport=httpx.MockTransport(groq_handler),
        tts_audio_output=audio_mgr,
        playback_start_timeout_seconds=3.0,
        playback_complete_timeout_seconds=5.0,
    )

    with TestClient(app) as client:
        client.put("/api/credentials/azure_tts", json={"api_key": "az-browser-key"})
        client.put("/api/credentials/groq", json={"api_key": "gsk_browser_voice_test"})
        client.put(
            "/api/settings",
            json={"tts": {"provider": "azure", "outputDeviceId": "browser"}},
        )

        with client.websocket_connect("/ws/state") as ws:
            snap_msg = ws.receive_json()
            assert snap_msg["type"] == "snapshot"

            # Trigger async speech routed to Browser Audio Output
            speak_res = client.post("/api/tts/speak", json={"text": "Hello browser listener. Second sentence here.", "wait": False})
            assert speak_res.status_code == 200

            play_event = None
            for _ in range(15):
                ev = ws.receive_json()
                if ev["type"] == "tts_play_clip":
                    play_event = ev["payload"]
                    break
            assert play_event is not None
            clip_id = play_event["clip_id"]

            # Download ephemeral clip and verify no-store cache headers
            audio_dl = client.get(play_event["url"])
            assert audio_dl.status_code == 200
            assert "no-store" in audio_dl.headers.get("cache-control", "")
            assert len(audio_dl.content) > 64

            # Acknowledge playback started -> state enters SPEAKING
            ack_start = client.post("/api/tts/playback-ack", json={"clip_id": clip_id, "status": "started"})
            assert ack_start.status_code == 200
            deadline = time.monotonic() + 2.0
            while time.monotonic() < deadline:
                if client.get("/api/state").json()["state"] == "speaking":
                    break
                time.sleep(0.02)
            assert client.get("/api/state").json()["state"] == "speaking"

            # Voice command ("Buddy pause") transcribed via Groq pauses active TTS cleanly
            voice_pause = client.post(
                "/api/voice/transcribe",
                files={"file": ("cmd.wav", make_test_wav(100, sample_rate=16000), "audio/wav")},
            )
            assert voice_pause.status_code == 200
            assert client.get("/api/tts/status").json()["tts_stage"] == "paused"

            # Stop clears remaining paused queue and returns to standby
            stop_res = client.post("/api/tts/stop", json={"return_to_standby": True})
            assert stop_res.status_code == 200
            assert client.get("/api/tts/status").json()["tts_stage"] == "idle"
            assert client.get(play_event["url"]).status_code == 404
            assert client.get("/api/state").json()["state"] == "standby"
