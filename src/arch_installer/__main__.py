"""Command-line entry point.

One shape, every time: consent, then every question, then a plan, then -- and
only then -- anything that touches a disk.

    consent → answers → Config → plan() → execute()

Two stages, because the installer is used twice. `install` runs from the live
ISO and produces a system that boots. `post` runs on that system, as the user,
after the first login, and deploys the desktop -- it is what the installer
leaves behind as `~/setup.sh`.

    arch-installer                    install from the ISO
    arch-installer --dry-run          print the plan, run nothing
    arch-installer --config i.toml    take the answers from a file
    arch-installer post               deploy the desktop, after the reboot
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
    from .plan.post import Observed

MIN_PYTHON = (3, 11)
# python is not in archiso's releng package list; it arrives as a dependency of
# archinstall. That is the same provide-versus-package distinction that bites
# package names, and it can change without anything in this repo changing, so
# it is checked rather than assumed.
PYTHON_FIX = "install it with: pacman -Sy python"

# PAM files that unlock the login keyring, if they exist. sddm is HyDE's
# display manager; login covers a console session.
PAM_CANDIDATES = ("/etc/pam.d/sddm", "/etc/pam.d/login")
PAM_MARKER = "pam_gnome_keyring.so"


def preflight() -> str | None:
    """Return the reason the installer cannot start, or None."""
    if sys.version_info < MIN_PYTHON:
        running = ".".join(str(part) for part in sys.version_info[:3])
        wanted = ".".join(str(part) for part in MIN_PYTHON)
        return (
            f"arch-installer needs Python {wanted} or newer "
            f"(running {running}); {PYTHON_FIX}"
        )

    # The post-install layer runs as a separate process started by a shell
    # script, and that script invokes `python3` by name.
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
        "stage",
        nargs="?",
        default="install",
        choices=["install", "post"],
        help="install from the ISO (default), or deploy the desktop after the "
        "first reboot",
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


# ── install: from the ISO ───────────────────────────────────────────────────


def collect() -> tuple[Config, str, str]:
    """Ask every question, and return the answers: a `Config` and two passwords.

    Every prompt happens here, before a plan exists and long before one runs.
    That ordering is the invariant everything else is arranged around: a typo
    or a Ctrl-C must not be able to leave a wiped disk and no system.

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

    # Both wipe confirmations, up front. Asking about a secondary disk
    # halfway through -- once the primary is already gone -- means "no" leaves
    # someone with neither their data nor a system.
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


def install(args: argparse.Namespace) -> int:
    """Partition, install, configure. Everything before the first reboot."""
    from pathlib import Path

    from .config import ConfigError, load
    from .plan import PlanError, plan
    from .prompts import Aborted, header, info, success, warn
    from .run import execute, format_plan

    try:
        if args.config:
            # A config file carries no passwords, and never will. So an
            # unattended run plans no chpasswd at all -- see `_plan_users`,
            # which will not hand one an empty line -- and finishes with both
            # accounts locked. The closing message below says how to open them.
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

    execute(steps)

    header("Installation Complete")
    success(f"Base system installed on {config.disk}")
    if not root_password or not user_password:
        # Only reachable from --config, which has no passwords to give. Said
        # here rather than left to be discovered at a login prompt on a machine
        # that will not accept any password, since the fix needs the ISO that
        # is still booted right now.
        locked = [
            name
            for name, given in (
                ("root", root_password),
                (config.username, user_password),
            )
            if not given
        ]
        state = "those accounts are" if len(locked) > 1 else "that account is"
        print("")
        warn(f"No password was set for {' and '.join(locked)}; {state} locked.")
        warn("  Set one before rebooting: arch-chroot /mnt passwd USER")
    print("")
    info("Next steps:")
    print("  1. umount -R /mnt && reboot")
    print(f"  2. Log in as {config.username}")
    print("  3. bash ~/setup.sh")
    print("  4. Reboot. Hyprland launches automatically on login")
    return 0


# ── post: on the installed system, after the reboot ─────────────────────────


def post(args: argparse.Namespace) -> int:
    """Deploy the desktop, in stages, reading the machine between them.

    This is the one layer that cannot be planned in one go: which Hyprland
    landed is a question only answerable after HyDE's own installer has run.
    Each stage is still planned in full before it runs, and every reading
    between them is a named field on `Observed` rather than a call buried in a
    branch.
    """
    import getpass
    import os
    import time
    from dataclasses import replace

    from . import prompts, run
    from .config import Config
    from .plan.post import (
        HYDE_LUA_ENTRY,
        ZSHRC_MARKER,
        Observed,
        PostAnswers,
        config_format_warning,
        home_of,
        plan_autolaunch,
        plan_hyde,
        plan_hyde_checkout,
        plan_shell,
        plan_tools,
        plan_wheel,
    )
    from .prompts import Aborted, header, info, success, warn
    from .run import execute, format_plan

    username = getpass.getuser()
    # Only the fields the post-install layer reads are meaningful here; the
    # disk was decided before the reboot and is nothing to do with this stage.
    config = Config(disk="/dev/null", efi=True, username=username)
    home = home_of(username)

    hyde_zshrc = f"{home}/.config/zsh/.zshrc"
    observed = Observed(
        has_yay=run.which("yay"),
        has_hyde_checkout=run.exists(f"{home}/HyDE/.git"),
        zshrc_configured=run.contains(hyde_zshrc, ZSHRC_MARKER),
        pam_files=run.pam_files_needing_keyring(PAM_CANDIDATES, PAM_MARKER),
        kernel=run.kernel_release(),
    )

    hyde_ref = os.environ.get("HYDE_REF", "master")
    try:
        # A dry run answers nothing: its job is to show what a run would do,
        # and a question in the way of that makes it unusable from a script.
        # The defaults are what it shows.
        if args.dry_run:
            answers = PostAnswers(hyde_ref=hyde_ref)
        else:
            # Every question before anything runs. HyDE's installer goes last
            # and can end in a reboot, so a question asked after it may never
            # be asked at all.
            answers = PostAnswers(editors=prompts.select_editors(), hyde_ref=hyde_ref)
            observed = _detect_wheel(observed, ask=True)
            answers = replace(answers, setup_wheel=observed.wheel_id != "")
    except Aborted as exc:
        print(exc, file=sys.stderr)
        return 1

    # The backup name carries a timestamp, and a plan may not read the clock --
    # so the clock is read here and the answer handed in.
    backup = f"{home}/.config.backup-{time.strftime('%Y%m%d-%H%M%S')}"

    if args.dry_run:
        # A dry run cannot observe what has not happened, so it prints the plan
        # for the machine as it is now and says so.
        wheel = _detect_wheel(observed, ask=False)
        stages = [
            ("Tools", plan_tools(config, answers, observed)),
            ("Racing Wheel", plan_wheel(answers, wheel)),
            ("HyDE checkout", plan_hyde_checkout(config, answers, observed)),
            ("User shell config", plan_shell(config, answers, observed)),
            ("Auto-launch", plan_autolaunch(config)),
            ("HyDE Desktop Setup", plan_hyde(config, backup)),
        ]
        for title, steps in stages:
            print(f"# ── {title} ──")
            print("\n".join(format_plan(steps)))
        return 0

    header("Tools")
    execute(plan_tools(config, answers, observed))

    wheel_steps = plan_wheel(answers, observed)
    if wheel_steps:
        header("Racing Wheel")
        execute(wheel_steps)
        prompts.confirm_replug()
        if run.wheel_force_feedback_active():
            success("Wheel bound, force feedback active")
        else:
            warn(
                "No force feedback detected yet. A reboot usually settles a "
                "fresh DKMS build."
            )
            warn("  Check with: cat /sys/class/input/event*/device/capabilities/ff")

    header("HyDE checkout")
    execute(plan_hyde_checkout(config, answers, observed))

    header("User shell config (zinit + aliases + Starship)")
    execute(plan_shell(config, answers, observed))

    header("Auto-launch Configuration")
    execute(plan_autolaunch(config))

    header("HyDE Desktop Setup")
    info("Everything else is in place. HyDE's installer runs last.")
    info("It offers to reboot at the end. Answer N to see the Hyprland check first.")
    execute(plan_hyde(config, backup))

    # HyDE has run: now the compositor and the config format it deployed can be
    # compared, which is the check whose failure looks like a black screen.
    observed = replace(
        observed,
        hyprland_version=run.installed_version("hyprland"),
        has_hyde_lua=run.exists(f"{home}/{HYDE_LUA_ENTRY}"),
    )
    warning = config_format_warning(answers, observed)
    if warning:
        warn(warning)
        warn("  This HyDE checkout predates the Lua migration. Hyprland 0.57")
        warn("  removes .conf support entirely, so this desktop will stop")
        warn("  starting after a future 'pacman -Syu'.")
        warn("  Fix: HYDE_REF=master bash ~/setup.sh")
    elif observed.hyprland_version:
        success(
            f"Hyprland {observed.hyprland_version} matches the config format "
            "HyDE deployed"
        )

    success("Setup complete. Reboot; Hyprland launches on login.")
    if warning:
        print("")
        warn(f"BEFORE REBOOTING: {warning}")
        warn("Run: HYDE_REF=master bash ~/setup.sh")
    return 0


def _detect_wheel(observed: Observed, *, ask: bool) -> Observed:
    """Find a racing wheel, and ask about it only if there is one.

    An optional section that prompted with nothing plugged in would block an
    unattended run forever. The `ask=False` path is for `--dry-run`.
    """
    from dataclasses import replace

    from . import prompts, run
    from .plan.post import wheel_driver_for, wheel_driver_to_install

    for usb_id in run.usb_ids():
        if wheel_driver_for(usb_id) is None:
            continue
        found = replace(observed, wheel_id=usb_id)
        if not ask:
            return found
        driver = wheel_driver_to_install(found)
        if prompts.confirm_wheel(usb_id, driver):
            return found
        prompts.info("Skipped. Re-run any time with: bash ~/setup.sh")
        return observed
    if ask:
        prompts.info("No racing wheel detected, skipping")
    return observed


def main(argv: list[str] | None = None) -> int:
    problem = preflight()
    if problem is not None:
        print(problem, file=sys.stderr)
        return 2

    args = build_parser().parse_args(argv)

    if args.unattended and not args.config:
        print(
            "--unattended has no answers to work from; pass --config PATH",
            file=sys.stderr,
        )
        return 2

    return post(args) if args.stage == "post" else install(args)


if __name__ == "__main__":
    sys.exit(main())
