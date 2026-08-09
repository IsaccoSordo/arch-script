"""Configuration: the single, immutable input to a plan.

Prompts are one way to build a `Config`; a TOML file is another. Neither is
privileged, and that is the whole point -- an unattended install and a QEMU
test are just the second constructor.
"""

from __future__ import annotations

import tomllib
from dataclasses import dataclass, fields
from pathlib import Path
from typing import Any

# Mirrors install-arch.sh:74-95. Changing a default here changes what an
# unattended install does, so they are kept in one place rather than spread
# through the prompts.
FILESYSTEMS = ("ext4", "btrfs", "keep")


class ConfigError(ValueError):
    """A configuration file that cannot be turned into a `Config`."""


@dataclass(frozen=True)
class SecondaryDisk:
    """An extra disk, mounted at boot through /etc/fstab with `nofail`."""

    label: str
    mount: str
    fs: str = "ext4"
    # Whole-disk path. Meaningful when fs formats the disk; the partition is
    # then derived from it.
    device: str = ""
    # Existing partition to mount as-is. Set instead of `device` when fs is
    # "keep", which is the mode that does not touch the data already there.
    partition: str = ""

    def __post_init__(self) -> None:
        if self.fs not in FILESYSTEMS:
            raise ConfigError(
                f"secondary disk {self.label!r}: fs = {self.fs!r} is not one of "
                f"{', '.join(FILESYSTEMS)}"
            )
        if self.fs == "keep" and not self.partition:
            raise ConfigError(
                f'secondary disk {self.label!r}: fs = "keep" mounts an existing '
                'partition, so it needs partition = "/dev/sdX1"'
            )
        if self.fs != "keep" and not self.device:
            raise ConfigError(
                f"secondary disk {self.label!r}: fs = {self.fs!r} formats a whole "
                'disk, so it needs device = "/dev/sdX"'
            )
        if not self.mount.startswith("/"):
            raise ConfigError(
                f"secondary disk {self.label!r}: mount = {self.mount!r} must be an "
                'absolute path, e.g. "/data"'
            )


@dataclass(frozen=True)
class Config:
    """Everything the installer needs, and nothing it discovers as it goes.

    Passwords are absent on purpose. They reach the machine through
    `Step.stdin`, never through a file that gets logged, echoed by --dry-run or
    committed next to a QEMU fixture.
    """

    disk: str
    efi: bool
    hostname: str = "archbox"
    username: str = "user"
    timezone: str = "Europe/Zurich"
    locale: str = "en_US.UTF-8"
    keymap: str = "us"
    # Human-readable, as the prompt takes it: "8G", "8", or "0" for no swap
    # partition at all. Parsed by the planner, which is where a bad value has
    # to fail -- before anything is wiped.
    swap: str = "8G"
    root_label: str = "arch"
    secondary: tuple[SecondaryDisk, ...] = ()

    def __post_init__(self) -> None:
        # A TOML file is untyped input from outside the program, so the types
        # are checked here rather than trusted from the annotations. mypy sees
        # the call sites; it does not see the file.
        for name in _field_names(Config):
            value = getattr(self, name)
            if name in ("efi", "secondary"):
                continue
            if not isinstance(value, str):
                raise ConfigError(
                    f"{name} = {value!r}: expected a string; quote it, as in "
                    f'{name} = "{value}"'
                )
        if not isinstance(self.efi, bool):
            raise ConfigError(
                f"efi = {self.efi!r}: expected the unquoted TOML boolean true or false"
            )
        if not self.disk.startswith("/dev/"):
            raise ConfigError(
                f'disk = "{self.disk}": expected a device path, as in "/dev/nvme0n1"'
            )


def _field_names(cls: type) -> tuple[str, ...]:
    return tuple(f.name for f in fields(cls))


def _reject_unknown(table: dict[str, Any], cls: type, where: str) -> None:
    unknown = sorted(set(table) - set(_field_names(cls)))
    if unknown:
        raise ConfigError(
            f"{where}: unknown key{'s' if len(unknown) > 1 else ''} "
            f"{', '.join(repr(k) for k in unknown)}; valid keys are "
            f"{', '.join(_field_names(cls))}"
        )


def loads(text: str, *, where: str = "<string>") -> Config:
    """Build a `Config` from TOML source."""
    try:
        table = tomllib.loads(text)
    except tomllib.TOMLDecodeError as exc:
        raise ConfigError(f"{where}: not valid TOML: {exc}") from exc

    secondary_tables = table.pop("secondary", [])
    if not isinstance(secondary_tables, list):
        raise ConfigError(
            f"{where}: `secondary` must be a list of tables, written as repeated "
            "[[secondary]] sections"
        )
    _reject_unknown(table, Config, where)

    secondary: list[SecondaryDisk] = []
    for index, entry in enumerate(secondary_tables, start=1):
        if not isinstance(entry, dict):
            raise ConfigError(f"{where}: [[secondary]] #{index} is not a table")
        _reject_unknown(entry, SecondaryDisk, f"{where}: [[secondary]] #{index}")
        try:
            secondary.append(SecondaryDisk(**entry))
        except TypeError as exc:
            raise ConfigError(
                f"{where}: [[secondary]] #{index} is missing a required key; it "
                "needs at least label and mount"
            ) from exc

    try:
        return Config(**table, secondary=tuple(secondary))
    except TypeError as exc:
        raise ConfigError(
            f"{where}: {exc}; a config file needs at least "
            'disk = "/dev/nvme0n1" and efi = true'
        ) from exc


def load(path: Path) -> Config:
    """Build a `Config` from a TOML file."""
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise ConfigError(f"cannot read {path}: {exc.strerror}") from exc
    return loads(text, where=str(path))
