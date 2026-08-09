"""The properties that make this installer safe to run.

`tests/suites/40-invariants.sh` asserts these against the bash by grepping its
source. The same properties are asserted here against the plan, which is a
stronger position to assert them from: a grep checks that a line exists, this
checks what the installer would actually do.

They are listed in [tests/README.md](README.md#40-invariants) with what each
one protects against. Nothing here is a style rule -- every assertion below
corresponds to a way a real install could hurt someone.
"""

from __future__ import annotations

import pytest

from arch_installer.config import Config, ConfigError, SecondaryDisk
from arch_installer.plan import (
    PlanError,
    plan,
    plan_base,
    plan_partitions,
    plan_secondary_disks,
)
from arch_installer.steps import Step

LAYOUTS = [
    Config(disk="/dev/nvme9n9", efi=True, swap="8G"),
    Config(disk="/dev/nvme9n9", efi=True, swap="0"),
    Config(disk="/dev/sdz", efi=False, swap="8G"),
    Config(disk="/dev/sdz", efi=False, swap="0"),
]

DESTRUCTIVE_COMMANDS = {
    "wipefs",
    "parted",
    "mkfs.ext4",
    "mkfs.fat",
    "mkfs.btrfs",
    "mkswap",
    "pacstrap",
}


# ── Planning happens before anything runs ───────────────────────────────────


@pytest.mark.parametrize("swap", ["8GB", "abc", "8 G", "-4G", "4.5G", "8G8G"])
def test_a_bad_swap_size_fails_before_a_single_step_exists(swap: str) -> None:
    """The invariant the whole architecture is arranged around.

    In the bash this was a line-order property -- `swap_mib` had to be called
    above `wipefs`. Here it is structural: planning raises, so there is no list
    to execute and nothing has been touched.
    """
    with pytest.raises(PlanError, match="8G"):
        plan_partitions(Config(disk="/dev/nvme9n9", efi=True, swap=swap))


def test_the_error_names_the_way_out() -> None:
    """Read on a live ISO, by someone with no browser open."""
    with pytest.raises(PlanError) as caught:
        plan_partitions(Config(disk="/dev/nvme9n9", efi=True, swap="4.5G"))
    message = str(caught.value)
    assert "4.5G" in message
    assert "8G" in message
    assert "0 to skip swap" in message


@pytest.mark.parametrize("config", LAYOUTS, ids=lambda c: f"efi={c.efi},swap={c.swap}")
def test_planning_is_repeatable(config: Config) -> None:
    """Same Config, same plan: no clock, no disk, no ambient state.

    If this ever fails, something in planning has started reading the machine,
    and `--dry-run` has stopped predicting what a run would do.
    """
    assert [s.argv for s in plan(config)] == [s.argv for s in plan(config)]


# ── Destructive steps ───────────────────────────────────────────────────────


@pytest.mark.parametrize("config", LAYOUTS, ids=lambda c: f"efi={c.efi},swap={c.swap}")
def test_nothing_destructive_happens_before_the_wipe(config: Config) -> None:
    """The first destructive step is the one the user is warned about."""
    steps = plan(config)
    assert steps[0].argv[0] == "wipefs"
    assert steps[0].destructive


@pytest.mark.parametrize("config", LAYOUTS, ids=lambda c: f"efi={c.efi},swap={c.swap}")
def test_every_destructive_step_says_so(config: Config) -> None:
    """`destructive` drives what --dry-run flags, so an unmarked wipe is a lie."""
    unmarked = [
        s.trace()
        for s in plan(config)
        if s.command in DESTRUCTIVE_COMMANDS and not s.destructive
    ]
    assert not unmarked


@pytest.mark.parametrize("config", LAYOUTS, ids=lambda c: f"efi={c.efi},swap={c.swap}")
def test_no_step_carries_an_empty_argument(config: Config) -> None:
    """An empty argument is an unset variable that reached the command line.

    This is the Python shape of "no `rm -rf` on a bare variable": in bash the
    damage came from `$VAR` expanding to nothing and the command applying to
    something else. Here it would be a plan built from a half-filled Config.
    """
    for step in plan(config):
        assert all(step.argv), step.trace()


# ── Disk layout ─────────────────────────────────────────────────────────────


@pytest.mark.parametrize("config", LAYOUTS, ids=lambda c: f"efi={c.efi},swap={c.swap}")
def test_each_partition_is_formatted_exactly_once(config: Config) -> None:
    """The other half of "no `A && mkfs.X || mkfs.Y`".

    That chain reads as if/else but runs mkfs.Y when mkfs.X *fails*, which on
    the ESP means ext4 where FAT32 belongs and a machine that never boots. A
    plan cannot express it -- but it can still name one partition twice.
    """
    formatted = [
        s.argv[-1] for s in plan(config) if s.command.startswith(("mkfs.", "mkswap"))
    ]
    assert len(formatted) == len(set(formatted))


def test_the_esp_is_fat32_and_root_is_ext4() -> None:
    """Firmware reads FAT32 and nothing else."""
    steps = plan_partitions(Config(disk="/dev/nvme9n9", efi=True, swap="8G"))
    assert "mkfs.fat -F32 -n BOOT /dev/nvme9n9p1" in [s.trace() for s in steps]
    assert "mkfs.ext4 -F -L arch /dev/nvme9n9p3" in [s.trace() for s in steps]


def test_bios_boots_from_ext4() -> None:
    """No ESP on an MBR layout; the boot partition is a plain ext4 one."""
    traces = [s.trace() for s in plan_partitions(Config(disk="/dev/sdz", efi=False))]
    assert "mkfs.ext4 -F -L boot /dev/sdz1" in traces
    assert not any(t.startswith("mkfs.fat") for t in traces)


@pytest.mark.parametrize("efi", [True, False])
def test_zero_swap_drops_the_partition_rather_than_shrinking_it(efi: bool) -> None:
    """A zero-length swap partition is what parted chokes on.

    Both firmware paths need the no-swap variant, and root moves up to
    partition 2 when there is no swap between it and boot.
    """
    disk = "/dev/nvme9n9" if efi else "/dev/sdz"
    sep = "p" if efi else ""
    traces = [s.trace() for s in plan_partitions(Config(disk=disk, efi=efi, swap="0"))]
    assert not any(t.startswith(("mkswap", "swapon")) for t in traces)
    assert f"mkfs.ext4 -F -L arch {disk}{sep}2" in traces


@pytest.mark.parametrize("config", LAYOUTS, ids=lambda c: f"efi={c.efi},swap={c.swap}")
def test_swap_is_formatted_only_when_the_partition_exists(config: Config) -> None:
    """`mkswap` keys off the partition, never off re-reading the size."""
    traces = [s.trace() for s in plan_partitions(config)]
    has_mkswap = any(t.startswith("mkswap") for t in traces)
    has_swapon = any(t.startswith("swapon") for t in traces)
    assert has_mkswap == has_swapon == (config.swap not in ("0", ""))


@pytest.mark.parametrize("config", LAYOUTS, ids=lambda c: f"efi={c.efi},swap={c.swap}")
def test_root_is_mounted_before_anything_is_mounted_inside_it(
    config: Config,
) -> None:
    """Mounting boot first would put it under a directory root then hides."""
    mounts = [s.argv[-1] for s in plan(config) if s.command == "mount"]
    assert mounts[0] == "/mnt"
    assert all(later.startswith("/mnt/") for later in mounts[1:])


# ── Secondary disks ─────────────────────────────────────────────────────────


def test_secondary_disks_are_mounted_under_the_new_root() -> None:
    """`genfstab` reads /mnt. A secondary mounted elsewhere never reaches fstab."""
    config = Config(
        disk="/dev/nvme9n9",
        efi=True,
        secondary=(
            SecondaryDisk(label="data", mount="/data", fs="ext4", device="/dev/sdy"),
        ),
    )
    mounts = [s.argv[-1] for s in plan_secondary_disks(config) if s.command == "mount"]
    assert mounts == ["/mnt/data"]


@pytest.mark.parametrize(
    "mount", ["/etc", "/usr/local", "/", "/home/isacco", "/data/../etc", "/data/"]
)
def test_a_secondary_disk_cannot_claim_a_system_path(mount: str) -> None:
    """Each secondary mount point is later chowned to the created user.

    Pointing one at /etc or /usr would hand the system to a normal account, so
    the refusal happens while the Config is built -- long before a chown.
    """
    with pytest.raises(ConfigError, match="system path"):
        SecondaryDisk(label="data", mount=mount, fs="ext4", device="/dev/sdy")


def test_an_adopted_disk_is_never_wiped() -> None:
    """ "keep" means the data survives. Nothing in that path may be destructive."""
    config = Config(
        disk="/dev/nvme9n9",
        efi=True,
        secondary=(
            SecondaryDisk(
                label="archive",
                mount="/archive",
                fs="keep",
                partition="/dev/sdx1",
                existing_fs="ext4",
            ),
        ),
    )
    steps = plan_secondary_disks(config)
    assert not any(s.destructive for s in steps)
    assert not any(s.command in DESTRUCTIVE_COMMANDS for s in steps)


# ── Base install ────────────────────────────────────────────────────────────


def test_the_headers_ship_with_the_kernel() -> None:
    """nvidia-dkms builds a module at install time.

    Without linux-headers already on the disk that build fails inside the
    chroot, on a machine that then has no GPU driver at all.
    """
    pacstrap = next(s for s in plan_base(LAYOUTS[0]) if s.command == "pacstrap")
    assert "linux-headers" in pacstrap.argv
    assert "linux" in pacstrap.argv


# ── Secrets ─────────────────────────────────────────────────────────────────


def test_a_plan_never_carries_a_secret_in_argv() -> None:
    """/proc/<pid>/cmdline is world-readable, and --dry-run prints argv in full.

    Nothing in Phase 1 handles a password yet. The assertion is here so that
    the first step that does has something to fail.
    """
    steps: list[Step] = plan(LAYOUTS[0])
    assert not any(s.stdin for s in steps)
    joined = " ".join(s.trace() for s in steps)
    for secret_ish in ("passwd", "chpasswd", "--password"):
        assert secret_ish not in joined
