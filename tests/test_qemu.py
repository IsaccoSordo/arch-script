"""A real install, in a virtual machine.

This is the suite the whole port was arranged to make possible, and the one
that would close the gap `tests/README.md` has always named: no other test
partitions a disk, runs `pacstrap`, or boots the result. A parity trace proves
which commands were issued; only this proves what they did.

    pytest -m qemu                          the whole thing
    ARCH_ISO=/path/to.iso pytest -m qemu    reuse an ISO you already have

**Not yet green.** It is wired and excluded from the default run, and it has
not been run to completion -- doing that needs a 1.2 GB download and the better
part of an hour. Until someone runs it and it passes, the coverage gap at the
bottom of tests/README.md is still open, and `install-arch.sh` is still the
implementation with a real install behind it.

How the ISO is driven: archiso's `automated_script` runtime hook takes a
`script=` kernel parameter and runs what it points at, which is the supported
way to install unattended. Reaching that parameter means booting the ISO's
kernel directly rather than its bootloader, so the kernel and initramfs are
extracted from the ISO first.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import urllib.request
from pathlib import Path

import pytest

pytestmark = pytest.mark.qemu

MIRROR = "https://geo.mirror.pkgbuild.com/iso/latest"
DISK_SIZE = "16G"
# pacstrap wants room, and the ISO runs from a copy-on-write overlay in RAM.
MEMORY = "4G"

# The answers a real install would be given. No passwords: an unattended run
# leaves the two chpasswd steps with empty input, which is exactly what the
# `--config` path does everywhere else.
UNATTENDED = """\
disk = "/dev/vda"
efi = false
hostname = "qemu-arch"
username = "tester"
swap = "0"
root_label = "arch"
"""

# Runs inside the booted ISO, as root, before anything else. The payload drive
# carries the installer; mounting it by label avoids guessing at device names,
# which the virtio ordering does not guarantee.
AUTOMATION = """\
#!/usr/bin/env bash
set -uo pipefail
exec > /dev/ttyS0 2>&1

mkdir -p /payload
mount -L PAYLOAD /payload || mount /dev/vdb /payload

export PYTHONPATH=/payload
python3 -m arch_installer --config /payload/install.toml
echo "installer exited $?"
"""


def have(*binaries: str) -> bool:
    return all(shutil.which(binary) for binary in binaries)


requires_qemu = pytest.mark.skipif(
    not have("qemu-system-x86_64", "qemu-img", "bsdtar"),
    reason="needs qemu-system-x86_64, qemu-img and bsdtar",
)


def arch_iso(cache: Path) -> Path:
    """The ISO to boot. Taken from $ARCH_ISO, or downloaded once and kept."""
    supplied = os.environ.get("ARCH_ISO")
    if supplied:
        return Path(supplied)

    cache.mkdir(parents=True, exist_ok=True)
    target = cache / "archlinux-x86_64.iso"
    if target.is_file():
        return target
    with urllib.request.urlopen(  # noqa: S310
        f"{MIRROR}/archlinux-x86_64.iso", timeout=120
    ) as response:
        target.write_bytes(response.read())
    return target


def extract_boot_files(iso: Path, into: Path) -> tuple[Path, Path]:
    """Pull the kernel and initramfs out of the ISO.

    Booting them directly is what makes `script=` reachable: the ISO's own
    bootloader has no way to take an extra kernel parameter from outside.
    """
    into.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        ["bsdtar", "-x", "-f", str(iso), "-C", str(into), "arch/boot/x86_64"],
        capture_output=True,
        check=True,
    )
    boot = into / "arch" / "boot" / "x86_64"
    return boot / "vmlinuz-linux", boot / "initramfs-linux.img"


def qemu(*args: str, timeout: int) -> subprocess.CompletedProcess[str]:
    accel = ["-enable-kvm"] if Path("/dev/kvm").exists() else []
    return subprocess.run(
        ["qemu-system-x86_64", *accel, "-m", MEMORY, "-smp", "2", "-nographic", *args],
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )


@requires_qemu
def test_a_real_install_produces_a_disk_that_boots(tmp_path: Path) -> None:
    """The end of the coverage gap.

    Everything else in this repo checks what the installer *would* do. This
    runs it, on a real kernel, against a real block device, and then boots what
    it produced. If the ESP is formatted wrong, if GRUB lands in the wrong
    place, if fstab names a partition that is not there, this is what says so.
    """
    iso = arch_iso(Path(os.environ.get("ARCH_ISO_CACHE", str(tmp_path / "iso"))))
    kernel, initramfs = extract_boot_files(iso, tmp_path / "boot")

    disk = tmp_path / "disk.qcow2"
    subprocess.run(
        ["qemu-img", "create", "-f", "qcow2", str(disk), DISK_SIZE],
        capture_output=True,
        check=True,
    )

    # The installer and its answers reach the VM as a second drive: the ISO has
    # no way to fetch anything from the machine running this.
    payload = tmp_path / "payload"
    shutil.copytree(
        Path(__file__).resolve().parents[1] / "src" / "arch_installer",
        payload / "arch_installer",
    )
    (payload / "install.toml").write_text(UNATTENDED, encoding="utf-8")
    automation = payload / "automated.sh"
    automation.write_text(AUTOMATION, encoding="utf-8")
    automation.chmod(0o755)

    install = qemu(
        "-kernel",
        str(kernel),
        "-initrd",
        str(initramfs),
        "-append",
        "archisobasedir=arch archisodevice=/dev/sr0 console=ttyS0 "
        "script=/dev/disk/by-label/PAYLOAD/automated.sh",
        "-cdrom",
        str(iso),
        "-drive",
        f"file={disk},format=qcow2,if=virtio",
        "-drive",
        f"file=fat:rw:{payload},format=raw,if=virtio,label=PAYLOAD",
        timeout=3600,
    )
    assert "Installation Complete" in install.stdout, install.stdout[-4000:]

    # Boot the disk this time, with no ISO attached. Nothing but a bootloader
    # in the right place, on a filesystem the firmware can read, gets this far.
    booted = qemu(
        "-drive",
        f"file={disk},format=qcow2,if=virtio",
        "-boot",
        "c",
        timeout=900,
    )
    assert "qemu-arch login:" in booted.stdout, booted.stdout[-4000:]
