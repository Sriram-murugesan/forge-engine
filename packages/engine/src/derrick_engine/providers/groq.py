"""Groq."""

from derrick_engine.contracts import (
    ModelCapabilities,
    ModelRequest,
    ProviderError,
    ProviderErrorKind,
)
from derrick_engine.providers.openai_compatible import OpenAICompatibleProvider


class GroqProvider(OpenAICompatibleProvider):
    max_tokens_field = "max_completion_tokens"

    async def capabilities(self, model: str) -> ModelCapabilities:
        info = await self._model_info(model)
        if info is None:
            raise ProviderError(
                ProviderErrorKind.INVALID_REQUEST, f"{self.name}: unknown model {model!r}"
            )
        return ModelCapabilities(
            # Groq's documentation says every model supports tools. It says only some
            # support structured output, and the API doesn't say which.
            tool_calling=True,
            structured_output=False,
            streaming=True,
            context_window=info.context_window or None,
            max_output_tokens=info.max_completion_tokens or None,
        )

    def _check_request(self, request: ModelRequest) -> None:
        if request.tools and request.response_schema is not None:
            raise ProviderError(
                ProviderErrorKind.UNSUPPORTED,
                f"{self.name}: Groq cannot combine tools with structured output",
            )

    def _should_stream(self, request: ModelRequest) -> bool:
        return request.response_schema is None  # Groq can't stream structured output
