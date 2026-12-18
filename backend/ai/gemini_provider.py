from __future__ import annotations

import asyncio
import time
from typing import Any, AsyncIterator, Callable, Optional

from google import genai
from google.genai import errors as genai_errors
from google.genai import types

from .base import (
    AIConnectionTestResult,
    AIErrorCategory,
    AIProviderError,
    AIRequest,
    AIResponse,
    AIStreamEvent,
    AITurn,
    AIUsage,
    BaseAIProvider,
)
from .security import scrub_exception_text


def _extract_usage(usage_meta: Any) -> Optional[AIUsage]:
    if usage_meta is None:
        return None
    prompt_tok = getattr(usage_meta, "prompt_token_count", None)
    cand_tok = getattr(usage_meta, "candidates_token_count", None)
    total_tok = getattr(usage_meta, "total_token_count", None)
    if prompt_tok is None and cand_tok is None and total_tok is None:
        return None
    return AIUsage(
        input_tokens=int(prompt_tok) if prompt_tok is not None else None,
        output_tokens=int(cand_tok) if cand_tok is not None else None,
        total_tokens=int(total_tok) if total_tok is not None else None,
    )


def _extract_text_from_response(resp: Any) -> str:
    txt = getattr(resp, "text", None)
    if isinstance(txt, str) and txt:
        return txt
    candidates = getattr(resp, "candidates", None) or []
    parts_out: list[str] = []
    for cand in candidates:
        content = getattr(cand, "content", None)
        parts = getattr(content, "parts", None) or []
        for part in parts:
            pt = getattr(part, "text", None)
            if isinstance(pt, str) and pt:
                parts_out.append(pt)
    return "".join(parts_out)


def _classify_gemini_error(exc: Exception, api_key: str, model: str) -> AIProviderError:
    if isinstance(exc, AIProviderError):
        return exc
    if isinstance(exc, asyncio.CancelledError):
        raise exc
    if isinstance(exc, (asyncio.TimeoutError, TimeoutError)):
        return AIProviderError(
            category=AIErrorCategory.TIMEOUT,
            user_message="Google Gemini timed out before completing the response. Please try again.",
            technical_detail=scrub_exception_text(exc, [api_key]),
            retryable=True,
        )

    raw_detail = scrub_exception_text(exc, [api_key])
    lower = raw_detail.lower()

    if isinstance(exc, genai_errors.APIError):
        code = getattr(exc, "code", None)
        status = str(getattr(exc, "status", "") or "").upper()
        if code == 400 and ("api_key" in lower or "api key" in lower or "key not valid" in lower):
            return AIProviderError(
                category=AIErrorCategory.INVALID_API_KEY,
                user_message="Google Gemini rejected the stored API key. Check your key in Settings -> AI Brain.",
                technical_detail=raw_detail,
                retryable=False,
                http_status=400,
            )
        if code in (401, 403) or status in ("PERMISSION_DENIED", "UNAUTHENTICATED"):
            return AIProviderError(
                category=AIErrorCategory.INVALID_API_KEY,
                user_message="Google Gemini denied access (invalid or unauthorized API key).",
                technical_detail=raw_detail,
                retryable=False,
                http_status=code,
            )
        if code == 404 or status == "NOT_FOUND" or ("model" in lower and "not found" in lower):
            return AIProviderError(
                category=AIErrorCategory.INVALID_MODEL,
                user_message=f"Selected Gemini model '{model}' was not found or is unsupported for your key.",
                technical_detail=raw_detail,
                retryable=False,
                http_status=404,
            )
        if code == 429 or status == "RESOURCE_EXHAUSTED":
            if "quota" in lower or "billing" in lower or "limit: 0" in lower:
                return AIProviderError(
                    category=AIErrorCategory.QUOTA_EXCEEDED,
                    user_message="Google Gemini quota exceeded for this API key or model tier.",
                    technical_detail=raw_detail,
                    retryable=False,
                    http_status=429,
                )
            return AIProviderError(
                category=AIErrorCategory.RATE_LIMIT,
                user_message="Google Gemini rate limit reached. Please wait a moment and try again.",
                technical_detail=raw_detail,
                retryable=True,
                http_status=429,
            )
        if code == 400 and ("context" in lower or "token" in lower or "too long" in lower or "exceeds" in lower):
            return AIProviderError(
                category=AIErrorCategory.CONTEXT_LENGTH_EXCEEDED,
                user_message="The conversation exceeded the model's context length limit.",
                technical_detail=raw_detail,
                retryable=False,
                http_status=400,
            )
        if code and int(code) >= 500:
            return AIProviderError(
                category=AIErrorCategory.SERVER_ERROR,
                user_message="Google Gemini service is temporarily unavailable. Please try again shortly.",
                technical_detail=raw_detail,
                retryable=True,
                http_status=int(code),
            )
        return AIProviderError(
            category=AIErrorCategory.UNKNOWN,
            user_message=f"Google Gemini returned an error ({code or 'API error'}). Check Activity / Logs for details.",
            technical_detail=raw_detail,
            retryable=False,
            http_status=int(code) if isinstance(code, int) else None,
        )

    if "timeout" in lower or "timed out" in lower:
        return AIProviderError(
            category=AIErrorCategory.TIMEOUT,
            user_message="Google Gemini request timed out.",
            technical_detail=raw_detail,
            retryable=True,
        )
    if any(tok in lower for tok in ("connect", "dns", "name or service", "network", "ssl", "socket", "unreachable")):
        return AIProviderError(
            category=AIErrorCategory.NETWORK_ERROR,
            user_message="Network error while reaching Google Gemini. Check your internet connection.",
            technical_detail=raw_detail,
            retryable=True,
        )
    return AIProviderError(
        category=AIErrorCategory.UNKNOWN,
        user_message="Unexpected error communicating with Google Gemini.",
        technical_detail=raw_detail,
        retryable=False,
    )


class GeminiProvider(BaseAIProvider):
    """Official google-genai Python SDK adapter for Google Gemini."""

    provider_id = "gemini"
    label = "Google Gemini"

    def __init__(
        self,
        *,
        api_key: Optional[str],
        model: str,
        timeout_seconds: int = 45,
        client_factory: Optional[Callable[[str, int], Any]] = None,
    ) -> None:
        self._api_key = (api_key or "").strip()
        self._model = (model or "").strip()
        self._timeout_seconds = max(5, min(int(timeout_seconds), 180))
        self._client_factory = client_factory

    def _build_client(self, timeout_seconds: Optional[int] = None) -> Any:
        if not self._api_key:
            raise AIProviderError(
                category=AIErrorCategory.MISSING_CREDENTIALS,
                user_message="Google Gemini API key is not configured. Add it in Settings -> AI Brain.",
            )
        if not self._model:
            raise AIProviderError(
                category=AIErrorCategory.INVALID_MODEL,
                user_message="No Gemini model is selected in Settings -> AI Brain.",
            )
        t_sec = timeout_seconds or self._timeout_seconds
        if self._client_factory is not None:
            return self._client_factory(self._api_key, t_sec)
        return genai.Client(
            api_key=self._api_key,
            http_options=types.HttpOptions(
                timeout=t_sec * 1000,
                headers={"User-Agent": "buddy-ai-desktop"},
            ),
        )

    @staticmethod
    def _build_contents(messages: list[AITurn]) -> list[types.Content]:
        contents: list[types.Content] = []
        for turn in messages:
            role = "model" if turn.role == "assistant" else "user"
            parts: list[Any] = [types.Part.from_text(text=turn.content)]
            for img in getattr(turn, "images", ()) or ():
                if img.data:
                    parts.append(
                        types.Part.from_bytes(
                            data=img.data,
                            mime_type=img.mime_type or "image/png",
                        )
                    )
            contents.append(types.Content(role=role, parts=parts))
        return contents

    def _build_config(self, request: AIRequest) -> types.GenerateContentConfig:
        kwargs: dict[str, Any] = {
            "system_instruction": request.system_instruction,
            "max_output_tokens": request.max_output_tokens,
        }
        # Gemini 4 family models disallow legacy sampling params like temperature
        if not request.model.startswith("gemini-4-"):
            kwargs["temperature"] = request.temperature
        return types.GenerateContentConfig(**kwargs)

    async def test_connection(self) -> AIConnectionTestResult:
        if not self._api_key:
            return AIConnectionTestResult(
                provider=self.provider_id,
                label=self.label,
                connected=False,
                model=self._model,
                status="missing_credentials",
                message="Google Gemini API key is not stored in Credential Manager.",
                error_category=AIErrorCategory.MISSING_CREDENTIALS,
            )
        if not self._model:
            return AIConnectionTestResult(
                provider=self.provider_id,
                label=self.label,
                connected=False,
                model="",
                status="invalid_model",
                message="Select a Google Gemini model before testing.",
                error_category=AIErrorCategory.INVALID_MODEL,
            )

        started = time.monotonic()
        client: Any = None
        try:
            probe_timeout = min(self._timeout_seconds, 20)
            client = self._build_client(timeout_seconds=probe_timeout)
            config = types.GenerateContentConfig(
                system_instruction="Respond concisely with OK.",
                max_output_tokens=16,
            )
            contents = [
                types.Content(
                    role="user",
                    parts=[types.Part.from_text(text="Connection check. Reply with OK.")],
                )
            ]
            resp = await asyncio.wait_for(
                client.aio.models.generate_content(
                    model=self._model,
                    contents=contents,
                    config=config,
                ),
                timeout=probe_timeout + 2,
            )
            text = _extract_text_from_response(resp).strip()
            latency_ms = int((time.monotonic() - started) * 1000)
            if not text:
                return AIConnectionTestResult(
                    provider=self.provider_id,
                    label=self.label,
                    connected=False,
                    model=self._model,
                    status="malformed_response",
                    message=f"Google Gemini ({self._model}) returned an empty response during verification.",
                    latency_ms=latency_ms,
                    error_category=AIErrorCategory.MALFORMED_RESPONSE,
                )
            return AIConnectionTestResult(
                provider=self.provider_id,
                label=self.label,
                connected=True,
                model=self._model,
                status="connected",
                message=f"Connected to Google Gemini ({self._model}) in {latency_ms} ms.",
                latency_ms=latency_ms,
            )
        except Exception as exc:
            err = _classify_gemini_error(exc, self._api_key, self._model)
            latency_ms = int((time.monotonic() - started) * 1000)
            return AIConnectionTestResult(
                provider=self.provider_id,
                label=self.label,
                connected=False,
                model=self._model,
                status=err.category.value,
                message=err.user_message,
                latency_ms=latency_ms,
                error_category=err.category,
                detail=err.technical_detail,
            )
        finally:
            await self._close_client(client)

    async def generate(self, request: AIRequest) -> AIResponse:
        started = time.monotonic()
        client = self._build_client(timeout_seconds=request.timeout_seconds)
        try:
            resp = await asyncio.wait_for(
                client.aio.models.generate_content(
                    model=request.model,
                    contents=self._build_contents(request.messages),
                    config=self._build_config(request),
                ),
                timeout=request.timeout_seconds + 2,
            )
            text = _extract_text_from_response(resp)
            if not text:
                raise AIProviderError(
                    category=AIErrorCategory.MALFORMED_RESPONSE,
                    user_message="Google Gemini returned an empty response.",
                )
            usage = _extract_usage(getattr(resp, "usage_metadata", None))
            latency_ms = int((time.monotonic() - started) * 1000)
            return AIResponse(
                text=text,
                provider=self.provider_id,
                model=request.model,
                usage=usage,
                latency_ms=latency_ms,
            )
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            raise _classify_gemini_error(exc, self._api_key, request.model) from exc
        finally:
            await self._close_client(client)

    async def stream_generate(self, request: AIRequest) -> AsyncIterator[AIStreamEvent]:
        client = self._build_client(timeout_seconds=request.timeout_seconds)
        emitted_any = False
        last_usage: Optional[AIUsage] = None
        try:
            stream = await asyncio.wait_for(
                client.aio.models.generate_content_stream(
                    model=request.model,
                    contents=self._build_contents(request.messages),
                    config=self._build_config(request),
                ),
                timeout=request.timeout_seconds + 2,
            )
            async for chunk in stream:
                chunk_text = _extract_text_from_response(chunk)
                if chunk_text:
                    emitted_any = True
                    yield AIStreamEvent(type="delta", text=chunk_text)
                u = _extract_usage(getattr(chunk, "usage_metadata", None))
                if u is not None:
                    last_usage = u
            if not emitted_any:
                raise AIProviderError(
                    category=AIErrorCategory.MALFORMED_RESPONSE,
                    user_message="Google Gemini completed without returning response text.",
                )
            if last_usage is not None:
                yield AIStreamEvent(type="usage", usage=last_usage)
            yield AIStreamEvent(type="done", usage=last_usage)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            err = _classify_gemini_error(exc, self._api_key, request.model)
            if emitted_any and err.category in (
                AIErrorCategory.NETWORK_ERROR,
                AIErrorCategory.TIMEOUT,
                AIErrorCategory.UNKNOWN,
            ):
                raise AIProviderError(
                    category=AIErrorCategory.STREAM_INTERRUPTED,
                    user_message="Gemini response stream was interrupted before finishing.",
                    technical_detail=err.technical_detail,
                    retryable=False,
                    http_status=err.http_status,
                ) from exc
            raise err from exc
        finally:
            await self._close_client(client)

    @staticmethod
    async def _close_client(client: Any) -> None:
        if client is None:
            return
        aio = getattr(client, "aio", None)
        aclose = getattr(aio, "aclose", None)
        if callable(aclose):
            try:
                await aclose()
            except Exception:
                pass
