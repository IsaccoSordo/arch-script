#!/usr/bin/env bash
# Structural invariants: the properties that make this installer safe to run,
# asserted so a future edit cannot quietly remove one.
#
# Each assertion here corresponds to a way the script could hurt someone if it
# regressed -- a half-partitioned disk, a password on a command line, a driver
# that cannot build. They are cheap and they run offline.
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$(cd "$HERE/../.." && pwd)"
# shellcheck source=../lib/assert.sh
source "$ROOT/tests/lib/assert.sh"

BUILD="${BUILD_DIR:?BUILD_DIR not set}"
SRC="$ROOT/install-arch.sh"

echo "40-invariants: structural properties of the installer"

# ── Error handling ───────────────────────────────────────────────────────────
# Without this, a failed pacstrap or mkfs keeps going and the next step runs
# against a broken system.
for f in "$SRC" "$BUILD/chroot-config.sh" "$BUILD/setup.sh"; do
  assert_grep "set -euo pipefail in $(basename "$f")" '^set -euo pipefail' "$f"
done

# ── Consent and prompt ordering ──────────────────────────────────────────────
assert_grep "consent gate is invoked" '^require_consent$' "$SRC"

# Everything interactive must be collected before the first destructive step.
# If a prompt moved after partition_disk, a typo or a Ctrl-C would leave a
# wiped disk and no system.
order=$(sed -n '/^main() {/,/^}/p' "$SRC" | grep -oE '^  (preflight|select_disk|select_secondary_disks|collect_identity|collect_passwords|partition_disk|setup_secondary_disks|install_base|configure_system|chown_secondary_disks|write_postinstall)$' | tr -d ' ')
first_destructive=$(echo "$order" | grep -nE '^(partition_disk|setup_secondary_disks|install_base)$' | head -1 | cut -d: -f1)
last_prompt=$(echo "$order" | grep -nE '^(select_disk|select_secondary_disks|collect_identity|collect_passwords)$' | tail -1 | cut -d: -f1)
if [[ -n "$first_destructive" && -n "$last_prompt" ]] && ((last_prompt < first_destructive)); then
  pass "all prompts are collected before the first destructive step"
else
  fail "all prompts are collected before the first destructive step" \
    "main() order: $(echo "$order" | tr '\n' ' ')"
fi

# ── Secrets ──────────────────────────────────────────────────────────────────
# Passwords go through a 0600 temp file, never argv: argv is world-readable
# via /proc while the chroot runs.
chroot_call=$(grep -A3 '^  arch-chroot /mnt' "$SRC" || true)
if grep -qE 'ROOT_PW|USER_PW' <<< "$chroot_call"; then
  fail "passwords are not passed on the arch-chroot command line" "$chroot_call"
else
  pass "passwords are not passed on the arch-chroot command line"
fi
assert_grep "password temp file is created under a restrictive umask" '^  umask 077' "$SRC"
assert_grep "password temp file is destroyed after the chroot" 'shred -u /mnt/root/\.pw_tmp' "$SRC"

# ── Driver prerequisites ─────────────────────────────────────────────────────
# nvidia-dkms builds a kernel module at install time; without linux-headers in
# the pacstrap set it fails inside the chroot, on a machine with no GPU driver.
if grep -qE 'nvidia-dkms' "$BUILD/chroot-config.sh"; then
  assert_grep "linux-headers is in the pacstrap set (nvidia-dkms builds against it)" \
    'linux-headers' "$SRC"
fi

# The chroot layer is being ported to Python and runs in the installed system,
# not on the ISO. Neither `base` nor `base-devel` pulls python, so nothing else
# carries it onto the disk.
pacstrap_set=$(sed -n '/^  pacstrap -K \/mnt/,/^$/p' "$SRC")
if grep -qw 'python' <<< "$pacstrap_set"; then
  pass "python is in the pacstrap set (the chroot layer needs an interpreter)"
else
  fail "python is in the pacstrap set (the chroot layer needs an interpreter)" \
    "$pacstrap_set"
fi

# ── Editor picker ────────────────────────────────────────────────────────────
# The three arrays are indexed by the same number. If they drift out of sync
# the user picks one editor and gets another, or the shell's EDITOR points at
# a binary that was never installed.
names=$(grep -c '^  "' <(sed -n '/^EDITOR_NAMES=(/,/^)/p' "$BUILD/setup.sh"))
pkgs=$(sed -n 's/^EDITOR_PKGS=( *\(.*\) *)$/\1/p' "$BUILD/setup.sh" | wc -w)
cmds=$(sed -n 's/^EDITOR_CMDS=( *\(.*\) *)$/\1/p' "$BUILD/setup.sh" | wc -w)
if [[ "$names" == "$pkgs" && "$pkgs" == "$cmds" ]] && ((names > 0)); then
  pass "EDITOR_NAMES/PKGS/CMDS are the same length ($names)"
else
  fail "EDITOR_NAMES/PKGS/CMDS are the same length" "names=$names pkgs=$pkgs cmds=$cmds"
fi

# ── Destructive-command safety ───────────────────────────────────────────────
# `rm -rf` on an unset variable expands to `rm -rf /`.
assert_not_grep "no rm -rf on a bare variable" 'rm -rf +"?\$\{?[A-Za-z_]+\}?"?/?$' "$SRC"

# `A && mkfs.X || mkfs.Y` reads as if/else but is not one: when mkfs.X fails,
# mkfs.Y runs against the same partition. On the ESP that means ext4 where
# FAT32 belongs, and a machine that never boots. Use a real if/else.
# `[^#]*` keeps this off comment lines -- including the one at the mkfs call
# that explains why the chain form is wrong.
assert_not_grep "no filesystem is created from an && || chain" \
  '^[^#]*&&[^#]*\bmkfs\.[a-z0-9]+\b[^#]*\|\|' "$SRC"

# ── Swap layout ──────────────────────────────────────────────────────────────
# SWAP_SIZE has to be parsed before wipefs: a typo should abort while the disk
# is still intact, not after it has been erased.
swap_parse_line=$(grep -n 'swap_mib "\$SWAP_SIZE"' "$SRC" | head -1 | cut -d: -f1)
wipe_line=$(grep -n '^  wipefs -af "\$DISK"$' "$SRC" | head -1 | cut -d: -f1)
if [[ -n "$swap_parse_line" && -n "$wipe_line" ]] && ((swap_parse_line < wipe_line)); then
  pass "SWAP_SIZE is validated before the disk is wiped"
else
  fail "SWAP_SIZE is validated before the disk is wiped" \
    "swap_mib at line ${swap_parse_line:-none}, wipefs at line ${wipe_line:-none}"
fi

# SWAP_SIZE=0 must produce no swap partition rather than a zero-length one,
# which is what parted chokes on. Both firmware paths need the no-swap variant.
noswap=$(grep -cE 'mkpart primary ext4 513MiB 100%' "$SRC")
if [[ "$noswap" == "2" ]]; then
  pass "both EFI and BIOS paths have a no-swap layout"
else
  fail "both EFI and BIOS paths have a no-swap layout" "found $noswap no-swap mkpart lines, expected 2"
fi

# mkswap must key off SWAP_PART being set, not off re-parsing SWAP_SIZE --
# SWAP_PART is the single source of truth for whether the partition exists.
assert_grep "mkswap runs only when a swap partition was created" \
  '\[\[ -n "\$SWAP_PART" \]\] && \{ mkswap' "$SRC"

# ── Pacman hooks ─────────────────────────────────────────────────────────────
# `nvidia-dkms` is not a package any more, only a provide of nvidia-open-dkms,
# and pacman hooks match real package names. A hook targeting it never fires.
# mkinitcpio's own 90-mkinitcpio-install.hook already covers kernel and DKMS
# rebuilds via path triggers.
assert_not_grep "no pacman hook targets the vanished nvidia-dkms package" \
  '^Target=nvidia-dkms' "$SRC"

# ── Upstream tracking ────────────────────────────────────────────────────────
# HyDE tracks master so the desktop config keeps pace with the compositor
# Arch rolls forward underneath it -- but the ref stays overridable so a run
# can be pinned when reproducibility matters more.
assert_grep "HyDE ref defaults to master and is overridable" \
  '^HYDE_REF="\$\{HYDE_REF:-master\}"$' "$BUILD/setup.sh"
assert_grep "an existing HyDE checkout is moved onto HYDE_REF, not reused" \
  'git -C "\$HOME/HyDE" checkout --force "\$HYDE_REF"' "$BUILD/setup.sh"
assert_grep "an existing HyDE checkout is brought up to date" \
  'git -C "\$HOME/HyDE" fetch' "$BUILD/setup.sh"

# ── Config-format compatibility ──────────────────────────────────────────────
# Tracking master is only safe if the combination is verified afterwards: the
# failure mode is silent, and shows up as a black screen on the next boot.
assert_grep "the installed Hyprland version is checked against the deployed config" \
  'pacman -Q hyprland' "$BUILD/setup.sh"
assert_grep "the check looks for HyDE's Lua entry point" \
  'hypr/hyde\.lua' "$BUILD/setup.sh"
assert_grep "a format mismatch is repeated at the end of the run" \
  'BEFORE REBOOTING' "$BUILD/setup.sh"

# ── Hyprland entry point ─────────────────────────────────────────────────────
# HYPRLAND_CONFIG comes from HyDE's uwsm drop-in. The non-uwsm fallback skips
# it, so it has to name HyDE's Lua entry point itself or the session comes up
# bare. hyde.lua is the entry point; hyprland.lua is loaded by it.
assert_grep "the non-uwsm fallback points Hyprland at HyDE's entry point" \
  'exec Hyprland -c .*hypr/hyde\.lua' "$BUILD/setup.sh"

# ── User data ────────────────────────────────────────────────────────────────
# HyDE overwrites ~/.config wholesale; the backup is the only way back.
assert_grep "~/.config is backed up before HyDE deploys over it" \
  'cp -r "\$HOME/\.config" "\$HOME/\.config\.backup' "$BUILD/setup.sh"

suite_summary
