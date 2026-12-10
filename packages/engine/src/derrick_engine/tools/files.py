"""Tools for files in the workspace."""

import asyncio
import re

from pydantic import Field

from derrick_engine.contracts import Permission
from derrick_engine.sandbox import REMOVED, WorkspaceError
from derrick_engine.tools.base import Arguments, Tool, ToolContext, ToolError, ToolOutput

MAX_FILE_BYTES = 10_000_000
# Less than the context limit, which would otherwise cut the middle out of a file.
MAX_READ_CHARS = 18_000
MAX_ENTRIES = 1000


class ListFilesArguments(Arguments):
    path: str = Field(default=".", description="A directory, relative to the workspace.")


class ListFiles(Tool[ListFilesArguments]):
    name = "list_files"
    description = (
        'List a directory in the workspace. Directories end in "/" and links in "@". '
        "Use this instead of guessing file names."
    )
    permissions = frozenset({Permission.FILESYSTEM_READ})
    arguments_type = ListFilesArguments

    async def run(self, arguments: ListFilesArguments, context: ToolContext) -> ToolOutput:
        workspace = context.require_workspace()
        try:
            entries = await asyncio.to_thread(workspace.list, arguments.path)
        except WorkspaceError as exc:
            raise ToolError(str(exc)) from None
        if not entries:
            return ToolOutput("(empty)")
        shown = "\n".join(entries[:MAX_ENTRIES])
        if len(entries) > MAX_ENTRIES:
            return ToolOutput(f"{shown}\n({len(entries)} entries in total)", truncated=True)
        return ToolOutput(shown)


class ReadFileArguments(Arguments):
    path: str = Field(description="Relative to the workspace.")
    start_line: int = Field(default=1, ge=1, description="The first line to read.")


class ReadFile(Tool[ReadFileArguments]):
    name = "read_file"
    description = "Read a text file in the workspace."
    permissions = frozenset({Permission.FILESYSTEM_READ})
    arguments_type = ReadFileArguments

    async def run(self, arguments: ReadFileArguments, context: ToolContext) -> ToolOutput:
        workspace = context.require_workspace()
        try:
            data = await asyncio.to_thread(workspace.read, arguments.path, MAX_FILE_BYTES)
        except WorkspaceError as exc:
            raise ToolError(str(exc)) from None
        if b"\0" in data:
            raise ToolError(f"{arguments.path} is not a text file")

        # Not splitlines, which also splits on characters that editors don't.
        lines = re.findall(r"[^\n]*\n|[^\n]+", data.decode(errors="replace"))
        start = arguments.start_line - 1
        if start and start >= len(lines):
            raise ToolError(f"{arguments.path} has only {len(lines)} lines")
        text, end = "", start
        for line in lines[start:]:
            if len(text) + len(line) > MAX_READ_CHARS:
                break
            text += line
            end += 1
        if end == len(lines):
            return ToolOutput(text or "(empty)")
        if end == start:  # a single enormous line
            text, end = lines[start][:MAX_READ_CHARS], start + 1
        note = f"[lines {start + 1} to {end} of {len(lines)}]"
        return ToolOutput(f"{text.rstrip()}\n{note}", truncated=True)


class WriteFileArguments(Arguments):
    path: str = Field(description="Relative to the workspace.")
    content: str = Field(description="The whole of the file's new content.")


class WriteFile(Tool[WriteFileArguments]):
    name = "write_file"
    description = "Create a file in the workspace, or replace all of an existing one."
    permissions = frozenset({Permission.FILESYSTEM_WRITE})
    arguments_type = WriteFileArguments

    async def run(self, arguments: WriteFileArguments, context: ToolContext) -> ToolOutput:
        workspace = context.require_workspace()
        if REMOVED in arguments.content:
            raise ToolError(
                "this would replace a real secret in the file with a placeholder. "
                "Ask the user to make this change"
            )
        data = arguments.content.encode()
        try:
            await asyncio.to_thread(workspace.write, arguments.path, data)
        except WorkspaceError as exc:
            raise ToolError(str(exc)) from None
        return ToolOutput(f"Wrote {len(data):,} bytes to {arguments.path}")
