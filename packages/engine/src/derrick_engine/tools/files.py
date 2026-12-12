"""Tools for files in the workspace."""

import asyncio
import re
from collections.abc import Sequence

from pydantic import Field

from derrick_engine.contracts import Permission
from derrick_engine.sandbox import REMOVED, WorkspaceError, replace_text
from derrick_engine.tools.base import Arguments, Tool, ToolContext, ToolError, ToolOutput

MAX_FILE_BYTES = 10_000_000
# Less than the context limit, which would otherwise cut the middle out of a file.
MAX_READ_CHARS = 18_000
MAX_ENTRIES = 1000
MAX_FOUND = 200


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

    def paths_read(self, arguments: ReadFileArguments) -> Sequence[str]:
        return (arguments.path,)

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
    description = (
        "Create a file in the workspace, or replace all of an existing one. "
        "To change part of a file, use edit_file instead."
    )
    permissions = frozenset({Permission.FILESYSTEM_WRITE})
    arguments_type = WriteFileArguments

    def paths_changed(self, arguments: WriteFileArguments) -> Sequence[str]:
        return (arguments.path,)

    async def run(self, arguments: WriteFileArguments, context: ToolContext) -> ToolOutput:
        workspace = context.require_workspace()
        _check_no_placeholder(arguments.content)
        data = arguments.content.encode()
        try:
            await asyncio.to_thread(workspace.write, arguments.path, data)
        except WorkspaceError as exc:
            raise ToolError(str(exc)) from None
        return ToolOutput(f"Wrote {len(data):,} bytes to {arguments.path}")


class EditFileArguments(Arguments):
    path: str = Field(description="Relative to the workspace.")
    old_text: str = Field(
        min_length=1,
        description="Text to replace, copied exactly. It must appear only once in the file, so "
        "include whole lines, and enough of them.",
    )
    new_text: str = Field(description="What to put in its place.")
    replace_all: bool = Field(default=False, description="Replace it everywhere in the file.")


class EditFile(Tool[EditFileArguments]):
    name = "edit_file"
    description = "Change part of a text file in the workspace. Read the file first."
    permissions = frozenset({Permission.FILESYSTEM_WRITE})
    arguments_type = EditFileArguments

    def paths_changed(self, arguments: EditFileArguments) -> Sequence[str]:
        return (arguments.path,)

    def paths_read(self, arguments: EditFileArguments) -> Sequence[str]:
        # Whether an edit works says whether the old text is there.
        return (arguments.path,)

    async def run(self, arguments: EditFileArguments, context: ToolContext) -> ToolOutput:
        workspace = context.require_workspace()
        _check_no_placeholder(arguments.old_text + arguments.new_text)

        def edit() -> None:
            data = workspace.read(arguments.path, MAX_FILE_BYTES)
            changed = replace_text(
                data.decode(),
                arguments.old_text,
                arguments.new_text,
                everywhere=arguments.replace_all,
            )
            workspace.write(arguments.path, changed.encode())

        try:
            await asyncio.to_thread(edit)
        except WorkspaceError as exc:
            raise ToolError(str(exc)) from None
        except UnicodeDecodeError:
            raise ToolError(f"{arguments.path} is not a UTF-8 text file") from None
        return ToolOutput(f"Changed {arguments.path}")


class FindFilesArguments(Arguments):
    pattern: str = Field(min_length=1, description="Such as *.py, or src/**/test_*.")


class FindFiles(Tool[FindFilesArguments]):
    name = "find_files"
    description = "Find files anywhere in the workspace by name."
    permissions = frozenset({Permission.FILESYSTEM_READ})
    arguments_type = FindFilesArguments

    async def run(self, arguments: FindFilesArguments, context: ToolContext) -> ToolOutput:
        workspace = context.require_workspace()
        found = await asyncio.to_thread(workspace.find, arguments.pattern, MAX_FOUND)
        if not found:
            return ToolOutput("No files match.")
        shown = "\n".join(found[:MAX_FOUND])
        if len(found) > MAX_FOUND:
            return ToolOutput(f"{shown}\n(there are more: be more specific)", truncated=True)
        return ToolOutput(shown)


def _check_no_placeholder(text: str) -> None:
    if REMOVED in text:
        raise ToolError(
            "this would replace a real secret in the file with a placeholder. "
            "Ask the user to make this change"
        )
