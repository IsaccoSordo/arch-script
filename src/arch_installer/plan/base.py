"""Keyring, mirrors and pacstrap. Ported from `install_base`."""

from __future__ import annotations

import tomllib
from pathlib import Path
from typing import Any

from arch_installer.config import Config
from arch_installer.steps import Step

# Read once, at import, so planning stays a pure function of `Config`. The
# alternative -- reading the file inside plan_base() -- would make the plan
# depend on the filesystem, and the whole package is arranged around it not
# doing that.
_DATA = Path(__file__).resolve().parent.parent / "data" / "packages.toml"
_TABLE: dict[str, Any] = tomllib.loads(_DATA.read_text(encoding="utf-8"))
PACKAGES: dict[str, list[str]] = {
    name: list(names) for name, names in _TABLE["sets"].items()
}
PACSTRAP_SET: list[str] = PACKAGES["pacstrap"]

# Neighbours first, and rate-sorted: a mirror list picked by latency is the
# difference between a ten-minute install and an hour of it. Not in `Config`
# because it is a constant of this installer's opinion, not an answer anyone
# is asked for.
MIRROR_COUNTRIES = "Switzerland,Germany,France"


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
            argv=["pacstrap", "-K", "/mnt", *PACSTRAP_SET],
            why=f"Install the base system onto {config.disk}",
            destructive=True,
        ),
    ]
