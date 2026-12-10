"""Prepares earlier tool calls to be sent back to a model.

A model can invent a tool name or write malformed arguments. Providers reject requests
containing either, so one mistake would otherwise make every later request fail. The
model still learns of its mistake from the tool result that follows.
"""

import re

from derrick_engine.contracts import InvalidToolArgumentsError, JsonObject, ToolCall


def sendable_name(call: ToolCall) -> str:
    return re.sub(r"[^A-Za-z0-9_-]", "_", call.name)[:64] or "unknown"


def sendable_arguments(call: ToolCall) -> JsonObject:
    try:
        return call.parse_arguments()
    except InvalidToolArgumentsError:
        return {}
