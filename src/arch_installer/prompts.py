"""The only module allowed to call `input()`, and the only one that prints UI.

Prompt wording is a user-visible contract: someone who has run this installer
before knows what "Type 'yes' to continue" means and answers it without
reading. Rewording is not a free change.

Nothing here spawns a process. What the picker needs to know about the machine
is read by `run.py` and passed in, which keeps `input()` and `subprocess` in
different files and both of them out of `plan/`.

tests/test_layering.py asserts the containment. A stray `input()` in planning
code hangs an unattended install forever, on a tty nobody is watching.
"""

from __future__ import annotations

import getpass
import re

from .config import (
    DEFAULT_HOSTNAME,
    DEFAULT_KEYMAP,
    DEFAULT_ROOT_LABEL,
    DEFAULT_TIMEZONE,
    DEFAULT_USERNAME,
    Disk,
    SecondaryDisk,
)
from .packages import EDITORS

RED = "\033[0;31m"
GREEN = "\033[0;32m"
YELLOW = "\033[1;33m"
CYAN = "\033[0;36m"
BOLD = "\033[1m"
RESET = "\033[0m"

DISCLAIMER = """\
═══════════════════════════════════════════════════════════════════════════════
                              ⚠  DISCLAIMER  ⚠
═══════════════════════════════════════════════════════════════════════════════

This script is provided "AS IS", WITHOUT WARRANTY OF ANY KIND, express or
implied. It performs DESTRUCTIVE operations including partitioning and
formatting disks, installing system packages, and modifying bootloader and
system configuration.

By continuing you acknowledge that:
  • You are SOLELY RESPONSIBLE for any outcome, data loss, hardware issues,
    system instability or anything else.
  • You have reviewed the source code and understand what it does.
  • The author and contributors are NOT LIABLE for any damages of any kind
    arising from the use or inability to use this script.

The source is open and visible to you. Use at your own risk.

═══════════════════════════════════════════════════════════════════════════════"""

# Menu entries as "code  description". The code is what ends up in the Config;
# the description is what the user reads. One list of pairs rather than two
# lists indexed by the same number, because those drift -- and drift here means
# picking one keymap and getting another.
KEYMAPS: list[tuple[str, str]] = [
    ("us", "us        English (QWERTY)                    [default]"),
    ("de_CH", "de_CH     Swiss German  (QWERTZ + ä ö ü)"),
    ("fr_CH", "fr_CH     Swiss French  (QWERTZ + é à è)"),
    ("de", "de        German  (QWERTZ)"),
    ("fr", "fr        French  (AZERTY)"),
    ("it", "it        Italian / Swiss Italian"),
    ("es", "es        Spanish (QWERTY + ñ)"),
    ("pt", "pt        Portuguese (Portugal)"),
    ("br", "br        Portuguese (Brazil)"),
    ("ru", "ru        Russian (Cyrillic)"),
    ("pl", "pl        Polish"),
    ("nl", "nl        Dutch"),
    ("sv", "sv        Swedish"),
    ("ara", "ara       Arabic"),
    ("jp106", "jp106     Japanese"),
    ("kr106", "kr106     Korean"),
    ("custom", "custom    Enter manually"),
]

TIMEZONES: list[tuple[str, str]] = [
    ("Europe/Zurich", "Europe/Zurich     Switzerland          [default]"),
    ("Europe/London", "Europe/London     United Kingdom"),
    ("Europe/Paris", "Europe/Paris      France / Belgium"),
    ("Europe/Berlin", "Europe/Berlin     Germany / Austria"),
    ("Europe/Rome", "Europe/Rome       Italy"),
    ("Europe/Madrid", "Europe/Madrid     Spain"),
    ("Europe/Amsterdam", "Europe/Amsterdam  Netherlands"),
    ("Europe/Warsaw", "Europe/Warsaw     Poland"),
    ("Europe/Moscow", "Europe/Moscow     Russia"),
    ("America/New_York", "America/New_York  US Eastern"),
    ("America/Chicago", "America/Chicago   US Central"),
    ("America/Denver", "America/Denver    US Mountain"),
    ("America/Los_Angeles", "America/Los_Angeles US Pacific"),
    ("America/Sao_Paulo", "America/Sao_Paulo Brazil"),
    ("Asia/Tokyo", "Asia/Tokyo        Japan"),
    ("Asia/Shanghai", "Asia/Shanghai     China"),
    ("Asia/Kolkata", "Asia/Kolkata      India"),
    ("Asia/Dubai", "Asia/Dubai        UAE"),
    ("Australia/Sydney", "Australia/Sydney  Australia"),
    ("UTC", "UTC               UTC"),
    ("custom", "custom            Enter manually"),
]

LABEL = re.compile(r"^[a-zA-Z0-9_-]{1,16}$")
USERNAME = re.compile(r"^[a-z_][a-z0-9_-]*$")


class Aborted(Exception):
    """The user declined, or answered something the installer will not guess at."""


# ── Console ─────────────────────────────────────────────────────────────────


def info(message: str) -> None:
    print(f"{CYAN}[•]{RESET} {message}")


def success(message: str) -> None:
    print(f"{GREEN}[✓]{RESET} {message}")


def warn(message: str) -> None:
    print(f"{YELLOW}[!]{RESET} {message}")


def header(message: str) -> None:
    print(f"\n{BOLD}{CYAN}══ {message} ══{RESET}\n")


# ── Primitives ──────────────────────────────────────────────────────────────


def ask(prompt: str, default: str = "") -> str:
    """Read one line, falling back to `default` on an empty answer."""
    return input(prompt).strip() or default


def confirm(prompt: str, *, expect: str = "yes") -> bool:
    """Read one line and compare it to `expect`.

    Typed in full, never a bare y/N: every caller is about to destroy something.
    """
    return input(prompt).strip() == expect


def ask_secret(prompt: str) -> str:
    """Read a password without echoing it."""
    return getpass.getpass(prompt)


def choose(prompt: str, count: int, default: int = 1) -> int:
    """Read a 1-based menu selection, re-asking until it is one."""
    while True:
        answer = ask(prompt, str(default))
        if answer.isdigit() and 1 <= int(answer) <= count:
            return int(answer)
        warn(f"Enter a number between 1 and {count}")


# ── The flow ────────────────────────────────────────────────────────────────


def require_consent() -> None:
    """The gate. Everything destructive is downstream of this answer."""
    print(f"{BOLD}{YELLOW}")
    print(DISCLAIMER)
    print(RESET)
    print(
        f"{BOLD}Type {GREEN}yes{RESET}{BOLD} to accept and continue, "
        f"anything else to abort: {RESET}",
        end="",
    )
    if input().strip() != "yes":
        raise Aborted("Consent not given, aborting.")
    success("Consent recorded. Proceeding.")


def select_disk(disks: list[Disk], live: str) -> tuple[str, str]:
    """Pick the disk to install on, and the label its root gets.

    Returns (disk, root_label). The live ISO's own disk is filtered out where
    it can be identified; where it cannot, every disk is shown with a warning,
    because refusing to continue would strand anyone not booted from an ISO.
    """
    header("Disk Selection")

    installable = [d for d in disks if d.name != live]
    if not installable:
        warn("Auto-exclude failed, showing all disks. Do NOT select your USB drive.")
        installable = list(disks)
    if not installable:
        raise Aborted("No installable disks found")

    print("  Available disks:\n")
    for index, disk in enumerate(installable, start=1):
        if "nvme" in disk.name or disk.transport == "nvme":
            kind = f"{GREEN}NVMe{RESET}"
        elif disk.transport in ("sata", "ata"):
            kind = f"{YELLOW}SATA{RESET}"
        elif disk.transport == "usb":
            kind = f"{RED}USB {RESET}"
        else:
            kind = f"{CYAN}DISK{RESET}"
        print(
            f"  {CYAN}[{index}]{RESET} {disk.name:<15} {disk.size:>8}  "
            f"{kind}  {disk.model}"
        )

    print("")
    chosen = installable[
        choose(f"  Select disk number [1-{len(installable)}]: ", len(installable)) - 1
    ]

    print("")
    success(f"Selected: {chosen.name}  ({chosen.size}  {chosen.model})")
    sep = "p" if "nvme" in chosen.name or chosen.transport == "nvme" else ""
    kind = "NVMe" if sep else "SATA"
    info(
        f"{kind}. Partitions: {chosen.name}{sep}1  {chosen.name}{sep}2  "
        f"{chosen.name}{sep}3"
    )

    print("")
    # Asked again rather than replaced with the default: someone who typed
    # "Vault 101" wanted a name, and a silent "arch" is not the one they chose.
    while True:
        label = ask(
            f"  Label/name for root partition [{DEFAULT_ROOT_LABEL}]: ",
            DEFAULT_ROOT_LABEL,
        )
        if LABEL.match(label):
            break
        warn("Invalid label (max 16 chars: a-z, A-Z, 0-9, _, -)")
    success(f"Root label: {label}")
    return chosen.name, label


def select_secondary_disks(
    disks: list[Disk],
    primary: str,
    live: str,
    partitions: dict[str, list[str]],
    partition_info: dict[str, str],
) -> list[SecondaryDisk]:
    """Pick extra disks to auto-mount at boot.

    `partitions` and `partition_info` are what the machine already told
    `run.py`: which partitions each disk has, and how to describe one in the
    menu.
    """
    header("Secondary Disks (Optional)")
    info("These extra disks will be auto-mounted at boot via /etc/fstab.")
    info("Press Enter at the prompt to skip / finish.")
    print("")

    chosen: list[SecondaryDisk] = []
    while True:
        remaining = [
            d
            for d in disks
            if d.name not in (primary, live) and not _already_taken(d.name, chosen)
        ]
        if not remaining:
            info("No more disks available.")
            break

        print("  Remaining disks:")
        for index, disk in enumerate(remaining, start=1):
            print(
                f"    {CYAN}[{index}]{RESET} {disk.name:<15} {disk.size:>8}  "
                f"{disk.model}"
            )
        print(f"    {CYAN}[0]{RESET} Done, no (more) secondary disks")
        print("")

        answer = ask(f"  Add a secondary disk [0-{len(remaining)}]: ", "0")
        if answer == "0":
            break
        if not answer.isdigit() or not 1 <= int(answer) <= len(remaining):
            warn("Invalid choice")
            continue
        device = remaining[int(answer) - 1].name

        entry = _configure_secondary(device, partitions.get(device, []), partition_info)
        if entry is None:
            continue
        chosen.append(entry)

        print("")
        if entry.fs == "keep":
            success(
                f"Added: {entry.partition} → {entry.mount}  "
                f"(label: {entry.label}, keep existing FS)"
            )
        else:
            success(
                f"Added: {entry.device} → {entry.mount}  "
                f"(label: {entry.label}, format as {entry.fs})"
            )
        print("")

    print("")
    if chosen:
        success(f"Secondary disks configured: {len(chosen)}")
    else:
        info("No secondary disks configured.")
    return chosen


def _already_taken(device: str, chosen: list[SecondaryDisk]) -> bool:
    """Whether a disk is already spoken for, whole or by one of its partitions."""
    return any(s.device == device or s.partition.startswith(device) for s in chosen)


def _configure_secondary(
    device: str, partitions: list[str], partition_info: dict[str, str]
) -> SecondaryDisk | None:
    """One disk's worth of questions. None means "skip this disk"."""
    print("")
    info(f"Configuring {device}")
    print("    [1] Format the whole disk (wipes ALL data, creates 1 partition)")
    print("    [2] Mount an existing partition (preserves data)")
    mode = ask("  Choose [1/2]: ")

    partition = ""
    if mode == "1":
        print("")
        print("    [1] ext4")
        print("    [2] btrfs")
        choice = ask("  Filesystem [1/2]: ")
        if choice == "1":
            fs = "ext4"
        elif choice == "2":
            fs = "btrfs"
        else:
            warn("Invalid filesystem, skipping disk")
            return None
    elif mode == "2":
        if not partitions:
            warn(f"No partitions on {device}, choose option [1] to format")
            return None
        print("")
        print(f"  Partitions on {device}:")
        for index, part in enumerate(partitions, start=1):
            print(
                f"    {CYAN}[{index}]{RESET} {part:<20} {partition_info.get(part, '')}"
            )
        answer = ask(f"  Choose partition [1-{len(partitions)}]: ")
        if not answer.isdigit() or not 1 <= int(answer) <= len(partitions):
            warn("Invalid partition, skipping disk")
            return None
        partition = partitions[int(answer) - 1]
        fs = "keep"
    else:
        warn("Invalid choice, skipping disk")
        return None

    while True:
        label = ask("  Label/name for this disk (e.g. 'data'): ")
        if LABEL.match(label):
            break
        warn("Invalid label (max 16 chars: a-z, A-Z, 0-9, _, -)")

    while True:
        mount = ask(f"  Mount point [/mnt/{label}]: ", f"/mnt/{label}")
        try:
            return SecondaryDisk(
                label=label,
                mount=mount,
                fs=fs,
                device="" if fs == "keep" else device,
                partition=partition,
            )
        except ValueError:
            # SecondaryDisk holds the rule, so there is one definition of what
            # a usable mount point is and it is the one an unattended config
            # is checked against too.
            warn(
                "Mount point must be absolute, free of '..', and not a system "
                "path. Use /mnt/<name> or /data/<name>."
            )


def collect_identity(
    known_keymaps: list[str], known_timezones: list[str]
) -> dict[str, str]:
    """Hostname, username, keymap and timezone.

    Locale is absent on purpose: it is a `Config` default, and one more
    question in an already long sequence buys very little.
    """
    header("User & Hostname")

    hostname = ask(f"  Hostname [{DEFAULT_HOSTNAME}]: ", DEFAULT_HOSTNAME)

    username = DEFAULT_USERNAME
    while True:
        answer = ask(f"  Username [{username}]: ", username)
        if USERNAME.match(answer) and len(answer) <= 32:
            username = answer
            break
        warn(
            "Invalid username. Use lowercase letters, digits, _, -. Must start "
            "with letter or underscore. Max 32 chars."
        )
        username = DEFAULT_USERNAME

    print("")
    success(f"Hostname: {hostname}")
    success(f"Username: {username}")

    print("")
    header("Keyboard Layout")
    keymap = _choose_or_type(
        KEYMAPS,
        "  Common keyboard layouts:",
        "  Enter keymap code (e.g. de-latin1, fr-pc): ",
        known=known_keymaps,
        fallback=DEFAULT_KEYMAP,
        noun="keymap",
        browse="Run 'localectl list-keymaps' for the full list.",
    )
    success(f"Keymap: {keymap}")

    print("")
    header("Timezone")
    timezone = _choose_or_type(
        TIMEZONES,
        "  Common timezones:",
        "  Enter timezone (e.g. Europe/Zurich, America/New_York): ",
        known=known_timezones,
        fallback=DEFAULT_TIMEZONE,
        noun="timezone",
        browse="Browse with: ls /usr/share/zoneinfo/",
    )
    success(f"Timezone: {timezone}")

    return {
        "hostname": hostname,
        "username": username,
        "keymap": keymap,
        "timezone": timezone,
    }


def _choose_or_type(
    menu: list[tuple[str, str]],
    title: str,
    custom_prompt: str,
    *,
    known: list[str],
    fallback: str,
    noun: str,
    browse: str,
) -> str:
    """A short menu with "custom" at the bottom, validated against `known`.

    A mistyped keymap or timezone is not caught until first boot, when the
    keyboard is wrong and nobody remembers why. So a custom answer is checked
    against what the system actually has, and near misses are offered back.
    """
    print(title)
    for index, (_, description) in enumerate(menu, start=1):
        print(f"    {CYAN}[{index:2d}]{RESET} {description}")
    print("")

    code = menu[choose("  Selection [1]: ", len(menu)) - 1][0]
    if code != "custom":
        return code

    while True:
        answer = ask(custom_prompt)
        if not answer:
            warn(f"No input, keeping default '{fallback}'")
            return fallback
        if answer in known:
            return answer

        warn(f"'{answer}' is not a valid {noun}.")
        suggestions = [k for k in known if answer.lower() in k.lower()][:10]
        if suggestions:
            info("Did you mean:")
            for suggestion in suggestions:
                print(f"      {suggestion}")
        else:
            info(f"No similar {noun}s found. {browse}")
        print("")


def collect_passwords(username: str) -> tuple[str, str]:
    """Root and user passwords, in that order.

    Returned rather than stored on the `Config`: a Config is printed by
    --dry-run, written to a file for --unattended and committed next to a QEMU
    fixture. A password belongs in none of those.
    """
    header("Set Passwords")
    root = _ask_password("  Set ROOT password:")
    print("")
    user = _ask_password(f"  Set password for {username}:")
    success("Passwords captured")
    return root, user


def _ask_password(heading: str) -> str:
    print(f"{YELLOW}{heading}{RESET}")
    while True:
        first = ask_secret("    Password: ")
        second = ask_secret("    Confirm:  ")
        if not first:
            print("    Empty password not allowed.")
            continue
        if first == second:
            return first
        print("    Passwords do not match, try again.")


def confirm_wipe(disk: str) -> None:
    """The last question before the disk is destroyed."""
    header(f"Partitioning {disk}")
    warn(f"This will DESTROY all data on {disk}")
    if not confirm("  Type 'yes' to continue: "):
        raise Aborted("Aborted")


def select_editors() -> tuple[str, ...]:
    """Pick one or more editors. The first chosen becomes $EDITOR.

    Accepts "1", "1 3", "1,3" and "all". An answer with no valid number in it
    falls back to the default rather than installing nothing -- a machine with
    no editor is a machine you cannot fix from.
    """
    header("Code Editor")
    print("  Available editors:")
    for index, editor in enumerate(EDITORS, start=1):
        print(f"    {CYAN}[{index}]{RESET} {editor.name}")
    print("")
    info("Enter numbers separated by spaces or commas, or 'all'.")
    answer = ask("  Selection [1]: ", "1")

    if answer.strip().lower() == "all":
        chosen = list(range(1, len(EDITORS) + 1))
    else:
        chosen = []
        for token in answer.replace(",", " ").split():
            if token.isdigit() and 1 <= int(token) <= len(EDITORS):
                chosen.append(int(token))
            else:
                warn(f"Invalid selection '{token}', skipping")

    if not chosen:
        warn("No valid selection, defaulting to VS Code")
        chosen = [1]

    # De-duplicated, order preserved: "1 1 3" installs two editors, not three,
    # and the first is still the one EDITOR points at.
    seen: list[str] = []
    for index in chosen:
        package = EDITORS[index - 1].package
        if package not in seen:
            seen.append(package)
    success(f"Editor(s) selected. Primary: {EDITORS[chosen[0] - 1].command}")
    return tuple(seen)


def select_wheel(names: list[str], detected: int) -> int:
    """Pick a racing wheel, or none. Returns a 1-based index, 0 for none.

    Asked whether or not one is plugged in, because usually none is: the wheel
    lives on a desk the machine has not been carried to yet. `detected` is the
    1-based index of a wheel found on the bus, or 0, and only sets the default.
    """
    header("Racing Wheel (optional)")
    if detected:
        success(f"Detected: {names[detected - 1]}")
    print(f"    {CYAN}[0]{RESET} No wheel")
    for index, name in enumerate(names, start=1):
        print(f"    {CYAN}[{index}]{RESET} {name}")
    print("")
    info(
        "Installs the force feedback driver where one is needed, plus jstest "
        "and evtest. The wheel does not need to be plugged in."
    )
    while True:
        answer = ask(f"  Wheel [{detected}]: ", str(detected))
        if answer.isdigit() and 0 <= int(answer) <= len(names):
            return int(answer)
        warn(f"Enter a number between 0 and {len(names)}")


def confirm_replug() -> None:
    """Wait for the wheel to be replugged, so the new driver can claim it."""
    warn("Unplug and replug the wheel so the new driver claims it.")
    ask("  Press Enter once done: ")


def confirm_secondary_wipe(device: str) -> None:
    """The same question, per extra disk that is being formatted.

    Asked up front rather than when the wipe runs: by then the primary disk
    is already gone, so an answer of "no" at that point leaves someone with
    neither their data nor a system.
    """
    warn(f"About to WIPE {device}. All data will be lost")
    if not confirm(f"  Type 'yes' to wipe {device}: "):
        raise Aborted("Aborted by user")
