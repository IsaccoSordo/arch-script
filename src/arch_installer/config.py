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

# install-arch.sh:74-95. Named rather than written inline so the prompts can
# offer the same values they default to -- in the bash those two were the same
# variable, and keeping them one thing here is what stops them drifting.
DEFAULT_HOSTNAME = "archbox"
DEFAULT_USERNAME = "user"
DEFAULT_TIMEZONE = "Europe/Zurich"
DEFAULT_LOCALE = "en_US.UTF-8"
DEFAULT_KEYMAP = "us"
DEFAULT_SWAP = "8G"
DEFAULT_ROOT_LABEL = "arch"

FILESYSTEMS = ("ext4", "btrfs", "keep")

# GPU vendors the installer has a driver set for. More than one is normal on a
# hybrid laptop; none is normal in a virtual machine, and is what the mesa
# fallback covers.
GPU_VENDORS = ("nvidia", "amd", "intel")

# Paths a secondary disk may not be mounted at. The installer chowns each
# secondary mount point to the user it creates; pointing one at /usr or /etc
# would hand the system to a normal account. /mnt is absent on purpose -- it is
# the documented default (/mnt/<label>) and belongs to nobody during install.
SYSTEM_PATHS = (
    "/bin",
    "/boot",
    "/dev",
    "/etc",
    "/home",
    "/lib",
    "/lib64",
    "/opt",
    "/proc",
    "/root",
    "/run",
    "/sbin",
    "/srv",
    "/sys",
    "/tmp",  # noqa: S108 - listed to forbid it, not to write there
    "/usr",
    "/var",
)


class ConfigError(ValueError):
    """A configuration file that cannot be turned into a `Config`."""


@dataclass(frozen=True)
class Disk:
    """One whole disk, as the machine reports it and the picker shows it.

    Data about the machine rather than a decision about it, which is why it
    lives here: `run.py` fills these in, `prompts.py` displays them, and
    neither has to import the other to do it.
    """

    name: str
    size: str
    model: str
    transport: str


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
    # What is already on the partition, in "keep" mode. Read from the machine
    # while this Config is built, because it decides which relabel command
    # runs and planning is not allowed to look. An unrecognised or empty value
    # means the partition keeps the label it has.
    existing_fs: str = ""
    # Devices the live environment has mounted from this disk. They come off
    # before it is relabelled or wiped -- also read at Config time, for the
    # same reason.
    mounted: tuple[str, ...] = ()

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
        # The mount point is later chowned to the created user. A system path
        # here would hand /etc or /usr to a normal account, so the check is a
        # safety property rather than tidiness.
        if (
            ".." in self.mount
            or self.mount.endswith("/")
            or self.mount == "/"
            or self.mount.startswith(SYSTEM_PATHS)
        ):
            raise ConfigError(
                f"secondary disk {self.label!r}: mount = {self.mount!r} is a system "
                'path, or contains ".."; the installer chowns it to the user it '
                'creates, so use something like "/data" or "/mnt/games"'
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
    hostname: str = DEFAULT_HOSTNAME
    username: str = DEFAULT_USERNAME
    timezone: str = DEFAULT_TIMEZONE
    locale: str = DEFAULT_LOCALE
    keymap: str = DEFAULT_KEYMAP
    # Human-readable, as the top of install-arch.sh takes it: "8G", "8", or
    # "0" for no swap partition at all. Parsed by the planner, which is where a
    # bad value has to fail -- before anything is wiped.
    swap: str = DEFAULT_SWAP
    root_label: str = DEFAULT_ROOT_LABEL
    secondary: tuple[SecondaryDisk, ...] = ()
    # Read from the PCI bus while this Config is built. Empty means no
    # recognised GPU, which is a virtual machine and gets mesa.
    gpus: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        # A TOML file is untyped input from outside the program, so the types
        # are checked here rather than trusted from the annotations. mypy sees
        # the call sites; it does not see the file.
        for name in _field_names(Config):
            value = getattr(self, name)
            if name in ("efi", "secondary", "gpus"):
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
        unknown = sorted(set(self.gpus) - set(GPU_VENDORS))
        if unknown:
            raise ConfigError(
                f"gpus = {list(self.gpus)}: {', '.join(unknown)} has no driver set; "
                f"use any of {', '.join(GPU_VENDORS)}, or leave it empty for mesa"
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
    # TOML has no tuple, and a Config that can be mutated after it is built is
    # a Config that cannot be replayed.
    if "gpus" in table:
        table["gpus"] = tuple(table["gpus"])

    secondary: list[SecondaryDisk] = []
    for index, entry in enumerate(secondary_tables, start=1):
        if not isinstance(entry, dict):
            raise ConfigError(f"{where}: [[secondary]] #{index} is not a table")
        _reject_unknown(entry, SecondaryDisk, f"{where}: [[secondary]] #{index}")
        # TOML has no tuple, and `mounted` has to stay immutable like the rest
        # of the Config.
        if "mounted" in entry:
            entry = {**entry, "mounted": tuple(entry["mounted"])}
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
