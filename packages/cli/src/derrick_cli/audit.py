"""Showing the audit log: what Derrick was asked to do, and what happened."""

import re

from derrick_engine.contracts import ToolCall
from derrick_engine.storage import AuditDecision, AuditEntry, AuditLog, Database
from rich.table import Table
from rich.text import Text

from derrick_cli.models import UsageError
from derrick_cli.permission import summarize
from derrick_cli.terminal import Terminal
from derrick_cli.text import clean

_BY = {"user": "by you", "rule": "by your settings", "earlier_answer": "by an earlier answer"}
_RESULTS = {
    "success": ("done", "green"),
    "error": ("failed", "red"),
    "denied": ("not run", "dim"),
    "timed_out": ("timed out", "red"),
    "cancelled": ("stopped", "yellow"),
}
_SESSION = re.compile(r"[0-9a-f-]{1,64}")


async def show_audit(terminal: Terminal, limit: int, session: str | None) -> None:
    if session is not None and not _SESSION.fullmatch(session):
        raise UsageError("a session ID has only the letters a to f, digits and hyphens")
    async with await Database.open() as database:
        entries = await AuditLog(database).recent(limit, session)
    if not entries:
        terminal.say("Nothing has been recorded yet.")
        return
    table = Table(box=None, pad_edge=False)
    for heading in ("Time", "Session", "Action", "Decision", "Result"):
        table.add_column(heading)
    for entry in entries:
        table.add_row(
            f"{entry.time.astimezone():%Y-%m-%d %H:%M:%S}",
            Text(clean(entry.session_id[:8])),
            Text(_action(entry)),
            _decision(entry),
            _result(entry),
        )
    terminal.console.print(table)
    terminal.say("File contents and output aren't recorded, and secrets were removed.", "dim")


def _action(entry: AuditEntry) -> str:
    """One line, such as Run(pytest). Recorded arguments may be cut short, so may not parse."""
    return clean(summarize(ToolCall(id=entry.id, name=entry.tool, arguments_json=entry.arguments)))


def _decision(entry: AuditEntry) -> Text:
    by = _BY.get(entry.decided_by, clean(entry.decided_by))
    match entry.decision:
        case AuditDecision.ALLOWED:
            return Text(f"allowed {by}")
        case AuditDecision.DENIED:
            return Text(f"refused {by}", "yellow")
        case _:
            return Text("not understood", "dim")


def _result(entry: AuditEntry) -> Text:
    if entry.status is None:
        # Refused or invalid calls never run; otherwise Derrick stopped before it finished.
        return Text("—" if entry.decision is not AuditDecision.ALLOWED else "unfinished", "dim")
    text, style = _RESULTS.get(entry.status, (clean(entry.status), ""))
    return Text(text, style)
