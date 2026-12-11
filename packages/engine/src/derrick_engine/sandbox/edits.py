"""Changing part of a file's text."""

from derrick_engine.sandbox.workspace import WorkspaceError


def replace_text(text: str, old: str, new: str, *, everywhere: bool = False) -> str:
    """Replace `old`, which must appear exactly once unless `everywhere`.

    Raises `WorkspaceError`, with a message that helps a model correct itself.
    """
    if old not in text and "\r\n" in text:
        # Models see and write ordinary line endings. Keep the file's own.
        old, new = (part.replace("\r\n", "\n").replace("\n", "\r\n") for part in (old, new))
    if old == new:
        raise WorkspaceError("the old and new text are the same")
    count = text.count(old) if old else 0
    if count == 0:
        raise WorkspaceError(
            "the old text isn't in the file. Read the file again, and copy the text exactly, "
            "including its spaces"
        )
    if count > 1 and not everywhere:
        raise WorkspaceError(
            f"the old text appears {count} times. Include more of the lines around it, or set "
            "replace_all"
        )
    return text.replace(old, new)
