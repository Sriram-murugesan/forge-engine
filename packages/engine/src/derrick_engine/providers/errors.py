"""Turns provider failures into `ProviderError`."""

import math
import re
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from http import HTTPStatus

from derrick_engine.contracts import ProviderError, ProviderErrorKind

_MAX_DETAIL = 300
_TOO_LONG = re.compile(
    r"context.?(length|window|size)|maximum context|prompt is too long|too many tokens"
    r"|reduce the length",
    re.IGNORECASE,
)


def status_error(
    provider: str,
    status: int,
    detail: object = None,
    *,
    retry_after: str | None = None,
    secret: str | None = None,
) -> ProviderError:
    """Describe an HTTP error response.

    `detail` is the provider's own message, which is untrusted.
    """
    if status in (HTTPStatus.UNAUTHORIZED, HTTPStatus.FORBIDDEN):
        kind = ProviderErrorKind.AUTHENTICATION
    elif status == HTTPStatus.TOO_MANY_REQUESTS:
        kind = ProviderErrorKind.RATE_LIMITED
    elif status in (HTTPStatus.REQUEST_TIMEOUT, HTTPStatus.GATEWAY_TIMEOUT):
        kind = ProviderErrorKind.TIMEOUT
    elif status >= HTTPStatus.INTERNAL_SERVER_ERROR:
        kind = ProviderErrorKind.UNAVAILABLE
    elif status == HTTPStatus.REQUEST_ENTITY_TOO_LARGE or (
        isinstance(detail, str) and _TOO_LONG.search(detail)
    ):
        kind = ProviderErrorKind.CONTEXT_TOO_LONG
    else:
        kind = ProviderErrorKind.INVALID_REQUEST

    message = f"{provider}: HTTP {status}"
    # Providers tend to repeat part of a rejected key, which `clean` cannot recognize.
    if status != HTTPStatus.UNAUTHORIZED and (text := clean(detail, secret)):
        message += f": {text}"
    return ProviderError(kind, message, retry_after_seconds=parse_retry_after(retry_after))


def clean(detail: object, secret: str | None = None) -> str:
    """Make a provider's message safe to show: no API key, control characters or essays."""
    if not isinstance(detail, str):
        return ""
    if secret:
        detail = detail.replace(secret, "[redacted]")
    text = "".join(c for c in " ".join(detail.split()) if c.isprintable())
    return text if len(text) <= _MAX_DETAIL else text[:_MAX_DETAIL] + "…"


def parse_retry_after(value: str | None) -> float | None:
    """Read a Retry-After header, which is either seconds or a date."""
    if not value:
        return None
    try:
        seconds = float(value)
    except ValueError:
        try:
            when = parsedate_to_datetime(value)
        except ValueError:
            return None
        if when.tzinfo is None:
            when = when.replace(tzinfo=UTC)
        seconds = (when - datetime.now(UTC)).total_seconds()
    return max(0.0, seconds) if math.isfinite(seconds) else None
