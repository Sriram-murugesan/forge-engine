"""OpenRouter, which passes requests on to many other providers."""

from typing import Any

from derrick_engine.contracts import (
    ModelCapabilities,
    ModelRequest,
    ProviderError,
    ProviderErrorKind,
)
from derrick_engine.providers.openai_compatible import OpenAICompatibleProvider


class OpenRouterProvider(OpenAICompatibleProvider):
    async def capabilities(self, model: str) -> ModelCapabilities:
        # Routing suffixes like ":nitro" aren't listed, but variants like ":free" are.
        info = await self._model_info(model) or await self._model_info(model.partition(":")[0])
        if info is None:
            raise ProviderError(
                ProviderErrorKind.INVALID_REQUEST, f"{self.name}: unknown model {model!r}"
            )
        parameters = info.supported_parameters or ()
        return ModelCapabilities(
            tool_calling="tools" in parameters,
            structured_output="structured_outputs" in parameters,
            streaming=True,
            context_window=info.context_length or None,
            max_output_tokens=(info.top_provider and info.top_provider.max_completion_tokens)
            or None,
        )

    def _body(self, request: ModelRequest) -> dict[str, Any]:
        body = super()._body(request)
        if request.tools or request.response_schema is not None:
            # Otherwise it may silently drop these when the upstream lacks support.
            body["provider"] = {"require_parameters": True}
        return body
