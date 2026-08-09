"""The parity harness, proving itself before anything depends on it.

Phase 0 has no Python plan to compare against, so these compare bash with
bash: the same function traced twice must give the same trace, and four
different configurations must give four different ones. That is not a
tautology -- it fails if the shims are not on PATH, if the log is empty, if the
lifter pulls the wrong function, or if the trace records something the
configuration should have changed and did not.

Phase 1 keeps every test below and adds one: the same list, from `plan()`.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from parity import (
    CONFIRM_WIPE,
    FAKE_NVME,
    FAKE_SATA,
    HAVE_BASH,
    TraceFailed,
    bash_trace,
)

pytestmark = pytest.mark.skipif(not HAVE_BASH, reason="bash not available")

# The four cases Phase 1 has to match. Firmware decides the partition table
# (gpt/esp versus msdos/boot) and swap decides whether root is partition 2 or
# 3, so between them they cover every layout the installer can produce.
MATRIX: dict[str, dict[str, str]] = {
    "efi-swap": {"EFI_MODE": "true", "SWAP_SIZE": "8G", "DISK": FAKE_NVME},
    "efi-noswap": {"EFI_MODE": "true", "SWAP_SIZE": "0", "DISK": FAKE_NVME},
    "bios-swap": {"EFI_MODE": "false", "SWAP_SIZE": "8G", "DISK": FAKE_SATA},
    "bios-noswap": {"EFI_MODE": "false", "SWAP_SIZE": "0", "DISK": FAKE_SATA},
}

# What the bash issues for the default install: EFI, 8G of swap, an NVMe disk.
# Written out rather than snapshotted so a change to the destructive path has
# to be typed here too, in front of a reviewer.
EFI_SWAP_TRACE = [
    "wipefs -af /dev/nvme9n9",
    "parted -s /dev/nvme9n9 mklabel gpt mkpart ESP fat32 1MiB 513MiB set 1 esp on"
    " mkpart primary linux-swap 513MiB 8705MiB mkpart primary ext4 8705MiB 100%",
    "sleep 1",
    "partprobe /dev/nvme9n9",
    "sleep 1",
    "mkfs.fat -F32 -n BOOT /dev/nvme9n9p1",
    "mkswap -L swap /dev/nvme9n9p2",
    "swapon /dev/nvme9n9p2",
    "mkfs.ext4 -F -L arch /dev/nvme9n9p3",
    "mount /dev/nvme9n9p3 /mnt",
    "mkdir -p /mnt/boot/efi",
    "mount /dev/nvme9n9p1 /mnt/boot/efi",
]


def trace_partitioning(work: Path, case: str) -> list[str]:
    return bash_trace(["partition_disk"], work, config=MATRIX[case], stdin=CONFIRM_WIPE)


def test_the_default_layout_is_traced_command_for_command(tmp_path: Path) -> None:
    assert trace_partitioning(tmp_path, "efi-swap") == EFI_SWAP_TRACE


@pytest.mark.parametrize("case", sorted(MATRIX))
def test_bash_matches_bash(tmp_path: Path, case: str) -> None:
    """The no-op diff. Two traces of one configuration are one trace."""
    golden = trace_partitioning(tmp_path / "golden", case)
    candidate = trace_partitioning(tmp_path / "candidate", case)
    assert golden == candidate
    # An empty trace compares equal to an empty trace, so the harness has to
    # prove it intercepted something before its silence means anything.
    assert any(line.startswith("wipefs ") for line in golden)


def test_every_configuration_produces_a_different_trace(tmp_path: Path) -> None:
    """The diff has to be able to fail, or a green one says nothing."""
    traces = {
        case: "\n".join(trace_partitioning(tmp_path / case, case)) for case in MATRIX
    }
    assert len(set(traces.values())) == len(MATRIX)


def test_swap_size_reaches_the_partition_table(tmp_path: Path) -> None:
    """8G of swap puts root at 513 + 8192 MiB, and nowhere else."""
    trace = trace_partitioning(tmp_path, "efi-swap")
    parted = next(line for line in trace if line.startswith("parted "))
    assert "linux-swap 513MiB 8705MiB" in parted
    assert "ext4 8705MiB 100%" in parted


def test_no_swap_means_no_swap_partition(tmp_path: Path) -> None:
    """SWAP_SIZE=0 drops the partition rather than creating a zero-length one."""
    trace = trace_partitioning(tmp_path, "efi-noswap")
    assert not any(line.startswith(("mkswap", "swapon")) for line in trace)
    # Root moves up to partition 2, and the ESP is still partition 1.
    assert "mkfs.ext4 -F -L arch /dev/nvme9n9p2" in trace
    assert "mkfs.fat -F32 -n BOOT /dev/nvme9n9p1" in trace


def test_bios_puts_ext4_on_the_boot_partition(tmp_path: Path) -> None:
    """The mkfs if/else, from the other side: msdos boot is ext4, not FAT32."""
    trace = trace_partitioning(tmp_path, "bios-swap")
    assert "mkfs.ext4 -F -L boot /dev/sdz1" in trace
    assert not any(line.startswith("mkfs.fat") for line in trace)
    assert "mount /dev/sdz1 /mnt/boot" in trace


def test_base_install_is_traced(tmp_path: Path) -> None:
    """The other half of Phase 1: keyring, mirrors, pacstrap."""
    trace = bash_trace(["install_base"], tmp_path)
    pacstrap = next(line for line in trace if line.startswith("pacstrap "))
    # nvidia-dkms builds a module at install time, so the headers have to be
    # in the set that lands before the first boot. 40-invariants asserts this
    # against the source; here it is asserted against what actually ran.
    assert "linux-headers" in pacstrap.split()
    assert "pacman-key --init" in trace
    assert any(line.startswith("reflector ") for line in trace)


def test_a_failing_trace_is_not_silently_empty(tmp_path: Path) -> None:
    """Answering the wipe prompt with anything but `yes` aborts, loudly."""
    with pytest.raises(TraceFailed):
        bash_trace(
            ["partition_disk"], tmp_path, config=MATRIX["efi-swap"], stdin="no\n"
        )


def test_a_real_block_device_is_refused(tmp_path: Path) -> None:
    """The guard that makes running this on a laptop safe.

    Every shim would have to be missing for it to matter, and that is exactly
    when a guard has to hold.
    """
    real = next(
        (p for p in sorted(Path("/dev").glob("*")) if p.is_block_device()), None
    )
    if real is None:
        pytest.skip("no block device to point the harness at")
    with pytest.raises(TraceFailed, match="real block device"):
        bash_trace(
            ["partition_disk"],
            tmp_path,
            config={**MATRIX["efi-swap"], "DISK": str(real)},
            stdin=CONFIRM_WIPE,
        )
