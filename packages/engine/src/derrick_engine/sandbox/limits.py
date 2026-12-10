"""How much of the machine a command may use."""

import os
from collections.abc import Iterator, Mapping
from dataclasses import dataclass, field
from typing import Self

_MB = 1024**2
_GB = 1024**3
# The description would otherwise put the whole command in the system's log.
_SYSTEMD_OPTIONS = ("--user", "--scope", "--quiet", "--collect", "--description=Derrick command")


@dataclass(frozen=True)
class Limits:
    memory_bytes: int
    cpu_percent: int
    """100 is one whole core."""
    systemd: tuple[str, ...] = ()
    """The start of a systemd-run command, if it can be used."""
    processes: int = 512
    file_bytes: int = _GB
    temporary_bytes: int = 512 * _MB
    free_disk_bytes: int = _GB
    environment: Mapping[str, str] = field(default_factory=dict)

    @classmethod
    def detect(cls, systemd: tuple[str, ...] | None) -> Self:
        """Choose limits that leave this machine usable."""
        total = os.sysconf("SC_PHYS_PAGES") * os.sysconf("SC_PAGE_SIZE")
        runtime = os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}"
        return cls(
            memory_bytes=min(max(total // 4, 512 * _MB), 4 * _GB),
            cpu_percent=max(100, (os.cpu_count() or 1) * 50),
            systemd=systemd or (),
            environment={"XDG_RUNTIME_DIR": runtime} if systemd else {},
        )

    @classmethod
    def options(cls, systemd_run: str | None) -> Iterator[Self]:
        """Ways of limiting a command, best first."""
        if systemd_run:
            base = (systemd_run, *_SYSTEMD_OPTIONS)
            # Newer versions can replace $VARIABLES in the command, which the shell should
            # do, and stop everything if one process runs out of memory.
            yield cls.detect((*base, "--expand-environment=no", "--property=OOMPolicy=continue"))
            yield cls.detect(base)
        yield cls.detect(None)

    @property
    def whole_command(self) -> bool:
        """Whether the limits cover all of a command's processes together."""
        return bool(self.systemd)

    @property
    def outer(self) -> list[str]:
        """Goes before the sandbox."""
        if not self.systemd:
            return []
        properties = {
            "MemoryMax": self.memory_bytes,
            "MemorySwapMax": 0,
            "TasksMax": self.processes,
            "CPUQuota": f"{self.cpu_percent}%",
        }
        return [*self.systemd, *(f"--property={k}={v}" for k, v in properties.items()), "--"]

    @property
    def inner(self) -> list[str]:
        """Goes before the command, in the sandbox."""
        arguments = ["/usr/bin/prlimit", "--core=0", f"--fsize={self.file_bytes}"]
        if not self.systemd:
            arguments += [f"--data={self.memory_bytes}", f"--nproc={self.processes}"]
        return [*arguments, "--"]

    def disk_floor(self, free: int) -> int:
        """How little space may be left, given what there was at the start."""
        return min(self.free_disk_bytes, free // 2)

    def explain(self, exit_code: int) -> str | None:
        memory = f"{self.memory_bytes / _GB:.1f} GB"
        match exit_code:
            case 137 | -9:  # SIGKILL
                return f"exit code 137: killed, probably for using more than {memory} of memory"
            case 153 | -25:  # SIGXFSZ
                return f"exit code 153: a file grew larger than {self.file_bytes // _GB} GB"
        return None
