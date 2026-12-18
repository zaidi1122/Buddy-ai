from __future__ import annotations

import asyncio
import json
import math
import struct
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional

import httpx
import pytest
from fastapi.testclient import TestClient
from keyring.errors import PasswordDeleteError
from starlette.websockets import WebSocketDisconnect

from backend.app import create_app
from backend.config import BackendConfig
from backend.voice.commands import (
    VoiceCommandAction,
    parse_voice_command,
    strip_wake_prefix,
)
from backend.voice.groq_stt import GroqSTTError, GroqSTTProvider, encode_pcm16_to_wav
from backend.voice.microphone import MicrophoneError, MicrophoneManager
from backend.voice.vad import FRAME_BYTES, FRAME_SAMPLES, SAMPLE_RATE_HZ, SpeechSegmenter, pcm16_rms
from backend.voice.wake_word import WakeWordDetector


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
        data_dir=tmp_path / "buddy_p4_data",
        keyring_service="BuddyAI.Phase4.Test",
        allow_vault_fallback=True,
    )


def make_pcm_silence(duration_ms: int, sample_rate: int = SAMPLE_RATE_HZ) -> bytes:
    n_samples = int(sample_rate * duration_ms / 1000)
    return b"\x00\x00" * n_samples


def make_pcm_tone(duration_ms: int, amplitude: int = 8000, freq_hz: float = 440.0) -> bytes:
    n_samples = int(SAMPLE_RATE_HZ * duration_ms / 1000)
    frames = [
        int(max(-32767, min(32767, amplitude * math.sin(2.0 * math.pi * freq_hz * (i / SAMPLE_RATE_HZ)))))
        for i in range(n_samples)
    ]
    return struct.pack(f"<{n_samples}h", *frames)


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


# ---------------------------------------------------------------------------
# 1. MicrophoneManager tests (hardware mock + browser fallback + error handling)
# ---------------------------------------------------------------------------


class FakeInputStream:
    def __init__(self, *, active: bool = True, callback: Any = None) -> None:
        self.active = active
        self.started = False
        self.stopped = False
        self.closed = False
        self.callback = callback

    def start(self) -> None:
        self.started = True

    def stop(self) -> None:
        self.stopped = True
        self.active = False

    def close(self) -> None:
        self.closed = True


class FakeSoundDeviceModule:
    class default:
        device = (1, 0)

    def __init__(self, *, open_error: Optional[Exception] = None) -> None:
        self._open_error = open_error
        self.streams_created: list[FakeInputStream] = []
        self.last_device_idx: Optional[int] = None

    def query_devices(self) -> list[dict[str, Any]]:
        return [
            {"name": "Speakers (Realtek)", "max_input_channels": 0, "default_samplerate": 48000},
            {"name": "Desktop Array Mic", "max_input_channels": 2, "default_samplerate": 16000},
            {"name": "USB Studio Mic", "max_input_channels": 1, "default_samplerate": 44100},
        ]

    def RawInputStream(self, **kwargs: Any) -> FakeInputStream:
        if self._open_error is not None:
            raise self._open_error
        self.last_device_idx = kwargs.get("device")
        stream = FakeInputStream(callback=kwargs.get("callback"))
        self.streams_created.append(stream)
        return stream


def test_microphone_enumeration_switching_and_single_stream_cleanup() -> None:
    fake_sd = FakeSoundDeviceModule()
    captured: list[bytes] = []
    errors: list[tuple[str, str]] = []
    mgr = MicrophoneManager(
        on_pcm_frame=captured.append,
        on_error=lambda code, msg: errors.append((code, msg)),
        sounddevice_module=fake_sd,
    )

    catalog = mgr.list_devices()
    assert catalog["host_audio_available"] is True
    assert catalog["has_hardware_input"] is True
    ids = [d["id"] for d in catalog["devices"]]
    assert ids == ["hw:1", "hw:2", "browser"]
    hw1 = next(d for d in catalog["devices"] if d["id"] == "hw:1")
    assert hw1["is_default"] is True

    # Start default device -> selects hw:1
    res1 = mgr.start_capture("default")
    assert res1["running"] is True
    assert res1["transport"] == "portaudio"
    assert res1["device_label"] == "Desktop Array Mic"
    assert fake_sd.last_device_idx == 1
    first_stream = fake_sd.streams_created[0]

    # Switch to USB Studio Mic (hw:2) -> must close previous stream cleanly
    res2 = mgr.start_capture("hw:2")
    assert first_stream.stopped is True
    assert first_stream.closed is True
    assert res2["device_label"] == "USB Studio Mic"
    assert fake_sd.last_device_idx == 2

    # Emit real callback frame and verify delivery
    second_stream = fake_sd.streams_created[1]
    tone = make_pcm_tone(20)
    second_stream.callback(tone, FRAME_SAMPLES, None, None)
    time.sleep(0.05)
    assert len(captured) >= 1
    assert captured[0] == tone

    # Stop releases resource
    mgr.stop_capture()
    assert second_stream.stopped is True
    assert second_stream.closed is True
    assert mgr.capture_running is False
    assert errors == []


def test_microphone_error_classification_and_disconnect_callback() -> None:
    denied_sd = FakeSoundDeviceModule(open_error=RuntimeError("Permission denied by OS"))
    mgr_denied = MicrophoneManager(sounddevice_module=denied_sd)
    with pytest.raises(MicrophoneError) as exc_denied:
        mgr_denied.start_capture("default")
    assert exc_denied.value.code == "microphone_permission_denied"

    busy_sd = FakeSoundDeviceModule(open_error=RuntimeError("Device busy / in use"))
    mgr_busy = MicrophoneManager(sounddevice_module=busy_sd)
    with pytest.raises(MicrophoneError) as exc_busy:
        mgr_busy.start_capture("default")
    assert exc_busy.value.code == "microphone_busy"

    # Missing explicit device id
    ok_sd = FakeSoundDeviceModule()
    mgr_missing = MicrophoneManager(sounddevice_module=ok_sd)
    with pytest.raises(MicrophoneError) as exc_missing:
        mgr_missing.start_capture("hw:99")
    assert exc_missing.value.code == "microphone_not_found"

    # Unexpected disconnect triggers on_error
    disconnect_events: list[tuple[str, str]] = []
    mgr_disc = MicrophoneManager(
        on_error=lambda code, msg: disconnect_events.append((code, msg)),
        sounddevice_module=ok_sd,
    )
    mgr_disc.start_capture("default")
    ok_sd.streams_created[-1].active = False
    time.sleep(0.25)
    mgr_disc.stop_capture()
    assert any(code == "device_disconnected" for code, _ in disconnect_events)


# ---------------------------------------------------------------------------
# 2. VAD / SpeechSegmenter tests
# ---------------------------------------------------------------------------


def test_vad_speech_segmentation_silence_timeout_and_noise_rejection() -> None:
    seg = SpeechSegmenter(
        silence_duration_ms=400,
        listening_timeout_seconds=3,
        min_speech_ms=200,
    )

    # Pure silence for >3s triggers listening timeout cleanly
    timed_out = False
    silence = make_pcm_silence(100)
    for _ in range(35):
        res = seg.push_listening_audio(silence)
        if res.timed_out:
            timed_out = True
            break
    assert timed_out is True

    # Brief transient noise click (<200ms) followed by silence is discarded
    seg.reset()
    click_res = seg.push_listening_audio(make_pcm_tone(80, amplitude=7000))
    assert click_res.segment_completed is None
    discarded = False
    for _ in range(6):
        r = seg.push_listening_audio(make_pcm_silence(100))
        if r.discarded_short_noise:
            discarded = True
            break
    assert discarded is True

    # Real speech (600ms) followed by trailing silence completes an utterance segment
    seg.reset()
    speech_chunk = make_pcm_tone(600, amplitude=9000)
    res_speech = seg.push_listening_audio(speech_chunk)
    assert res_speech.is_speech is True
    assert res_speech.segment_completed is None

    completed: Optional[bytes] = None
    for _ in range(8):
        r = seg.push_listening_audio(make_pcm_silence(100))
        if r.segment_completed is not None:
            completed = r.segment_completed
            break
    assert completed is not None
    assert len(completed) > len(speech_chunk)
    assert pcm16_rms(speech_chunk) > 0.1


# ---------------------------------------------------------------------------
# 3. Offline WakeWordDetector tests (injected + real Vosk model check)
# ---------------------------------------------------------------------------


class FakeVoskRecognizer:
    def __init__(self, script: list[tuple[bool, dict[str, str]]]) -> None:
        self._script = list(script)
        self._last: dict[str, str] = {}
        self.reset_calls = 0

    def AcceptWaveform(self, _pcm: bytes) -> bool:
        if self._script:
            completed, payload = self._script.pop(0)
            self._last = payload
            return completed
        self._last = {"text": ""}
        return False

    def Result(self) -> str:
        return json.dumps(self._last)

    def PartialResult(self) -> str:
        return json.dumps(self._last)

    def Reset(self) -> None:
        self.reset_calls += 1


def test_wake_word_detector_real_offline_model_loads_cleanly() -> None:
    detector = WakeWordDetector()
    ok, err = detector.initialize()
    assert ok is True, f"Expected local cached Vosk model to load offline, got: {err}"
    assert detector.available is True
    # Feeding silence skips Kaldi processing and never falsely triggers
    assert detector.process_audio(make_pcm_silence(100), vad_active=False) is None


def test_wake_word_detector_phrases_and_cooldown_debounce() -> None:
    rec = FakeVoskRecognizer(
        [
            (False, {"partial": "hey buddy"}),
            (False, {"partial": "hey buddy"}),  # immediate echo should be debounced
            (True, {"text": "buddy pause"}),
        ]
    )
    detector = WakeWordDetector(cooldown_seconds=1.0, recognizer_factory=lambda: rec)
    ok, err = detector.initialize()
    assert ok is True and err is None

    tone = make_pcm_tone(40, amplitude=6000)
    det1 = detector.process_audio(tone, vad_active=True)
    assert det1 is not None
    assert det1.kind == "wake"
    assert det1.phrase == "hey buddy"
    assert rec.reset_calls == 1

    # Within cooldown window -> suppressed
    det2 = detector.process_audio(tone, vad_active=True)
    assert det2 is None

    # After cooldown expires, command phrase "buddy pause" triggers with command kind
    detector._last_trigger_at = time.monotonic() - 2.0
    det3 = detector.process_audio(tone, vad_active=True)
    assert det3 is not None
    assert det3.kind == "command"
    assert det3.phrase == "buddy pause"


# ---------------------------------------------------------------------------
# 4. Multilingual Priority Voice Command Parser tests
# ---------------------------------------------------------------------------


def test_voice_command_parser_multilingual_priority_and_false_positive_guards() -> None:
    # Stop commands (English, Roman Urdu, Urdu script)
    assert parse_voice_command("Buddy stop").action == VoiceCommandAction.STOP
    assert parse_voice_command("Stop buddy").action == VoiceCommandAction.STOP
    assert parse_voice_command("Buddy band ho jao").action == VoiceCommandAction.STOP
    assert parse_voice_command("Bas buddy").action == VoiceCommandAction.STOP
    assert parse_voice_command("بڈی بند ہو جاؤ").action == VoiceCommandAction.STOP

    # Pause commands
    assert parse_voice_command("Buddy pause").action == VoiceCommandAction.PAUSE
    assert parse_voice_command("Buddy ruk jao").action == VoiceCommandAction.PAUSE
    assert parse_voice_command("Thori der ruko").action == VoiceCommandAction.PAUSE
    assert parse_voice_command("بڈی رک جاؤ").action == VoiceCommandAction.PAUSE

    # Resume commands
    assert parse_voice_command("Buddy resume").action == VoiceCommandAction.RESUME
    assert parse_voice_command("Buddy dobara shuru karo").action == VoiceCommandAction.RESUME
    assert parse_voice_command("Buddy wapas chalo").action == VoiceCommandAction.RESUME
    assert parse_voice_command("دوبارہ شروع کرو", is_paused=True).action == VoiceCommandAction.RESUME

    # Standby commands
    assert parse_voice_command("Buddy go to standby").action == VoiceCommandAction.STANDBY
    assert parse_voice_command("Buddy so jao").action == VoiceCommandAction.STANDBY

    # Priority ordering: Stop > Pause > Resume > Standby
    mixed_stop_pause = parse_voice_command("Buddy pause nahi buddy stop")
    assert mixed_stop_pause.action == VoiceCommandAction.STOP

    # Wake activation vs inline conversational request
    wake_only = parse_voice_command("Hey Buddy!")
    assert wake_only.action == VoiceCommandAction.ACTIVATE

    had_wake, query = strip_wake_prefix("Hey Buddy, what is FastAPI?")
    assert had_wake is True
    assert query == "what is FastAPI?"
    inline = parse_voice_command("Hey Buddy, what is FastAPI?")
    assert inline.action == VoiceCommandAction.CONVERSATION
    assert inline.cleaned_query == "what is FastAPI?"

    # Safety: meta-question mentioning command keywords stays conversational, never stops/pauses
    meta = parse_voice_command("explain what buddy pause means")
    assert meta.action == VoiceCommandAction.CONVERSATION

    # Paused state rejects normal questions while allowing resume
    paused_chat = parse_voice_command("Mausam kaisa hai aaj?", is_paused=True)
    assert paused_chat.action == VoiceCommandAction.CONVERSATION
    assert "Ignored" in paused_chat.reason


# ---------------------------------------------------------------------------
# 5. GroqSTTProvider tests (MockTransport for multilingual STT + errors)
# ---------------------------------------------------------------------------


def test_groq_stt_multilingual_and_error_handling() -> None:
    captured_forms: list[bytes] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/models"):
            return httpx.Response(
                200,
                json={"data": [{"id": "whisper-large-v3"}, {"id": "whisper-large-v3-turbo"}]},
            )
        body_bytes = await request.aread()
        captured_forms.append(body_bytes)
        auth = request.headers.get("authorization", "")
        if "bad-key" in auth:
            return httpx.Response(401, json={"error": {"message": "Invalid API Key"}})
        if "rate-limit" in auth:
            return httpx.Response(429, json={"error": {"message": "Rate limit exceeded"}})
        if "quota-out" in auth:
            return httpx.Response(429, json={"error": {"message": "Monthly quota limit reached"}})
        if "server-err" in auth:
            return httpx.Response(503, text="Upstream busy")
        if "phantom" in auth:
            return httpx.Response(
                200,
                json={
                    "text": "Thank you.",
                    "language": "en",
                    "duration": 0.4,
                    "segments": [{"no_speech_prob": 0.95}],
                },
            )
        return httpx.Response(
            200,
            json={
                "text": "Aaj ka weather kaisa hai aur Python script likho",
                "language": "ur",
                "duration": 2.4,
                "segments": [{"no_speech_prob": 0.04}],
            },
        )

    transport = httpx.MockTransport(handler)

    async def run_checks() -> None:
        # Connection test
        ok_client = GroqSTTProvider(api_key="gsk_valid_test_key_1234", transport=transport)
        test_res = await ok_client.test_connection()
        assert test_res.connected is True
        assert test_res.model == "whisper-large-v3"

        # PCM -> WAV transcription
        pcm = make_pcm_tone(500, amplitude=6000)
        wav = encode_pcm16_to_wav(pcm)
        assert wav[:4] == b"RIFF"

        tr = await ok_client.transcribe_pcm16(pcm, language_mode="auto")
        assert tr.text == "Aaj ka weather kaisa hai aur Python script likho"
        assert tr.detected_language == "ur"
        assert tr.model == "whisper-large-v3"
        assert b"whisper-large-v3" in captured_forms[-1]

        # Explicit language focus sends language parameter
        await ok_client.transcribe_pcm16(pcm, language_mode="ur")
        assert b'name="language"\r\n\r\nur' in captured_forms[-1]

        # Error states
        with pytest.raises(GroqSTTError) as e_missing:
            await GroqSTTProvider(api_key="", transport=transport).transcribe_pcm16(pcm)
        assert e_missing.value.code == "missing_credentials"

        with pytest.raises(GroqSTTError) as e_401:
            await GroqSTTProvider(api_key="gsk_bad-key_1234", transport=transport).transcribe_pcm16(pcm)
        assert e_401.value.code == "invalid_api_key"

        with pytest.raises(GroqSTTError) as e_429:
            await GroqSTTProvider(api_key="gsk_rate-limit_1234", transport=transport).transcribe_pcm16(pcm)
        assert e_429.value.code == "rate_limit"
        assert e_429.value.retryable is True

        with pytest.raises(GroqSTTError) as e_quota:
            await GroqSTTProvider(api_key="gsk_quota-out_1234", transport=transport).transcribe_pcm16(pcm)
        assert e_quota.value.code == "quota_exceeded"
        assert e_quota.value.retryable is False

        with pytest.raises(GroqSTTError) as e_503:
            await GroqSTTProvider(api_key="gsk_server-err_1234", transport=transport).transcribe_pcm16(pcm)
        assert e_503.value.code == "provider_unavailable"

        with pytest.raises(GroqSTTError) as e_phantom:
            await GroqSTTProvider(api_key="gsk_phantom_1234", transport=transport).transcribe_pcm16(pcm)
        assert e_phantom.value.code == "empty_transcription"

        with pytest.raises(GroqSTTError) as e_fmt:
            await ok_client.transcribe_audio_file(audio_bytes=b"1234", filename="clip.exe")
        assert e_fmt.value.code == "unsupported_audio_format"

    asyncio.run(run_checks())


# ---------------------------------------------------------------------------
# 6. End-to-End FastAPI Voice Pipeline, Commands, AI Brain & Emergency Stop
# ---------------------------------------------------------------------------


def test_end_to_end_voice_pipeline_commands_gemini_and_emergency_stop(tmp_path: Path) -> None:
    cfg = make_test_config(tmp_path)
    keyring = InMemoryKeyringAdapter()

    # Configurable response queue for Groq STT upload calls
    next_transcripts = [
        {"text": "Hey Buddy", "language": "en"},
        {"text": "Mujhe Python dictionary samjhao", "language": "ur"},
        {"text": "Buddy ruk jao", "language": "ur"},
        {"text": "Yeh sawal ignore hona chahiye", "language": "ur"},
        {"text": "Buddy dobara shuru karo", "language": "ur"},
        {"text": "Buddy band ho jao", "language": "ur"},
    ]

    async def groq_handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/models"):
            return httpx.Response(200, json={"data": [{"id": "whisper-large-v3"}]})
        payload = next_transcripts.pop(0)
        return httpx.Response(
            200,
            json={
                "text": payload["text"],
                "language": payload["language"],
                "duration": 1.6,
                "segments": [{"no_speech_prob": 0.01}],
            },
        )

    gemini_prompts: list[str] = []

    async def gemini_handler(mode: str, _model: str, contents: Any, _config: Any) -> Any:
        # Capture last user turn text
        last_turn = contents[-1].parts[0].text if hasattr(contents[-1], "parts") else str(contents[-1])
        gemini_prompts.append(last_turn)

        async def _stream() -> Any:
            yield FakeGenResp(
                text="Python dictionary key-value pairs store karti hai.",
                usage_metadata=FakeUsageMeta(12, 8, 20),
            )

        if mode == "stream":
            return _stream()
        return FakeGenResp(text="Gemini OK", usage_metadata=FakeUsageMeta(5, 3, 8))

    fake_sd = FakeSoundDeviceModule()
    mic_mgr = MicrophoneManager(sounddevice_module=fake_sd)
    fake_rec = FakeVoskRecognizer([])
    wake_det = WakeWordDetector(recognizer_factory=lambda: fake_rec)

    app = create_app(
        cfg,
        keyring_backend=keyring,
        gemini_client_factory=lambda _k, _t: FakeGeminiClient(gemini_handler),
        groq_transport=httpx.MockTransport(groq_handler),
        mic_manager=mic_mgr,
        wake_detector=wake_det,
    )

    with TestClient(app) as client:
        # Store Gemini + Groq credentials
        assert client.put("/api/credentials/gemini", json={"api_key": "AIzaFakeGeminiKey12345"}).status_code == 200
        assert client.put("/api/credentials/groq", json={"api_key": "gsk_FakeGroqKey_12345"}).status_code == 200

        # Test Groq STT endpoint returns real connected status
        t_groq = client.post("/api/providers/groq/test")
        assert t_groq.status_code == 200
        assert t_groq.json()["connected"] is True

        # Persist Phase 4 voice settings and verify device discovery
        devs = client.get("/api/voice/devices").json()
        assert devs["has_hardware_input"] is True
        put_voice = client.put(
            "/api/settings",
            json={
                "voice": {
                    "wakeWordEnabled": True,
                    "standbyListeningEnabled": True,
                    "selectedDeviceId": "default",
                    "languageMode": "auto",
                    "silenceDurationMs": 900,
                    "listeningTimeoutSeconds": 10,
                    "wakeSensitivity": "high",
                    "activationResponse": "Ji, main sun raha hoon.",
                    "noiseSuppression": True,
                    "autoGainControl": True,
                }
            },
        )
        assert put_voice.status_code == 200
        assert put_voice.json()["preferences"]["voice"]["activationResponse"] == "Ji, main sun raha hoon."

        wav_bytes = encode_pcm16_to_wav(make_pcm_tone(400))

        # 1. Wake phrase upload activates listening + emits Phase 5 hook payload
        r_wake = client.post(
            "/api/voice/transcribe",
            files={"file": ("wake.wav", wav_bytes, "audio/wav")},
        )
        assert r_wake.status_code == 200
        d_wake = r_wake.json()
        assert d_wake["action"] == "activate"
        assert d_wake["voice_status"]["voice_stage"] == "listening"
        assert d_wake["voice_status"]["phase5_output_hook"]["text"] == "Ji, main sun raha hoon."
        assert d_wake["voice_status"]["phase5_output_hook"]["tts_pending"] is True

        # 2. Conversational Urdu/Roman Urdu query routes through Gemini AI Brain & saves messages
        r_chat = client.post(
            "/api/voice/transcribe",
            files={"file": ("query.wav", wav_bytes, "audio/wav")},
        )
        assert r_chat.status_code == 200
        d_chat = r_chat.json()
        assert d_chat["ok"] is True
        assert d_chat["action"] == "conversation"
        conv_id = d_chat["conversation_id"]
        assert conv_id
        assert gemini_prompts[-1] == "Mujhe Python dictionary samjhao"

        conv_detail = client.get(f"/api/conversations/{conv_id}").json()
        assert len(conv_detail["messages"]) == 2
        assert conv_detail["messages"][1]["content"] == "Python dictionary key-value pairs store karti hai."

        # Phase 5 hook holds AI reply text cleanly
        vs_after_chat = client.get("/api/voice/status").json()
        assert vs_after_chat["phase5_output_hook"]["source"] == "ai_response"
        assert "Python dictionary" in vs_after_chat["phase5_output_hook"]["text"]

        # 3. Roman Urdu Pause command transitions to PAUSED and blocks ordinary speech
        r_pause = client.post(
            "/api/voice/transcribe",
            files={"file": ("pause.wav", wav_bytes, "audio/wav")},
        )
        assert r_pause.status_code == 200
        assert r_pause.json()["action"] == "pause"
        assert client.get("/api/state").json()["state"] == "paused"

        r_ignored = client.post(
            "/api/voice/transcribe",
            files={"file": ("ignored.wav", wav_bytes, "audio/wav")},
        )
        assert r_ignored.status_code == 200
        assert r_ignored.json()["paused"] is True
        assert len(gemini_prompts) == 1  # Gemini was NOT called while paused!

        # 4. Roman Urdu Resume command restores standby & preserves active conversation
        r_resume = client.post(
            "/api/voice/transcribe",
            files={"file": ("resume.wav", wav_bytes, "audio/wav")},
        )
        assert r_resume.status_code == 200
        assert r_resume.json()["action"] == "resume"
        assert client.get("/api/state").json()["state"] == "standby"
        assert client.get("/api/voice/status").json()["active_conversation_id"] == conv_id

        # 5. Roman Urdu Stop command transitions voice stage to stopped cleanly
        r_stop = client.post(
            "/api/voice/transcribe",
            files={"file": ("stop.wav", wav_bytes, "audio/wav")},
        )
        assert r_stop.status_code == 200
        assert r_stop.json()["action"] == "stop"
        assert r_stop.json()["voice_status"]["voice_stage"] == "stopped"

        # 6. Mic OFF stops capture and rejects manual listening start
        client.post("/api/state/mic", json={"enabled": False})
        assert mic_mgr.capture_running is False
        assert client.get("/api/voice/status").json()["voice_stage"] == "mic_off"
        r_mic_off = client.post("/api/voice/listen/start", json={})
        assert r_mic_off.status_code == 400
        assert r_mic_off.json()["error"] == "microphone_off"

        # Turn Mic ON again, then verify Emergency Stop locks all voice endpoints (423)
        client.post("/api/state/mic", json={"enabled": True})
        assert client.post("/api/state/emergency-stop", json={"reason": "Safety test"}).status_code == 200
        assert client.post("/api/voice/listen/start", json={}).status_code == 423
        assert client.post("/api/voice/pause").status_code == 423
        assert client.post("/api/voice/resume").status_code == 423
        assert client.post(
            "/api/voice/transcribe",
            files={"file": ("blocked.wav", wav_bytes, "audio/wav")},
        ).status_code == 423
        assert mic_mgr.capture_running is False


def test_browser_pcm_websocket_wake_and_origin_enforcement(tmp_path: Path) -> None:
    cfg = make_test_config(tmp_path)
    keyring = InMemoryKeyringAdapter()

    # No host hardware audio -> selects browser transport
    mic_mgr = MicrophoneManager(sounddevice_module=None)
    fake_rec = FakeVoskRecognizer([(False, {"partial": "hello buddy"})])
    wake_det = WakeWordDetector(cooldown_seconds=1.0, recognizer_factory=lambda: fake_rec)

    app = create_app(
        cfg,
        keyring_backend=keyring,
        mic_manager=mic_mgr,
        wake_detector=wake_det,
    )

    with TestClient(app) as client:
        # Untrusted cross-origin WebSocket rejected with 1008
        with pytest.raises(WebSocketDisconnect) as ws_err:
            with client.websocket_connect("/ws/voice", headers={"Origin": "https://evil.example"}):
                pass
        assert ws_err.value.code == 1008

        # Trusted local WebSocket connects, accepts ping & binary PCM frames -> triggers wake word
        with client.websocket_connect("/ws/voice", headers={"Origin": "http://localhost:3000"}) as ws:
            initial = json.loads(ws.receive_text())
            assert initial["type"] == "voice_state"
            assert initial["payload"]["transport"] == "browser"
            assert initial["payload"]["browser_clients_connected"] == 1

            ws.send_text(json.dumps({"type": "ping"}))
            pong = json.loads(ws.receive_text())
            assert pong["type"] == "pong"

            # Send loud PCM tone so RMS VAD gate opens and FakeVoskRecognizer hears "hello buddy"
            ws.send_bytes(make_pcm_tone(40, amplitude=8000)[:FRAME_BYTES])
            time.sleep(0.15)

        vs = client.get("/api/voice/status").json()
        assert vs["last_wake_phrase"] == "hello buddy"
        assert vs["voice_stage"] == "listening"
        assert vs["browser_clients_connected"] == 0
