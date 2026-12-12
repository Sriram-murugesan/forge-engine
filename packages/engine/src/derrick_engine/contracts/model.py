"""The boundary between the engine and language-model providers."""

from collections.abc import AsyncGenerator, Sequence
from enum import StrEnum
from typing import Annotated, Literal, Protocol

from pydantic import Field

from derrick_engine.contracts._base import Contract, JsonObject, NonEmptyStr
from derrick_engine.contracts.tools import ToolCall, ToolDefinition


class ModelRef(Contract):
    """Identifies a model at a provider."""

    provider: NonEmptyStr
    model: NonEmptyStr


class ModelCapabilities(Contract):
    """What one model at one provider supports.

    Feature flags default to unsupported: an adapter must claim a feature explicitly.
    """

    tool_calling: bool = False
    streaming: bool = False
    structured_output: bool = False
    context_window: int | None = Field(default=None, gt=0)
    """In tokens, or None if unknown."""
    max_output_tokens: int | None = Field(default=None, gt=0)


class SystemMessage(Contract):
    """Trusted instructions. Never put file, web or tool content here."""

    role: Literal["system"] = "system"
    content: str


class UserMessage(Contract):
    role: Literal["user"] = "user"
    content: str


class AssistantMessage(Contract):
    role: Literal["assistant"] = "assistant"
    content: str = ""
    tool_calls: tuple[ToolCall, ...] = ()


class ToolMessage(Contract):
    """A tool's result, sent back to the model. Untrusted content."""

    role: Literal["tool"] = "tool"
    tool_call_id: NonEmptyStr
    content: str


type Message = Annotated[
    SystemMessage | UserMessage | AssistantMessage | ToolMessage, Field(discriminator="role")
]


class ModelRequest(Contract):
    model: NonEmptyStr
    messages: tuple[Message, ...] = Field(min_length=1)
    tools: tuple[ToolDefinition, ...] = ()
    response_schema: JsonObject | None = None
    """JSON Schema for structured output. Needs the `structured_output` capability."""
    temperature: float | None = Field(default=None, ge=0)
    max_output_tokens: int | None = Field(default=None, gt=0)


class FinishReason(StrEnum):
    STOP = "stop"
    TOOL_CALLS = "tool_calls"
    LENGTH = "length"
    CONTENT_FILTER = "content_filter"
    UNKNOWN = "unknown"


class TokenUsage(Contract):
    input_tokens: int = Field(ge=0)
    output_tokens: int = Field(ge=0)


class ModelResponse(Contract):
    """A complete response, in the same form whichever provider produced it."""

    text: str = ""
    tool_calls: tuple[ToolCall, ...] = ()
    finish_reason: FinishReason
    usage: TokenUsage | None = None
    """None when the provider does not report usage."""


class ModelTextDelta(Contract):
    type: Literal["text_delta"] = "text_delta"
    text: str


class ModelResponseCompleted(Contract):
    type: Literal["completed"] = "completed"
    response: ModelResponse


type ModelStreamItem = Annotated[
    ModelTextDelta | ModelResponseCompleted, Field(discriminator="type")
]


class ProviderErrorKind(StrEnum):
    AUTHENTICATION = "authentication"
    RATE_LIMITED = "rate_limited"
    QUOTA_EXHAUSTED = "quota_exhausted"
    """The account's credits or allowance are used up, so retrying soon won't help."""
    MODEL_NOT_FOUND = "model_not_found"
    TIMEOUT = "timeout"
    UNAVAILABLE = "unavailable"
    INVALID_REQUEST = "invalid_request"
    CONTEXT_TOO_LONG = "context_too_long"
    UNSUPPORTED = "unsupported"
    INVALID_RESPONSE = "invalid_response"


_RETRYABLE = frozenset(
    {ProviderErrorKind.RATE_LIMITED, ProviderErrorKind.TIMEOUT, ProviderErrorKind.UNAVAILABLE}
)


class ProviderError(Exception):
    """The only exception adapters may raise for a provider failure.

    The message may be logged, so it must never contain credentials.
    """

    def __init__(
        self, kind: ProviderErrorKind, message: str, *, retry_after_seconds: float | None = None
    ) -> None:
        super().__init__(message)
        self.kind = kind
        self.retry_after_seconds = retry_after_seconds

    @property
    def retryable(self) -> bool:
        return self.kind in _RETRYABLE


class ModelProvider(Protocol):
    """Implemented by each provider adapter.

    Adapters never retry; the model router does. They raise `ProviderError` on failure
    and let `asyncio.CancelledError` propagate.
    """

    @property
    def name(self) -> str: ...

    async def list_models(self) -> Sequence[str]: ...

    async def capabilities(self, model: str) -> ModelCapabilities: ...

    def stream(self, request: ModelRequest) -> AsyncGenerator[ModelStreamItem, None]:
        """Yield any number of text deltas, then exactly one `ModelResponseCompleted`.

        Models that cannot stream yield only the final item. Tool calls appear only in
        the final response, so callers never see a partial one.

        Use `contextlib.aclosing`, so that stopping early closes the connection.
        """
        ...

    async def aclose(self) -> None: ...
