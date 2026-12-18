from __future__ import annotations

import uuid
from typing import Any, Callable, Optional

from .ai.base import AIErrorCategory
from .ai.custom_provider import CustomAPIProvider
from .ai.gemini_provider import GeminiProvider
from .credentials import CredentialManager
from .database import DatabaseManager
from .models import (
    AiBrainProvider,
    BuddyPreferences,
    CredentialProviderKey,
    CustomAuthType,
    LogCategory,
    LogStatus,
    ProviderReadiness,
    TtsProvider,
)
from .tts.azure_provider import AzureTTSProvider
from .tts.elevenlabs_provider import ElevenLabsTTSProvider
from .voice.groq_stt import GroqSTTProvider


def evaluate_provider_readiness(
    prefs: BuddyPreferences,
    creds: CredentialManager,
    db: Optional[DatabaseManager] = None,
) -> tuple[dict[str, ProviderReadiness], bool, list[str]]:
    """
    Evaluate structural readiness + verified live connection state for all providers.
    Only reports connected=True when a real backend connection test succeeded for the
    current configuration and credential.
    """
    statuses = creds.list_statuses()
    meta_map = db.get_all_credential_metadata() if db is not None else {}
    providers: dict[str, ProviderReadiness] = {}
    overall_issues: list[str] = []

    # 1. Google Gemini (Phase 3 Implemented)
    gemini_cred = statuses[CredentialProviderKey.GEMINI].configured
    gemini_model = prefs.aiBrain.geminiModel.strip()
    gemini_cfg_ok = bool(gemini_model)
    gemini_meta = meta_map.get("gemini", {})
    gemini_verified = (
        gemini_meta.get("last_test_status") == "connected"
        and gemini_cred
        and gemini_cfg_ok
    )
    gemini_issues: list[str] = []
    if prefs.aiBrain.provider == AiBrainProvider.GOOGLE_GEMINI and not gemini_cred:
        gemini_issues.append("Google Gemini API key not stored in Credential Manager.")
    if not gemini_cfg_ok:
        gemini_issues.append("No Google Gemini model is selected.")

    if not gemini_cred:
        gemini_status_text = "Not Configured (Add API key in Settings)"
    elif gemini_verified:
        gemini_status_text = f"Connected ({gemini_model})"
    elif gemini_meta.get("last_test_status"):
        gemini_status_text = f"Not Connected ({gemini_meta.get('last_test_status')})"
    else:
        gemini_status_text = "Configured · Not Tested"

    providers["gemini"] = ProviderReadiness(
        provider="gemini",
        label="Google Gemini",
        implemented=True,
        connected=gemini_verified,
        config_valid=gemini_cfg_ok,
        credentials_stored=gemini_cred,
        status_text=gemini_status_text,
        model=gemini_model,
        last_tested_at=gemini_meta.get("last_tested_at"),
        last_error=None if gemini_verified else gemini_meta.get("last_test_detail"),
        issues=gemini_issues,
    )

    # 2. Groq Whisper Large V3 (Phase 4 Implemented)
    groq_cred = statuses[CredentialProviderKey.GROQ].configured
    groq_model = prefs.stt.whisperModel.strip()
    groq_cfg_ok = bool(groq_model)
    groq_meta = meta_map.get("groq", {})
    groq_verified = (
        groq_meta.get("last_test_status") == "connected"
        and groq_cred
        and groq_cfg_ok
    )
    groq_issues: list[str] = []
    if not groq_cred:
        groq_issues.append("Groq API key not stored in Credential Manager.")
    if not groq_cfg_ok:
        groq_issues.append("No Groq Whisper model is selected.")

    if not groq_cred:
        groq_status_text = "Not Configured (Add API key in Settings)"
    elif groq_verified:
        groq_status_text = f"Connected ({groq_model})"
    elif groq_meta.get("last_test_status"):
        groq_status_text = f"Not Connected ({groq_meta.get('last_test_status')})"
    else:
        groq_status_text = "Configured · Not Tested"

    providers["groq"] = ProviderReadiness(
        provider="groq",
        label="Groq Whisper",
        implemented=True,
        connected=groq_verified,
        config_valid=groq_cfg_ok,
        credentials_stored=groq_cred,
        status_text=groq_status_text,
        model=groq_model,
        last_tested_at=groq_meta.get("last_tested_at"),
        last_error=None if groq_verified else groq_meta.get("last_test_detail"),
        issues=groq_issues,
    )

    # 3. Microsoft Azure AI Speech (Phase 5 Implemented)
    azure_cred = statuses[CredentialProviderKey.AZURE_TTS].configured
    azure_region = prefs.tts.azure.region.strip()
    azure_voice = prefs.tts.azure.voice.strip()
    azure_cfg_ok = bool(azure_region and azure_voice)
    azure_meta = meta_map.get("azure_tts", {})
    azure_verified = (
        azure_meta.get("last_test_status") == "connected"
        and azure_cred
        and azure_cfg_ok
    )
    azure_issues: list[str] = []
    if not azure_region:
        azure_issues.append("Azure Speech region is missing.")
    if not azure_voice:
        azure_issues.append("Azure Speech voice is missing.")
    if prefs.tts.provider == TtsProvider.AZURE and not azure_cred:
        azure_issues.append("Azure Speech API key not stored in Credential Manager.")

    if not azure_cred:
        azure_status_text = "Not Configured (Add API key in Settings)"
    elif not azure_cfg_ok:
        azure_status_text = "Configuration Incomplete"
    elif azure_verified:
        azure_status_text = f"Connected ({azure_voice})"
    elif azure_meta.get("last_test_status"):
        azure_status_text = f"Not Connected ({azure_meta.get('last_test_status')})"
    else:
        azure_status_text = "Configured · Not Tested"

    providers["azure_tts"] = ProviderReadiness(
        provider="azure_tts",
        label="Microsoft Azure AI Speech",
        implemented=True,
        connected=azure_verified,
        config_valid=azure_cfg_ok,
        credentials_stored=azure_cred,
        status_text=azure_status_text,
        model=azure_voice or None,
        last_tested_at=azure_meta.get("last_tested_at"),
        last_error=None if azure_verified else azure_meta.get("last_test_detail"),
        issues=azure_issues,
    )

    # 4. ElevenLabs (Phase 5 Implemented)
    eleven_cred = statuses[CredentialProviderKey.ELEVENLABS].configured
    eleven_voice = prefs.tts.elevenlabs.voice.strip()
    eleven_model = prefs.tts.elevenlabs.model.strip()
    eleven_cfg_ok = bool(eleven_voice and eleven_model)
    eleven_meta = meta_map.get("elevenlabs", {})
    eleven_verified = (
        eleven_meta.get("last_test_status") == "connected"
        and eleven_cred
        and eleven_cfg_ok
    )
    eleven_issues: list[str] = []
    if not eleven_voice:
        eleven_issues.append("ElevenLabs voice or Voice ID is missing.")
    if not eleven_model:
        eleven_issues.append("ElevenLabs model is missing.")
    if prefs.tts.provider == TtsProvider.ELEVENLABS and not eleven_cred:
        eleven_issues.append("ElevenLabs API key not stored in Credential Manager.")

    if not eleven_cred:
        eleven_status_text = "Not Configured (Add API key in Settings)"
    elif not eleven_cfg_ok:
        eleven_status_text = "Configuration Incomplete"
    elif eleven_verified:
        eleven_status_text = f"Connected ({eleven_voice} · {eleven_model})"
    elif eleven_meta.get("last_test_status"):
        eleven_status_text = f"Not Connected ({eleven_meta.get('last_test_status')})"
    else:
        eleven_status_text = "Configured · Not Tested"

    providers["elevenlabs"] = ProviderReadiness(
        provider="elevenlabs",
        label="ElevenLabs",
        implemented=True,
        connected=eleven_verified,
        config_valid=eleven_cfg_ok,
        credentials_stored=eleven_cred,
        status_text=eleven_status_text,
        model=eleven_model or None,
        last_tested_at=eleven_meta.get("last_tested_at"),
        last_error=None if eleven_verified else eleven_meta.get("last_test_detail"),
        issues=eleven_issues,
    )

    # 5. Custom API (Phase 3 Implemented)
    custom_cred = statuses[CredentialProviderKey.CUSTOM_API].configured
    custom_issues: list[str] = []
    custom_cfg_ok = bool(
        prefs.customApi.providerName.strip()
        and prefs.customApi.baseUrl.strip()
        and prefs.customApi.modelId.strip()
    )
    custom_creds_ok = custom_cred if prefs.customApi.authType != CustomAuthType.NONE else True
    custom_meta = meta_map.get("custom_api", {})
    custom_verified = (
        custom_meta.get("last_test_status") == "connected"
        and prefs.customApi.enabled
        and custom_cfg_ok
        and custom_creds_ok
    )

    if prefs.aiBrain.provider == AiBrainProvider.CUSTOM_API:
        if not prefs.customApi.enabled:
            custom_issues.append("Custom API provider is disabled.")
        if not custom_cfg_ok:
            custom_issues.append("Custom API provider name, base URL, or model ID is missing.")
        if prefs.customApi.authType != CustomAuthType.NONE and not custom_cred:
            custom_issues.append("Custom API credential not stored in Credential Manager.")
        if (
            prefs.customApi.authType == CustomAuthType.CUSTOM_HEADER
            and not prefs.customApi.customAuthHeader.strip()
        ):
            custom_issues.append("Custom authentication header name is required.")

    if not prefs.customApi.enabled:
        custom_status_text = "Disabled"
    elif not custom_cfg_ok or not custom_creds_ok:
        custom_status_text = "Not Configured"
    elif custom_verified:
        custom_status_text = f"Connected ({prefs.customApi.modelId.strip()})"
    elif custom_meta.get("last_test_status"):
        custom_status_text = f"Not Connected ({custom_meta.get('last_test_status')})"
    else:
        custom_status_text = "Configured · Not Tested"

    providers["custom_api"] = ProviderReadiness(
        provider="custom_api",
        label=f"Custom API ({prefs.customApi.providerName.strip()})"
        if prefs.customApi.providerName.strip()
        else "Custom API",
        implemented=True,
        connected=custom_verified,
        config_valid=custom_cfg_ok,
        credentials_stored=custom_creds_ok,
        status_text=custom_status_text,
        model=prefs.customApi.modelId.strip() or None,
        last_tested_at=custom_meta.get("last_tested_at"),
        last_error=None if custom_verified else custom_meta.get("last_test_detail"),
        issues=custom_issues,
    )

    # Aggregate active selection issues
    if prefs.aiBrain.provider == AiBrainProvider.GOOGLE_GEMINI:
        overall_issues.extend(gemini_issues)
    else:
        overall_issues.extend(custom_issues)

    return providers, len(overall_issues) == 0, overall_issues


async def test_provider_connection(
    *,
    provider_key: str,
    prefs: BuddyPreferences,
    creds: CredentialManager,
    db: DatabaseManager,
    gemini_client_factory: Optional[Callable[[str, int], Any]] = None,
    custom_transport: Optional[Any] = None,
    groq_transport: Optional[Any] = None,
    azure_transport: Optional[Any] = None,
    elevenlabs_transport: Optional[Any] = None,
) -> dict[str, Any]:
    """
    Execute real connection verification for Phase 3 AI providers ('gemini', 'custom_api'),
    Phase 4 Speech Recognition ('groq'), and Phase 5 Text-to-Speech ('azure_tts', 'elevenlabs').
    """
    providers, _, _ = evaluate_provider_readiness(prefs, creds, db)
    if provider_key not in providers:
        raise KeyError(f"Unknown provider '{provider_key}'.")

    info = providers[provider_key]

    if provider_key == "gemini":
        api_key = creds.get_secret_internal(CredentialProviderKey.GEMINI)
        adapter = GeminiProvider(
            api_key=api_key,
            model=prefs.aiBrain.geminiModel.strip(),
            timeout_seconds=prefs.aiBrain.requestTimeoutSeconds,
            client_factory=gemini_client_factory,
        )
        res = await adapter.test_connection()
        db.record_provider_test_metadata(
            provider_key="gemini",
            status=res.status,
            detail=res.message,
        )
        db.record_usage_event(
            request_id=f"test-gemini-{uuid.uuid4().hex[:12]}",
            conversation_id=None,
            provider="gemini",
            model=res.model,
            operation="connection_test",
            status="success" if res.connected else "error",
            error_category=res.error_category.value if res.error_category else None,
            latency_ms=res.latency_ms,
        )
        log = db.add_log(
            category=LogCategory.AI,
            message=res.message,
            status=LogStatus.SUCCESS if res.connected else LogStatus.ERROR,
            error_detail=res.detail if not res.connected else None,
        )
        return {
            "provider": "gemini",
            "connected": res.connected,
            "implemented": True,
            "config_valid": info.config_valid,
            "credentials_stored": info.credentials_stored,
            "status": res.status,
            "model": res.model,
            "latency_ms": res.latency_ms,
            "error_category": res.error_category.value if res.error_category else None,
            "message": res.message,
            "log": log.model_dump(mode="json"),
        }

    if provider_key == "custom_api":
        if not prefs.customApi.enabled:
            msg = "Custom API provider is currently disabled. Enable it in Custom API Settings before testing."
            db.record_provider_test_metadata(
                provider_key="custom_api",
                status=AIErrorCategory.PROVIDER_DISABLED.value,
                detail=msg,
            )
            log = db.add_log(
                category=LogCategory.SETTINGS,
                message=msg,
                status=LogStatus.WARNING,
            )
            return {
                "provider": "custom_api",
                "connected": False,
                "implemented": True,
                "config_valid": info.config_valid,
                "credentials_stored": info.credentials_stored,
                "status": AIErrorCategory.PROVIDER_DISABLED.value,
                "model": prefs.customApi.modelId.strip(),
                "message": msg,
                "log": log.model_dump(mode="json"),
            }

        api_key = creds.get_secret_internal(CredentialProviderKey.CUSTOM_API)
        adapter_c = CustomAPIProvider(
            config=prefs.customApi,
            api_key=api_key,
            transport=custom_transport,
        )
        res = await adapter_c.test_connection()
        db.record_provider_test_metadata(
            provider_key="custom_api",
            status=res.status,
            detail=res.message,
        )
        db.record_usage_event(
            request_id=f"test-custom-{uuid.uuid4().hex[:12]}",
            conversation_id=None,
            provider="custom_api",
            model=res.model,
            operation="connection_test",
            status="success" if res.connected else "error",
            error_category=res.error_category.value if res.error_category else None,
            latency_ms=res.latency_ms,
        )
        log = db.add_log(
            category=LogCategory.AI,
            message=res.message,
            status=LogStatus.SUCCESS if res.connected else LogStatus.ERROR,
            error_detail=res.detail if not res.connected else None,
        )
        return {
            "provider": "custom_api",
            "connected": res.connected,
            "implemented": True,
            "config_valid": info.config_valid,
            "credentials_stored": info.credentials_stored,
            "status": res.status,
            "model": res.model,
            "latency_ms": res.latency_ms,
            "error_category": res.error_category.value if res.error_category else None,
            "message": res.message,
            "log": log.model_dump(mode="json"),
        }

    if provider_key == "groq":
        api_key = creds.get_secret_internal(CredentialProviderKey.GROQ)
        stt = GroqSTTProvider(
            api_key=api_key,
            model=prefs.stt.whisperModel.strip(),
            timeout_seconds=min(30, prefs.aiBrain.requestTimeoutSeconds),
            transport=groq_transport,
        )
        res_g = await stt.test_connection()
        db.record_provider_test_metadata(
            provider_key="groq",
            status=res_g.status,
            detail=res_g.message,
        )
        db.record_usage_event(
            request_id=f"test-groq-{uuid.uuid4().hex[:12]}",
            conversation_id=None,
            provider="groq",
            model=res_g.model,
            operation="connection_test",
            status="success" if res_g.connected else "error",
            error_category=res_g.error_category,
            latency_ms=res_g.latency_ms,
        )
        log = db.add_log(
            category=LogCategory.MICROPHONE,
            message=res_g.message,
            status=LogStatus.SUCCESS if res_g.connected else LogStatus.ERROR,
            error_detail=res_g.detail if not res_g.connected else None,
        )
        return {
            "provider": "groq",
            "connected": res_g.connected,
            "implemented": True,
            "config_valid": info.config_valid,
            "credentials_stored": info.credentials_stored,
            "status": res_g.status,
            "model": res_g.model,
            "latency_ms": res_g.latency_ms,
            "error_category": res_g.error_category,
            "message": res_g.message,
            "log": log.model_dump(mode="json"),
        }

    if provider_key == "azure_tts":
        api_key = creds.get_secret_internal(CredentialProviderKey.AZURE_TTS)
        azure = AzureTTSProvider(
            api_key=api_key,
            region=prefs.tts.azure.region.strip(),
            voice=prefs.tts.azure.voice.strip(),
            speaking_rate=prefs.tts.azure.speakingRate,
            pitch_percent=prefs.tts.azure.pitchPercent,
            style_degree=prefs.tts.azure.styleDegree,
            timeout_seconds=min(25, prefs.aiBrain.requestTimeoutSeconds),
            transport=azure_transport,
        )
        res_az = await azure.test_connection()
        db.record_provider_test_metadata(
            provider_key="azure_tts",
            status=res_az.status,
            detail=res_az.message,
        )
        db.record_usage_event(
            request_id=f"test-azure-{uuid.uuid4().hex[:12]}",
            conversation_id=None,
            provider="azure",
            model=res_az.model,
            operation="connection_test",
            status="success" if res_az.connected else "error",
            error_category=res_az.error_category,
            latency_ms=res_az.latency_ms,
        )
        log = db.add_log(
            category=LogCategory.SETTINGS,
            message=res_az.message,
            status=LogStatus.SUCCESS if res_az.connected else LogStatus.ERROR,
            error_detail=res_az.detail if not res_az.connected else None,
        )
        return {
            "provider": "azure_tts",
            "connected": res_az.connected,
            "implemented": True,
            "config_valid": info.config_valid,
            "credentials_stored": info.credentials_stored,
            "status": res_az.status,
            "model": res_az.model,
            "latency_ms": res_az.latency_ms,
            "error_category": res_az.error_category,
            "voice_count": res_az.voice_count,
            "selected_voice_verified": res_az.selected_voice_verified,
            "supported_styles": res_az.supported_styles,
            "message": res_az.message,
            "log": log.model_dump(mode="json"),
        }

    # elevenlabs
    api_key = creds.get_secret_internal(CredentialProviderKey.ELEVENLABS)
    eleven = ElevenLabsTTSProvider(
        api_key=api_key,
        voice=prefs.tts.elevenlabs.voice.strip(),
        model=prefs.tts.elevenlabs.model.strip(),
        stability=prefs.tts.elevenlabs.stability,
        similarity_boost=prefs.tts.elevenlabs.similarityBoost,
        style=prefs.tts.elevenlabs.style,
        use_speaker_boost=prefs.tts.elevenlabs.useSpeakerBoost,
        speed=prefs.tts.elevenlabs.speed,
        timeout_seconds=min(25, prefs.aiBrain.requestTimeoutSeconds),
        transport=elevenlabs_transport,
    )
    res_el = await eleven.test_connection()
    db.record_provider_test_metadata(
        provider_key="elevenlabs",
        status=res_el.status,
        detail=res_el.message,
    )
    db.record_usage_event(
        request_id=f"test-elevenlabs-{uuid.uuid4().hex[:12]}",
        conversation_id=None,
        provider="elevenlabs",
        model=res_el.model,
        operation="connection_test",
        status="success" if res_el.connected else "error",
        error_category=res_el.error_category,
        latency_ms=res_el.latency_ms,
    )
    log = db.add_log(
        category=LogCategory.SETTINGS,
        message=res_el.message,
        status=LogStatus.SUCCESS if res_el.connected else LogStatus.ERROR,
        error_detail=res_el.detail if not res_el.connected else None,
    )
    return {
        "provider": "elevenlabs",
        "connected": res_el.connected,
        "implemented": True,
        "config_valid": info.config_valid,
        "credentials_stored": info.credentials_stored,
        "status": res_el.status,
        "model": res_el.model,
        "latency_ms": res_el.latency_ms,
        "error_category": res_el.error_category,
        "voice_count": res_el.voice_count,
        "selected_voice_verified": res_el.selected_voice_verified,
        "compatibility_warning": res_el.compatibility_warning,
        "message": res_el.message,
        "log": log.model_dump(mode="json"),
    }
