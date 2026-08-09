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
    # What the command reads on stdin. Never printed, by anything: this is
    # where passwords go, because /proc/<pid>/cmdline is world-readable and
    # --dry-run prints argv in full. File contents travel here too -- what is
    # being written belongs in `why`, where a reviewer will actually see it.
    stdin: str | None = field(default=None, repr=False)
    # Append the command's stdout to this file. There is exactly one thing in
    # the installer that cannot be said any other way -- `genfstab -U /mnt >>
    # /mnt/etc/fstab` is a pipeline, not an argv -- and inventing a second kind
    # of Step for it would cost more than this field does.
    stdout_append: str | None = None
    # Directory to run in. Steps are spawned without a shell, so there is no
    # `cd` to inherit: a command that only works from its own directory --
    # `makepkg` in a build tree, HyDE's `./install.sh` -- has to say so.
    cwd: str | None = None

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
        """Shell-quoted form, for humans reading --dry-run.

        The redirection is shown because a reader needs it to understand what
        the command does. `stdin` is not, because that is where passwords are.
        """
        shown = shlex.join(self.argv)
        if self.stdout_append:
            shown = f"{shown} >> {self.stdout_append}"
        return f"(cd {self.cwd} && {shown})" if self.cwd else shown
