"""Saves files before they are changed, so that the user can undo it."""

from derrick_engine.checkpoints.checkpoints import Checkpoints, identify_file
from derrick_engine.checkpoints.contents import DamagedError
from derrick_engine.checkpoints.records import (
    Change,
    ChangeStatus,
    Checkpoint,
    CheckpointError,
    CheckpointStatus,
)

__all__ = [
    "Change",
    "ChangeStatus",
    "Checkpoint",
    "CheckpointError",
    "CheckpointStatus",
    "Checkpoints",
    "DamagedError",
    "identify_file",
]
