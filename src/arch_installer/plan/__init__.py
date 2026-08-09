"""Turning a `Config` into a list of `Step`s, and nothing else.

Every function here is pure: no subprocess, no filesystem, no clock, no
prompting. That is what lets the destructive path be asserted command by
command in a test with no disk attached, and what makes `--dry-run` total
rather than best-effort.

The corollary is the constraint that shapes the whole package: no step may
depend on the observed result of an earlier one. Anything the machine has to
be asked -- the filesystem already on a partition, what is mounted from a disk,
which GPUs are on the bus -- is read while the `Config` is built, and arrives
here as data.

The one exception is the post-install layer, which cannot know which Hyprland
landed until HyDE's installer has run. See `plan/post.py`: it is a sequence of
stages with an `Observed` between them, and each stage is still pure.
"""

from __future__ import annotations

from arch_installer.config import Config
from arch_installer.steps import Step

from .base import plan_base
from .chroot import plan_chroot, plan_fstab
from .deliver import package_source, plan_delivery
from .disk import (
    PlanError,
    part_suffix,
    plan_partitions,
    plan_secondary_disks,
    plan_secondary_ownership,
    swap_mib,
)

__all__ = [
    "PlanError",
    "package_source",
    "part_suffix",
    "plan",
    "plan_base",
    "plan_chroot",
    "plan_delivery",
    "plan_fstab",
    "plan_partitions",
    "plan_secondary_disks",
    "plan_secondary_ownership",
    "swap_mib",
]


def plan(
    config: Config,
    root_password: str = "",
    user_password: str = "",
    source: str | None = None,
) -> list[Step]:
    """The ordered plan for one install, as far as it has been ported.

    The order is `main()`'s, and every part of it is load-bearing: the primary
    disk is partitioned and mounted at /mnt before secondary disks are mounted
    beneath it; fstab is generated after everything is mounted, because
    `genfstab` reads what is mounted; and ownership of the secondary disks is
    set last, because `chown` runs inside a system that has to exist first.

    The passwords are arguments rather than `Config` fields on purpose. A
    Config is printed by --dry-run, written to a file for --unattended and
    committed next to a QEMU fixture; these go straight into `Step.stdin`,
    which nothing prints.
    """
    return [
        *plan_partitions(config),
        *plan_secondary_disks(config),
        *plan_base(config),
        *plan_fstab(config),
        *plan_chroot(config, root_password, user_password),
        *plan_secondary_ownership(config),
        *plan_delivery(config, source if source is not None else package_source()),
    ]
