"""Keyring, mirrors and pacstrap: getting a base system onto the disk."""

from __future__ import annotations

from arch_installer.config import Config
from arch_installer.packages import SETS
from arch_installer.steps import Step

PACSTRAP_SET: list[str] = SETS["pacstrap"]

# Neighbours first, and rate-sorted: a mirror list picked by latency is the
# difference between a ten-minute install and an hour of it. Not in `Config`
# because it is a constant of this installer's opinion, not an answer anyone
# is asked for.
MIRROR_COUNTRIES = "Switzerland,Germany,France"


def pacstrap_set(config: Config) -> list[str]:
    """The base system, plus whatever this install's disks need to be usable.

    btrfs is the only one so far. A disk formatted or adopted as btrfs mounts
    on a system with no btrfs-progs, because the kernel does that part, so
    nothing goes wrong until the day someone wants to scrub or repair it and
    finds no tool to do it with.
    """
    filesystems = {entry.fs for entry in config.secondary} | {
        entry.existing_fs for entry in config.secondary
    }
    extra = SETS["btrfs"] if "btrfs" in filesystems else []
    return [*PACSTRAP_SET, *extra]


def plan_base(config: Config) -> list[Step]:
    """Prepare pacman on the live system, then install the base system."""
    return [
        Step(
            argv=["pacman-key", "--init"],
            why="Create the pacman keyring on the live system",
        ),
        Step(
            argv=["pacman-key", "--populate", "archlinux"],
            why="Load Arch's signing keys into it",
        ),
        Step(
            argv=["pacman", "-Sy", "--noconfirm", "reflector"],
            why="Install reflector, which picks the mirrors",
        ),
        Step(
            argv=[
                "reflector",
                "--country",
                MIRROR_COUNTRIES,
                "--age",
                "12",
                "--protocol",
                "https",
                "--sort",
                "rate",
                "--save",
                "/etc/pacman.d/mirrorlist",
            ],
            why=f"Rank mirrors in {MIRROR_COUNTRIES} by speed and save the list",
        ),
        # A cache carried over from the live ISO can hold packages older than
        # the mirror list just fetched.
        Step(
            argv=["pacman", "-Scc", "--noconfirm"],
            why="Clear the package cache so nothing stale is installed",
        ),
        Step(
            argv=["pacstrap", "-K", "/mnt", *pacstrap_set(config)],
            why=f"Install the base system onto {config.disk}",
            destructive=True,
        ),
    ]
