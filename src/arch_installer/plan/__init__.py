"""Turning a `Config` into a list of `Step`s, and nothing else.

Every function here is pure: no subprocess, no filesystem, no clock, no
prompting. That is what lets the destructive path be asserted command by
command in a test with no disk attached, and what makes `--dry-run` total
rather than best-effort.

The corollary is the constraint that shapes the whole package: no step may
depend on the observed result of an earlier one. Where the bash inspected the
machine mid-run -- the filesystem already on a partition, what is mounted from
a disk -- that reading moves into building the `Config`, and the answer arrives
here as data.

Coverage: `install-arch.sh` up to `install_base`. `configure_system` onward
still lives in the bash; see HANDOFF.md.
"""

from __future__ import annotations

from arch_installer.config import Config
from arch_installer.steps import Step

from .base import plan_base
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
    "part_suffix",
    "plan",
    "plan_base",
    "plan_partitions",
    "plan_secondary_disks",
    "plan_secondary_ownership",
    "swap_mib",
]


def plan(config: Config) -> list[Step]:
    """The ordered plan for one install, as far as it has been ported.

    The order is `main()`'s and is load-bearing: the primary disk is
    partitioned and mounted at /mnt before secondary disks are mounted beneath
    it, and both happen before pacstrap writes anything.

    `plan_secondary_ownership` is deliberately absent. It runs `chown` inside
    the installed system, so it cannot be issued until `configure_system` has
    made one -- it joins this list in Phase 2, in `main()`'s position.
    """
    return [
        *plan_partitions(config),
        *plan_secondary_disks(config),
        *plan_base(config),
    ]
