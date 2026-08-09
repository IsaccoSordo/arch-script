"""The unit of work: one external command, with the reason for running it."""

from __future__ import annotations

import shlex
from dataclasses import dataclass, field
from pathlib import PurePosixPath


@dataclass(frozen=True)
class Step:
    """One command the installer intends to run.

    A plan is a list of these and nothing else. They are built by pure planning
    code and handed to :mod:`arch_installer.run`, which is the only place they
    turn into processes.
    """

    argv: list[str]
    why: str
    destructive: bool = False
    # Secrets go here, never into argv: /proc/<pid>/cmdline is world-readable
    # and --dry-run prints argv in full. Nothing ever prints this field.
    stdin: str | None = field(default=None, repr=False)

    def __post_init__(self) -> None:
        if not self.argv:
            raise ValueError(f"Step({self.why!r}) has an empty argv; give it a command")
        if not self.why:
            raise ValueError(
                f"Step({self.argv[0]!r}) has no `why`; write the sentence a user "
                "reads before agreeing to it"
            )

    @property
    def command(self) -> str:
        """The bare command name, as the shell would resolve it on PATH."""
        return PurePosixPath(self.argv[0]).name

    def trace(self) -> str:
        """One line in the shape ``tests/shims/shim`` logs.

        The shim logs ``echo "$cmd $*"`` -- command basename, then the raw
        arguments, single-space separated and unquoted. Matching that shape
        byte for byte is what lets tests/test_parity.py diff a Python plan
        against a trace of the bash it replaces, so do not "improve" it into
        shell-quoted output.
        """
        return " ".join([self.command, *self.argv[1:]])

    def display(self) -> str:
        """Shell-quoted form, for humans reading --dry-run."""
        return shlex.join(self.argv)
