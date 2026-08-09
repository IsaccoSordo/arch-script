"""The only module allowed to spawn a process.

Every external command in the installer funnels through here, which is what
makes ``--dry-run`` total rather than best-effort: a step that bypassed this
module would run for real during a dry run. ``pyproject.toml`` enforces the
choke point with ruff's banned-api rules, and tests/test_layering.py asserts it
independently of the linter.
"""

from __future__ import annotations

import subprocess
import sys
from collections.abc import Iterable, Sequence

from .steps import Step


class StepFailed(RuntimeError):
    """An executed step exited non-zero."""


def format_plan(steps: Iterable[Step]) -> list[str]:
    """Render a plan for ``--dry-run``.

    The reason is a comment line and the command is not: drop every line
    starting with ``#`` and what remains is exactly the golden-trace format
    tests/shims/shim writes, so a plan can be diffed against a traced run of
    the bash without parsing prose. `Step.stdin` is deliberately never shown --
    it is where passwords live.
    """
    lines: list[str] = []
    for step in steps:
        mark = "  [DESTRUCTIVE]" if step.destructive else ""
        lines.append(f"# {step.why}{mark}")
        lines.append(step.trace())
    return lines


def execute(steps: Iterable[Step], *, dry_run: bool = False) -> None:
    """Run a plan, or print it.

    The plan is walked, never built here: nothing in this module may inspect a
    result and decide what runs next. If a step needs information only the
    machine has, that information belongs in `Config`, before planning starts.
    """
    for step in steps:
        if dry_run:
            print("\n".join(format_plan([step])))
            continue

        print(f"[•] {step.why}", file=sys.stderr)
        completed = subprocess.run(
            step.argv,
            input=step.stdin,
            text=True,
            check=False,
        )
        if completed.returncode != 0:
            raise StepFailed(
                f"{step.display()} exited {completed.returncode} while trying to: "
                f"{step.why}"
            )


def capture(argv: Sequence[str]) -> str:
    """Run a command for its stdout, stripped.

    This reads the machine, so it may only be called while building a `Config`.
    Planning code must stay callable with no machine attached, which means it
    never calls this.
    """
    completed = subprocess.run(
        list(argv),
        capture_output=True,
        text=True,
        check=False,
    )
    return completed.stdout.strip()
