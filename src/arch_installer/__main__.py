"""Command-line entry point.

The shape of a run is the shape of the port: consent, then every question, then
a plan, then -- and only then -- anything that touches a disk.

    consent → answers → Config → plan() → review → execute()

Phases 1 and 2 have moved `install-arch.sh` across as far as
`configure_system`, which is a system that boots. What is missing is
`write_postinstall` and the desktop it deploys, so this still refuses to
execute for real; `--dry-run` prints exactly what it would issue. See
HANDOFF.md.
"""

# This module runs before the interpreter has been checked, so it stays
# parseable by an interpreter old enough to fail that check: no match
# statements, no runtime-evaluated `X | Y`, and nothing from this package
# imported at module scope. Someone whose ISO shipped without a modern python
# should read one line naming the fix, not a SyntaxError from three files down.
from __future__ import annotations

import argparse
import sys
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    # Never imported at runtime, so the version gate below still runs first.
    # With `from __future__ import annotations` these names only ever have to
    # exist for mypy.
    from .config import Config, SecondaryDisk

MIN_PYTHON = (3, 11)
# python is not in archiso's releng package list; it arrives as a dependency of
# archinstall (HANDOFF.md, Risks). That is a provide-versus-package distinction
# exactly like the ones 30-packages tracks, and it can change without anything
# in this repo changing, so it is checked rather than assumed.
PYTHON_FIX = "install it with: pacman -Sy python"

NOT_PORTED = (
    "arch-installer cannot complete an install yet: the post-install layer "
    "(~/setup.sh, the HyDE desktop) still lives in install-arch.sh.\n"
    "Run ./install-arch.sh for a real install, or --dry-run to see the plan "
    "for the part that has been ported. See HANDOFF.md."
)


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


def collect() -> tuple[Config, str, str]:
    """Ask every question, and return the answers: a `Config` and two passwords.

    Every prompt happens here, before a plan exists and long before one runs.
    That ordering is the invariant the bash protected by hand: a typo or a
    Ctrl-C must not be able to leave a wiped disk and no system.

    The passwords come back separately because they must not be part of the
    `Config` -- which gets printed, saved and committed -- and go from here
    straight into the `Step.stdin` of the two `chpasswd` calls.
    """
    from . import prompts, run
    from .config import Config

    prompts.require_consent()

    disks = run.list_disks()
    live = run.live_device()
    disk, root_label = prompts.select_disk(disks, live)

    partitions = {d.name: run.partitions_of(d.name) for d in disks}
    info = {part: run.describe(part) for parts in partitions.values() for part in parts}
    secondary = prompts.select_secondary_disks(disks, disk, live, partitions, info)

    identity = prompts.collect_identity(run.keymaps(), run.timezones())
    root_password, user_password = prompts.collect_passwords(identity["username"])

    # Both wipe confirmations, up front. The bash asks the second one halfway
    # through, by which time the primary disk is already gone -- so "no" there
    # leaves someone with neither their data nor a system.
    prompts.confirm_wipe(disk)
    for entry in secondary:
        if entry.fs != "keep":
            prompts.confirm_secondary_wipe(entry.device)

    # The last machine readings, taken once the targets are known: what is on a
    # partition being kept, what the live system has mounted from a disk about
    # to be wiped, and which GPUs need drivers. After this line, nothing looks
    # at the machine again.
    config = Config(
        disk=disk,
        efi=run.is_efi(),
        root_label=root_label,
        secondary=tuple(_observe(entry) for entry in secondary),
        gpus=run.gpu_vendors(),
        **identity,
    )
    return config, root_password, user_password


def _observe(entry: SecondaryDisk) -> SecondaryDisk:
    """Fill in what only the machine knows about one secondary disk."""
    from dataclasses import replace

    from . import run

    if entry.fs == "keep":
        return replace(
            entry,
            existing_fs=run.filesystem_on(entry.partition),
            mounted=(entry.partition,) if run.is_mounted(entry.partition) else (),
        )
    return replace(entry, mounted=run.mounted_from(entry.device))


def main(argv: list[str] | None = None) -> int:
    problem = preflight()
    if problem is not None:
        print(problem, file=sys.stderr)
        return 2

    args = build_parser().parse_args(argv)

    # Imported here rather than at module scope: everything below this line may
    # use syntax that the preflight above exists to guarantee.
    from pathlib import Path

    from .config import ConfigError, load
    from .plan import PlanError, plan
    from .prompts import Aborted
    from .run import format_plan

    if args.unattended and not args.config:
        print(
            "--unattended has no answers to work from; pass --config PATH",
            file=sys.stderr,
        )
        return 2

    # Three ways to not get a plan, and they mean different things to whoever
    # or whatever is reading the exit code: 2 is "you asked wrongly", 1 is
    # "the answer was no, or the answers do not describe an install".
    try:
        if args.config:
            # A config file carries no passwords, and never will. An unattended
            # run plans the whole install and stops short of the two chpasswd
            # steps having anything to say.
            config, root_password, user_password = load(Path(args.config)), "", ""
        else:
            config, root_password, user_password = collect()
    except ConfigError as exc:
        print(exc, file=sys.stderr)
        return 2
    except Aborted as exc:
        print(exc, file=sys.stderr)
        return 1

    try:
        steps = plan(config, root_password, user_password)
    except PlanError as exc:
        print(exc, file=sys.stderr)
        return 1

    if args.dry_run:
        print("\n".join(format_plan(steps)))
        return 0

    # Executing a partial install would leave a wiped disk with no bootloader
    # and no user, which is worse than not starting. The refusal goes away in
    # Phase 3, when there is a whole install to run.
    print(NOT_PORTED, file=sys.stderr)
    print(
        f"({len(steps)} steps planned; re-run with --dry-run to see them)",
        file=sys.stderr,
    )
    return 3


if __name__ == "__main__":
    sys.exit(main())
