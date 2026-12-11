from collections.abc import AsyncGenerator, Sequence
from contextlib import aclosing

import pytest
from derrick_engine.config import CapabilityOverrides, RetrySettings
from derrick_engine.contracts import (
    FinishReason,
    ModelCapabilities,
    ModelRequest,
    ModelResponse,
    ModelResponseCompleted,
    ModelStreamItem,
    ModelTextDelta,
    ProviderError,
    ProviderErrorKind,
    ToolDefinition,
    UserMessage,
)
from derrick_engine.providers import ModelRouter
from derrick_engine.providers.errors import clean, parse_retry_after, status_error

pytestmark = pytest.mark.anyio

DONE = ModelResponseCompleted(response=ModelResponse(finish_reason=FinishReason.STOP))
TEXT = ModelTextDelta(text="hi")
REQUEST = ModelRequest(model="m", messages=(UserMessage(content="hi"),))
TOOL = ToolDefinition(
    name="t", description="d", input_schema={"type": "object"}, permissions=frozenset()
)
UNAVAILABLE = ProviderError(ProviderErrorKind.UNAVAILABLE, "down")


class FakeProvider:
    """Plays one script per call. An exception in a script is raised."""

    name = "fake"

    def __init__(self, *scripts: Sequence[ModelStreamItem | Exception]) -> None:
        self.scripts = list(scripts)
        self.calls = 0
        self.capability_calls = 0
        self.closed_streams = 0

    async def list_models(self) -> Sequence[str]:
        return ("m",)

    async def capabilities(self, model: str) -> ModelCapabilities:
        self.capability_calls += 1
        return ModelCapabilities(context_window=100)

    async def stream(self, request: ModelRequest) -> AsyncGenerator[ModelStreamItem, None]:
        self.calls += 1
        try:
            for item in self.scripts.pop(0):
                if isinstance(item, Exception):
                    raise item
                yield item
        finally:
            self.closed_streams += 1

    async def aclose(self) -> None: ...


class Harness:
    def __init__(
        self,
        *scripts: Sequence[ModelStreamItem | Exception],
        override: CapabilityOverrides | None = None,
    ) -> None:
        self.provider = FakeProvider(*scripts)
        self.delays: list[float] = []
        self.router = ModelRouter(
            [self.provider],
            retry=RetrySettings(max_attempts=3, base_delay_seconds=1, max_delay_seconds=10),
            overrides={"fake": {"m": override}} if override else None,
            sleep=self._sleep,
        )

    async def _sleep(self, seconds: float) -> None:
        self.delays.append(seconds)

    async def run(self, request: ModelRequest = REQUEST) -> list[ModelStreamItem]:
        return [item async for item in self.router.stream("fake", request)]


class TestRetries:
    async def test_success_needs_no_retry(self) -> None:
        harness = Harness([TEXT, DONE])
        assert await harness.run() == [TEXT, DONE]
        assert harness.delays == []

    async def test_retries_before_output_with_growing_delays(self) -> None:
        harness = Harness([UNAVAILABLE], [UNAVAILABLE], [DONE])
        assert await harness.run() == [DONE]
        first, second = harness.delays
        assert 0.5 <= first <= 1
        assert 1 <= second <= 2

    async def test_gives_up_after_the_last_attempt(self) -> None:
        harness = Harness(*[[UNAVAILABLE]] * 4)
        with pytest.raises(ProviderError, match="down"):
            await harness.run()
        assert harness.provider.calls == 3

    async def test_never_retries_after_output(self) -> None:
        harness = Harness([TEXT, UNAVAILABLE], [DONE])
        with pytest.raises(ProviderError, match="down"):
            await harness.run()
        assert harness.provider.calls == 1

    async def test_permanent_errors_are_not_retried(self) -> None:
        harness = Harness([ProviderError(ProviderErrorKind.AUTHENTICATION, "bad key")], [DONE])
        with pytest.raises(ProviderError, match="bad key"):
            await harness.run()
        assert harness.provider.calls == 1

    @pytest.mark.parametrize(("wait", "attempts"), [(7.0, 2), (11.0, 1)])
    async def test_requested_wait_is_followed_unless_too_long(
        self, wait: float, attempts: int
    ) -> None:
        error = ProviderError(ProviderErrorKind.RATE_LIMITED, "slow", retry_after_seconds=wait)
        harness = Harness([error], [DONE])
        if attempts == 2:
            await harness.run()
            assert harness.delays == [wait]
        else:
            with pytest.raises(ProviderError, match="slow"):
                await harness.run()
        assert harness.provider.calls == attempts

    async def test_rate_limits_need_more_patience(self) -> None:
        harness = Harness([ProviderError(ProviderErrorKind.RATE_LIMITED, "slow")], [DONE])
        await harness.run()
        assert 5 <= harness.delays[0] <= 10

    async def test_bugs_are_not_hidden(self) -> None:
        with pytest.raises(ZeroDivisionError):
            await Harness([ZeroDivisionError()], [DONE]).run()


class TestStream:
    async def test_stopping_early_closes_the_provider_stream(self) -> None:
        harness = Harness([TEXT, TEXT, DONE])
        async with aclosing(harness.router.stream("fake", REQUEST)) as items:
            await anext(items)
        assert harness.provider.closed_streams == 1

    async def test_missing_final_response_is_an_error(self) -> None:
        with pytest.raises(ProviderError, match="no complete response"):
            await Harness([TEXT]).run()

    async def test_unknown_provider(self) -> None:
        with pytest.raises(ProviderError, match=r"unknown provider 'x' \(configured: fake\)"):
            await Harness().router.list_models("x")


class TestCapabilities:
    @pytest.mark.parametrize(
        ("change", "feature"),
        [
            ({"tools": (TOOL,)}, "tool calling"),
            ({"response_schema": {"type": "object"}}, "structured output"),
        ],
    )
    async def test_unsupported_features_fail_before_sending(
        self, change: dict[str, object], feature: str
    ) -> None:
        harness = Harness([DONE])
        with pytest.raises(ProviderError, match=feature) as caught:
            await harness.run(REQUEST.model_copy(update=change))
        assert caught.value.kind is ProviderErrorKind.UNSUPPORTED
        assert harness.provider.calls == 0

    async def test_user_can_correct_them(self) -> None:
        harness = Harness([DONE], override=CapabilityOverrides(tool_calling=True))
        await harness.run(REQUEST.model_copy(update={"tools": (TOOL,)}))
        capabilities = await harness.router.capabilities("fake", "m")
        assert capabilities == ModelCapabilities(tool_calling=True, context_window=100)
        assert harness.provider.capability_calls == 1  # cached

    async def test_not_looked_up_unless_needed(self) -> None:
        harness = Harness([DONE])
        await harness.run()
        assert harness.provider.capability_calls == 0


class TestErrors:
    @pytest.mark.parametrize(
        ("value", "expected"),
        [
            (None, None),
            ("", None),
            ("5", 5.0),
            ("1.5", 1.5),
            ("-3", 0.0),
            ("inf", None),
            ("nan", None),
            ("soon", None),
            ("Wed, 21 Oct 2015 07:28:00 GMT", 0.0),
            ("Wed, 21 Oct 2015 07:28:00 -0000", 0.0),
        ],
    )
    async def test_retry_after(self, value: str | None, expected: float | None) -> None:
        assert parse_retry_after(value) == expected

    async def test_detail_is_made_safe(self) -> None:
        assert clean("bad key sk-1!\n\x1b[31mred", "sk-1") == "bad key [redacted]! [31mred"
        assert len(clean("x" * 5000)) == 301
        assert clean({"not": "text"}) == ""

    async def test_rejected_key_detail_is_dropped(self) -> None:
        assert str(status_error("p", 401, "Incorrect key sk-...abc")) == "p: HTTP 401"


@pytest.mark.parametrize(
    ("status", "detail", "too_long"),
    [
        (413, None, True),
        (413, "Request too large for model", True),
        (400, "This endpoint's maximum context length is 131072 tokens", True),
        (400, "the input length exceeds the context length", True),
        (400, "Please reduce the length of the messages or completion", True),
        (400, "invalid model", False),
        (400, {"odd": 1}, False),
        (429, "too many tokens per minute", False),
    ],
)
def test_too_long(status: int, detail: object, too_long: bool) -> None:
    kind = status_error("p", status, detail).kind
    assert (kind is ProviderErrorKind.CONTEXT_TOO_LONG) is too_long
