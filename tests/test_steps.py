"""Step, and the trace format the parity harness diffs against."""

from __future__ import annotations

import pytest

from arch_installer.steps import Step


def test_trace_matches_what_the_shim_logs() -> None:
    """tests/shims/shim writes `echo "$cmd $*"`: basename, then raw args.

    Byte-identical output is the whole acceptance criterion for the port, so
    this is the one formatting rule in the codebase worth a test.
    """
    step = Step(
        argv=[
            "/usr/bin/parted",
            "-s",
            "/dev/nvme0n1",
            "mkpart",
            "ext4",
            "1MiB",
            "100%",
        ],
        why="Create the root partition",
        destructive=True,
    )
    assert step.trace() == "parted -s /dev/nvme0n1 mkpart ext4 1MiB 100%"


def test_display_quotes_for_humans() -> None:
    """--dry-run output is meant to be pasted into a shell and understood."""
    step = Step(argv=["mkfs.ext4", "-L", "my disk"], why="Format the data disk")
    assert step.display() == "mkfs.ext4 -L 'my disk'"


def test_a_step_is_frozen() -> None:
    step = Step(argv=["true"], why="do nothing")
    with pytest.raises(AttributeError):
        step.why = "something else"  # type: ignore[misc]


def test_a_step_without_a_command_is_refused() -> None:
    with pytest.raises(ValueError, match="empty argv"):
        Step(argv=[], why="nothing to run")


def test_a_step_without_a_reason_is_refused() -> None:
    """`why` is shown before a user agrees to wipe a disk; it is not optional."""
    with pytest.raises(ValueError, match="no `why`"):
        Step(argv=["wipefs", "-af", "/dev/sda"], why="")


def test_secrets_are_not_part_of_the_repr() -> None:
    step = Step(argv=["chpasswd"], why="Set the root password", stdin="root:hunter2")
    assert "hunter2" not in repr(step)
