from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, AsyncIterator, Literal, Optional

from pydantic import BaseModel, Field


class AIErrorCategory(str, Enum):
    MISSING_CREDENTIALS = "missing_credentials"
    INVALID_API_KEY = "invalid_api_key"
    INVALID_MODEL = "invalid_model"
    RATE_LIMIT = "rate_limit"
    QUOTA_EXCEEDED = "quota_exceeded"
    TIMEOUT = "timeout"
    NETWORK_ERROR = "network_error"
    MALFORMED_RESPONSE = "malformed_response"
    SERVER_ERROR = "server_error"
    CONTEXT_LENGTH_EXCEEDED = "context_length_exceeded"
    STREAM_INTERRUPTED = "stream_interrupted"
    INVALID_ENDPOINT = "invalid_endpoint"
    AUTH_FAILED = "auth_failed"
    UNSUPPORTED_FORMAT = "unsupported_format"
    PROVIDER_DISABLED = "provider_disabled"
    CANCELLED = "cancelled"
    UNKNOWN = "unknown"


class AIProviderError(RuntimeError):
    """Normalized provider exception with user-friendly message and safe error category."""

    def __init__(
        self,
        *,
        category: AIErrorCategory,
        user_message: str,
        technical_detail: Optional[str] = None,
        retryable: bool = False,
        http_status: Optional[int] = None,
    ) -> None:
        super().__init__(user_message)
        self.category = category
        self.user_message = user_message
        self.technical_detail = technical_detail
        self.retryable = retryable
        self.http_status = http_status


# Future tool-calling / action-planning foundation (NO execution in Phase 3)


class ToolDefinition(BaseModel):
    name: str = Field(..., min_length=1, max_length=100)
    description: str = Field(..., min_length=1, max_length=500)
    parameters_schema: dict[str, Any] = Field(default_factory=dict)


class ToolCallProposal(BaseModel):
    call_id: str
    tool_name: str
    arguments: dict[str, Any] = Field(default_factory=dict)
    executed: bool = False


@dataclass(slots=True)
class AIImageInput:
    data: bytes
    mime_type: str = "image/png"


@dataclass(slots=True)
class AITurn:
    role: Literal["user", "assistant"]
    content: str
    images: list[AIImageInput] = field(default_factory=list)


@dataclass(slots=True)
class AIUsage:
    input_tokens: Optional[int] = None
    output_tokens: Optional[int] = None
    total_tokens: Optional[int] = None


@dataclass(slots=True)
class AIRequest:
    request_id: str
    model: str
    system_instruction: str
    messages: list[AITurn]
    temperature: float = 0.7
    max_output_tokens: int = 2048
    timeout_seconds: int = 45
    stream: bool = True
    tools: list[ToolDefinition] = field(default_factory=list)


@dataclass(slots=True)
class AIStreamEvent:
    type: Literal["delta", "usage", "done"]
    text: str = ""
    usage: Optional[AIUsage] = None
    finish_reason: Optional[str] = None


@dataclass(slots=True)
class AIResponse:
    text: str
    provider: str
    model: str
    usage: Optional[AIUsage] = None
    latency_ms: int = 0
    finish_reason: Optional[str] = None
    tool_calls: list[ToolCallProposal] = field(default_factory=list)


@dataclass(slots=True)
class AIConnectionTestResult:
    provider: str
    label: str
    connected: bool
    model: str
    status: str
    message: str
    latency_ms: Optional[int] = None
    error_category: Optional[AIErrorCategory] = None
    detail: Optional[str] = None


class BaseAIProvider(ABC):
    provider_id: str
    label: str

    @abstractmethod
    async def test_connection(self) -> AIConnectionTestResult:
        """Execute a real, minimal verification request against the provider."""

    @abstractmethod
    async def generate(self, request: AIRequest) -> AIResponse:
        """Execute a single non-streaming completion request."""

    @abstractmethod
    async def stream_generate(self, request: AIRequest) -> AsyncIterator[AIStreamEvent]:
        """Execute a streaming completion request yielding deltas and optional usage."""
