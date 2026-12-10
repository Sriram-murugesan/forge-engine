"""Building blocks shared by all contracts."""

from datetime import UTC, datetime
from typing import Annotated
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, JsonValue, StringConstraints

type JsonObject = dict[str, JsonValue]

NonEmptyStr = Annotated[str, StringConstraints(min_length=1)]


class Contract(BaseModel):
    """Base for all contracts.

    Unknown fields are rejected, so a misspelled or smuggled field is an error instead
    of being silently dropped. Fields cannot be reassigned, though nested dicts are
    still mutable.
    """

    model_config = ConfigDict(frozen=True, extra="forbid", allow_inf_nan=False)


def new_id() -> str:
    return uuid4().hex


def utc_now() -> datetime:
    return datetime.now(UTC)
