#!/usr/bin/env bash
# Produce a golden argv trace for one or more functions of install-arch.sh.
#
#   tests/lib/trace.sh <install-arch.sh> <workdir> <fn>...
#
# The named functions are lifted out of the installer (lib/functions.sh), every
# external command they reach is replaced by tests/shims/shim, and the shim log
# left in <workdir>/shim.log is the trace: one line per command, in the order
# it was issued, with its arguments exactly as passed.
#
# That trace is the acceptance criterion for the Python port. Phase 1 diffs a
# plan built by plan_partitions() against a trace of partition_disk, and a
# green diff means the Python issues the same commands as the bash it replaces
# -- an argument transposed in a parted invocation cannot survive it.
#
# The traced function's own configuration comes from the environment (DISK,
# SWAP_SIZE, EFI_MODE, ROOT_LABEL...), which is the same set of globals the
# prompts would have filled in. Prompts inside the function read stdin, so the
# caller pipes the answers in.
#
# Limitation, and the reason Phase 0 traces partition_disk and install_base
# only: functions that write to /mnt (configure_system, write_postinstall) need
# a writable /mnt, so they have to be traced inside a container. The shims are
# already there for them; the driver is not.
set -euo pipefail

SRC="${1:?usage: trace.sh <install-arch.sh> <workdir> <fn>...}"
WORK="${2:?usage: trace.sh <install-arch.sh> <workdir> <fn>...}"
shift 2
(($# > 0)) || { echo "trace.sh: name at least one function to trace" >&2; exit 2; }

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=functions.sh
source "$HERE/functions.sh"

# Every command the outer installer shells out to. A name missing from this
# list is a command that would run for real, so the list is checked against
# what the shim actually shadows below rather than trusted.
SHIMMED=(
  lsblk findmnt lspci blkid
  wipefs parted partprobe
  mkfs.fat mkfs.ext4 mkfs.btrfs mkswap swapon
  # Relabelling a partition the installer was told to keep: one command per
  # filesystem, because none of them agree on a flag.
  e2label fatlabel ntfslabel xfs_admin btrfs
  mount umount mkdir
  pacman pacman-key pacstrap reflector arch-chroot genfstab
  ping sleep chmod chown shred
)

# Two guards, because the failure they prevent is a wiped disk.
#
# The first is the one that matters: a device path that does not exist has
# nothing to destroy even if every shim below were missing. Callers pass
# /dev/nvme9n9 and /dev/sdz for exactly this reason -- they parse identically
# to the real thing and cannot resolve to it.
if [[ -b "${DISK:-}" ]]; then
  echo "trace.sh: refusing to trace against '$DISK', which is a real block device" >&2
  exit 1
fi
# The second is defence in depth: as a normal user even a missed shim fails on
# permissions. Containers run as root, so they opt out explicitly.
if [[ "$EUID" -eq 0 && -z "${TRACE_ALLOW_ROOT:-}" ]]; then
  echo "trace.sh: refusing to run as root; set TRACE_ALLOW_ROOT=1 in a container" >&2
  exit 1
fi

SHIMS="$WORK/shims"
LOG="$WORK/shim.log"
mkdir -p "$SHIMS"
: > "$LOG"
for name in "${SHIMMED[@]}"; do
  cp "$HERE/../shims/shim" "$SHIMS/$name"
  chmod +x "$SHIMS/$name"
done

export SHIM_LOG="$LOG"
export SHIM_BIN="$SHIMS"
export PATH="$SHIMS:$PATH"

for name in "${SHIMMED[@]}"; do
  resolved="$(command -v "$name" || true)"
  if [[ "$resolved" != "$SHIMS/$name" ]]; then
    echo "trace.sh: $name resolves to '${resolved:-nothing}', not the shim" >&2
    exit 1
  fi
done

# The installer's UI helpers. They are not lifted with the rest because their
# definitions are column-aligned (`info()    { ... }`) and the lifter matches a
# single space -- and because a trace wants them out of the way. They print to
# stderr so stdout stays free for anything a traced function genuinely emits.
info()    { echo "[i] $*" >&2; }
success() { echo "[+] $*" >&2; }
warn()    { echo "[!] $*" >&2; }
header()  { echo "== $* ==" >&2; }
die()     { echo "[x] $*" >&2; exit 1; }

# Defaults matching install-arch.sh:74-95, so a caller only has to set what it
# is varying. The parallel secondary-disk arrays are declared because `set -u`
# makes an unset array fatal the moment a traced function measures one.
#
# HOSTNAME is set by bash itself, so the default below never fires: a caller
# that cares about it has to pass it, or the trace picks up the machine's own
# hostname and stops being reproducible. tests/parity.py passes the full set.
: "${HOSTNAME:=archbox}"
: "${USERNAME:=user}"
: "${TIMEZONE:=Europe/Zurich}"
: "${LOCALE:=en_US.UTF-8}"
: "${KEYMAP:=us}"
: "${SWAP_SIZE:=8G}"
: "${ROOT_LABEL:=arch}"
: "${DISK:=/dev/nvme9n9}"
: "${EFI_MODE:=true}"
SECONDARY_DISKS=() SECONDARY_PARTS=() SECONDARY_LABELS=()
SECONDARY_MOUNTS=() SECONDARY_FORMATS=()

# Bash cannot export an array, so secondary disks arrive as one string:
#   SECONDARY_SPEC='dev|part|label|mount|fs;dev|part|label|mount|fs'
# and are unpacked into the five parallel arrays the installer indexes.
if [[ -n "${SECONDARY_SPEC:-}" ]]; then
  IFS=';' read -ra _entries <<< "$SECONDARY_SPEC"
  for _entry in "${_entries[@]}"; do
    [[ -z "$_entry" ]] && continue
    IFS='|' read -r _dev _part _label _mount _fs <<< "$_entry"
    SECONDARY_DISKS+=("$_dev")
    SECONDARY_PARTS+=("$_part")
    SECONDARY_LABELS+=("$_label")
    SECONDARY_MOUNTS+=("$_mount")
    SECONDARY_FORMATS+=("$_fs")
  done
fi

# part_suffix and swap_mib are called by the functions under trace, so they are
# lifted whether or not the caller asked for them.
load_functions "$SRC" part_suffix swap_mib "$@" >/dev/null

for fn in "$@"; do
  "$fn"
done
