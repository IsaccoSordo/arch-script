#!/usr/bin/env bash
# Unit tests for the pure helpers in install-arch.sh.
#
# These decide the partition table. Getting swap_mib wrong means a wrong
# layout on a disk that has already been wiped, so it is worth testing
# directly rather than inferring from a grep.
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$(cd "$HERE/../.." && pwd)"
# shellcheck source=../lib/assert.sh
source "$ROOT/tests/lib/assert.sh"
# shellcheck source=../lib/functions.sh
source "$ROOT/tests/lib/functions.sh"

SRC="$ROOT/install-arch.sh"

echo "15-units: pure helpers lifted out of the installer"

if ! load_functions "$SRC" part_suffix swap_mib; then
  fail "load part_suffix and swap_mib" "extraction failed"
  suite_summary
  exit 1
fi
pass "loaded part_suffix and swap_mib"

# check_eq <description> <expected> <actual>
check_eq() {
  if [[ "$2" == "$3" ]]; then
    pass "$1"
  else
    fail "$1" "expected '$2', got '$3'"
  fi
}

# ── part_suffix ──────────────────────────────────────────────────────────────
# /dev/nvme0n1 partitions are nvme0n1p1; /dev/sda partitions are sda1.
check_eq "part_suffix nvme -> p"   "p" "$(part_suffix /dev/nvme0n1)"
check_eq "part_suffix sata -> ''"  ""  "$(part_suffix /dev/sda)"
check_eq "part_suffix mmc  -> ''"  ""  "$(part_suffix /dev/mmcblk0)"

# ── swap_mib ─────────────────────────────────────────────────────────────────
check_eq "swap_mib 8G  -> 8192"   "8192"  "$(swap_mib 8G)"
check_eq "swap_mib 16G -> 16384"  "16384" "$(swap_mib 16G)"
check_eq "swap_mib 8   -> 8192"   "8192"  "$(swap_mib 8)"
# The whole point: zero must mean "no swap partition", not a zero-length one.
check_eq "swap_mib 0   -> 0"      "0"     "$(swap_mib 0)"
check_eq "swap_mib 0G  -> 0"      "0"     "$(swap_mib 0G)"
check_eq "swap_mib ''  -> 0"      "0"     "$(swap_mib '')"

# Garbage must fail loudly, before the disk is wiped -- not silently produce a
# partition table built from a mis-parsed number.
for bad in "8GB" "abc" "8 G" "-4G" "4.5G" "8G8G"; do
  if swap_mib "$bad" >/dev/null 2>&1; then
    fail "swap_mib rejects '$bad'" "returned success (value: $(swap_mib "$bad" 2>/dev/null))"
  else
    pass "swap_mib rejects '$bad'"
  fi
done

# ── layout arithmetic ────────────────────────────────────────────────────────
# Root starts right after the 513MiB boot partition plus whatever swap takes.
check_eq "root starts at 8705MiB with 8G swap" "8705" "$(( 513 + $(swap_mib 8G) ))"
check_eq "root starts at 513MiB with no swap"  "513"  "$(( 513 + $(swap_mib 0) ))"

suite_summary
