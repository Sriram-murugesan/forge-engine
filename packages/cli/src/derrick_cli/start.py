"""Where the `derrick` command starts: by checking that Derrick can work here at all.

This imports nothing else first, as Derrick's own modules need Linux.
"""

import sys

WSL = "https://learn.microsoft.com/windows/wsl/install"


def unsupported(platform: str | None = None) -> str | None:
    """Why Derrick can't run on a platform, normally this one, or None if it can."""
    platform = platform or sys.platform
    if platform == "linux":
        return None
    if platform in ("win32", "cygwin", "msys"):
        return f"Derrick needs Linux. On Windows, run it inside WSL2: {WSL}"
    name = "macOS" if platform == "darwin" else platform
    return f"Derrick needs Linux, and doesn't work on {name} yet"


def main() -> None:
    if problem := unsupported():
        sys.stderr.write(f"Error: {problem}\n")
        raise SystemExit(1)
    from derrick_cli.main import main as run

    run()
