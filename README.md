# arch-script

> Opinionated, interactive Arch Linux installer. Hyprland (via HyDE), NVIDIA-friendly, developer focused.

[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)
[![Platform: Arch Linux](https://img.shields.io/badge/Platform-Arch%20Linux-1793D1?logo=archlinux&logoColor=white)](https://archlinux.org/)
[![Shell: Bash](https://img.shields.io/badge/Shell-Bash-4EAA25?logo=gnubash&logoColor=white)](https://www.gnu.org/software/bash/)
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
- [Companion Scripts](#companion-scripts)
- [Tests](#tests)
- [Troubleshooting](#troubleshooting)
- [Disclaimer](#disclaimer)
- [License](#license)

---

## Overview

`install-arch-new.sh` is a single-file Bash installer that takes a fresh Arch Linux live ISO from boot to a fully configured Hyprland desktop. It handles the common pain points of an Arch install: NVIDIA + Wayland quirks, multi-disk layouts, secondary data drives, hybrid GPU laptops, and a sane post-install bootstrap.

The script is interactive (prompts for disk, hostname, keymap, timezone, passwords, optional secondary disks) and idempotent where it can be, with explicit warnings before destructive actions.

## Features

- **Interactive disk picker** with auto-detection of the live USB and exclusion from the candidate list.
- **Optional secondary disks**, formatted (`ext4` / `btrfs`) or mounted as-is, auto-added to `/etc/fstab` with `nofail`.
- **GPU auto-detection** for NVIDIA, AMD, and Intel. Hybrid laptops get both stacks.
- **NVIDIA + Wayland** handled end to end: DKMS module, `nvidia_drm.modeset=1`, mkinitcpio MODULES wiring, pacman hook for kernel rebuilds.
- **UEFI and BIOS/Legacy** boot supported.
- **HyDE desktop** installed and pre-configured (Hyprland, Waybar, Rofi, Mako, Kitty, swww, hyprlock, hypridle).
- **Editor picker** at install time (VS Code, VSCodium, Zed, Emacs, Sublime).
- **Dev toolchain** on the host (Docker, Python, git, jq, yq), language runtimes go in containers.
- **Modern shell** stack: zsh + zinit + Starship + eza, bat, fd, ripgrep, fzf, zoxide, btop.
- **Secret Service** wired via gnome-keyring + PAM auto-unlock, so VS Code, Chromium, etc. get a working keyring.
- **Disclaimer + consent gate** before any destructive action.

## Requirements

- A booted Arch Linux live ISO (USB or VM).
- Active internet connection (the script will check).
- Root shell.
- At least one installable disk that is not the live USB.

## Quick Start

From the Arch live environment:

```bash
# Get the repository
pacman -Sy --noconfirm git
git clone https://github.com/IsaccoSordo/arch-script
cd arch-script

# Run it (as root)
./install-arch.sh
```

There is a second implementation in Python, being brought in to replace the
bash. It plans the whole install and can print it before running anything:

```bash
PYTHONPATH=src python3 -m arch_installer --dry-run     # print, run nothing
PYTHONPATH=src python3 -m arch_installer               # install
```

`install-arch.sh` is still the one to use for a real machine: it is what has
installed working systems. Both issue the same commands — that is checked
command-for-command by `pytest` — but the Python has not yet been through a
full install on real hardware. See [HANDOFF.md](HANDOFF.md).

Either way, the installer will prompt for consent, then walk through:

1. Disk selection (primary + optional secondary disks).
2. Hostname, username, keymap, timezone.
3. Root and user passwords.
4. Partitioning and formatting.
5. Base system install via `pacstrap`.
6. GPU drivers, bootloader, locale, networking.
7. Writes a `~/setup.sh` post-install script for first boot.

When it finishes:

```bash
umount -R /mnt
reboot
# After reboot, log in as your user, then:
bash ~/setup.sh
```

## Configuration

The defaults at the top of `install-arch.sh` are overridable in-place or via
the interactive prompts. The Python takes the same answers from a TOML file
instead, which is what makes an unattended install possible:

```toml
disk = "/dev/nvme0n1"
efi = true
hostname = "archbox"
username = "user"
swap = "8G"

[[secondary]]
device = "/dev/sdb"
label = "data"
mount = "/data"
fs = "ext4"
```

```bash
PYTHONPATH=src python3 -m arch_installer --config install.toml --dry-run
```


| Variable      | Default          | Purpose                                |
| ------------- | ---------------- | -------------------------------------- |
| `HOSTNAME`    | `archbox`        | System hostname                        |
| `USERNAME`    | `user`           | Primary user (wheel group)             |
| `TIMEZONE`    | `Europe/Zurich`  | Timezone, validated against zoneinfo   |
| `LOCALE`      | `en_US.UTF-8`    | System locale                          |
| `KEYMAP`      | `us`             | Console keymap                         |
| `SWAP_SIZE`   | `8G`             | Swap partition size (0 to skip)        |
| `ROOT_LABEL`  | `arch`           | Filesystem label for the root partition |
| `DISK`        | (auto-detected)  | Override to skip the interactive picker |

## What Gets Installed

**Base system** (via `pacstrap`):
`base`, `base-devel`, `linux`, `linux-firmware`, `linux-headers`, `networkmanager`, `git`, `curl`, `wget`, `zsh`.

**GPU drivers** (only the ones detected):
- NVIDIA: `nvidia-dkms`, `nvidia-utils`, `lib32-nvidia-utils`, `nvidia-settings`, `libva-nvidia-driver`.
- AMD: `mesa`, `lib32-mesa`, `vulkan-radeon`, `lib32-vulkan-radeon`, `libva-mesa-driver`, `xf86-video-amdgpu`.
- Intel: `mesa`, `lib32-mesa`, `vulkan-intel`, `lib32-vulkan-intel`, `intel-media-driver`.

**Bootloader**: GRUB (with `efibootmgr` on UEFI).

**Post-install `setup.sh`** adds:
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
bash ~/setup.sh
```

This is interactive. You will be asked to pick editor(s), and HyDE's own installer will run with its own prompts (say **YES** when it asks about NVIDIA, defaults are fine otherwise).

### Racing wheel (optional)

If a racing wheel is plugged in, the script offers to set it up. With nothing plugged in it says so and moves on without asking — the step never blocks a run.

Force feedback on Linux is not uniform: some wheels are plug-and-play, some are claimed by no in-tree driver at all and land on `hid-generic` with no forces whatsoever, and some work in-tree but implement only a fraction of the FF API. The script identifies the wheel by USB id and installs what that model actually needs:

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

It also installs `jstest`/`evtest` for testing axes and forces, adds Oversteer for Logitech wheels, then prompts you to replug and verifies force feedback actually came up.

Device mapping follows the compatibility table at [JacKeTUs/linux-steering-wheels](https://github.com/JacKeTUs/linux-steering-wheels).

Reboot once more. Hyprland will launch automatically. Key HyDE shortcuts:

- `SUPER + Return`: terminal
- `SUPER + Space`: app launcher
- `SUPER + H`: keybind cheatsheet
- `SUPER + Shift + T`: theme switcher
- `SUPER + Shift + W`: wallpaper picker

## Companion Scripts

### `purge_fastfetch.sh`

HyDE ships with a fastfetch banner that fires on every terminal open and pulls anime images by default. This script removes it surgically: deletes the config dir, strips invocations from `hyde-shell` and every shell startup file, and uninstalls the package.

```bash
chmod +x purge_fastfetch.sh
./purge_fastfetch.sh           # dry-run (preview only)
./purge_fastfetch.sh --apply   # actually patch files
```

Every file is backed up to `<file>.bak_nokill` before edit.

## Tests

Run before and after editing `install-arch.sh`:

```bash
tests/run.sh                 # everything (needs docker; ~2 min)
SKIP_NETWORK=1 tests/run.sh  # offline subset
tests/run.sh 50              # one suite
```

The installer is three executable layers — itself, the chroot script, and
`~/setup.sh` — and the last two live inside quoted heredocs where `bash -n`
and `shellcheck` see nothing but a string. The suites extract them first, so
all three get parsed and linted. Beyond that they resolve every package name
against live Arch repos and the AUR, assert the structural safety properties
(prompt ordering, password handling, editor-array alignment), and run the
303-line post-install layer twice in a container against stubbed commands to
prove it still works and is still idempotent.

Details, and what is still not covered, in [tests/README.md](tests/README.md).

## Disclaimer

This script is provided **AS IS**, without warranty of any kind. It performs **DESTRUCTIVE** operations including partitioning, formatting, package installation, and bootloader changes.

By running it you accept that:
- You are solely responsible for any outcome, including data loss, hardware issues, or system instability.
- You have reviewed the source code.
- The author and contributors are not liable for any damages.

The full disclaimer is shown interactively at startup and must be accepted before any destructive step.

## License

[MIT](LICENSE) © 2026 Isacco Sordo

## Author

**Isacco Sordo** <[https://github.com/IsaccoSordo](https://github.com/IsaccoSordo)>
