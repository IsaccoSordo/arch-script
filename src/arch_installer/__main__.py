"""Command-line entry point.

Phase 0 of the port to Python: the CLI, the interpreter preflight and the
Config/Step/run plumbing exist, and no install behaviour has moved out of
install-arch.sh yet. See HANDOFF.md for what lands in which phase.
"""

# This module runs before the interpreter has been checked, so it stays
# parseable by an interpreter old enough to fail that check: no match
# statements, no runtime-evaluated `X | Y`, and nothing from this package
# imported at module scope. Someone whose ISO shipped without a modern python
# should read one line naming the fix, not a SyntaxError from three files down.
from __future__ import annotations

import argparse
import sys

MIN_PYTHON = (3, 11)
# python is not in archiso's releng package list; it arrives as a dependency of
# archinstall (HANDOFF.md, Risks). That is a provide-versus-package distinction
# exactly like the ones 30-packages tracks, and it can change without anything
# in this repo changing, so it is checked rather than assumed.
PYTHON_FIX = "install it with: pacman -Sy python"


def preflight() -> str | None:
    """Return the reason the installer cannot start, or None."""
    if sys.version_info < MIN_PYTHON:
        running = ".".join(str(part) for part in sys.version_info[:3])
        wanted = ".".join(str(part) for part in MIN_PYTHON)
        return (
            f"arch-installer needs Python {wanted} or newer "
            f"(running {running}); {PYTHON_FIX}"
        )

    # Layers 2 and 3 run as separate processes and will invoke `python3` by
    # name, so the symlink has to exist, not just this interpreter.
    import shutil

    if shutil.which("python3") is None:
        return f"arch-installer needs `python3` on PATH; {PYTHON_FIX}"
    return None


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="arch-installer",
        description="Opinionated Arch Linux installer, run from the live ISO.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="print the exact commands that would run, and run none of them",
    )
    parser.add_argument(
        "--unattended",
        action="store_true",
        help="take every answer from --config instead of prompting",
    )
    parser.add_argument(
        "--config",
        metavar="PATH",
        help="TOML file holding the answers the prompts would otherwise collect",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    problem = preflight()
    if problem is not None:
        print(problem, file=sys.stderr)
        return 2

    args = build_parser().parse_args(argv)

    # Imported here rather than at module scope: everything below this line may
    # use syntax that the preflight above exists to guarantee.
    from pathlib import Path

    from . import __version__
    from .config import Config, ConfigError, load
    from .run import execute
    from .steps import Step

    if args.unattended and not args.config:
        print(
            "--unattended has no answers to work from; pass --config PATH",
            file=sys.stderr,
        )
        return 2

    config: Config | None = None
    if args.config:
        try:
            config = load(Path(args.config))
        except ConfigError as exc:
            print(str(exc), file=sys.stderr)
            return 2
        print(f"# config: {config}")

    # The plan is empty until Phase 1 moves the outer installer across.
    # Executing it anyway keeps --dry-run honest about what Python does today,
    # which is nothing.
    plan: list[Step] = []
    execute(plan, dry_run=args.dry_run)

    print(
        f"arch-installer {__version__}: no install step has been ported yet.\n"
        "Run ./install-arch.sh for a real install; see HANDOFF.md for the plan.",
        file=sys.stderr,
    )
    return 3


if __name__ == "__main__":
    sys.exit(main())
