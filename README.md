# arch-script

> Opinionated, interactive Arch Linux installer. Hyprland (via HyDE), NVIDIA-friendly, developer focused.

[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)
[![Platform: Arch Linux](https://img.shields.io/badge/Platform-Arch%20Linux-1793D1?logo=archlinux&logoColor=white)](https://archlinux.org/)
[![Python: 3.11+](https://img.shields.io/badge/Python-3.11%2B-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![Desktop: Hyprland](https://img.shields.io/badge/Desktop-Hyprland-5E81AC)](https://hyprland.org/)

---

## Table of Contents

- [Overview](#overview)
- [Features](#features)
- [Requirements](#requirements)
- [Quick Start](#quick-start)
- [Configuration](#configuration)
- [What Gets Installed](#what-gets-installed)
- [Post-Install Setup](#post-install-setup)
- [Tests](#tests)
- [Disclaimer](#disclaimer)
- [License](#license)

---

## Overview

`arch_installer` takes a fresh Arch Linux live ISO from boot to a fully
configured Hyprland desktop. It handles the common pain points of an Arch
install: NVIDIA + Wayland quirks, multi-disk layouts, secondary data drives,
hybrid GPU laptops, and a sane post-install bootstrap.

It is interactive — disk, hostname, keymap, timezone, passwords, optional
secondary disks — with explicit warnings before destructive actions, and it can
be driven from a config file instead.

It is also **inspectable before it runs**. `--dry-run` prints every command the
install would issue, in order, each with the reason it exists:

```
# Erase every existing filesystem signature on /dev/nvme0n1  [DESTRUCTIVE]
wipefs -af /dev/nvme0n1
# Create a GPT table on /dev/nvme0n1 with 3 partitions  [DESTRUCTIVE]
parted -s /dev/nvme0n1 mklabel gpt mkpart ESP fat32 1MiB 513MiB set 1 esp on ...
```

That is not a summary of what it does — it is the plan it will execute. Nothing
runs that is not on that list.

## Features

- **Interactive disk picker** with auto-detection of the live USB and exclusion from the candidate list.
- **Optional secondary disks**, formatted (`ext4` / `btrfs`) or mounted as-is, auto-added to `/etc/fstab` with `nofail`.
- **GPU auto-detection** for NVIDIA, AMD, and Intel. Hybrid laptops get both stacks.
- **NVIDIA + Wayland** handled end to end: DKMS module, `nvidia_drm.modeset=1`, mkinitcpio MODULES wiring.
- **UEFI and BIOS/Legacy** boot supported.
- **HyDE desktop** installed and pre-configured (Hyprland, Waybar, Rofi, Mako, Kitty, swww, hyprlock, hypridle).
- **Editor picker** at install time (VS Code, VSCodium, Zed, Emacs, Sublime).
- **Dev toolchain** on the host (Docker, Python, git, jq, yq), language runtimes go in containers.
- **Modern shell** stack: zsh + zinit + Starship + eza, bat, fd, ripgrep, fzf, zoxide, btop.
- **Secret Service** wired via gnome-keyring + PAM auto-unlock, so VS Code, Chromium, etc. get a working keyring.
- **Racing wheel force feedback**, by USB id, for wheels the kernel does not drive on its own.
- **`--dry-run` and `--config`**, so an install can be reviewed, scripted, or repeated.
- **Disclaimer + consent gate** before any destructive action.

## Requirements

- A booted Arch Linux live ISO (USB or VM).
- Active internet connection.
- Root shell.
- At least one installable disk that is not the live USB.
- Python 3.11+. The Arch ISO has it, as a dependency of `archinstall` rather
  than in its own right; if it is ever missing, `pacman -Sy python`.

## Quick Start

From the Arch live environment, as root:

```bash
pacman -Sy --noconfirm git
git clone https://github.com/IsaccoSordo/arch-script
cd arch-script

# See exactly what it would do
PYTHONPATH=src python3 -m arch_installer --dry-run

# Do it
PYTHONPATH=src python3 -m arch_installer
```

It prompts for consent, then walks through:

1. Disk selection (primary + optional secondary disks).
2. Hostname, username, keymap, timezone.
3. Root and user passwords.
4. Both wipe confirmations — every question is asked before anything is
   destroyed, so a typo or a Ctrl-C cannot leave a wiped disk and no system.

Then it partitions, installs the base system, configures the new system through
`arch-chroot`, and copies itself onto the target so the desktop layer survives
the reboot.

When it finishes:

```bash
umount -R /mnt
reboot
# After reboot, log in as your user, then:
bash ~/setup.sh
```

## Configuration

Every answer the prompts collect can come from a TOML file instead, which is
what makes an unattended install possible:

```toml
disk = "/dev/nvme0n1"
efi = true
hostname = "archbox"
username = "user"
timezone = "Europe/Zurich"
locale = "en_US.UTF-8"
keymap = "us"
swap = "8G"          # "0" for no swap partition at all
root_label = "arch"
gpus = ["nvidia"]    # omit to detect; empty installs mesa

[[secondary]]
device = "/dev/sdb"
label = "data"
mount = "/data"
fs = "ext4"          # ext4 | btrfs | keep
```

```bash
PYTHONPATH=src python3 -m arch_installer --config install.toml --dry-run
PYTHONPATH=src python3 -m arch_installer --config install.toml
```

| Key | Default | Purpose |
| :--- | :--- | :--- |
| `disk` | (required) | Target disk, e.g. `/dev/nvme0n1` |
| `efi` | (required) | `true` for UEFI, `false` for BIOS/Legacy |
| `hostname` | `archbox` | System hostname |
| `username` | `user` | Primary user (wheel group) |
| `timezone` | `Europe/Zurich` | Timezone, validated against zoneinfo |
| `locale` | `en_US.UTF-8` | System locale |
| `keymap` | `us` | Console keymap |
| `swap` | `8G` | Swap partition size, `0` to skip |
| `root_label` | `arch` | Filesystem label for the root partition |
| `gpus` | (detected) | Any of `nvidia`, `amd`, `intel` |

A config file carries no passwords and never will: they go straight into the
`stdin` of the two `chpasswd` calls, because `/proc/<pid>/cmdline` is
world-readable and `--dry-run` prints every argv in full.

## What Gets Installed

Every package name lives in
[src/arch_installer/data/packages.toml](src/arch_installer/data/packages.toml),
and `pytest` resolves each of them against live Arch repos and the AUR.

**Base system** (via `pacstrap`):
`base`, `base-devel`, `linux`, `linux-firmware`, `linux-headers`,
`networkmanager`, `git`, `curl`, `wget`, `zsh`, `python`.

**GPU drivers** (only the ones detected):
- NVIDIA: `nvidia-dkms`, `nvidia-utils`, `lib32-nvidia-utils`, `nvidia-settings`, `libva-nvidia-driver`.
- AMD: `mesa`, `lib32-mesa`, `vulkan-radeon`, `lib32-vulkan-radeon`, `xf86-video-amdgpu`.
- Intel: `mesa`, `lib32-mesa`, `vulkan-intel`, `lib32-vulkan-intel`, `intel-media-driver`.
- None detected: `mesa`, which covers a virtual machine.

**Bootloader**: GRUB (with `efibootmgr` on UEFI).

**After the reboot**, `~/setup.sh` adds:
- `yay` (AUR helper).
- Dev: `docker`, `docker-compose`, `docker-buildx`, `python`, `python-pip`, `jq`, `yq`.
- Editor of your choice (VS Code default).
- Shell: `starship`, `eza`, `bat`, `fd`, `ripgrep`, `fzf`, `zoxide`, `btop`, `fastfetch`.
- Apps: `firefox`, `thunar` (+ plugins), `mpv`, `imv`, `gnome-keyring`, `libsecret`.
- HyDE (Hyprland desktop, theme switcher, dotfiles).
- gnome-keyring PAM auto-unlock for SDDM and TTY login.
- zinit, aliases, Starship init wired into HyDE's `ZDOTDIR`.
- TTY1 auto-launch of Hyprland via `uwsm` (fallback to bare `Hyprland`).

## Post-Install Setup

After the first reboot, log in as the user you created, then:

```bash
bash ~/setup.sh              # deploy the desktop
bash ~/setup.sh --dry-run    # print what it would do, run nothing
```

This is interactive: you pick your editor(s), and HyDE's own installer runs
with its own prompts (say **YES** when it asks about NVIDIA, defaults are fine
otherwise).

It is safe to run again. Every step is guarded, so a run that failed halfway
can be fixed and repeated without duplicating anything.

HyDE tracks `master` by default, deliberately — Arch rolls, Hyprland moves, and
a frozen desktop config eventually stops matching the compositor underneath it.
Pin it when reproducibility matters more:

```bash
HYDE_REF=v26.7.4 bash ~/setup.sh
```

Afterwards the installed Hyprland is checked against the config format HyDE
actually deployed, because that mismatch fails silently and looks like a black
screen with a cursor on the next boot.

### Racing wheel (optional)

If a racing wheel is plugged in, the installer offers to set it up. With
nothing plugged in it says so and moves on without asking — the step never
blocks a run.

Force feedback on Linux is not uniform: some wheels are plug-and-play, some are
claimed by no in-tree driver at all and land on `hid-generic` with no forces
whatsoever, and some work in-tree but implement only a fraction of the FF API.
The wheel is identified by USB id and gets what that model actually needs:

| Wheels | Driver | Source |
| :--- | :--- | :--- |
| Logitech G923 (PlayStation + Xbox) | `logitech-trueforce` | AUR — force feedback *and* TrueForce; the PS edition has no in-tree support at all |
| Logitech G29, G27, G25, DFGT, MOMO, Driving Force | `new-lg4ff` | AUR — far more of the FF API than in-tree |
| Logitech G920, G Pro | `hid-logitech-hidpp` | in-tree, nothing installed |
| Thrustmaster T248, T300RS, TX, TS-XV | `hid-tmff2` | AUR |
| Thrustmaster (older) | `hid-tmff` | in-tree |
| Fanatec CSL / DD / ClubSport / Podium | `hid-fanatecff` | AUR |
| Simagic Alpha / EVO | `simagic-ff` | AUR |
| Moza, Cammus, Asetek, PXN, Simucube, VRS, FFBeast, OpenFFBoard | `hid-universal-pidff` | in-tree on 6.15+, AUR below that |

It also installs `jstest`/`evtest` for testing axes and forces, adds Oversteer
for Logitech wheels, then prompts you to replug and verifies force feedback
actually came up.

Device mapping follows the compatibility table at
[JacKeTUs/linux-steering-wheels](https://github.com/JacKeTUs/linux-steering-wheels).

Reboot once more. Hyprland will launch automatically. Key HyDE shortcuts:

- `SUPER + Return`: terminal
- `SUPER + Space`: app launcher
- `SUPER + H`: keybind cheatsheet
- `SUPER + Shift + T`: theme switcher
- `SUPER + Shift + W`: wallpaper picker

## Tests

```bash
pip install '.[dev]'
ruff check . && ruff format --check . && mypy && pytest
```

The installer turns a config into a list of commands before it runs any of
them, and that list is a pure function of the config — no disk, no clock, no
prompting. So the destructive path is asserted directly, with no mock and no
fixture:

```python
steps = plan_partitions(Config(disk="/dev/nvme0n1", efi=True, swap="8G"))
assert [s.argv for s in steps] == [["wipefs", "-af", "/dev/nvme0n1"], ...]
```

`pytest -m qemu` is the slow one: it boots an Arch ISO in a virtual machine,
installs unattended, and then boots the disk that came out.

Details in [tests/README.md](tests/README.md).

## Disclaimer

This installer is provided **AS IS**, without warranty of any kind. It performs
**DESTRUCTIVE** operations including partitioning, formatting, package
installation, and bootloader changes.

By running it you accept that:
- You are solely responsible for any outcome, including data loss, hardware issues, or system instability.
- You have reviewed the source code.
- The author and contributors are not liable for any damages.

The full disclaimer is shown interactively at startup and must be accepted
before any destructive step. `--dry-run` shows the whole plan without running
any of it.

## License

[MIT](LICENSE) © 2026 Isacco Sordo

## Author

**Isacco Sordo** <[https://github.com/IsaccoSordo](https://github.com/IsaccoSordo)>
