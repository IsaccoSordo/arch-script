"""Partitioning, filesystems and secondary disks.

This is the destructive half of the installer. Every argv here is asserted
literally by tests/test_invariants.py, so an argument reordered for readability
is a test failure rather than a style choice -- which is the point: a
transposed `parted` argument is a partition table nobody wanted.
"""

from __future__ import annotations

from arch_installer.config import Config, SecondaryDisk
from arch_installer.steps import Step

# The boot partition ends at 513MiB, leaving 1MiB of alignment slack in front
# of it. Root -- or swap, when there is swap -- starts here.
BOOT_END_MIB = 513

# Relabelling an existing filesystem: one command per type, because none of
# them agree on a flag. A type not listed here is left with the label it has;
# the alternative is guessing at a filesystem carrying someone's data.
RELABEL = {
    "ext2": ["e2label", "{part}", "{label}"],
    "ext3": ["e2label", "{part}", "{label}"],
    "ext4": ["e2label", "{part}", "{label}"],
    "btrfs": ["btrfs", "filesystem", "label", "{part}", "{label}"],
    # FAT labels are uppercase-only; fatlabel takes the string as given and
    # writes something the kernel then reports differently.
    "vfat": ["fatlabel", "{part}", "{LABEL}"],
    "ntfs": ["ntfslabel", "{part}", "{label}"],
    "xfs": ["xfs_admin", "-L", "{label}", "{part}"],
}


class PlanError(ValueError):
    """A `Config` that cannot be turned into a plan.

    Raised while planning, which is before anything has run. That timing is the
    point: a bad swap size has to abort while the disk is still intact.
    """


def part_suffix(disk: str) -> str:
    """The partition suffix for a disk.

    /dev/nvme0n1 partitions are nvme0n1p1; /dev/sda partitions are sda1.
    """
    return "p" if "nvme" in disk else ""


def swap_mib(value: str) -> int:
    """Swap size in MiB, from the human-readable form the prompt takes.

    "0" yields 0, which is what suppresses the swap partition entirely rather
    than creating a zero-length one. A bare number is read as GiB, matching the
    "8G" default. Anything unparseable raises, so a typo fails before the disk
    is touched instead of producing a nonsense partition table.
    """
    if value in ("", "0", "0G"):
        return 0

    def reject() -> PlanError:
        return PlanError(
            f"Invalid swap size {value!r}: use an integer with a G suffix, "
            "e.g. 8G, or 0 to skip swap"
        )

    # An explicit ASCII check, not str.isdigit(): that accepts digits from
    # other scripts, and int() then parses them into a partition table.
    if any(char not in "0123456789G" for char in value):
        raise reject()
    if value.count("G") > 1:
        raise reject()

    digits = value.removesuffix("G")
    if not digits:
        # A bare "G". The bash reads it as zero and so does this, rather than
        # as an error, because the two have to agree.
        return 0
    try:
        return int(digits) * 1024
    except ValueError as exc:
        raise reject() from exc


def plan_partitions(config: Config) -> list[Step]:
    """Wipe the target disk, lay out partitions, format and mount them."""
    disk = config.disk
    sep = part_suffix(disk)
    # Parsed before the first destructive step is even built, so a bad value
    # aborts with the disk intact.
    swap = swap_mib(config.swap)
    root_start = BOOT_END_MIB + swap

    boot_part = f"{disk}{sep}1"
    swap_part = f"{disk}{sep}2" if swap else ""
    root_part = f"{disk}{sep}{3 if swap else 2}"

    if config.efi:
        label: list[str] = ["mklabel", "gpt"]
        boot_layout = [
            "mkpart",
            "ESP",
            "fat32",
            "1MiB",
            "513MiB",
            "set",
            "1",
            "esp",
            "on",
        ]
    else:
        label = ["mklabel", "msdos"]
        boot_layout = [
            "mkpart",
            "primary",
            "ext4",
            "1MiB",
            "513MiB",
            "set",
            "1",
            "boot",
            "on",
        ]

    if swap:
        rest = [
            "mkpart",
            "primary",
            "linux-swap",
            "513MiB",
            f"{root_start}MiB",
            "mkpart",
            "primary",
            "ext4",
            f"{root_start}MiB",
            "100%",
        ]
    else:
        rest = ["mkpart", "primary", "ext4", "513MiB", "100%"]

    steps = [
        Step(
            argv=["wipefs", "-af", disk],
            why=f"Erase every existing filesystem signature on {disk}",
            destructive=True,
        ),
        Step(
            argv=["parted", "-s", disk, *label, *boot_layout, *rest],
            why=(
                f"Create a {'GPT' if config.efi else 'MBR'} table on {disk} with "
                f"{3 if swap else 2} partitions"
            ),
            destructive=True,
        ),
        # NVMe devices occasionally need a moment before the kernel shows the
        # partitions the table just described.
        Step(argv=["sleep", "1"], why="Let the device settle"),
        Step(argv=["partprobe", disk], why=f"Re-read the partition table on {disk}"),
        Step(argv=["sleep", "1"], why="Let the new partition nodes appear"),
    ]

    # An if/else rather than a `cond && mkfs.fat ... || mkfs.ext4 ...` chain:
    # in that form a *failing* mkfs.fat also runs the right-hand side, putting
    # ext4 on the ESP. Firmware cannot read it and the machine never boots.
    if config.efi:
        steps.append(
            Step(
                argv=["mkfs.fat", "-F32", "-n", "BOOT", boot_part],
                why=f"Format the EFI system partition {boot_part} as FAT32",
                destructive=True,
            )
        )
    else:
        steps.append(
            Step(
                argv=["mkfs.ext4", "-F", "-L", "boot", boot_part],
                why=f"Format the boot partition {boot_part} as ext4",
                destructive=True,
            )
        )

    # Keyed off the partition existing, not off re-reading the size: one source
    # of truth for whether there is swap at all.
    if swap_part:
        steps += [
            Step(
                argv=["mkswap", "-L", "swap", swap_part],
                why=f"Format {swap_part} as swap",
                destructive=True,
            ),
            Step(argv=["swapon", swap_part], why=f"Bring {swap_part} online"),
        ]

    boot_mount = "/mnt/boot/efi" if config.efi else "/mnt/boot"
    steps += [
        Step(
            argv=["mkfs.ext4", "-F", "-L", config.root_label, root_part],
            why=f"Format the root partition {root_part} as ext4",
            destructive=True,
        ),
        Step(argv=["mount", root_part, "/mnt"], why="Mount the new root at /mnt"),
        Step(argv=["mkdir", "-p", boot_mount], why=f"Create {boot_mount}"),
        Step(argv=["mount", boot_part, boot_mount], why=f"Mount {boot_part} there"),
    ]
    return steps


def plan_secondary_disks(config: Config) -> list[Step]:
    """Format or adopt each extra disk, and mount it under /mnt.

    Mounting under /mnt is what puts these in `genfstab`'s output later, which
    is how they end up in the installed system's fstab.
    """
    steps: list[Step] = []
    for secondary in config.secondary:
        steps += (
            _plan_keep(secondary) if secondary.fs == "keep" else _plan_format(secondary)
        )
    return steps


def _plan_keep(secondary: SecondaryDisk) -> list[Step]:
    """Adopt an existing partition: relabel it, mount it, touch nothing else."""
    part = secondary.partition
    steps: list[Step] = []
    # Relabelling a mounted filesystem fails on most types, so it comes off
    # first. Anything still mounted here was mounted by the live environment,
    # not by this installer.
    steps += [
        Step(argv=["umount", device], why=f"Unmount {device} before relabelling it")
        for device in secondary.mounted
    ]

    template = RELABEL.get(secondary.existing_fs)
    if template is not None:
        steps.append(
            Step(
                argv=[
                    piece.format(
                        part=part, label=secondary.label, LABEL=secondary.label.upper()
                    )
                    for piece in template
                ],
                why=f"Label {part} as {secondary.label!r}",
            )
        )

    target = f"/mnt{secondary.mount}"
    steps += [
        Step(argv=["mkdir", "-p", target], why=f"Create {target}"),
        Step(
            argv=["mount", part, target],
            why=f"Mount {part} at {target}, which becomes {secondary.mount} after "
            "the reboot",
        ),
    ]
    return steps


def _plan_format(secondary: SecondaryDisk) -> list[Step]:
    """Wipe an extra disk and give it one partition spanning the whole thing."""
    device = secondary.device
    part = f"{device}{part_suffix(device)}1"
    mkfs = (
        ["mkfs.btrfs", "-f", "-L", secondary.label, part]
        if secondary.fs == "btrfs"
        else ["mkfs.ext4", "-F", "-L", secondary.label, part]
    )
    target = f"/mnt{secondary.mount}"
    return [
        # Wiping a disk with a mounted filesystem on it leaves the kernel
        # holding a partition table that no longer exists.
        *[
            Step(
                argv=["umount", mounted],
                why=f"Unmount {mounted} before wiping {device}",
            )
            for mounted in secondary.mounted
        ],
        Step(
            argv=["wipefs", "-af", device],
            why=f"Erase every existing filesystem signature on {device}",
            destructive=True,
        ),
        Step(
            argv=[
                "parted",
                "-s",
                device,
                "mklabel",
                "gpt",
                "mkpart",
                "primary",
                "1MiB",
                "100%",
            ],
            why=f"Give {device} one partition spanning the whole disk",
            destructive=True,
        ),
        Step(argv=["sleep", "1"], why="Let the device settle"),
        Step(
            argv=["partprobe", device], why=f"Re-read the partition table on {device}"
        ),
        Step(argv=["sleep", "1"], why="Let the new partition node appear"),
        Step(
            argv=mkfs,
            why=f"Format {part} as {secondary.fs}, labelled {secondary.label!r}",
            destructive=True,
        ),
        Step(argv=["mkdir", "-p", target], why=f"Create {target}"),
        Step(
            argv=["mount", part, target],
            why=f"Mount {part} at {target}, which becomes {secondary.mount} after "
            "the reboot",
        ),
    ]


def plan_secondary_ownership(config: Config) -> list[Step]:
    """Hand each secondary mount to the user the installer created.

    A formatted disk is empty, so recursion is free and gives the user the
    whole thing. An adopted one carries existing per-file ownership from
    whatever wrote it, so only the mount point itself changes hands.
    """
    steps: list[Step] = []
    owner = f"{config.username}:{config.username}"
    for secondary in config.secondary:
        recursive = [] if secondary.fs == "keep" else ["-R"]
        steps.append(
            Step(
                argv=[
                    "arch-chroot",
                    "/mnt",
                    "chown",
                    *recursive,
                    owner,
                    secondary.mount,
                ],
                why=(
                    f"Give {config.username} ownership of {secondary.mount}"
                    + ("" if recursive else ", top level only")
                ),
            )
        )
    return steps
