# Tests

```bash
pip install '.[dev]'

pytest                        # everything except the VM runs
pytest -m qemu                # four real installs in a virtual machine
pytest -m desktop             # and the desktop deployed onto one
SKIP_NETWORK=1 pytest         # skips the package-resolution test
ruff check . && ruff format --check . && mypy
```

Only three tests need anything beyond Python.
`test_packages.py` wants network and either a local `pacman` or docker; `test_qemu.py` and `test_qemu_desktop.py` want qemu, and the UEFI installs want OVMF.
All of them skip with a reason rather than passing quietly.

The VM suites work in `~/.cache/arch-installer`, or wherever `$ARCH_ISO_CACHE` points.
The ISO stays, because it is 1.5 GB and the same one all month.
Disk images do not: a case that passes deletes its own, and a case that fails keeps it to be booted by hand.
The serial transcripts are kept either way, since they are the only account of what a machine did.

CI runs the installs on every pull request that touches `src/` or `tests/`, and the desktop deploy weekly.
The split is deliberate: the installs gate merges, and the desktop deploy depends on HyDE and the AUR, so a break upstream would otherwise block changes that have nothing to do with it.

## Why the destructive path is testable at all

The installer never runs a command it has not first written down.
A `Config` goes in, a `list[Step]` comes out, and that function touches no disk, spawns no process and reads no clock:

```python
steps = plan_partitions(Config(disk="/dev/nvme0n1", efi=True, swap="8G"))
assert [s.argv for s in steps] == [
    ["wipefs", "-af", "/dev/nvme0n1"],
    ["parted", "-s", "/dev/nvme0n1", "mklabel", "gpt",
     "mkpart", "ESP", "fat32", "1MiB", "513MiB", "set", "1", "esp", "on",
     "mkpart", "primary", "linux-swap", "513MiB", "8705MiB",
     "mkpart", "primary", "ext4", "8705MiB", "100%"],
]
```

No `unittest.mock`.
No fixture.
No patch.
That is why most of what follows can assert what a wipe would actually do, on a machine with nothing attached.

## Suites

| File | Checks |
| :--- | :--- |
| `test_invariants.py` | The safety properties, below |
| `test_post.py` | The desktop layer: wheel drivers, the config-format check, running it twice |
| `test_prompts.py` | What happens when a question is answered badly |
| `test_config.py` | The TOML boundary, and what it refuses |
| `test_steps.py`, `test_run.py` | `Step`, and the runner's dry-run and failure paths |
| `test_packages.py` | Every package name, against live Arch repos and the AUR |
| `test_layering.py` | `input()` only in prompts, `subprocess` only in run |
| `test_stdlib_only.py` | No third-party import reaches the installer |
| `test_cli.py` | The interpreter preflight, exit codes, and both stages |
| `test_qemu.py` | Four real installs in a VM, each booted afterwards. Excluded from the default run |
| `test_qemu_desktop.py` | HyDE deployed on one of those machines. Excluded from that too |

## Safety invariants

`test_invariants.py` asserts the properties that make this installer safe to run, so an edit cannot quietly drop one.
Each one corresponds to a way a real install could hurt someone.

- A bad swap size fails before a single step exists.
  Planning raises, so there is no list to execute and the disk is untouched.
  The error names the fix, because it is read on a live ISO by someone with no browser open.
- Nothing destructive precedes the wipe, and every destructive step is marked as such.
  `--dry-run` flags them, so an unmarked one is a lie.
- No step carries an empty argument.
  An empty argv element is an unset value that reached the command line, which is where `rm -rf /` comes from.
- Each partition is formatted exactly once, the ESP is FAT32 and root is ext4.
  Firmware reads FAT32 and nothing else.
- Zero swap drops the partition rather than creating a zero-length one, which is what parted chokes on.
  Root moves up to partition 2.
- Root is mounted before anything is mounted inside it, and `genfstab` runs after everything is mounted, since it writes down what it finds.
- Secondary mounts get `nofail`, so a missing data disk is an inconvenience rather than an emergency shell at boot.
  The sed that does it is tested by running it against a real fstab, including that `/` is untouched and a mount that already had `nofail` does not collect a second.
- A secondary disk cannot claim a system path.
  Each is chowned to the created user afterwards, and `/etc` there would hand the system to a normal account.
- An adopted disk is never wiped.
  `keep` means the data survives, so nothing in that path may be destructive.
- Passwords never reach argv, are never printed, and do reach `chpasswd`.
  The last part matters: a test that only checks absence passes on an empty plan.
- No password plans no `chpasswd`.
  Given an empty line it answers "No password has been supplied" and exits 1, and that is every unattended run, since a config file carries no passwords.
  The account is left locked instead, and the closing message says which one and how to open it.
- `linux-headers` and `python` ship with the base system.
  The first because `nvidia-dkms` builds a module at install time, the second because the layer that runs inside `arch-chroot` is Python and neither `base` nor `base-devel` pulls it.
- Everything in the chroot runs in the chroot.
  One missing `arch-chroot /mnt` and the command configures the ISO instead, which is thrown away at reboot.
- A bootloader is always installed, in the place the firmware will look: the ESP under UEFI, the boot sector under BIOS.
  Under UEFI it goes in twice, once with a boot entry and once at `EFI/BOOT/BOOTX64.EFI`, because an MSI X570 board threw the entry away and came up with no boot device.
- NVIDIA gets kernel mode-setting, and the `kms` hook is removed along with it.
  The hook loads the in-tree driver early and takes the display before `nvidia_drm` can, which leaves Wayland coming up to a black screen.
- A failed step stops the plan.
  Otherwise a failed `pacstrap` is followed by a chroot into a system that was never installed.
- The consent gate comes first.
  Nothing runs, and nothing is even asked, before the disclaimer is accepted.
- `~/.config` is backed up before HyDE overwrites it, and the auto-launch is gated on TTY1 so an ssh login does not try to start a compositor.
- HyDE's installer is the last step of the desktop layer.
  It ends by offering to reboot, and a yes kills the run on the spot.
  On a real machine the shell config, the wheel and the auto-launch all came after it, and none of them ran.
- The installer delivers itself.
  The live environment is gone after the reboot, so the package is copied onto the target rather than fetched again.

## Running it twice

The post-install layer is re-run by design: someone fixes one failed step and runs it again.
`test_post.py` asserts that a second run does not rebuild `yay`, does not re-clone HyDE, does not append the shell block twice, and does not accumulate `export EDITOR=` lines.
It still moves the checkout onto the wanted ref, because before that a second run silently redeployed a months-old tree.

## What is still not covered

`test_qemu.py` runs four installs and boots each one.
Between them they cover both firmware paths with and without swap, which is every partition layout the installer can produce, along with both secondary-disk modes and both filesystems offered for one.
What each install is then checked against is not its own closing message: a one-shot unit goes onto the target and reports the running system back over the serial line on first boot, so the claim is about the machine that booted.

| Install | Covers |
| :--- | :--- |
| `bios` | The plainest one. No swap, no extra disk |
| `uefi-swap-formatted-disk` | The ESP, `grub-install --target=x86_64-efi`, swap, a disk formatted ext4 |
| `bios-swap-adopted-disk` | `fs = "keep"`, against a disk holding a file that has to survive |
| `uefi-btrfs-two-secondaries` | btrfs, two secondary disks at once, UEFI with root on partition 2, booted by firmware that kept no boot entry |

The first thing any of it caught was `chpasswd` refusing an empty password, which failed the run two steps from the end, on a disk already wiped, installed onto and given a bootloader.
Every other test checks what the installer would do, which cannot catch a wrong order of two independent steps or a missing `sync`.

`pytest -m desktop` covers the layer after the reboot, and is excluded from `pytest -m qemu` as well as from the default run, because it takes ten minutes rather than three.
It installs a machine, boots it, and runs `bash ~/setup.sh` on it exactly as the closing message tells a person to, against the real AUR and the real HyDE.
Four pieces of scaffolding go on the target first.
Passwordless sudo, since an unattended install sets no password and every step in that layer uses sudo.
A script that runs `setup.sh` in a pseudo-terminal and answers what it prints: Enter to everything, except yes when HyDE's installer offers to reboot.
A polkit rule that lets the account reboot from a service, which a person at the console can already do.
And lingering for the account, so it has the user manager and `/run/user/<uid>` a console login brings, without which HyDE's theme step fails.

The yes is deliberate.
On real hardware it rebooted the machine in the middle of `setup.sh`, and every step after HyDE was lost.
So the machine reboots partway through the test as well, and the report comes from the boot after it.

It found both of the bugs that made it worth writing.
`~/setup.sh` failed on the first run of every fresh machine, because `tee` does not create `~/.config/environment.d`.
And `mpv` pulled in jack2 as the `jack` provider, which conflicts with the pipewire-jack HyDE installs later, so the transaction carrying `lua` was abandoned and HyDE's installer died looking for a Lua interpreter.

None of it runs against real hardware, which is where firmware stops behaving like OVMF.
