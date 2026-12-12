"""Print each dependency of the packages pinned to the oldest version they accept.

CI installs with these as constraints and runs the tests, so the lower bounds are true.
"""

import re
import sys
import tomllib
from pathlib import Path

ROOT = Path(__file__).parents[1]


def lowest() -> list[str]:
    pins = []
    for package in ("engine", "cli"):
        text = (ROOT / "packages" / package / "pyproject.toml").read_text(encoding="utf-8")
        for dependency in tomllib.loads(text)["project"]["dependencies"]:
            if found := re.match(r"([\w.-]+)(\[[\w,]+\])?>=([\w.]+)", dependency):
                pins.append(f"{found[1]}=={found[3]}")
    return pins


if __name__ == "__main__":
    sys.stdout.write("".join(f"{pin}\n" for pin in lowest()))
