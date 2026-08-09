"""A real install, in a virtual machine.

The one test that closes the gap `tests/README.md` names: no other test
partitions a disk, runs `pacstrap`, or boots the result. Asserting a plan
proves which commands would be issued; only this proves what they do.

    pytest -m qemu                          the whole thing
    ARCH_ISO=/path/to.iso pytest -m qemu    reuse an ISO you already have

The first run downloads a 1.5 GB ISO into `~/.cache/arch-installer`, or
wherever `$ARCH_ISO_CACHE` points, and keeps it. After that it takes about two
and a half minutes with KVM, and much longer without.

How the ISO is driven: archiso's `automated_script` hook takes a `script=`
kernel parameter and runs what it points at, which is the supported way to
install unattended. Two things follow from that.

Reaching the parameter at all means booting the ISO's kernel directly rather
than its bootloader, so the kernel and initramfs are extracted from the ISO
first.

And the hook fetches `script=` before anything is mounted, so the script has to
come over the network: it is served from a throwaway HTTP server on the host,
which the guest reaches at 10.0.2.2 through QEMU's user networking. The
installer itself follows the same way in, as a tarball. A second drive would
have been simpler and does not work -- nothing has mounted it when the hook
runs.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import tarfile
import threading
import time
import urllib.request
from contextlib import contextmanager
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

if TYPE_CHECKING:
    from collections.abc import Generator

pytestmark = pytest.mark.qemu

MIRROR = "https://geo.mirror.pkgbuild.com/iso/latest"
DISK_SIZE = "16G"
# What the disk image grows to in practice, plus room to be wrong about it. The
# check exists because running out is not reported as running out: pacman
# reports a write it could not finish as a failure to retrieve the file, once
# per mirror, and a screenful of "failed retrieving ... from <mirror>" reads as
# a network problem right up until someone checks `df`.
DISK_HEADROOM = 8 * 1024**3
# pacstrap wants room, and the ISO runs from a copy-on-write overlay in RAM.
MEMORY = "4G"

# Wall-clock ceilings. The install downloads a base system over the network, so
# most of its budget is somebody else's mirror.
INSTALL_TIMEOUT = 3600
BOOT_TIMEOUT = 600

# The address QEMU's user-mode networking gives the host. Fixed by slirp.
HOST_FROM_GUEST = "10.0.2.2"

# What the automation echoes when it is done, and what says the install worked.
# A sentinel of our own rather than the installer's closing banner: this one
# carries the exit status, so a plan that failed halfway cannot look like a
# plan that finished.
DONE = "ARCH-INSTALLER-DONE"
INSTALLED = "ARCH-INSTALLER-EXIT 0"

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

# Runs inside the booted ISO, as root, fetched by the `script=` hook. The lock
# is because that hook is reached from a login shell and the ISO autologins on
# more than one console; two installers on one disk would be a hard failure to
# read.
#
# The GRUB edit at the end is test scaffolding, not part of the install: the
# system that was just built has no serial console, and the boot check reads
# one. It is the only thing here that touches the target after the installer
# has had its say.
AUTOMATION = """\
#!/usr/bin/env bash
exec > /dev/ttyS0 2>&1
exec 9> /tmp/automation.lock
flock -n 9 || exit 0

set -x
mkdir -p /payload
cd /payload || exit 1

until curl -fsS -o payload.tar http://{host}:{port}/payload.tar; do
    echo "payload fetch failed, retrying"
    sleep 5
done
tar -xf payload.tar

PYTHONPATH=/payload python3 -m arch_installer --config /payload/install.toml
status=$?
echo "ARCH-INSTALLER-EXIT $status"

if [ "$status" -eq 0 ]; then
    sed -i 's/^\\(GRUB_CMDLINE_LINUX_DEFAULT=".*\\)"/\\1 console=ttyS0,115200"/' \\
        /mnt/etc/default/grub
    arch-chroot /mnt grub-mkconfig -o /boot/grub/grub.cfg
fi

umount -R /mnt
sync
echo "ARCH-INSTALLER-DONE"
systemctl poweroff -f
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
    # Downloaded beside the target and moved into place, so an interrupted run
    # does not leave half an ISO looking like a cache hit for every run after.
    partial_file = target.with_suffix(".part")
    with (
        urllib.request.urlopen(  # noqa: S310
            f"{MIRROR}/archlinux-x86_64.iso", timeout=120
        ) as response,
        partial_file.open("wb") as sink,
    ):
        shutil.copyfileobj(response, sink)
    partial_file.rename(target)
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


def build_payload(into: Path) -> Path:
    """The installer and its answers, as one tarball the guest can curl."""
    package = Path(__file__).resolve().parents[1] / "src" / "arch_installer"
    into.mkdir(parents=True, exist_ok=True)
    (into / "install.toml").write_text(UNATTENDED, encoding="utf-8")

    tarball = into / "payload.tar"
    with tarfile.open(tarball, "w") as archive:
        archive.add(package, arcname="arch_installer", filter=_without_caches)
        archive.add(into / "install.toml", arcname="install.toml")
    return tarball


def _without_caches(entry: tarfile.TarInfo) -> tarfile.TarInfo | None:
    """Keep __pycache__ out: bytecode from the host is a different Python."""
    return None if "__pycache__" in entry.name else entry


@contextmanager
def serving(directory: Path) -> Generator[int, None, None]:
    """Serve `directory` on localhost for as long as the block runs.

    The guest reaches this at 10.0.2.2, which is the host as QEMU's user-mode
    networking presents it. Bound to 127.0.0.1 all the same: this is a test
    fixture, not something to hand to the rest of the network.
    """
    handler = partial(SimpleHTTPRequestHandler, directory=str(directory))
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield server.server_address[1]
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=10)


def run_vm(*args: str, log: Path, until: str, timeout: int) -> str:
    """Boot a machine, and give back its serial output.

    Returns as soon as `until` shows up, or when QEMU exits, or when the
    timeout runs out -- in every case with whatever the machine had said by
    then, because that transcript is the only diagnosis available afterwards.
    """
    accel = ["-enable-kvm"] if Path("/dev/kvm").exists() else []
    log.write_text("", encoding="utf-8")
    # QEMU's own complaints go to a file rather than a pipe nothing reads,
    # which fills and stops the machine. They are also the whole diagnosis when
    # a machine says nothing at all: a refused option or an image it could not
    # open looks exactly like a boot that hung.
    errors = log.with_suffix(".qemu.err")

    def collected() -> str:
        transcript = log.read_text(encoding="utf-8", errors="replace")
        return transcript or errors.read_text(encoding="utf-8", errors="replace")

    with errors.open("w", encoding="utf-8") as sink:
        process = subprocess.Popen(
            [
                "qemu-system-x86_64",
                *accel,
                "-m",
                MEMORY,
                "-smp",
                "2",
                "-display",
                "none",
                "-no-reboot",
                "-serial",
                f"file:{log}",
                *args,
            ],
            stdout=subprocess.DEVNULL,
            stderr=sink,
            text=True,
        )
    deadline = time.monotonic() + timeout
    try:
        while True:
            if until in log.read_text(encoding="utf-8", errors="replace"):
                return collected()
            if process.poll() is not None or time.monotonic() > deadline:
                return collected()
            time.sleep(2)
    finally:
        if process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=30)
            except subprocess.TimeoutExpired:
                process.kill()


def tail(transcript: str, lines: int = 60) -> str:
    return "\n".join(transcript.splitlines()[-lines:])


@requires_qemu
def test_a_real_install_produces_a_disk_that_boots(tmp_path: Path) -> None:
    """The end of the coverage gap.

    Everything else in this repo checks what the installer *would* do. This
    runs it, on a real kernel, against a real block device, and then boots what
    it produced. If the ESP is formatted wrong, if GRUB lands in the wrong
    place, if fstab names a partition that is not there, this is what says so.
    """
    cache = Path(
        os.environ.get("ARCH_ISO_CACHE") or Path.home() / ".cache" / "arch-installer"
    )
    cache.mkdir(parents=True, exist_ok=True)
    iso = arch_iso(cache)
    kernel, initramfs = extract_boot_files(iso, tmp_path / "boot")

    # The disk image lives beside the ISO rather than under `tmp_path`, because
    # /tmp is a tmpfs on Arch and a base system installed into a tmpfs is a base
    # system installed into RAM. It fills, the guest starts failing every write,
    # and pacman blames the mirrors. The serial logs, which are what anyone
    # reads afterwards, do stay in `tmp_path`.
    if shutil.disk_usage(cache).free < DISK_HEADROOM:
        pytest.skip(f"{cache} needs {DISK_HEADROOM // 1024**3} GB free for the install")
    # Cleared at the start of a run rather than the end, so exactly one image is
    # ever on disk and a failed install is still there to be booted by hand.
    disk = cache / "disk.qcow2"
    disk.unlink(missing_ok=True)
    subprocess.run(
        ["qemu-img", "create", "-f", "qcow2", str(disk), DISK_SIZE],
        capture_output=True,
        check=True,
    )

    payload = tmp_path / "payload"
    build_payload(payload)

    with serving(payload) as port:
        (payload / "automated.sh").write_text(
            AUTOMATION.format(host=HOST_FROM_GUEST, port=port), encoding="utf-8"
        )
        install = run_vm(
            "-kernel",
            str(kernel),
            "-initrd",
            str(initramfs),
            # archisosearchfilename is how the ISO's own bootloader finds the
            # image: the initramfs walks the block devices looking for that
            # file, so nothing here has to guess which one the CD landed on.
            "-append",
            "archisobasedir=arch "
            "archisosearchfilename=/arch/boot/x86_64/vmlinuz-linux "
            "console=ttyS0,115200 "
            f"script=http://{HOST_FROM_GUEST}:{port}/automated.sh",
            "-cdrom",
            str(iso),
            "-drive",
            f"file={disk},format=qcow2,if=virtio",
            log=tmp_path / "install.log",
            until=DONE,
            timeout=INSTALL_TIMEOUT,
        )

    assert INSTALLED in install, tail(install)
    assert "Installation Complete" in install, tail(install)

    # Boot the disk this time, with no ISO attached. Nothing but a bootloader
    # in the right place, on a filesystem the firmware can read, gets this far.
    booted = run_vm(
        "-drive",
        f"file={disk},format=qcow2,if=virtio",
        "-boot",
        "c",
        log=tmp_path / "boot.log",
        until="qemu-arch login:",
        timeout=BOOT_TIMEOUT,
    )
    assert "qemu-arch login:" in booted, tail(booted)
