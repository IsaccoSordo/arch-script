"""The only module allowed to spawn a process.

Every external command in the installer funnels through here, which is what
makes ``--dry-run`` total rather than best-effort: a step that bypassed this
module would run for real during a dry run. ``pyproject.toml`` enforces the
choke point with ruff's banned-api rules, and tests/test_layering.py asserts it
independently of the linter.
"""

from __future__ import annotations

import platform
import subprocess
import sys
from collections.abc import Iterable, Sequence
from pathlib import Path

from .config import Disk
from .steps import Step


class StepFailed(RuntimeError):
    """An executed step exited non-zero."""


def format_plan(steps: Iterable[Step]) -> list[str]:
    """Render a plan for ``--dry-run``, for a person to read.

    Shell-quoted, redirections included, so a line can be pasted into a
    terminal and mean the same thing. The reason above each command is a `#`
    comment, which is also what makes the output greppable.

    `Step.stdin` is deliberately absent: it is where passwords live, and what
    a file write contains belongs in `why`, which is printed.
    """
    lines: list[str] = []
    for step in steps:
        mark = "  [DESTRUCTIVE]" if step.destructive else ""
        lines.append(f"# {step.why}{mark}")
        lines.append(step.display())
    return lines


def execute(steps: Iterable[Step], *, dry_run: bool = False) -> None:
    """Run a plan, or print it.

    The plan is walked, never built here: nothing in this module may inspect a
    result and decide what runs next. If a step needs information only the
    machine has, that information belongs in `Config`, before planning starts.
    """
    for step in steps:
        if dry_run:
            print("\n".join(format_plan([step])))
            continue

        print(f"[•] {step.why}", file=sys.stderr)
        if step.stdout_append is None:
            completed = subprocess.run(
                step.argv,
                input=step.stdin,
                text=True,
                cwd=step.cwd,
                check=False,
            )
        else:
            # Opened in append mode and handed straight to the child, which is
            # what `>>` means. Doing it here rather than capturing and writing
            # keeps the output streaming and the file locked for as long as the
            # command runs.
            with Path(step.stdout_append).open("a", encoding="utf-8") as sink:
                completed = subprocess.run(
                    step.argv,
                    input=step.stdin,
                    text=True,
                    stdout=sink,
                    cwd=step.cwd,
                    check=False,
                )
        if completed.returncode != 0:
            raise StepFailed(
                f"{step.display()} exited {completed.returncode} while trying to: "
                f"{step.why}"
            )


def capture(argv: Sequence[str]) -> str:
    """Run a command for its stdout, stripped.

    This reads the machine, so it may only be called while building a `Config`.
    Planning code must stay callable with no machine attached, which means it
    never calls this.
    """
    completed = subprocess.run(
        list(argv),
        capture_output=True,
        text=True,
        check=False,
    )
    return completed.stdout.strip()


# ── Reading the machine ─────────────────────────────────────────────────────
#
# Everything below answers a question about the hardware. It lives here rather
# than in prompts.py or plan/ because this module is the only one allowed to
# spawn a process, and the answers are needed exactly once: while a `Config` is
# being built. Once it exists, nothing looks at the machine again -- that is
# what makes a plan replayable, testable and printable.


def is_efi() -> bool:
    """Whether the live system booted through UEFI rather than a BIOS."""
    return Path("/sys/firmware/efi").is_dir()


def live_device() -> str:
    """The disk the live ISO booted from, so the picker can exclude it.

    Empty when it cannot be worked out, which is the case on any system not
    booted from an Arch ISO -- and the reason the picker has a fallback that
    shows everything with a warning attached.
    """
    source = capture(["findmnt", "-n", "-o", "SOURCE", "/run/archiso/bootmnt"])
    if not source:
        return ""
    parent = capture(["lsblk", "-no", "PKNAME", source])
    return f"/dev/{parent}" if parent else ""


def list_disks() -> list[Disk]:
    """Every whole disk on the machine, loop devices aside."""
    disks = []
    output = capture(["lsblk", "-dpno", "NAME,SIZE,MODEL,TRAN,TYPE"])
    for line in output.splitlines():
        fields = line.split()
        # NAME SIZE [MODEL...] TRAN TYPE. The model is whatever is left in the
        # middle, which is how it survives having spaces in it.
        if len(fields) < 4 or fields[-1] != "disk":
            continue
        if fields[0].startswith("loop"):
            continue
        disks.append(
            Disk(
                name=fields[0],
                size=fields[1],
                model=" ".join(fields[2:-2]) or "Unknown",
                transport=fields[-2] or "unknown",
            )
        )
    return disks


def partitions_of(disk: str) -> list[str]:
    """The partitions already on a disk."""
    output = capture(["lsblk", "-lpno", "NAME,TYPE", disk])
    return [
        line.split()[0]
        for line in output.splitlines()
        if len(line.split()) >= 2 and line.split()[1] == "part"
    ]


def describe(partition: str) -> str:
    """Size, filesystem and label of a partition, for the picker."""
    return capture(["lsblk", "-no", "SIZE,FSTYPE,LABEL", partition]).splitlines()[0]


def filesystem_on(partition: str) -> str:
    """The filesystem already on a partition, or "" if there is none.

    Decides which relabel command a kept partition gets, so it is read here and
    carried in the `Config` rather than looked up mid-install.
    """
    output = capture(["lsblk", "-no", "FSTYPE", partition]).splitlines()
    return output[0].strip() if output else ""


def mounted_from(disk: str) -> tuple[str, ...]:
    """Devices the live environment has mounted from this disk.

    They have to come off before the disk is relabelled or wiped, and knowing
    which ones is a question only the machine can answer.
    """
    output = capture(["lsblk", "-lnpo", "NAME,MOUNTPOINT", disk])
    return tuple(
        line.split()[0] for line in output.splitlines() if len(line.split()) >= 2
    )


def is_mounted(partition: str) -> bool:
    """Whether a partition is mounted anywhere right now."""
    return bool(capture(["findmnt", "-n", partition]))


def gpu_vendors() -> tuple[str, ...]:
    """Which GPU vendors have a display device on the PCI bus.

    More than one is normal: a laptop with an Intel iGPU and an NVIDIA dGPU
    needs both driver sets. None is also normal -- a virtual machine -- and is
    what the mesa fallback exists for. Vendor IDs: 10de NVIDIA, 1002 AMD,
    8086 Intel.
    """
    ids = {"nvidia": "10de", "amd": "1002", "intel": "8086"}
    found = []
    for vendor, pci_id in ids.items():
        output = capture(["lspci", "-d", f"{pci_id}:"]).lower()
        if any(kind in output for kind in ("vga", "3d", "display")):
            found.append(vendor)
    return tuple(found)


def usb_ids(devices: Path = Path("/sys/bus/usb/devices")) -> list[str]:
    """Every "vid:pid" on the USB bus, as the kernel reports them.

    From sysfs rather than lsusb: this is read before the post stage has
    installed anything, and on a fresh system usbutils is not there yet. Asking
    lsusb crashed setup.sh before its first question.
    """
    ids = []
    for device in sorted(devices.glob("*")):
        try:
            vendor = (device / "idVendor").read_text(encoding="ascii").strip()
            product = (device / "idProduct").read_text(encoding="ascii").strip()
        except OSError:
            # Interfaces sit beside devices in that directory and carry no ids.
            continue
        ids.append(f"{vendor}:{product}")
    return ids


def kernel_release() -> str:
    """The running kernel, as `uname -r` gives it."""
    return platform.release()


def installed_version(package: str) -> str:
    """The version of an installed package, or "" if it is not installed.

    Read after the thing that installs it has run, which is the whole reason
    the post-install layer has stages.
    """
    line = capture(["pacman", "-Q", package])
    if not line:
        return ""
    parts = line.split()
    # "hyprland 0.57.0-1" -> "0.57.0". The pkgrel is not part of the version
    # the config format keys off.
    return parts[1].split("-")[0] if len(parts) > 1 else ""


def exists(path: str) -> bool:
    return Path(path).exists()


def which(command: str) -> bool:
    """Whether a command is on PATH.

    yay takes minutes to build from source, so "is it already here" decides
    whether a second run repeats that.
    """
    import shutil

    return shutil.which(command) is not None


def wheel_force_feedback_active() -> bool:
    """Whether a wheel is present and exposing force feedback.

    Asked after the driver was installed and the wheel replugged: a DKMS module
    built minutes ago does not claim the device until it is reconnected, and
    sometimes not until a reboot.
    """
    for name in Path("/sys/class/input").glob("event*/device/name"):
        try:
            device = name.read_text(encoding="utf-8", errors="replace").lower()
        except OSError:
            continue
        if not any(
            marker in device
            for marker in (
                "wheel",
                "racing",
                "fanatec",
                "moza",
                "simucube",
                "simagic",
                "thrustmaster",
            )
        ):
            continue
        capability = name.parent / "capabilities" / "ff"
        try:
            if capability.read_text(encoding="utf-8").strip() not in ("", "0"):
                return True
        except OSError:
            continue
    return False


def contains(path: str, text: str) -> bool:
    """Whether a file exists and already holds `text`.

    This is how the post-install layer knows a previous run got there first.
    """
    target = Path(path)
    if not target.is_file():
        return False
    return text in target.read_text(encoding="utf-8", errors="replace")


def pam_files_needing_keyring(
    candidates: Sequence[str], marker: str
) -> tuple[str, ...]:
    """The PAM files that exist and do not yet reference the keyring module.

    Both halves matter: a file that is not there cannot be edited, and one
    edited twice is a login that stops working.
    """
    return tuple(
        path
        for path in candidates
        if Path(path).is_file() and not contains(path, marker)
    )


def keymaps() -> list[str]:
    """Every console keymap this system knows about."""
    return capture(["localectl", "list-keymaps"]).splitlines()


def timezones() -> list[str]:
    """Every timezone this system knows about."""
    root = Path("/usr/share/zoneinfo")
    if not root.is_dir():
        return []
    return sorted(
        str(path.relative_to(root)) for path in root.rglob("*") if path.is_file()
    )
