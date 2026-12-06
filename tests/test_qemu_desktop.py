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

It answers the way a person did on real hardware: Enter for every question,
except yes when HyDE's installer offers to reboot at the end. That yes ended
the run there, and the shell config, the wheel and the auto-launch, which
used to come after HyDE, never ran. So the machine reboots partway, and the
report comes from the boot after, about whatever the run left behind.

Four pieces of scaffolding go onto the target, and all are named here because
none belongs on a real machine.

The account gets passwordless sudo. An unattended install sets no password at
all, by design -- a config file carries none -- so `sudo` in the post stage
would sit at a prompt that nothing is going to answer.

The answers come from `ANSWER`, which runs the stage in a pseudo-terminal and
reads what it prints. A pipe of answers cannot do it: HyDE's timed prompts read
one keystroke at a time, and the yes has to reach the one prompt that wants it.

And a polkit rule lets the account reboot. A person at the console is in an
active session, which polkit allows; a system service is in none, and without
the rule `systemctl reboot` asks for a password instead.

And the account lingers, so its user manager and /run/user/<uid> exist from
boot, as they do for someone logged in at the console. A system service gets
neither, and HyDE's theme step dies without a runtime directory -- before it
ever offers the reboot.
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

# What HyDE's installer prints when it was told yes and is about to reboot.
HYDE_REBOOTS = "Rebooting system"

# A person at the keyboard, as far as setup.sh can tell. Runs the command in a
# pseudo-terminal, copies everything it prints to stdout, and answers:
#
#   yes, to HyDE's closing "reboot the system?", which is what was answered on
#   the machine that found the bug;
#   Enter, to one of HyDE's timed prompts, the moment it appears. They redraw a
#   countdown every second, so they never go quiet;
#   all, to HyDE's "Select dots to deploy", which refuses an empty answer;
#   Enter, to anything else that ends like a prompt and has been quiet for a
#   few seconds. Ours, pacman's and yay's.
#
# Never a password. Scaffolding broke if one is asked for, so the run stops
# there and says so, rather than failing three times and carrying on. Nor the
# same answer forever: a prompt that keeps refusing it would otherwise spin
# until the two-hour ceiling, printing all the while, so no stall is noticed.
ANSWER = r"""#!/usr/bin/env python3
import os, pty, re, select, sys, time

REBOOT = b"Do you want to reboot the system"
PASSWORD = b"password for "
DOTS = b"Select dots to deploy"
COUNTDOWN = re.compile(rb"\(\d+s\) : $")
PROMPT = re.compile(rb"[:?\]] *$")
ANSI = re.compile(rb"\x1b\[[0-9;?]*[a-zA-Z]")
QUIET = 3
# The same prompt answered this many times running, with next to nothing
# printed in between, is a prompt refusing the answer. Five installs in a row
# each asking "Proceed?" print plenty between their questions.
LOOPING = 5
LITTLE = 512

pid, fd = pty.fork()
if pid == 0:
    os.execvp(sys.argv[1], sys.argv[1:])

def give_up(why, code):
    print(f"\nANSWER-GAVE-UP: {why}", flush=True)
    os.kill(pid, 15)
    sys.exit(code)


seen, last, previous, repeats, since = b"", time.monotonic(), b"", 0, 0
while True:
    ready, _, _ = select.select([fd], [], [], 1)
    if ready:
        try:
            chunk = os.read(fd, 65536)
        except OSError:
            break
        if not chunk:
            break
        os.write(1, chunk)
        seen, last = (seen + chunk)[-4096:], time.monotonic()
        since += len(chunk)
    line = ANSI.sub(b"", re.split(rb"[\r\n]", seen)[-1])
    if PASSWORD in line:
        give_up("asked for a password", 97)
    if REBOOT in seen:
        os.write(fd, b"y\n")
    elif DOTS in line:
        os.write(fd, b"all\n")
    elif COUNTDOWN.search(line):
        os.write(fd, b"\n")
    elif time.monotonic() - last > QUIET and PROMPT.search(line):
        os.write(fd, b"\n")
    else:
        continue
    seen, last = b"", time.monotonic()
    prompt = COUNTDOWN.sub(b"", line).strip()
    repeats = repeats + 1 if prompt == previous and since < LITTLE else 1
    previous, since = prompt, 0
    if repeats >= LOOPING:
        give_up(f"answered the same prompt {repeats} times: {prompt[-120:]!r}", 98)

_, status = os.waitpid(pid, 0)
sys.exit(os.waitstatus_to_exitcode(status))
"""

# Runs on the installed system, as the user, on every boot. The first boot
# deploys, and is expected to end in HyDE's reboot. The boot after reports on
# what that left; so does the first, if no reboot came.
DEPLOY = f"""\
#!/usr/bin/env bash
export HOME=/home/{USERNAME}
cd "$HOME" || exit 1

started="$HOME/.qemu-deploy-started"
if [ ! -e "$started" ]; then
    touch "$started"
    python3 /usr/local/bin/qemu-answer bash "$HOME/setup.sh"
    echo "DESKTOP-EXIT $?"
fi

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
# compositor. Looked for where a login zsh reads it, which is $ZDOTDIR once
# HyDE's ~/.zshenv has set it, rather than at a fixed path.
zdotdir=$(zsh -l -c 'echo "${{ZDOTDIR:-$HOME}}"' 2>/dev/null </dev/null)
say zprofile_tty1 "$(grep -c tty1 "${{zdotdir:-$HOME}}/.zprofile" 2>/dev/null)"

say docker_group "$(id -nG {USERNAME} | grep -qw docker && echo yes || echo no)"
say docker_enabled "$(systemctl is-enabled docker 2>/dev/null)"

echo "{DONE}"
"""

DEPLOY_UNIT = f"""\
[Unit]
Description=Deploy the desktop, the way the closing message tells a person to
After=multi-user.target qemu-verify.service network-online.target user@1000.service
Wants=network-online.target user@1000.service

[Service]
Type=oneshot
User={USERNAME}
WorkingDirectory=/home/{USERNAME}
TimeoutStartSec=infinity
ExecStart=/usr/local/bin/qemu-desktop
# What a login session would have set. 1000 is the first account useradd makes,
# which on a fresh install is this one.
Environment=XDG_RUNTIME_DIR=/run/user/1000
Environment=DBUS_SESSION_BUS_ADDRESS=unix:path=/run/user/1000/bus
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
    # verifypw=any: `sudo -v`, which HyDE's package step runs first, otherwise
    # still wants a password, because %wheel matches the account too and its
    # entry is not NOPASSWD.
    printf '{USERNAME} ALL=(ALL) NOPASSWD: ALL\\nDefaults:{USERNAME} verifypw=any\\n' \\
        > /mnt/etc/sudoers.d/99-qemu-test
    chmod 440 /mnt/etc/sudoers.d/99-qemu-test

    arch-chroot /mnt pacman -S --noconfirm --needed polkit
    cat > /mnt/etc/polkit-1/rules.d/99-qemu-test.rules <<'RULE'
polkit.addRule(function(action, subject) {{
    if (action.id.indexOf("org.freedesktop.login1.reboot") == 0 &&
        subject.user == "{USERNAME}") {{
        return polkit.Result.YES;
    }}
}});
RULE

    # What `loginctl enable-linger` writes, which needs a running logind.
    mkdir -p /mnt/var/lib/systemd/linger
    touch /mnt/var/lib/systemd/linger/{USERNAME}

    curl -fsS -o /mnt/usr/local/bin/qemu-answer http://@HOST@:@PORT@/answer.py
    chmod +x /mnt/usr/local/bin/qemu-answer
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
        ("answer.py", ANSWER),
        ("qemu-desktop.service", DEPLOY_UNIT),
    ),
    disk_size=DISK,
    memory=MEMORY,
    cpus=CPUS,
    headroom=HEADROOM,
    boot_until=DONE,
    boot_timeout=DEPLOY_TIMEOUT,
    boot_stall=DEPLOY_STALL,
    boots=2,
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
    # The scenario itself: HyDE was told yes and took the machine down. A run
    # that never got that far, or a stray Enter that answered no, fails here
    # rather than passing on a path nobody took.
    assert HYDE_REBOOTS in booted, tail(booted, 120)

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

    zprofile = report.get("zprofile_tty1") or "0"
    assert int(zprofile) >= 1, f"no auto-launch where a login zsh reads it: {zprofile}"

    # Every question came before HyDE's installer, so none was lost with it.
    asked = booted.split(HYDE_REBOOTS, 1)[0]
    assert "Racing Wheel" in asked, "the wheel question was never asked"

    # A 40 GB image nobody is going to look at. A failure never gets here.
    discard_images(ran.work)
