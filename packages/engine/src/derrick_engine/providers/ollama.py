"""Ollama, through its native API.

Its OpenAI-compatible API can't set the context size per request.
"""

import json
from collections.abc import AsyncGenerator, Iterator, Sequence
from contextlib import contextmanager
from typing import Any
from uuid import uuid4

import httpx
from pydantic import BaseModel, Field, JsonValue

from derrick_engine.config import OllamaSettings, is_loopback
from derrick_engine.contracts import (
    AssistantMessage,
    FinishReason,
    Message,
    ModelCapabilities,
    ModelRequest,
    ModelResponse,
    ModelResponseCompleted,
    ModelStreamItem,
    ModelTextDelta,
    ProviderError,
    ProviderErrorKind,
    SystemMessage,
    TokenUsage,
    ToolCall,
    ToolMessage,
    UserMessage,
)
from derrick_engine.providers.errors import clean, status_error
from derrick_engine.providers.history import sendable_arguments, sendable_name


class OllamaProvider:
    def __init__(self, name: str, settings: OllamaSettings) -> None:
        self._name = name
        self._context_window = settings.context_window
        timeouts = settings.timeouts
        self._client = httpx.AsyncClient(
            base_url=settings.base_url,
            timeout=httpx.Timeout(timeouts.read_seconds, connect=timeouts.connect_seconds),
            # Don't send requests for this machine through a proxy.
            trust_env=not is_loopback(settings.base_url),
        )

    @property
    def name(self) -> str:
        return self._name

    async def aclose(self) -> None:
        await self._client.aclose()

    async def list_models(self) -> Sequence[str]:
        with self._translate_errors():
            response = await self._client.get("/api/tags")
            self._check_status(response)
            return tuple(m.name for m in _Tags.model_validate_json(response.content).models)

    async def capabilities(self, model: str) -> ModelCapabilities:
        with self._translate_errors():
            response = await self._client.post("/api/show", json={"model": model})
            self._check_status(response)
            info = _Show.model_validate_json(response.content)
        trained = info.model_info.get(
            f"{info.model_info.get('general.architecture')}.context_length"
        )
        limit = trained if isinstance(trained, int) and trained > 0 else self._context_window
        return ModelCapabilities(
            tool_calling="tools" in info.capabilities,
            structured_output=True,
            streaming=True,
            context_window=min(limit, self._context_window),
        )

    async def stream(self, request: ModelRequest) -> AsyncGenerator[ModelStreamItem, None]:
        text: list[str] = []
        calls: list[ToolCall] = []
        with self._translate_errors():
            async with self._client.stream(
                "POST", "/api/chat", json=self._body(request)
            ) as response:
                if response.is_error:
                    await response.aread()
                    self._check_status(response)
                async for line in response.aiter_lines():
                    if not line.strip():
                        continue
                    chunk = _Chunk.model_validate_json(line)
                    if chunk.error:
                        raise ProviderError(
                            ProviderErrorKind.UNAVAILABLE, f"{self._name}: {clean(chunk.error)}"
                        )
                    calls.extend(
                        ToolCall(
                            id=call.id or f"call_{uuid4().hex}",
                            name=call.function.name,
                            arguments_json=json.dumps(call.function.arguments),
                        )
                        for call in chunk.message.tool_calls or ()
                    )
                    if chunk.message.content:
                        text.append(chunk.message.content)
                        yield ModelTextDelta(text=chunk.message.content)
                    if chunk.done:
                        yield ModelResponseCompleted(response=_response(chunk, text, calls))
                        return
        raise ProviderError(
            ProviderErrorKind.UNAVAILABLE, f"{self._name}: the response was cut off"
        )

    def _body(self, request: ModelRequest) -> dict[str, Any]:
        options: dict[str, Any] = {"num_ctx": self._context_window}
        if request.temperature is not None:
            options["temperature"] = request.temperature
        if request.max_output_tokens is not None:
            options["num_predict"] = request.max_output_tokens
        body: dict[str, Any] = {
            "model": request.model,
            "messages": _encode(request.messages),
            "options": options,
            # Fail rather than silently drop part of a prompt that is too long.
            # Older versions of Ollama ignore these.
            "truncate": False,
            "shift": False,
        }
        if request.tools:
            body["tools"] = [
                {
                    "type": "function",
                    "function": {
                        "name": tool.name,
                        "description": tool.description,
                        "parameters": tool.input_schema,
                    },
                }
                for tool in request.tools
            ]
        if request.response_schema is not None:
            body["format"] = request.response_schema
        return body

    def _check_status(self, response: httpx.Response) -> None:
        if response.is_success:
            return
        try:
            detail = response.json().get("error")
        except (ValueError, AttributeError):
            detail = None
        raise status_error(
            self._name,
            response.status_code,
            detail,
            retry_after=response.headers.get("retry-after"),
        )

    @contextmanager
    def _translate_errors(self) -> Iterator[None]:
        try:
            yield
        except httpx.TimeoutException:
            raise ProviderError(ProviderErrorKind.TIMEOUT, f"{self._name}: timed out") from None
        except httpx.RequestError:
            raise ProviderError(
                ProviderErrorKind.UNAVAILABLE, f"{self._name}: connection failed. Is it running?"
            ) from None
        except ValueError:
            raise ProviderError(
                ProviderErrorKind.INVALID_RESPONSE, f"{self._name}: unreadable response"
            ) from None


def _encode(messages: Sequence[Message]) -> list[dict[str, Any]]:
    encoded: list[dict[str, Any]] = []
    tool_names: dict[str, str] = {}  # Ollama matches results to calls by tool name
    for message in messages:
        match message:
            case SystemMessage() | UserMessage():
                encoded.append({"role": message.role, "content": message.content})
            case ToolMessage():
                encoded.append(
                    {
                        "role": "tool",
                        "content": message.content,
                        "tool_name": tool_names.get(message.tool_call_id, "unknown"),
                        "tool_call_id": message.tool_call_id,
                    }
                )
            case AssistantMessage():
                entry: dict[str, Any] = {"role": "assistant", "content": message.content}
                if message.tool_calls:
                    entry["tool_calls"] = [
                        {
                            "id": call.id,
                            "function": {
                                "name": sendable_name(call),
                                "arguments": sendable_arguments(call),
                            },
                        }
                        for call in message.tool_calls
                    ]
                    tool_names |= {call.id: sendable_name(call) for call in message.tool_calls}
                encoded.append(entry)
    return encoded


class _Tag(BaseModel):
    name: str


class _Tags(BaseModel):
    models: list[_Tag]


class _Show(BaseModel):
    capabilities: list[str] = []
    model_info: dict[str, Any] = {}


class _Function(BaseModel):
    name: str
    arguments: dict[str, JsonValue] = {}


class _ToolCall(BaseModel):
    id: str = ""
    function: _Function


class _Message(BaseModel):
    content: str = ""
    tool_calls: list[_ToolCall] | None = None


class _Chunk(BaseModel):
    message: _Message = _Message()
    done: bool = False
    done_reason: str = ""
    prompt_eval_count: int | None = Field(default=None, ge=0)
    eval_count: int | None = Field(default=None, ge=0)
    error: str | None = None


def _response(last: _Chunk, text: list[str], calls: list[ToolCall]) -> ModelResponse:
    reason = {"stop": FinishReason.STOP, "length": FinishReason.LENGTH}.get(
        last.done_reason, FinishReason.UNKNOWN
    )
    if calls and reason is not FinishReason.LENGTH:
        reason = FinishReason.TOOL_CALLS
    usage = None
    if last.prompt_eval_count is not None and last.eval_count is not None:
        usage = TokenUsage(input_tokens=last.prompt_eval_count, output_tokens=last.eval_count)
    return ModelResponse(
        text="".join(text), tool_calls=tuple(calls), finish_reason=reason, usage=usage
    )
