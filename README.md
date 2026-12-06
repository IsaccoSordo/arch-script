# arch-script

[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)
[![Platform: Arch Linux](https://img.shields.io/badge/Platform-Arch%20Linux-1793D1?logo=archlinux&logoColor=white)](https://archlinux.org/)
[![Python: 3.11+](https://img.shields.io/badge/Python-3.11%2B-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![Desktop: Hyprland](https://img.shields.io/badge/Desktop-Hyprland-5E81AC)](https://hyprland.org/)

You boot the Arch ISO, answer about a dozen questions, and come back to a machine running Hyprland with NVIDIA drivers that work on Wayland, Docker on the host, zsh set up the way I like it, and your data disks already in `/etc/fstab`.

The defaults are mine rather than neutral ones: timezone `Europe/Zurich`, mirrors ranked across Switzerland, Germany and France, `en_US.UTF-8`, zsh with Starship, and a section for racing wheel force feedback.

Most of it is one TOML file away if you want it different.

## Before anything else

This wipes a disk.
All of it.

You get a disclaimer and you have to type `yes` in full, twice, before anything is touched.
After that there is no undo and no partial state worth keeping.
`--dry-run` prints the whole plan without running any of it, which is the easiest way to check you picked the disk you meant.

## Installing

From the Arch live environment, as root:

```bash
pacman-key --init
pacman-key --populate archlinux
pacman -Sy --noconfirm git
git clone https://github.com/IsaccoSordo/arch-script
cd arch-script
PYTHONPATH=src python3 -m arch_installer
```

It will ask about the disk, secondary disks if you have any, hostname, username, keymap, timezone, and two passwords.
Every question comes before anything is written, so a typo or a Ctrl-C at question six costs you nothing.
Once you have confirmed the wipe it runs to the end without stopping to ask.

Then:

```bash
umount -R /mnt
reboot
# log in as your user, then
bash ~/setup.sh
```

That second script is the desktop half: HyDE, your editor, the shell tools, and everything else that needs a real session rather than a chroot.
It is safe to run twice: if one step fails you fix it and run the whole thing again, and nothing gets installed or appended twice.

## Seeing what it will do first

Add `--dry-run` and nothing runs.
You get the whole plan instead:

```
# Erase every existing filesystem signature on /dev/nvme0n1  [DESTRUCTIVE]
wipefs -af /dev/nvme0n1
# Create a GPT table on /dev/nvme0n1 with 3 partitions  [DESTRUCTIVE]
parted -s /dev/nvme0n1 mklabel gpt mkpart ESP fat32 1MiB 513MiB set 1 esp on ...
# Let the device settle
sleep 1
```

Fifty-one commands for a typical install, each with the reason it exists.
It is the same list the installer executes, printed instead of run, so if a command is not in there it will not happen.

## Answering from a file

Every prompt has a key in a TOML file, which is how you install the same machine twice or install with nobody watching:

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
gpus = ["nvidia"]    # leave it out and it reads the PCI bus

[[secondary]]
device = "/dev/sdb"
label = "data"
mount = "/data"
fs = "ext4"          # ext4, btrfs, or keep to mount what is already there
```

```bash
PYTHONPATH=src python3 -m arch_installer --config install.toml --dry-run
PYTHONPATH=src python3 -m arch_installer --config install.toml
```

Passwords are not in there.
They go into the stdin of `chpasswd` instead, because `/proc/<pid>/cmdline` is world-readable and `--dry-run` prints every argument in full.

Secondary disks get `nofail` in fstab, so the day a data drive dies you get a desktop and a missing folder rather than an emergency shell.

## What ends up on the machine

All seventy-two package names live in [data/packages.toml](src/arch_installer/data/packages.toml), and the test suite resolves each one against live Arch repos and the AUR.
Arch renames things from time to time, and this is how I hear about it before an install does.

Before the reboot: `base`, `base-devel`, kernel and headers, NetworkManager, git, curl, wget, zsh, python, GRUB, and the drivers for whichever GPUs are actually on the PCI bus.
Two vendors if it is a hybrid laptop.
Mesa if it is a VM and nothing else matched.

After it: yay, Docker and the dev bits, your choice of editor, the shell stack (starship, eza, bat, fd, ripgrep, fzf, zoxide, btop), Firefox and Thunar and the usual desktop furniture, gnome-keyring wired into PAM so VS Code stops complaining about a missing keyring, and HyDE on top of all of it.

For NVIDIA that means the DKMS module, `nvidia_drm.modeset=1`, the modules in the initramfs, and the `kms` hook taken back out, since it grabs the display first and leaves you looking at a black screen.

## After the reboot

```bash
bash ~/setup.sh              # deploy the desktop
bash ~/setup.sh --dry-run    # look first
```

The editor and the wheel are asked about first, then everything installs without stopping.
HyDE's installer runs last and asks its own questions.
Say yes when it asks about NVIDIA.
The defaults are fine for the rest.
It ends by offering to reboot, which is safe, since everything else is done by then.
Say no first if you want to see the Hyprland config check.

HyDE tracks `master` on purpose.
Arch rolls, Hyprland moves, and a pinned desktop config eventually stops matching the compositor underneath it.
Hyprland dropped `.conf` support in 0.57 and HyDE moved everything to Lua, so an old checkout on a new compositor gives you a cursor on a black screen and not much of a clue why.
The installer compares the two afterwards and says so if they disagree.

Pin it anyway when you want the same desktop twice:

```bash
HYDE_REF=v26.7.4 bash ~/setup.sh
```

### Racing wheels

`setup.sh` asks which wheel you have, from the families in the table below, and Enter means none.
The wheel does not have to be plugged in, since the driver builds without it.
If one is plugged in, it is picked as the default.

Force feedback support varies a lot between wheels.
Plenty are fine with the in-tree driver.
Others are driven in-tree but only implement part of the FF API, so the forces are there but thin.
A few are claimed by nothing at all and fall back to `hid-generic`, where the wheel works as a joystick and has no forces at all: the G923 PlayStation edition does this, and nothing on screen says so.
Which driver a wheel needs is not guessable from the brand, so it is looked up by USB id:

| Wheels | Driver | Where from |
| :--- | :--- | :--- |
| Logitech G923 (PlayStation and Xbox) | `logitech-trueforce` | AUR. Adds TrueForce; the PS edition has nothing in-tree |
| Logitech G29, G27, G25, DFGT, MOMO, Driving Force | `new-lg4ff` | AUR. Covers more of the FF API than in-tree |
| Logitech G920, G Pro | `hid-logitech-hidpp` | in-tree, nothing to install |
| Thrustmaster T248, T300RS, TX, TS-XV | `hid-tmff2` | AUR |
| Thrustmaster, older | `hid-tmff` | in-tree |
| Fanatec CSL, DD, ClubSport, Podium | `hid-fanatecff` | AUR |
| Simagic Alpha, EVO | `simagic-ff` | AUR |
| Moza, Cammus, Asetek, PXN, Simucube, VRS, FFBeast, OpenFFBoard | `hid-universal-pidff` | in-tree from 6.15, AUR below that |

`jstest` and `evtest` come along with it, and Oversteer if the wheel is a Logitech.
If the wheel is plugged in, it then asks you to unplug and replug it and looks for force feedback, since a DKMS module built a minute ago will not claim the device until it is reconnected.

The mapping comes from [JacKeTUs/linux-steering-wheels](https://github.com/JacKeTUs/linux-steering-wheels), which is worth a read if you are working out what your own wheel needs.

## Tests

```bash
pip install '.[dev]'
ruff check . && ruff format --check . && mypy && pytest
```

235 of them, in under twenty seconds, because almost none of them install anything.
The installer writes every command down before it runs any of them, so what a wipe would do can be checked with no disk attached.
That written-down list is what `--dry-run` prints.

The rest of the suite covers the things that would ruin someone's day: passwords never reaching a command line, the ESP being FAT32, `nofail` on the data disks and nowhere near `/`, a bad swap size failing before the disk is touched rather than after.

Two suites use a real machine, and are left out of the default run:

```bash
pytest -m qemu       # four installs in a VM, BIOS and UEFI, each booted afterwards
pytest -m desktop    # bash ~/setup.sh on one of them, against the real AUR and HyDE
```

Those check the machine that booted rather than the commands that built it: a unit on the installed system reports back what is mounted where, on which filesystem, owned by whom, and whether swap came up.
[tests/README.md](tests/README.md) lists the lot, with what each one is protecting against.

## License

[MIT](LICENSE) © 2026 [Isacco Sordo](https://github.com/IsaccoSordo).
Use it for whatever you like.
No warranty, and it can destroy data, so read the disclaimer it shows you.
