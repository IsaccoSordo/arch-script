"""Every package name the installer knows, read from `data/packages.toml`.

Read once, at import, so that planning stays a pure function of `Config`: a
plan that read a file each time it was built would depend on the filesystem,
and the whole package is arranged around it not doing that.

The names live in data rather than in Python literals because
`tests/suites/30-packages` resolves each of them against a real Arch container,
and it can only do that if they sit in one place it can read. Arch is rolling:
a name can be renamed upstream and survive only as a `provides`, which is
exactly what happened to `nvidia-dkms`.
"""

from __future__ import annotations

import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import Any

_DATA = Path(__file__).resolve().parent / "data" / "packages.toml"
_TABLE: dict[str, Any] = tomllib.loads(_DATA.read_text(encoding="utf-8"))

# Sets installed with pacman, by name: pacstrap, nvidia, amd, intel, fallback,
# grub_efi, grub_bios, dev, cli, apps, wheel_tools.
SETS: dict[str, list[str]] = {
    name: list(names) for name, names in _TABLE["sets"].items()
}

# Built from the AUR by yay, which is why they are separate: they resolve
# against a different index.
AUR: dict[str, list[str]] = {
    name: list(value)
    for name, value in _TABLE["aur"].items()
    if isinstance(value, list)
}

# Force-feedback driver token -> AUR package. Which driver a wheel needs is not
# guessable from the brand; the mapping from USB id to token is in plan/post.py.
WHEEL_DRIVERS: dict[str, str] = dict(_TABLE["aur"]["wheel_drivers"])


@dataclass(frozen=True)
class Editor:
    """One entry in the editor picker."""

    package: str
    name: str
    command: str


# In menu order. The bash held these as three arrays indexed by the same
# number, and `40-invariants` had to assert the lengths matched -- drift meant
# picking one editor and getting another. A table cannot drift, so that
# invariant is gone rather than ported.
EDITORS: tuple[Editor, ...] = tuple(
    Editor(package=package, name=entry["name"], command=entry["command"])
    for package, entry in _TABLE["editors"].items()
)
