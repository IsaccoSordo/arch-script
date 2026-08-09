"""Config: the frozen input, and the TOML that builds one.

A config file is the unattended path and, later, the QEMU path. Everything it
rejects it has to reject with the fix in the message, because the person
reading it is on a live ISO with no browser.
"""

from __future__ import annotations

import dataclasses
from pathlib import Path

import pytest

from arch_installer.config import Config, ConfigError, SecondaryDisk, load, loads

MINIMAL = 'disk = "/dev/nvme0n1"\nefi = true\n'


def test_defaults_match_the_bash() -> None:
    """install-arch.sh:74-95. Drift here changes what an install produces."""
    config = loads(MINIMAL)
    assert config.hostname == "archbox"
    assert config.username == "user"
    assert config.timezone == "Europe/Zurich"
    assert config.locale == "en_US.UTF-8"
    assert config.keymap == "us"
    assert config.swap == "8G"
    assert config.root_label == "arch"
    assert config.secondary == ()


def test_config_is_frozen() -> None:
    """Immutable by construction: a plan built twice from one Config matches."""
    config = loads(MINIMAL)
    with pytest.raises(dataclasses.FrozenInstanceError):
        config.disk = "/dev/sda"  # type: ignore[misc]


def test_a_file_round_trips(tmp_path: Path) -> None:
    path = tmp_path / "install.toml"
    path.write_text(MINIMAL + 'hostname = "workshop"\nswap = "0"\n', encoding="utf-8")
    config = load(path)
    assert config.hostname == "workshop"
    assert config.swap == "0"


def test_secondary_disks_are_read_as_tables() -> None:
    config = loads(
        MINIMAL
        + """
[[secondary]]
device = "/dev/sdb"
label = "data"
mount = "/data"
fs = "btrfs"

[[secondary]]
partition = "/dev/sdc1"
label = "archive"
mount = "/archive"
fs = "keep"
"""
    )
    assert [d.label for d in config.secondary] == ["data", "archive"]
    assert config.secondary[0].fs == "btrfs"
    assert config.secondary[1].partition == "/dev/sdc1"


def test_an_unknown_key_names_the_valid_ones() -> None:
    with pytest.raises(ConfigError) as caught:
        loads(MINIMAL + 'hostnam = "typo"\n')
    message = str(caught.value)
    assert "hostnam" in message
    assert "hostname" in message


def test_a_missing_disk_says_what_a_config_needs() -> None:
    with pytest.raises(ConfigError, match="/dev/nvme0n1"):
        loads("efi = true\n")


def test_efi_must_be_a_boolean() -> None:
    """A quoted `efi = "true"` is the natural typo.

    Anything that only checks truthiness reads it the same as `efi = "false"`,
    and the difference is a GPT table versus an MBR one.
    """
    with pytest.raises(ConfigError, match="unquoted"):
        loads('disk = "/dev/sda"\nefi = "true"\n')


def test_a_disk_must_look_like_a_device() -> None:
    with pytest.raises(ConfigError, match="/dev/nvme0n1"):
        loads('disk = "nvme0n1"\nefi = true\n')


def test_broken_toml_says_so() -> None:
    with pytest.raises(ConfigError, match="not valid TOML"):
        loads("disk = /dev/sda\n")


def test_keep_needs_a_partition() -> None:
    """Mounting what is already there needs the partition, not the disk."""
    with pytest.raises(ConfigError, match="partition"):
        SecondaryDisk(label="data", mount="/data", fs="keep", device="/dev/sdb")


def test_formatting_needs_a_disk() -> None:
    with pytest.raises(ConfigError, match="device"):
        SecondaryDisk(label="data", mount="/data", fs="ext4")


def test_an_unknown_filesystem_is_refused() -> None:
    with pytest.raises(ConfigError, match="ext4, btrfs, keep"):
        SecondaryDisk(label="data", mount="/data", fs="xfs", device="/dev/sdb")


def test_a_relative_mount_point_is_refused() -> None:
    with pytest.raises(ConfigError, match="absolute"):
        SecondaryDisk(label="data", mount="data", fs="ext4", device="/dev/sdb")


def test_no_password_field_exists() -> None:
    """Secrets reach the machine through Step.stdin, never through Config.

    A Config is printed by --dry-run, written to a file for --unattended and
    committed next to a QEMU fixture. A password field would leak through all
    three.
    """
    names = {field.name for field in dataclasses.fields(Config)}
    assert not {name for name in names if "pass" in name or "secret" in name}
