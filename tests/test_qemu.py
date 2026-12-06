"""Real installs, in a virtual machine.

The tests that close the gap `tests/README.md` names: no other test partitions
a disk, runs `pacstrap`, or boots the result. Asserting a plan proves which
commands would be issued; only this proves what they do.

    pytest -m qemu                          every install below
    pytest -m qemu -k uefi                  one of them
    ARCH_ISO=/path/to.iso pytest -m qemu    reuse an ISO you already have

The first run downloads a 1.5 GB ISO into `~/.cache/arch-installer`, or
wherever `$ARCH_ISO_CACHE` points, and keeps it. After that each install takes
about three minutes with KVM, and much longer without.

Four installs rather than one, because the interesting paths are the ones a
single config never reaches: the ESP and `grub-install --target=x86_64-efi`
only exist under UEFI, the partition numbering moves when swap is asked for,
and a secondary disk is either formatted, or adopted with the data left on it,
and formatted either ext4 or btrfs.

The desktop layer that runs after all this is in `test_qemu_desktop.py`, which
borrows the machinery here and is excluded separately, because it takes the
better part of an hour.

What each one is checked against is not the installer's own closing message.
A one-shot unit goes onto the target and reports the system back over the
serial line on first boot: what is mounted where, which filesystem, which
label, who owns it, whether swap came up. So the claim is about the machine
that booted rather than about the commands that built it.

How the ISO is driven: archiso's `automated_script` hook takes a `script=`
kernel parameter and runs what it points at, which is the supported way to
install unattended. Two things follow from that.

Reaching the parameter at all means booting the ISO's kernel directly rather
than its bootloader, so the kernel and initramfs are extracted from the ISO
first.

And the hook fetches `script=` before anything is mounted, so the script has to
come over the network: it is served from a throwaway HTTP server on the host,
which the guest reaches at 10.0.2.2 through QEMU's user networking. Everything
else the guest needs follows the same way in. A second drive would have been
simpler and does not work, because nothing has mounted it when the hook runs.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import tarfile
import threading
import time
import urllib.request
from contextlib import contextmanager
from dataclasses import dataclass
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
EXTRA_DISK_SIZE = "1G"
# pacstrap wants room, and the ISO runs from a copy-on-write overlay in RAM.
MEMORY = "4G"

# What the disk images grow to in practice, plus room to be wrong about it. The
# check exists because running out is not reported as running out: pacman
# reports a write it could not finish as a failure to retrieve the file, once
# per mirror, and a screenful of "failed retrieving ... from <mirror>" reads as
# a network problem right up until someone checks `df`.
DISK_HEADROOM = 8 * 1024**3

# Wall-clock ceilings. The install downloads a base system over the network, so
# most of its budget is somebody else's mirror.
INSTALL_TIMEOUT = 1800
BOOT_TIMEOUT = 600

# States that will not improve with waiting. A guest that drops into the
# initramfs emergency shell, or firmware that finds nothing to boot, sits there
# saying nothing until the ceiling above runs out -- half an hour spent on a
# failure that was decided in the first ten seconds.
GAVE_UP = (
    "No device containing the file",
    "device did not show up",
    "Kernel panic",
    "You are in emergency mode",
    "No bootable device",
    # OVMF's version of the same, followed by a wait for a keypress.
    "No bootable option or device was found",
)

# The address QEMU's user-mode networking gives the host. Fixed by slirp.
HOST_FROM_GUEST = "10.0.2.2"

# OVMF, for the UEFI installs. The split CODE/VARS pair rather than the single
# image: the variables have to survive from the install to the boot after it,
# since that is where `grub-install` writes the entry the firmware then looks
# for. Arch first, then the paths Debian and Fedora use.
OVMF_CANDIDATES = (
    ("/usr/share/edk2/x64/OVMF_CODE.4m.fd", "/usr/share/edk2/x64/OVMF_VARS.4m.fd"),
    ("/usr/share/OVMF/OVMF_CODE_4M.fd", "/usr/share/OVMF/OVMF_VARS_4M.fd"),
    ("/usr/share/OVMF/OVMF_CODE.fd", "/usr/share/OVMF/OVMF_VARS.fd"),
    ("/usr/share/edk2/ovmf/OVMF_CODE.fd", "/usr/share/edk2/ovmf/OVMF_VARS.fd"),
)

# What the automation echoes when it is done, and what says the install worked.
# A sentinel of our own rather than the installer's closing banner: this one
# carries the exit status, so a plan that failed halfway cannot look like a
# plan that finished.
DONE = "ARCH-INSTALLER-DONE"
INSTALLED = "ARCH-INSTALLER-EXIT 0"

# What the kernel prints on its way down when the guest asked for a reboot.
REBOOTED = "reboot: Restarting system"

# And what the installed system says about itself, on its own first boot.
REPORT_DONE = "VERIFY-DONE"
# Unanchored at the front, which costs nothing now that the report has a serial
# port to itself, and covers the case where something else in the guest has
# written a partial line to it first.
REPORT_LINE = re.compile(r"VERIFY ([a-z0-9_]+)=(.*)$", re.MULTILINE)

USERNAME = "tester"
HOSTNAME = "qemu-arch"

# Every mount point any case below asks for. The report walks all of them and
# says nothing for the ones that install did not ask for, so a mount that
# appeared where no case wanted one is as visible as a missing one.
WATCHED = ("/data", "/keep", "/games", "/vault")
WATCHED_SH = " ".join(WATCHED)


# ── The installs ────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class Case:
    """One install: the answers, the hardware, and what the result must say."""

    name: str
    toml: str
    expected: dict[str, str]
    efi: bool = False
    # Blank drives beyond the target, as /dev/vdb onwards.
    extra_disks: int = 0
    # Shell run inside the ISO before the installer, for a disk that has to
    # already have something on it.
    prepare: str = ""
    # Shell run inside the ISO after a successful install, against the target
    # mounted at /mnt. Scaffolding only: whatever the boot afterwards needs in
    # place that the installer has no reason to put there.
    after_install: str = ""
    swap_mb: tuple[int, int] = (0, 0)
    mounts: tuple[str, ...] = ()
    # Extra files served to the guest, as (name, body). What `after_install`
    # curls down.
    extra_payload: tuple[tuple[str, str], ...] = ()
    # The machine, and what the boot after the install waits for. A desktop
    # deploy needs all of these bigger than an install does.
    disk_size: str = DISK_SIZE
    memory: str = MEMORY
    cpus: str = "2"
    headroom: int = DISK_HEADROOM
    boot_until: str = REPORT_DONE
    # How many times the installed disk may be started to reach `boot_until`.
    # A guest that reboots ends QEMU, because of -no-reboot, so a case whose
    # machine reboots itself partway needs the next boot to carry on.
    boots: int = 1
    boot_timeout: int = BOOT_TIMEOUT
    boot_stall: int | None = None
    # Boot the installed disk on a fresh variable store, which holds no boot
    # entries. That is firmware that never kept the one `grub-install` wrote,
    # as an MSI X570 board did: only EFI/BOOT/BOOTX64.EFI is left to find.
    forget_boot_entries: bool = False


BIOS = Case(
    name="bios",
    efi=False,
    toml=f"""\
disk = "/dev/vda"
efi = false
hostname = "{HOSTNAME}"
username = "{USERNAME}"
swap = "0"
root_label = "arch"
""",
    expected={"firmware": "bios", "esp_fs": ""},
)

UEFI = Case(
    name="uefi-swap-formatted-disk",
    efi=True,
    extra_disks=1,
    toml=f"""\
disk = "/dev/vda"
efi = true
hostname = "{HOSTNAME}"
username = "{USERNAME}"
swap = "2G"
root_label = "arch"

[[secondary]]
label = "data"
mount = "/data"
fs = "ext4"
device = "/dev/vdb"
""",
    # mkswap rounds down, and the header costs a page.
    swap_mb=(2000, 2048),
    mounts=("/data",),
    expected={
        "firmware": "uefi",
        "esp_fs": "vfat",
        "data_fs": "ext4",
        "data_label": "data",
        "data_owner": USERNAME,
    },
)

ADOPTED = Case(
    name="bios-swap-adopted-disk",
    efi=False,
    extra_disks=1,
    # A disk that already holds something, which the installer must relabel and
    # mount without touching what is on it.
    prepare="""\
parted -s /dev/vdb mklabel gpt mkpart primary ext4 1MiB 100%
sleep 1
mkfs.ext4 -F -L oldname /dev/vdb1
mkdir -p /pre
mount /dev/vdb1 /pre
echo survived > /pre/canary
umount /pre
""",
    toml=f"""\
disk = "/dev/vda"
efi = false
hostname = "{HOSTNAME}"
username = "{USERNAME}"
swap = "1G"
root_label = "arch"

[[secondary]]
label = "keep"
mount = "/keep"
fs = "keep"
partition = "/dev/vdb1"
existing_fs = "ext4"
""",
    swap_mb=(1000, 1024),
    mounts=("/keep",),
    expected={
        "firmware": "bios",
        "esp_fs": "",
        "keep_fs": "ext4",
        "keep_label": "keep",
        "keep_owner": USERNAME,
        # The whole point of "keep": the data is still there afterwards.
        "keep_canary": "survived",
    },
)

TWO_DISKS = Case(
    name="uefi-btrfs-two-secondaries",
    efi=True,
    extra_disks=2,
    # No swap under UEFI, which is the third partition layout in this file:
    # the ESP takes partition 1 and root moves up to 2.
    toml=f"""\
disk = "/dev/vda"
efi = true
hostname = "{HOSTNAME}"
username = "{USERNAME}"
swap = "0"
root_label = "arch"

[[secondary]]
label = "games"
mount = "/games"
fs = "btrfs"
device = "/dev/vdb"

[[secondary]]
label = "vault"
mount = "/vault"
fs = "ext4"
device = "/dev/vdc"
""",
    mounts=("/games", "/vault"),
    forget_boot_entries=True,
    expected={
        "firmware": "uefi",
        "esp_fs": "vfat",
        "games_fs": "btrfs",
        "games_label": "games",
        "games_owner": USERNAME,
        # The kernel mounts btrfs on its own, so this is the part that is
        # missing without anything looking wrong until someone needs it.
        "btrfs_tools": "yes",
        "vault_fs": "ext4",
        "vault_label": "vault",
        "vault_owner": USERNAME,
    },
)

CASES = (BIOS, UEFI, ADOPTED, TWO_DISKS)

# True of every install, whatever was asked for. Most of these are the only
# check on their step that runs against a real system: the delivered package
# and its launcher, the shell the user got, who owns their home.
UNIVERSAL = {
    "hostname": HOSTNAME,
    "root_fs": "ext4",
    "root_label": "arch",
    "user_shell": "/bin/zsh",
    "setup_sh": "yes",
    "installer_pkg": "yes",
    "home_owner": USERNAME,
    "networkmanager": "enabled",
    # `nofail` belongs on the secondary mounts and nowhere near root, which
    # would turn a fsck into an unbootable machine rather than a slow boot.
    "root_nofail": "no",
}


# ── Driving the guest ───────────────────────────────────────────────────────

# Runs inside the booted ISO, as root, fetched by the `script=` hook. The lock
# is because that hook is reached from a login shell and the ISO autologins on
# more than one console; two installers on one disk would be a hard failure to
# read.
#
# The last third is test scaffolding rather than part of an install: a serial
# console the boot check can read, and the reporting unit whose output it
# reads. Both go on after the installer has had its say, so neither can affect
# what is being checked.
AUTOMATION = """\
#!/usr/bin/env bash
exec > /dev/ttyS1 2>&1
exec 9> /tmp/automation.lock
flock -n 9 || exit 0

set -x
mkdir -p /payload
cd /payload || exit 1

until curl -fsS -o payload.tar http://@HOST@:@PORT@/payload.tar; do
    echo "payload fetch failed, retrying"
    sleep 5
done
tar -xf payload.tar

@PREPARE@

PYTHONPATH=/payload python3 -m arch_installer --config /payload/install.toml
status=$?
echo "ARCH-INSTALLER-EXIT $status"

if [ "$status" -eq 0 ]; then
    sed -i 's/^\\(GRUB_CMDLINE_LINUX_DEFAULT=".*\\)"/\\1 console=ttyS0,115200"/' \\
        /mnt/etc/default/grub
    arch-chroot /mnt grub-mkconfig -o /boot/grub/grub.cfg

    curl -fsS -o /mnt/usr/local/bin/qemu-verify http://@HOST@:@PORT@/verify.sh
    chmod +x /mnt/usr/local/bin/qemu-verify
    curl -fsS -o /mnt/etc/systemd/system/qemu-verify.service \\
        http://@HOST@:@PORT@/qemu-verify.service
    arch-chroot /mnt systemctl enable qemu-verify.service

    @AFTER@
fi

umount -R /mnt
sync
echo "ARCH-INSTALLER-DONE"
systemctl poweroff -f
"""

# Runs once, on the installed system's first boot, and says what that system
# is. Every value is read from the running machine rather than from anything
# the installer left behind, so a step that appeared to succeed and changed
# nothing shows up here as a missing or wrong answer.
VERIFY = f"""\
#!/usr/bin/env bash
exec > /dev/ttyS1 2>&1

say() {{ echo "VERIFY $1=$2"; }}
mounted() {{ findmnt -no "$2" "$1" 2>/dev/null; }}

say hostname "$(hostnamectl hostname)"
say root_fs "$(mounted / FSTYPE)"
say root_label "$(mounted / LABEL)"
say firmware "$([ -d /sys/firmware/efi ] && echo uefi || echo bios)"
say esp_fs "$(mounted /boot/efi FSTYPE)"
# The entry the firmware booted, by its label: GRUB when the entry
# `grub-install` wrote was kept, something of the firmware's own when the
# removable path was all it had.
current=$(efibootmgr 2>/dev/null | sed -n 's/^BootCurrent: //p')
[ -n "$current" ] && booted=$(efibootmgr | grep "^Boot$current" | cut -d' ' -f2-)
say efi_booted "${{booted:-}}"

swap_kb=$(awk 'NR==2 {{print $3+0}}' /proc/swaps)
say swap_mb "$(( ${{swap_kb:-0}} / 1024 ))"

say user_shell "$(getent passwd {USERNAME} | cut -d: -f7)"
say user_groups "$(id -nG {USERNAME} | tr ' ' ',')"
delivered=/home/{USERNAME}/.local/lib/arch_installer
say setup_sh "$([ -x /home/{USERNAME}/setup.sh ] && echo yes || echo no)"
say installer_pkg "$([ -d "$delivered" ] && echo yes || echo no)"
say home_owner "$(stat -c %U /home/{USERNAME}/setup.sh)"
say networkmanager "$(systemctl is-enabled NetworkManager)"

# A filesystem the installer made is one the installed system should be able
# to check and repair, which takes the userspace tools and not just the module
# that mounts it.
say btrfs_tools "$(command -v btrfs >/dev/null && echo yes || echo no)"

# Straight out of the fstab the install generated, since that is what decides
# whether a missing disk is an inconvenience or an emergency shell at boot.
nofail() {{
    awk -v m="$1" '$2==m {{print ($4 ~ /nofail/) ? "yes" : "no"}}' /etc/fstab
}}
say root_nofail "$(nofail /)"

for mount in {WATCHED_SH}; do
    key=${{mount#/}}
    say "${{key}}_fs" "$(mounted "$mount" FSTYPE)"
    say "${{key}}_label" "$(mounted "$mount" LABEL)"
    say "${{key}}_owner" "$(stat -c %U "$mount" 2>/dev/null)"
    say "${{key}}_nofail" "$(nofail "$mount")"
    say "${{key}}_canary" "$(cat "$mount/canary" 2>/dev/null)"
done

echo "{REPORT_DONE}"
"""

VERIFY_UNIT = """\
[Unit]
Description=Report the installed system back to the test that installed it
After=multi-user.target

[Service]
Type=oneshot
ExecStart=/usr/local/bin/qemu-verify

[Install]
WantedBy=multi-user.target
"""


def have(*binaries: str) -> bool:
    return all(shutil.which(binary) for binary in binaries)


requires_qemu = pytest.mark.skipif(
    not have("qemu-system-x86_64", "qemu-img", "bsdtar"),
    reason="needs qemu-system-x86_64, qemu-img and bsdtar",
)


def ovmf() -> tuple[str, str] | None:
    """The OVMF code and variable images, if this machine has a pair."""
    for code, variables in OVMF_CANDIDATES:
        if Path(code).is_file() and Path(variables).is_file():
            return code, variables
    return None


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


def build_payload(case: Case, into: Path, port: int) -> None:
    """Everything the guest fetches: the installer, the answers, the reporting."""
    package = Path(__file__).resolve().parents[1] / "src" / "arch_installer"
    into.mkdir(parents=True, exist_ok=True)
    (into / "install.toml").write_text(case.toml, encoding="utf-8")

    with tarfile.open(into / "payload.tar", "w") as archive:
        archive.add(package, arcname="arch_installer", filter=_without_caches)
        archive.add(into / "install.toml", arcname="install.toml")

    automation = (
        AUTOMATION.replace("@HOST@", HOST_FROM_GUEST)
        .replace("@PORT@", str(port))
        .replace("@PREPARE@", case.prepare)
        .replace(
            "@AFTER@",
            case.after_install.replace("@HOST@", HOST_FROM_GUEST).replace(
                "@PORT@", str(port)
            ),
        )
    )
    (into / "automated.sh").write_text(automation, encoding="utf-8")
    (into / "verify.sh").write_text(VERIFY, encoding="utf-8")
    (into / "qemu-verify.service").write_text(VERIFY_UNIT, encoding="utf-8")
    for name, body in case.extra_payload:
        (into / name).write_text(body, encoding="utf-8")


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


def qcow2(path: Path, size: str) -> Path:
    """A fresh empty image, replacing whatever was there."""
    path.unlink(missing_ok=True)
    subprocess.run(
        ["qemu-img", "create", "-f", "qcow2", str(path), size],
        capture_output=True,
        check=True,
    )
    return path


def firmware_args(case: Case, work: Path) -> list[str]:
    """The pflash pair for a UEFI install, or nothing for a BIOS one.

    The variable store is a copy, and the same copy is handed to the install
    and to the boot after it. `grub-install` writes a boot entry into it, and a
    fresh one for the second machine throws that entry away -- which is what a
    case with `forget_boot_entries` does on purpose, and nothing else may.
    """
    if not case.efi:
        return []
    pair = ovmf()
    assert pair is not None
    code, variables = pair
    store = work / "ovmf-vars.fd"
    if not store.is_file():
        shutil.copyfile(variables, store)
    return [
        # q35 rather than the default machine, which is not a preference: with
        # OVMF on i440fx the IDE CD-ROM never enumerates, so the ISO the guest
        # is meant to install from is not there. It comes up in the initramfs
        # as "No device containing the file ... found", which reads like a
        # broken ISO and is a missing controller.
        "-machine",
        "q35",
        "-drive",
        f"if=pflash,format=raw,unit=0,readonly=on,file={code}",
        "-drive",
        f"if=pflash,format=raw,unit=1,file={store}",
    ]


def run_vm(
    *args: str,
    log: Path,
    report: Path,
    until: str,
    timeout: int,
    memory: str = MEMORY,
    cpus: str = "2",
    stall: int | None = None,
) -> str:
    """Boot a machine, and give back everything it said, both lines at once.

    Two serial ports, because they are for two different things and sharing
    one cost an hour to find out. `log` is ttyS0: the kernel, GRUB, and the
    getty the installed system runs there. `report` is ttyS1, which nothing in
    the guest owns, and which is where every script this suite puts on a
    machine writes.

    Sharing ttyS0 does not fail, it stops. A script writing to the console is
    a background process group on a terminal a getty keeps re-initialising,
    and the write that lands during one of those gets SIGTTOU. The process is
    suspended, mid-line, and from out here that is indistinguishable from a
    package manager taking its time.

    Returns as soon as `until` shows up, or when QEMU exits, or when the
    timeout runs out -- in every case with whatever the machine had said by
    then, because that transcript is the only diagnosis available afterwards.

    `stall` gives up early on a machine that has stopped saying anything for
    that many seconds. A long job is allowed to take hours; what it is not
    allowed to do is sit at a prompt nobody is going to answer, and from the
    outside those two look identical until the silence is measured.
    """
    # Writable rather than merely present. On a CI runner /dev/kvm exists and
    # belongs to a group the job is not in, and asking QEMU for acceleration it
    # cannot have fails the boot outright -- where falling back to emulation
    # only makes it slow.
    accel = ["-enable-kvm"] if os.access("/dev/kvm", os.R_OK | os.W_OK) else []
    log.write_text("", encoding="utf-8")
    report.write_text("", encoding="utf-8")
    # QEMU's own complaints go to a file rather than a pipe nothing reads,
    # which fills and stops the machine. They are also the whole diagnosis when
    # a machine says nothing at all: a refused option or an image it could not
    # open looks exactly like a boot that hung.
    errors = log.with_suffix(".qemu.err")

    def said() -> str:
        """Both ports, the reporting one first. Every assertion reads this."""
        spoken = report.read_text(encoding="utf-8", errors="replace")
        spoken += log.read_text(encoding="utf-8", errors="replace")
        return spoken or errors.read_text(encoding="utf-8", errors="replace")

    with errors.open("w", encoding="utf-8") as sink:
        process = subprocess.Popen(
            [
                "qemu-system-x86_64",
                *accel,
                "-m",
                memory,
                "-smp",
                cpus,
                "-display",
                "none",
                "-no-reboot",
                # Order is the device order: the first is ttyS0, the second
                # ttyS1.
                "-serial",
                f"file:{log}",
                "-serial",
                f"file:{report}",
                *args,
            ],
            stdout=subprocess.DEVNULL,
            stderr=sink,
            text=True,
        )
    deadline = time.monotonic() + timeout
    spoke_last = time.monotonic()
    spoken = 0
    try:
        while True:
            transcript = said()
            if until in transcript or any(dead in transcript for dead in GAVE_UP):
                return transcript
            if process.poll() is not None or time.monotonic() > deadline:
                return transcript
            if len(transcript) != spoken:
                spoken, spoke_last = len(transcript), time.monotonic()
            elif stall is not None and time.monotonic() - spoke_last > stall:
                return transcript
            time.sleep(2)
    finally:
        if process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=30)
            except subprocess.TimeoutExpired:
                process.kill()


def reported(transcript: str) -> dict[str, str]:
    """The installed system's own account of itself, as a dict."""
    return {key: value.strip() for key, value in REPORT_LINE.findall(transcript)}


def tail(transcript: str, lines: int = 60) -> str:
    return "\n".join(transcript.splitlines()[-lines:])


# ── Running one ─────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class Ran:
    """What one case left behind: two transcripts and the directory it used."""

    install: str
    booted: str
    work: Path


def discard_images(work: Path) -> None:
    """Drop the disk images, keep everything that can be read afterwards.

    Called once a case has passed, because a green run's images are tens of
    gigabytes nobody is going to look at. A failing case never reaches this,
    which is the point: its disk is still there to be booted by hand, and the
    serial logs stay either way.
    """
    for image in (*work.glob("*.qcow2"), *work.glob("*.fd")):
        image.unlink(missing_ok=True)


def perform(case: Case, tmp_path: Path) -> Ran:
    """Install, then boot what was installed. Both transcripts come back.

    Shared with the desktop test, which is the same install followed by a much
    longer first boot.
    """
    if case.efi and ovmf() is None:
        pytest.skip("needs OVMF; install edk2-ovmf")

    cache = Path(
        os.environ.get("ARCH_ISO_CACHE") or Path.home() / ".cache" / "arch-installer"
    )
    cache.mkdir(parents=True, exist_ok=True)
    iso = arch_iso(cache)
    kernel, initramfs = extract_boot_files(iso, tmp_path / "boot")

    # The disk images live beside the ISO rather than under `tmp_path`, because
    # /tmp is a tmpfs on Arch and a base system installed into a tmpfs is a base
    # system installed into RAM. It fills, the guest starts failing every write,
    # and pacman blames the mirrors.
    #
    # The serial logs go there too, next to the image they describe. They are
    # the only account of a run that takes an hour, and a tmpfs does not
    # survive the machine being rebooted halfway through one.
    if shutil.disk_usage(cache).free < case.headroom:
        pytest.skip(
            f"{cache} needs {case.headroom // 1024**3} GB free for this install"
        )
    # A directory per case, cleared on the way in rather than out, so exactly
    # one set of images is ever on disk per case and a failed install is still
    # there to be booted by hand.
    work = cache / case.name
    shutil.rmtree(work, ignore_errors=True)
    work.mkdir(parents=True)

    disks = [qcow2(work / "disk.qcow2", case.disk_size)]
    disks += [
        qcow2(work / f"extra{n}.qcow2", EXTRA_DISK_SIZE)
        for n in range(1, case.extra_disks + 1)
    ]
    attached = [
        arg
        for disk in disks
        for arg in ("-drive", f"file={disk},format=qcow2,if=virtio")
    ]

    payload = tmp_path / "payload"
    with serving(payload) as port:
        build_payload(case, payload, port)
        install = run_vm(
            *firmware_args(case, work),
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
            *attached,
            log=work / "install.log",
            report=work / "install-report.log",
            until=DONE,
            timeout=INSTALL_TIMEOUT,
            memory=case.memory,
            cpus=case.cpus,
        )

    if case.forget_boot_entries:
        # firmware_args copies a fresh store when there is none.
        (work / "ovmf-vars.fd").unlink(missing_ok=True)

    # Boot the disk this time, with no ISO attached. Nothing but a bootloader
    # in the place that firmware looks, on a filesystem it can read, gets this
    # far -- and the report only arrives if systemd reached multi-user on the
    # installed system.
    booted = ""
    for boot in range(1, case.boots + 1):
        name = "boot" if boot == 1 else f"boot-{boot}"
        this = run_vm(
            *firmware_args(case, work),
            *attached,
            "-boot",
            "c",
            log=work / f"{name}.log",
            report=work / f"{name}-report.log",
            until=case.boot_until,
            timeout=case.boot_timeout,
            memory=case.memory,
            cpus=case.cpus,
            stall=case.boot_stall,
        )
        booted += this
        # Only a machine that asked for a reboot gets another boot. One that
        # timed out or stalled would only do it again.
        if case.boot_until in this or REBOOTED not in this:
            break
    return Ran(install=install, booted=booted, work=work)


# ── The tests ───────────────────────────────────────────────────────────────


@requires_qemu
@pytest.mark.parametrize("case", CASES, ids=[case.name for case in CASES])
def test_a_real_install_produces_a_disk_that_boots(case: Case, tmp_path: Path) -> None:
    """The end of the coverage gap.

    Everything else in this repo checks what the installer *would* do. This
    runs it, on a real kernel, against real block devices, boots what it
    produced and asks that system what it is. If the ESP is formatted wrong, if
    GRUB lands in the wrong place, if fstab names a partition that is not
    there, if an adopted disk gets wiped after all, this is what says so.
    """
    ran = perform(case, tmp_path)
    install, booted = ran.install, ran.booted

    assert INSTALLED in install, tail(install)
    assert "Installation Complete" in install, tail(install)
    assert REPORT_DONE in booted, tail(booted)

    report = reported(booted)
    for key, value in {**UNIVERSAL, **case.expected}.items():
        assert report.get(key) == value, f"{key}: {report.get(key)!r}\n{tail(booted)}"

    assert "wheel" in report["user_groups"].split(","), report["user_groups"]

    # Which way the firmware found GRUB. Booting at all only proves one of the
    # two worked, and each case is here for a particular one.
    if case.efi:
        named = report.get("efi_booted", "").startswith("GRUB")
        assert named != case.forget_boot_entries, report.get("efi_booted")

    low, high = case.swap_mb
    assert low <= int(report["swap_mb"]) <= high, report["swap_mb"]

    # Every secondary mount carries `nofail`, so a disk that is not there at
    # boot costs a mount rather than the machine.
    for mount in case.mounts:
        assert report[f"{mount.lstrip('/')}_nofail"] == "yes", tail(booted)

    discard_images(ran.work)
