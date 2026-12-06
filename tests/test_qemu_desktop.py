"""The desktop layer, on a machine this suite installed a minute earlier.

    pytest -m desktop

Separate from `test_qemu.py`, and excluded separately, because it is a
different order of cost: an install, then a first boot that clones HyDE, builds
yay from the AUR and runs somebody else's installer. Reckon on most of an hour
and roughly 15 GB.

What it is for: `post` is the half of this repo that no test could reach. It
runs as the user, on the installed system, after the reboot, and every other
test of it asserts a plan. This runs the plan, against the real AUR and the
real HyDE, and then asks the machine what it ended up with.

Two pieces of scaffolding go onto the target, and both are named here because
neither belongs on a real machine.

The account gets passwordless sudo. An unattended install sets no password at
all, by design -- a config file carries none -- so `sudo` in the post stage
would sit at a prompt that nothing is going to answer.

And the stage is fed answers on stdin: one line for the editor question, then
empty lines for whatever HyDE's own installer asks. That is a person holding
down Enter, which is the same thing the defaults are for.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest
from test_qemu import (
    HOSTNAME,
    INSTALLED,
    USERNAME,
    Case,
    discard_images,
    perform,
    reported,
    requires_qemu,
    tail,
)

if TYPE_CHECKING:
    from pathlib import Path

pytestmark = pytest.mark.desktop

DONE = "DESKTOP-DONE"
DEPLOYED = "DESKTOP-EXIT 0"

# HyDE pulls a desktop down: Hyprland, a display manager, fonts, themes, and
# the AUR build trees for the rest. None of these numbers is what an install
# needs, and all of them are why this test is not in with the others.
DISK = "40G"
MEMORY = "6G"
CPUS = "4"
HEADROOM = 30 * 1024**3
DEPLOY_TIMEOUT = 7200
# A deploy that has said nothing for twenty minutes is not working, it is
# waiting. Package builds print constantly; a prompt prints once.
DEPLOY_STALL = 1200

UNATTENDED = f"""\
disk = "/dev/vda"
efi = true
hostname = "{HOSTNAME}"
username = "{USERNAME}"
swap = "4G"
root_label = "arch"
"""

# Runs on the installed system, as the user, on its first boot. The pipe is the
# answers: `1` picks the first editor, and the empty lines after it take the
# default for every question HyDE's installer asks after that.
DEPLOY = f"""\
#!/usr/bin/env bash
export HOME=/home/{USERNAME}
cd "$HOME" || exit 1

{{ echo 1; yes ''; }} | bash "$HOME/setup.sh"
echo "DESKTOP-EXIT $?"

say() {{ echo "VERIFY $1=$2"; }}
installed() {{ pacman -Qq "$1" >/dev/null 2>&1 && echo yes || echo no; }}

say yay "$(command -v yay >/dev/null && echo yes || echo no)"
say hyprland "$(installed hyprland)"
say editor "$(installed visual-studio-code-bin)"
say starship "$(installed starship)"

say hyde_checkout "$([ -d "$HOME/HyDE/.git" ] && echo yes || echo no)"
say hyde_ref "$(git -C "$HOME/HyDE" rev-parse --abbrev-ref HEAD 2>/dev/null)"
say hypr_config "$([ -d "$HOME/.config/hypr" ] && echo yes || echo no)"
# HyDE overwrites ~/.config wholesale, so the backup taken before it ran is the
# only copy of whatever was there.
say config_backups "$(ls -d "$HOME"/.config.backup-* 2>/dev/null | wc -l)"

zshrc="$HOME/.config/zsh/.zshrc"
say zshrc_block "$(grep -c 'user-shell-config' "$zshrc" 2>/dev/null)"
# Exactly one. The line is deleted and rewritten rather than appended, so a
# second deploy cannot leave two of them disagreeing.
say editor_lines "$(grep -c '^export EDITOR=' "$zshrc" 2>/dev/null)"
say editor_command "$(sed -n 's/^export EDITOR=//p' "$zshrc" 2>/dev/null | head -1)"

# The auto-launch is gated on TTY1, so an ssh login does not try to start a
# compositor.
say zprofile_tty1 "$(grep -c tty1 "$HOME/.config/zsh/.zprofile" 2>/dev/null)"

say docker_group "$(id -nG {USERNAME} | grep -qw docker && echo yes || echo no)"
say docker_enabled "$(systemctl is-enabled docker 2>/dev/null)"

echo "{DONE}"
"""

DEPLOY_UNIT = f"""\
[Unit]
Description=Deploy the desktop, the way the closing message tells a person to
After=multi-user.target qemu-verify.service network-online.target
Wants=network-online.target

[Service]
Type=oneshot
User={USERNAME}
WorkingDirectory=/home/{USERNAME}
TimeoutStartSec=infinity
ExecStart=/usr/local/bin/qemu-desktop
# systemd opens the port as root and hands it over. The deploy runs as the
# user, and /dev/ttyS1 is root:uucp 660, so a script redirecting itself there
# gets a permission error and carries on with its output in the journal --
# which from outside the machine looks exactly like a deploy that hung.
#
# ttyS1 rather than the console: nothing in the guest owns it. Writing to the
# console instead does not fail, it stops, when the getty there re-initialises
# the line under a background process group and the next write takes SIGTTOU.
StandardOutput=tty
StandardError=tty
TTYPath=/dev/ttyS1

[Install]
WantedBy=multi-user.target
"""

# Runs in the ISO, once the install has succeeded, against the target at /mnt.
SCAFFOLDING = f"""\
    printf '{USERNAME} ALL=(ALL) NOPASSWD: ALL\\n' \\
        > /mnt/etc/sudoers.d/99-qemu-test
    chmod 440 /mnt/etc/sudoers.d/99-qemu-test

    curl -fsS -o /mnt/usr/local/bin/qemu-desktop http://@HOST@:@PORT@/desktop.sh
    chmod +x /mnt/usr/local/bin/qemu-desktop
    curl -fsS -o /mnt/etc/systemd/system/qemu-desktop.service \\
        http://@HOST@:@PORT@/qemu-desktop.service
    arch-chroot /mnt systemctl enable qemu-desktop.service
"""

DESKTOP = Case(
    name="desktop",
    efi=True,
    toml=UNATTENDED,
    after_install=SCAFFOLDING,
    extra_payload=(
        ("desktop.sh", DEPLOY),
        ("qemu-desktop.service", DEPLOY_UNIT),
    ),
    disk_size=DISK,
    memory=MEMORY,
    cpus=CPUS,
    headroom=HEADROOM,
    boot_until=DONE,
    boot_timeout=DEPLOY_TIMEOUT,
    boot_stall=DEPLOY_STALL,
    expected={},
)


@requires_qemu
def test_the_desktop_deploys_on_the_system_that_was_just_installed(
    tmp_path: Path,
) -> None:
    """`bash ~/setup.sh`, run for real, on a machine that was just built.

    Every other test of the post-install layer asserts a plan. This one finds
    out whether HyDE still clones, whether yay still builds, and whether the
    edits this repo makes to the config HyDE lays down still land on files that
    exist by the names it expects.
    """
    ran = perform(DESKTOP, tmp_path)
    install, booted = ran.install, ran.booted

    assert INSTALLED in install, tail(install)
    assert DONE in booted, tail(booted, 120)
    assert DEPLOYED in booted, tail(booted, 120)
    assert "Setup complete" in booted, tail(booted, 120)

    report = reported(booted)
    expected = {
        "yay": "yes",
        "hyprland": "yes",
        "editor": "yes",
        "starship": "yes",
        "hyde_checkout": "yes",
        "hypr_config": "yes",
        "config_backups": "1",
        "zshrc_block": "1",
        # One EDITOR line, pointing at the editor that was picked.
        "editor_lines": "1",
        "editor_command": "code",
        "docker_group": "yes",
        "docker_enabled": "enabled",
    }
    for key, value in expected.items():
        assert report.get(key) == value, f"{key}: {report.get(key)!r}\n{tail(booted)}"

    assert int(report["zprofile_tty1"]) >= 1, report.get("zprofile_tty1")

    # A 40 GB image nobody is going to look at. A failure never gets here.
    discard_images(ran.work)
