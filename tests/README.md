# Tests

```bash
tests/run.sh                 # everything
tests/run.sh 10 40           # only the suites whose name contains 10 or 40
SKIP_NETWORK=1 tests/run.sh  # offline subset
KEEP_BUILD=1 tests/run.sh    # keep the extracted layers for inspection

pytest                       # the Python side, including the parity harness
```

Requires `docker` for the package and dry-run suites, and `shellcheck` (a
local binary if you have one, otherwise the container image). Suites that
cannot run announce themselves as skipped rather than passing quietly.

`pytest` needs neither for most of what it does: it runs the bash under shims
with no disk, no root and no container. The exception is the chroot layer,
which writes to `/etc` on the first line and so has to run in one. Those tests
skip when docker is absent. See [Parity](#parity-bash-against-python) below.

## Why extraction comes first

`install-arch.sh` is three executable layers, not one:

| Layer | Runs | Written as |
| :--- | :--- | :--- |
| `install-arch.sh` | on the Arch ISO | the file itself |
| `/mnt/root/chroot-config.sh` | inside `arch-chroot` | a `<<'CHROOT_SCRIPT'` heredoc |
| `~/setup.sh` | as the user, after reboot | a `<<'SETUP_EOF'` heredoc |

The last two are 31% of the script, and because they live in quoted heredocs
neither `bash -n` nor `shellcheck` sees them — to those tools they are inert
strings. A syntax error there is discovered by a user, on a fresh machine,
after a full install and a reboot.

`tests/lib/extract.sh` writes both out to real files before anything else
runs, so every suite checks all three layers. `20-shellcheck` maps line
numbers in the extracted files back to `install-arch.sh`, so a finding points
at the line you actually edit.

## Suites

| Suite | Checks | Needs |
| :--- | :--- | :--- |
| `10-syntax` | `bash -n` on all layers; every heredoc delimiter is terminated | — |
| `15-units` | `part_suffix` and `swap_mib` called directly | — |
| `20-shellcheck` | lint on all layers, severity ≥ warning | shellcheck or docker |
| `30-packages` | every package name is still installable | docker, network |
| `40-invariants` | structural safety properties (below) | — |
| `50-dryrun-setup` | runs `~/setup.sh` for real against stubbed commands | docker |
| `pytest` | the Python port: parity traces, safety invariants, prompts, layering | python 3.11 |

### 15-units

`install-arch.sh` cannot be sourced — it runs `main()` at the bottom, demands
root and starts partitioning. `tests/lib/functions.sh` lifts a single function
out of the file with `awk` and `eval`s it, so the pure helpers can be called
with real arguments.

Worth doing for these because they decide the partition table and the wheel
driver: `swap_mib "0"` returning anything but 0 means a zero-length swap
partition on a disk that has already been wiped. The suite also asserts that
garbage (`8GB`, `4.5G`, `-4G`) is *rejected*, since a mis-parsed size fails
after the wipe rather than before it.

`wheel_driver_for` gets a case per brand family — Logitech, Thrustmaster,
Fanatec, Simagic, and the PID-compliant group (Moza, Cammus, Asetek, PXN,
Simucube, VRS). Picking wrong means a wheel with no force feedback. Two cases
earn their place specifically: VID `0483` is STMicro and shared, so Simagic
(`0522`) and VRS (`a355`) must split on product id; and a Logitech *mouse*
(`046d:c084`) must be rejected rather than treated as a wheel.

`kernel_at_least` decides whether `hid-universal-pidff` is already in-tree
(6.15+) or needs the DKMS build.

### 30-packages

Extracts every literal package name handed to `pacstrap`, `pacman -S` and
`yay -S`, then resolves each one against a synced Arch container and the AUR.

"Installable" is not "exists": pacman resolves a target through `provides`, so
a name can outlive its own package. Two already have — `nvidia-dkms` is gone
as a package and is now provided by `nvidia-open-dkms`, and
`libva-mesa-driver` is only a provide of `mesa`. Both still install. The suite
reports them under a `note:` line, which is the early warning that a rename
already happened and the provide is the only thing holding it together.

### 40-invariants

Properties that make the installer safe to run, asserted so an edit cannot
quietly drop one:

- `set -euo pipefail` in all three layers
- the consent gate is invoked
- every prompt is collected before the first destructive step, so a typo or a
  Ctrl-C cannot leave a wiped disk and no system
- passwords never reach the `arch-chroot` argv (argv is world-readable through
  `/proc`), the temp file is written under `umask 077` and shredded after
- `linux-headers` is in the pacstrap set, because `nvidia-dkms` builds a
  module at install time
- `EDITOR_NAMES` / `EDITOR_PKGS` / `EDITOR_CMDS` stay the same length — they
  are indexed by the same number, and drift means you pick one editor and get
  another
- no `rm -rf` on a bare variable
- no filesystem is created from an `A && mkfs.X || mkfs.Y` chain — that reads
  as if/else but also runs `mkfs.Y` when `mkfs.X` *fails*, which on the ESP
  means ext4 where FAT32 belongs and a machine that never boots
- `SWAP_SIZE` is parsed *before* `wipefs`, so a typo aborts with the disk
  intact; both firmware paths carry a no-swap layout; `mkswap` keys off
  `SWAP_PART` being set rather than re-parsing `SWAP_SIZE`
- no pacman hook targets `nvidia-dkms` — it is no longer a package, only a
  provide of `nvidia-open-dkms`, and hooks match real package names, so such a
  hook never fires (mkinitcpio's own hook already covers kernel and DKMS
  rebuilds via path triggers)
- `~/.config` is backed up before HyDE deploys over it
- HyDE tracks `master` by default and the ref stays overridable
- the installed Hyprland version is checked against the config format HyDE
  actually deployed, and a mismatch is repeated at the end of the run

### 50-dryrun-setup

Runs the 303-line post-install layer end to end in a container with `pacman`,
`yay`, `git`, `sudo` and friends replaced by stubs (`tests/shims/shim`), so
the real control flow executes without installing anything. The `git clone`
stub fabricates a HyDE checkout whose `install.sh` lays down the files the
installer then edits — otherwise the `sed` guards downstream would be testing
nothing.

It runs the script **twice** and asserts the second run is a no-op: the
guarded `.zshrc` block appears exactly once and the `EDITOR` export does not
accumulate. Re-running after fixing one failed step is the normal way this
script gets used.

A third run uses `HYDE_STUB_NO_LUA=1` and `SHIM_HYPRLAND_VERSION=0.57.0-1` to
fake a pre-Lua HyDE landing on a Hyprland that no longer reads `.conf`, and
asserts the config-format check catches it, says so at the end, and warns
rather than aborting.

A fourth run sets `SHIM_WHEEL=1` so `lsusb` reports a G923 PlayStation edition
and answers `y` to the prompt, covering the optional wheel section end to end:
detection, driver mapping, and the install commands actually being issued. The
first run covers the opposite case — no wheel plugged in must skip silently and
without prompting, or an unattended run would block forever.

All container runs use `--network none`. Nothing in them needs network, and it
keeps the suites working on hosts where docker's `veth` setup is broken.

This is the suite that protects edits to the HyDE and Hyprland sections.

## Parity: bash against Python

The installer is being ported to Python ([HANDOFF.md](../HANDOFF.md)). The port
is verified by trace, not by reading: `tests/lib/trace.sh` lifts a function out
of `install-arch.sh`, puts `tests/shims/shim` in front of every command it
reaches, and keeps the log. That log is the list of commands the bash would
have issued, in order, with arguments intact — and it is what the Python plan
for the same `Config` has to reproduce.

```
$ pytest tests/test_parity.py
```

`partition_disk` under EFI with 8G of swap traces as:

```
wipefs -af /dev/nvme9n9
parted -s /dev/nvme9n9 mklabel gpt mkpart ESP fat32 1MiB 513MiB set 1 esp on \
  mkpart primary linux-swap 513MiB 8705MiB mkpart primary ext4 8705MiB 100%
...
```

Three things keep this honest. The four-case matrix (EFI/BIOS × swap/no-swap)
must produce four *different* traces, so a harness that silently records
nothing fails. The trace is compared against a list written out in the test, so
changing the destructive path means typing the new commands in front of a
reviewer. And the same four configurations are put through the Python plan and
diffed against the bash — that diff is the port's acceptance criterion.

One asymmetry is deliberate: `lsblk`, `findmnt` and `lspci` are dropped before
comparing. The bash asks the machine mid-install and branches on the answer;
the Python asks while building its `Config` and plans from data. Everything
that *changes* something still has to match exactly.

`tests/test_invariants.py` carries the layer-1 half of
[40-invariants](#40-invariants) across, asserted against the plan instead of
grepped out of the source — a grep proves a line exists, the plan shows what
would actually run.

Layer 1 runs with no disk, no root and no container, which is only safe because
it cannot reach a real device: the harness refuses a `DISK` that is a block
device, refuses to run as root without `TRACE_ALLOW_ROOT=1`, and the fake
`/dev/nvme9n9` and `/dev/sdz` parse like real disks while resolving to nothing.

The chroot layer is different. Every line of it writes to `/etc` of the system
it is configuring, so as a normal user the first redirection fails and `set -e`
ends the run before anything is traced. `parity.chroot_trace()` runs it in the
same `archlinux:base` container `50-dryrun-setup` uses. Those 145 lines had
never been checked by anything before — to `bash -n` and shellcheck they were a
string inside a quoted heredoc.

Two more asymmetries there, for the same reason as the queries. The plan's
`arch-chroot /mnt` prefix comes off before comparing, because the bash entered
the chroot once and ran a script inside it where the plan enters per step. And
file writes are dropped: the bash writes files with shell redirections, and
`echo x > /etc/f` spawns nothing a shim can see. What gets written is asserted
directly instead, in `tests/test_invariants.py`.

The post-install layer traces the same way, across three of the four scenarios
`50-dryrun-setup` covers: a first run, a second run, and a wheel plugged in.
The two suites are complements — that one asserts what the files end up
containing, this one asserts what was run — which is why the shims differ
between them. `sed` runs for real in `50-dryrun-setup` and is stubbed here.

`tests/test_layering.py` and `tests/test_stdlib_only.py` assert the two rules
the port cannot be allowed to lose: `input()` only in `prompts.py`,
`subprocess` only in `run.py`, and no third-party import anywhere — the ISO has
no pip.

## What is still not covered

No suite partitions a disk, runs `pacstrap`, or boots the result. Everything
in `main()` before `write_postinstall` is checked only by lint, by the
invariants above, and — for `partition_disk` and `install_base` — by the argv
traces. A trace proves which commands were issued, not what they did to a disk.
Closing that gap needs an unattended mode (the script has 33 interactive `read`
calls) plus a QEMU run against the Arch ISO.
