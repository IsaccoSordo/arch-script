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

if ! load_functions "$SRC" part_suffix swap_mib wheel_driver_for kernel_at_least; then
  fail "load pure helpers" "extraction failed"
  suite_summary
  exit 1
fi
pass "loaded part_suffix, swap_mib, wheel_driver_for, kernel_at_least"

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

# ── wheel_driver_for ─────────────────────────────────────────────────────────
# Picking the wrong driver here means a wheel with no force feedback, so every
# brand family gets a case. IDs from github.com/JacKeTUs/linux-steering-wheels.
check_eq "G923 PS  -> trueforce"    "trueforce" "$(wheel_driver_for 046d:c267)"
check_eq "G923 PC  -> trueforce"    "trueforce" "$(wheel_driver_for 046d:c266)"
check_eq "G923 Xbox-> trueforce"    "trueforce" "$(wheel_driver_for 046d:c26e)"
check_eq "G29      -> new-lg4ff"    "new-lg4ff" "$(wheel_driver_for 046d:c24f)"
check_eq "G27      -> new-lg4ff"    "new-lg4ff" "$(wheel_driver_for 046d:c29b)"
check_eq "G920     -> in-tree"      "in-tree"   "$(wheel_driver_for 046d:c262)"
check_eq "T300RS   -> tmff2"        "tmff2"     "$(wheel_driver_for 044f:b66e)"
check_eq "T248     -> tmff2"        "tmff2"     "$(wheel_driver_for 044f:b696)"
check_eq "TMX      -> tminit"       "tminit"    "$(wheel_driver_for 044f:b67f)"
check_eq "old TM   -> in-tree"      "in-tree"   "$(wheel_driver_for 044f:b654)"
check_eq "Fanatec DD  -> fanatecff" "fanatecff" "$(wheel_driver_for 0eb7:0020)"
check_eq "Fanatec CSL -> fanatecff" "fanatecff" "$(wheel_driver_for 0eb7:0e03)"
check_eq "Moza R9  -> pidff"        "pidff"     "$(wheel_driver_for 346e:0002)"
check_eq "Cammus C5-> pidff"        "pidff"     "$(wheel_driver_for 3416:0301)"
check_eq "Simucube 2 Pro -> pidff"  "pidff"     "$(wheel_driver_for 16d0:0d60)"
check_eq "PXN V10  -> pidff"        "pidff"     "$(wheel_driver_for 11ff:3245)"
check_eq "Asetek Forte -> pidff"    "pidff"     "$(wheel_driver_for 2433:f301)"
# VID 0483 is STMicro and shared: Simagic and VRS must split on product id.
check_eq "Simagic Alpha -> simagic" "simagic"   "$(wheel_driver_for 0483:0522)"
check_eq "VRS DFP -> pidff"         "pidff"     "$(wheel_driver_for 0483:a355)"
check_eq "Simagic EVO -> simagic"   "simagic"   "$(wheel_driver_for 3670:0501)"
check_eq "uppercase is handled"     "trueforce" "$(wheel_driver_for 046D:C267)"

for bad in "046d:c084" "1234:5678" "not-an-id" ""; do
  if wheel_driver_for "$bad" >/dev/null 2>&1; then
    fail "wheel_driver_for rejects '$bad'" "matched as $(wheel_driver_for "$bad")"
  else
    pass "wheel_driver_for rejects '$bad'"
  fi
done

# ── kernel_at_least ──────────────────────────────────────────────────────────
# hid-universal-pidff is in-tree from 6.15; below that the DKMS build is needed.
for v in "7.1.5-arch1-2" "6.15.0-arch1" "6.16.2"; do
  kernel_at_least "$v" 6 15 && pass "kernel_at_least: $v >= 6.15" \
    || fail "kernel_at_least: $v >= 6.15" "returned false"
done
for v in "6.14.9-arch1" "6.1.0" "5.15.140"; do
  kernel_at_least "$v" 6 15 && fail "kernel_at_least: $v < 6.15" "returned true" \
    || pass "kernel_at_least: $v < 6.15"
done
kernel_at_least "garbage" 6 15 && fail "kernel_at_least rejects garbage" "returned true" \
  || pass "kernel_at_least rejects garbage"

# ── layout arithmetic ────────────────────────────────────────────────────────
# Root starts right after the 513MiB boot partition plus whatever swap takes.
check_eq "root starts at 8705MiB with 8G swap" "8705" "$(( 513 + $(swap_mib 8G) ))"
check_eq "root starts at 513MiB with no swap"  "513"  "$(( 513 + $(swap_mib 0) ))"

suite_summary
