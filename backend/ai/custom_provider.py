from __future__ import annotations

import asyncio
import json
import re
import time
from typing import Any, AsyncIterator, Optional
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

import httpx

from ..models import (
    CustomApiPreferences,
    CustomAuthType,
    CustomRequestFormat,
    CustomResponseFormat,
)
from .base import (
    AIConnectionTestResult,
    AIErrorCategory,
    AIProviderError,
    AIRequest,
    AIResponse,
    AIStreamEvent,
    AIUsage,
    BaseAIProvider,
)
from .security import (
    scrub_exception_text,
    validate_custom_endpoint_url,
    validate_custom_header_name,
)

_INDEX_TOKEN_RE = re.compile(r"^([^\[\]]+)\[(\d+)\]$")


def extract_json_path(data: Any, path: str) -> Any:
    """Safely navigate dot/bracket JSON path (e.g. 'choices.0.message.content' or 'choices[0].text')."""
    if not path.strip():
        return None
    cur = data
    for raw_part in path.strip().split("."):
        part = raw_part.strip()
        if not part:
            continue
        m = _INDEX_TOKEN_RE.match(part)
        if m:
            key, idx = m.group(1), int(m.group(2))
            if not isinstance(cur, dict) or key not in cur:
                return None
            cur = cur[key]
            if not isinstance(cur, list) or idx >= len(cur):
                return None
            cur = cur[idx]
            continue
        if isinstance(cur, dict):
            if part not in cur:
                return None
            cur = cur[part]
        elif isinstance(cur, list) and part.isdigit():
            idx = int(part)
            if idx >= len(cur):
                return None
            cur = cur[idx]
        else:
            return None
    return cur


def _extract_auto_text(data: Any) -> Optional[str]:
    if isinstance(data, str):
        return data
    if not isinstance(data, dict):
        return None

    candidate_paths = (
        "choices.0.delta.content",
        "choices.0.message.content",
        "choices.0.text",
        "message.content",
        "delta.text",
        "output_text",
        "output.text",
        "response",
        "reply",
        "text",
        "content",
        "candidates.0.content.parts.0.text",
    )
    for path in candidate_paths:
        val = extract_json_path(data, path)
        if isinstance(val, str) and val != "":
            return val
        if isinstance(val, list):
            parts = [p.get("text", "") for p in val if isinstance(p, dict) and isinstance(p.get("text"), str)]
            joined = "".join(parts)
            if joined:
                return joined
    return None


def _extract_usage_from_payload(data: Any) -> Optional[AIUsage]:
    if not isinstance(data, dict):
        return None
    usage = data.get("usage")
    if not isinstance(usage, dict):
        usage = data.get("usageMetadata")
    if not isinstance(usage, dict):
        return None

    in_tok = (
        usage.get("prompt_tokens")
        or usage.get("input_tokens")
        or usage.get("promptTokenCount")
    )
    out_tok = (
        usage.get("completion_tokens")
        or usage.get("output_tokens")
        or usage.get("candidatesTokenCount")
    )
    tot_tok = (
        usage.get("total_tokens")
        or usage.get("totalTokenCount")
    )
    if in_tok is None and out_tok is None and tot_tok is None:
        return None
    return AIUsage(
        input_tokens=int(in_tok) if isinstance(in_tok, (int, float)) else None,
        output_tokens=int(out_tok) if isinstance(out_tok, (int, float)) else None,
        total_tokens=int(tot_tok) if isinstance(tot_tok, (int, float)) else None,
    )


class CustomAPIProvider(BaseAIProvider):
    """
    Vendor-neutral REST adapter for user-configured custom AI API endpoints.
    Uses httpx directly (never OpenAI SDK).
    """

    provider_id = "custom_api"
    label = "Custom API"

    def __init__(
        self,
        *,
        config: CustomApiPreferences,
        api_key: Optional[str],
        transport: Optional[httpx.AsyncBaseTransport] = None,
    ) -> None:
        self._cfg = config
        self._api_key = (api_key or "").strip()
        self._transport = transport
        if config.providerName.strip():
            self.label = f"Custom API ({config.providerName.strip()})"

    def _resolve_target_url_and_headers(self) -> tuple[str, dict[str, str]]:
        if not self._cfg.enabled:
            raise AIProviderError(
                category=AIErrorCategory.PROVIDER_DISABLED,
                user_message="Custom API provider is currently disabled in Custom API Settings.",
            )
        if not self._cfg.modelId.strip():
            raise AIProviderError(
                category=AIErrorCategory.INVALID_MODEL,
                user_message="Custom API model identifier is empty.",
            )

        base_url = validate_custom_endpoint_url(
            self._cfg.baseUrl,
            allow_local_endpoints=self._cfg.allowLocalEndpoints,
        )

        # Build endpoint URL cleanly: if chat_completions and URL ends in /v1 or /v1/, append /chat/completions
        parsed = urlparse(base_url)
        clean_path = parsed.path.rstrip("/")
        if self._cfg.requestFormat == CustomRequestFormat.CHAT_COMPLETIONS:
            if clean_path in ("", "/v1", "/api/v1") or (
                not clean_path.endswith("/chat/completions") and clean_path.endswith("/v1")
            ):
                clean_path = f"{clean_path}/chat/completions"

        headers: dict[str, str] = {
            "Content-Type": "application/json",
            "Accept": "text/event-stream, application/json",
            "User-Agent": "buddy-ai-desktop",
        }

        query_pairs = parse_qsl(parsed.query, keep_blank_values=True)
        auth_type = self._cfg.authType

        if auth_type != CustomAuthType.NONE and not self._api_key:
            raise AIProviderError(
                category=AIErrorCategory.MISSING_CREDENTIALS,
                user_message="Custom API credential is missing in Credential Manager.",
            )

        if auth_type == CustomAuthType.BEARER:
            headers["Authorization"] = f"Bearer {self._api_key}"
        elif auth_type == CustomAuthType.API_KEY_HEADER:
            headers["x-api-key"] = self._api_key
        elif auth_type == CustomAuthType.CUSTOM_HEADER:
            header_name = validate_custom_header_name(self._cfg.customAuthHeader)
            headers[header_name] = self._api_key
        elif auth_type == CustomAuthType.QUERY_PARAM:
            query_pairs.append(("api_key", self._api_key))

        final_url = urlunparse(
            (
                parsed.scheme,
                parsed.netloc,
                clean_path or "/",
                parsed.params,
                urlencode(query_pairs),
                "",
            )
        )
        return final_url, headers

    def _build_request_body(self, request: AIRequest, *, stream: bool) -> dict[str, Any]:
        fmt = self._cfg.requestFormat
        if fmt == CustomRequestFormat.PROMPT_JSON:
            history_lines = [f"{t.role.upper()}: {t.content}" for t in request.messages[:-1]]
            latest = request.messages[-1].content if request.messages else ""
            prompt = "\n".join(history_lines + [latest]).strip() if history_lines else latest
            return {
                "model": request.model,
                "system": request.system_instruction,
                "prompt": prompt,
                "messages": [
                    {"role": "system", "content": request.system_instruction},
                    *[{"role": t.role, "content": t.content} for t in request.messages],
                ],
                "temperature": request.temperature,
                "max_tokens": request.max_output_tokens,
                "stream": stream,
            }

        if fmt == CustomRequestFormat.GEMINI_COMPATIBLE:
            return {
                "model": request.model,
                "systemInstruction": {"parts": [{"text": request.system_instruction}]},
                "contents": [
                    {
                        "role": "model" if t.role == "assistant" else "user",
                        "parts": [{"text": t.content}],
                    }
                    for t in request.messages
                ],
                "generationConfig": {
                    "temperature": request.temperature,
                    "maxOutputTokens": request.max_output_tokens,
                },
            }

        # Default: vendor-neutral chat completions REST JSON
        return {
            "model": request.model,
            "messages": [
                {"role": "system", "content": request.system_instruction},
                *[{"role": t.role, "content": t.content} for t in request.messages],
            ],
            "temperature": request.temperature,
            "max_tokens": request.max_output_tokens,
            "stream": stream,
        }

    def _parse_response_payload(self, body_text: str) -> tuple[str, Optional[AIUsage]]:
        if self._cfg.responseFormat == CustomResponseFormat.PLAIN_TEXT:
            cleaned = body_text.strip()
            if not cleaned:
                raise AIProviderError(
                    category=AIErrorCategory.MALFORMED_RESPONSE,
                    user_message="Custom API returned an empty plain-text response.",
                )
            return cleaned, None

        try:
            parsed = json.loads(body_text)
        except json.JSONDecodeError as exc:
            if self._cfg.responseFormat == CustomResponseFormat.AUTO and body_text.strip():
                # If non-HTML plain text arrived without JSON
                stripped = body_text.strip()
                if not stripped.startswith("<"):
                    return stripped, None
            raise AIProviderError(
                category=AIErrorCategory.MALFORMED_RESPONSE,
                user_message="Custom API returned malformed or non-JSON response data.",
                technical_detail=scrub_exception_text(exc, [self._api_key]),
            ) from exc

        usage = _extract_usage_from_payload(parsed)

        if self._cfg.responseFormat == CustomResponseFormat.JSON_PATH:
            path = self._cfg.responseJsonPath.strip()
            if not path:
                raise AIProviderError(
                    category=AIErrorCategory.UNSUPPORTED_FORMAT,
                    user_message="Response format is set to JSON Path, but no Response JSON Path is configured.",
                )
            val = extract_json_path(parsed, path)
            if not isinstance(val, str) or not val:
                raise AIProviderError(
                    category=AIErrorCategory.MALFORMED_RESPONSE,
                    user_message=f"Could not extract text at JSON path '{path}' from Custom API response.",
                )
            return val, usage

        if self._cfg.responseJsonPath.strip():
            custom_val = extract_json_path(parsed, self._cfg.responseJsonPath.strip())
            if isinstance(custom_val, str) and custom_val:
                return custom_val, usage

        auto_text = _extract_auto_text(parsed)
        if auto_text is None or auto_text == "":
            raise AIProviderError(
                category=AIErrorCategory.MALFORMED_RESPONSE,
                user_message="Custom API JSON response did not match any known text field. Configure Response JSON Path in Custom API Settings.",
            )
        return auto_text, usage

    def _classify_http_status(self, status_code: int, body_snippet: str) -> AIProviderError:
        safe_body = scrub_exception_text(body_snippet[:400], [self._api_key])
        lower = safe_body.lower()
        if status_code in (401, 403):
            return AIProviderError(
                category=AIErrorCategory.AUTH_FAILED,
                user_message=f"Custom API authentication failed (HTTP {status_code}). Check your credential and auth method.",
                technical_detail=safe_body,
                http_status=status_code,
            )
        if status_code == 404:
            return AIProviderError(
                category=AIErrorCategory.INVALID_ENDPOINT,
                user_message="Custom API endpoint or model was not found (HTTP 404). Verify Base URL and Model ID.",
                technical_detail=safe_body,
                http_status=404,
            )
        if status_code == 429:
            return AIProviderError(
                category=AIErrorCategory.RATE_LIMIT,
                user_message="Custom API rate limit or quota reached (HTTP 429). Please try again shortly.",
                technical_detail=safe_body,
                retryable=True,
                http_status=429,
            )
        if status_code == 400 and ("context" in lower or "token" in lower or "length" in lower):
            return AIProviderError(
                category=AIErrorCategory.CONTEXT_LENGTH_EXCEEDED,
                user_message="Custom API reported that the prompt exceeded context length limits.",
                technical_detail=safe_body,
                http_status=400,
            )
        if status_code == 400 or status_code == 422:
            return AIProviderError(
                category=AIErrorCategory.UNSUPPORTED_FORMAT,
                user_message=f"Custom API rejected the request format or model (HTTP {status_code}).",
                technical_detail=safe_body,
                http_status=status_code,
            )
        if status_code >= 500:
            return AIProviderError(
                category=AIErrorCategory.SERVER_ERROR,
                user_message=f"Custom API server error (HTTP {status_code}).",
                technical_detail=safe_body,
                retryable=True,
                http_status=status_code,
            )
        return AIProviderError(
            category=AIErrorCategory.UNKNOWN,
            user_message=f"Custom API returned HTTP {status_code}.",
            technical_detail=safe_body,
            http_status=status_code,
        )

    def _classify_transport_error(self, exc: Exception) -> AIProviderError:
        if isinstance(exc, AIProviderError):
            return exc
        if isinstance(exc, asyncio.CancelledError):
            raise exc
        safe = scrub_exception_text(exc, [self._api_key])
        if isinstance(exc, (httpx.TimeoutException, asyncio.TimeoutError, TimeoutError)):
            return AIProviderError(
                category=AIErrorCategory.TIMEOUT,
                user_message="Custom API request timed out.",
                technical_detail=safe,
                retryable=True,
            )
        return AIProviderError(
            category=AIErrorCategory.NETWORK_ERROR,
            user_message="Unable to connect to Custom API endpoint. Check URL and network access.",
            technical_detail=safe,
            retryable=True,
        )

    def _client_kwargs(self, timeout_seconds: int) -> dict[str, Any]:
        kwargs: dict[str, Any] = {
            "timeout": httpx.Timeout(timeout_seconds),
            "follow_redirects": False,  # Block SSRF open-redirect bypasses
        }
        if self._transport is not None:
            kwargs["transport"] = self._transport
        return kwargs

    async def test_connection(self) -> AIConnectionTestResult:
        started = time.monotonic()
        try:
            url, headers = self._resolve_target_url_and_headers()
        except AIProviderError as err:
            return AIConnectionTestResult(
                provider=self.provider_id,
                label=self.label,
                connected=False,
                model=self._cfg.modelId,
                status=err.category.value,
                message=err.user_message,
                error_category=err.category,
                detail=err.technical_detail,
            )

        probe_req = AIRequest(
            request_id="conn-test",
            model=self._cfg.modelId.strip(),
            system_instruction="Respond concisely with OK.",
            messages=[],
            temperature=0.0,
            max_output_tokens=16,
            timeout_seconds=min(self._cfg.timeoutSeconds, 20),
            stream=False,
        )
        # Ensure non-empty user message
        from .base import AITurn
        probe_req.messages = [AITurn(role="user", content="Connection check. Reply with OK.")]
        body = self._build_request_body(probe_req, stream=False)

        try:
            async with httpx.AsyncClient(**self._client_kwargs(probe_req.timeout_seconds)) as client:
                resp = await client.post(url, headers=headers, json=body)
                if resp.status_code in (301, 302, 303, 307, 308):
                    raise AIProviderError(
                        category=AIErrorCategory.INVALID_ENDPOINT,
                        user_message="Custom API endpoint returned an HTTP redirect, which is blocked for security.",
                        http_status=resp.status_code,
                    )
                if resp.status_code >= 400:
                    raise self._classify_http_status(resp.status_code, resp.text)
                text, _ = self._parse_response_payload(resp.text)
                latency_ms = int((time.monotonic() - started) * 1000)
                return AIConnectionTestResult(
                    provider=self.provider_id,
                    label=self.label,
                    connected=True,
                    model=probe_req.model,
                    status="connected",
                    message=f"Connected to {self.label} ({probe_req.model}) in {latency_ms} ms ({len(text)} chars verified).",
                    latency_ms=latency_ms,
                )
        except Exception as exc:
            err = self._classify_transport_error(exc)
            latency_ms = int((time.monotonic() - started) * 1000)
            return AIConnectionTestResult(
                provider=self.provider_id,
                label=self.label,
                connected=False,
                model=probe_req.model,
                status=err.category.value,
                message=err.user_message,
                latency_ms=latency_ms,
                error_category=err.category,
                detail=err.technical_detail,
            )

    async def generate(self, request: AIRequest) -> AIResponse:
        started = time.monotonic()
        url, headers = self._resolve_target_url_and_headers()
        body = self._build_request_body(request, stream=False)
        try:
            async with httpx.AsyncClient(**self._client_kwargs(request.timeout_seconds)) as client:
                resp = await client.post(url, headers=headers, json=body)
                if resp.status_code in (301, 302, 303, 307, 308):
                    raise AIProviderError(
                        category=AIErrorCategory.INVALID_ENDPOINT,
                        user_message="Custom API endpoint returned an HTTP redirect, which is blocked.",
                        http_status=resp.status_code,
                    )
                if resp.status_code >= 400:
                    raise self._classify_http_status(resp.status_code, resp.text)
                text, usage = self._parse_response_payload(resp.text)
                latency_ms = int((time.monotonic() - started) * 1000)
                return AIResponse(
                    text=text,
                    provider=self.provider_id,
                    model=request.model,
                    usage=usage,
                    latency_ms=latency_ms,
                )
        except Exception as exc:
            raise self._classify_transport_error(exc) from exc

    async def stream_generate(self, request: AIRequest) -> AsyncIterator[AIStreamEvent]:
        if not self._cfg.streamingSupported or not request.stream:
            res = await self.generate(request)
            yield AIStreamEvent(type="delta", text=res.text)
            if res.usage:
                yield AIStreamEvent(type="usage", usage=res.usage)
            yield AIStreamEvent(type="done", usage=res.usage)
            return

        url, headers = self._resolve_target_url_and_headers()
        body = self._build_request_body(request, stream=True)
        emitted_any = False
        last_usage: Optional[AIUsage] = None

        try:
            async with httpx.AsyncClient(**self._client_kwargs(request.timeout_seconds)) as client:
                async with client.stream("POST", url, headers=headers, json=body) as resp:
                    if resp.status_code in (301, 302, 303, 307, 308):
                        raise AIProviderError(
                            category=AIErrorCategory.INVALID_ENDPOINT,
                            user_message="Custom API endpoint returned an HTTP redirect, which is blocked.",
                            http_status=resp.status_code,
                        )
                    if resp.status_code >= 400:
                        raw = (await resp.aread()).decode("utf-8", errors="replace")
                        raise self._classify_http_status(resp.status_code, raw)

                    ctype = (resp.headers.get("content-type") or "").lower()
                    if "text/event-stream" in ctype or "ndjson" in ctype:
                        async for raw_line in resp.aiter_lines():
                            line = raw_line.strip()
                            if not line or line.startswith(":"):
                                continue
                            if line.startswith("data:"):
                                payload_str = line[5:].strip()
                            else:
                                payload_str = line
                            if payload_str == "[DONE]":
                                break
                            try:
                                parsed = json.loads(payload_str)
                            except json.JSONDecodeError:
                                if "text/event-stream" in ctype:
                                    emitted_any = True
                                    yield AIStreamEvent(type="delta", text=payload_str)
                                continue

                            u = _extract_usage_from_payload(parsed)
                            if u is not None:
                                last_usage = u

                            delta_text: Optional[str] = None
                            if self._cfg.responseJsonPath.strip():
                                custom_val = extract_json_path(parsed, self._cfg.responseJsonPath.strip())
                                if isinstance(custom_val, str) and custom_val:
                                    delta_text = custom_val
                            if delta_text is None:
                                delta_text = _extract_auto_text(parsed)
                            if delta_text:
                                emitted_any = True
                                yield AIStreamEvent(type="delta", text=delta_text)
                    else:
                        # Server answered with standard non-streaming JSON or text despite stream=True
                        raw = (await resp.aread()).decode("utf-8", errors="replace")
                        text, usage = self._parse_response_payload(raw)
                        emitted_any = True
                        yield AIStreamEvent(type="delta", text=text)
                        last_usage = usage

            if not emitted_any:
                raise AIProviderError(
                    category=AIErrorCategory.MALFORMED_RESPONSE,
                    user_message="Custom API stream closed without returning any assistant text.",
                )
            if last_usage is not None:
                yield AIStreamEvent(type="usage", usage=last_usage)
            yield AIStreamEvent(type="done", usage=last_usage)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            err = self._classify_transport_error(exc)
            if emitted_any and err.category in (
                AIErrorCategory.NETWORK_ERROR,
                AIErrorCategory.TIMEOUT,
                AIErrorCategory.UNKNOWN,
            ):
                raise AIProviderError(
                    category=AIErrorCategory.STREAM_INTERRUPTED,
                    user_message="Custom API response stream was interrupted before completion.",
                    technical_detail=err.technical_detail,
                ) from exc
            raise err from exc
