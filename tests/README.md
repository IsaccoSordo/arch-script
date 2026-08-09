# Tests

```bash
pip install '.[dev]'

pytest                        # everything except the VM run
pytest -m qemu                # a real install in a virtual machine
SKIP_NETWORK=1 pytest         # skips the package-resolution test
ruff check . && ruff format --check . && mypy
```

Only two tests need anything beyond Python: `test_packages.py` wants network
and either a local `pacman` or docker, and `test_qemu.py` wants qemu. Both skip
with a reason rather than passing quietly.

## Why the destructive path is testable at all

The installer never runs a command it has not first written down. A `Config`
goes in, a `list[Step]` comes out, and that function touches no disk, spawns no
process and reads no clock:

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

No `unittest.mock`. No fixture. No patch. That is why most of what follows can
assert what a wipe would actually do, on a machine with nothing attached.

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
| `test_qemu.py` | A real install in a VM. Excluded from the default run |

## Safety invariants

`test_invariants.py` asserts the properties that make this installer safe to
run, so an edit cannot quietly drop one. Each corresponds to a way a real
install could hurt someone.

- **A bad swap size fails before a single step exists.** Planning raises, so
  there is no list to execute and the disk is untouched. The error names the
  fix, because it is read on a live ISO by someone with no browser open.
- **Nothing destructive precedes the wipe**, and every destructive step is
  marked as such — `--dry-run` flags them, so an unmarked one is a lie.
- **No step carries an empty argument.** An empty argv element is an unset
  value that reached the command line, which is where `rm -rf /` comes from.
- **Each partition is formatted exactly once**, the ESP is FAT32 and root is
  ext4. Firmware reads FAT32 and nothing else.
- **Zero swap drops the partition** rather than creating a zero-length one,
  which is what parted chokes on; root moves up to partition 2.
- **Root is mounted before anything is mounted inside it**, and `genfstab`
  runs after everything is mounted — it writes down what it finds.
- **Secondary mounts get `nofail`**, so a missing data disk is an
  inconvenience rather than an emergency shell at boot. The sed that does it is
  tested by running it against a real fstab, including that `/` is untouched
  and a mount that already had `nofail` does not collect a second.
- **A secondary disk cannot claim a system path.** Each is chowned to the
  created user afterwards; `/etc` there would hand the system to a normal
  account.
- **An adopted disk is never wiped.** `keep` means the data survives, so
  nothing in that path may be destructive.
- **Passwords never reach argv**, are never printed, and do reach `chpasswd` —
  a test that only checks absence passes on an empty plan.
- **`linux-headers` and `python` ship with the base system.** The first because
  `nvidia-dkms` builds a module at install time; the second because the layer
  that runs inside `arch-chroot` is Python, and neither `base` nor `base-devel`
  pulls it.
- **Everything in the chroot runs in the chroot.** One missing `arch-chroot
  /mnt` and the command configures the ISO instead, which is thrown away at
  reboot.
- **A bootloader is always installed**, in the place the firmware will look:
  the ESP under UEFI, the boot sector under BIOS.
- **NVIDIA gets kernel mode-setting**, and the `kms` hook is removed with it —
  it loads the in-tree driver early and takes the display before `nvidia_drm`
  can. Without this, Wayland comes up to a black screen.
- **A failed step stops the plan.** Otherwise a failed `pacstrap` is followed
  by a chroot into a system that was never installed.
- **The consent gate comes first.** Nothing runs, and nothing is even asked,
  before the disclaimer is accepted.
- **`~/.config` is backed up before HyDE overwrites it**, and the auto-launch
  is gated on TTY1 so an ssh login does not try to start a compositor.
- **The installer delivers itself.** The live environment is gone after the
  reboot, so the package is copied onto the target rather than fetched again.

## Running it twice

The post-install layer is re-run by design: someone fixes one failed step and
runs it again. `test_post.py` asserts that a second run does not rebuild `yay`,
does not re-clone HyDE, does not append the shell block twice, and does not
accumulate `export EDITOR=` lines — while still moving the checkout onto the
wanted ref, because before that a second run silently redeployed a months-old
tree.

## What is still not covered

`test_qemu.py` is the answer to this, and it has not been run to completion.
Until it passes, nothing here proves that a plan which issues the right
commands produces a machine that boots: every other test checks what the
installer *would* do. A trace of correct commands is strong evidence, not
proof — it cannot catch a wrong order of two independent steps, or a missing
`sync`.
