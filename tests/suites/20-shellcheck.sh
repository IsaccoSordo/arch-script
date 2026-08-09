#!/usr/bin/env bash
# shellcheck over all three layers. Uses a local shellcheck if present,
# otherwise the official container image.
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$(cd "$HERE/../.." && pwd)"
# shellcheck source=../lib/assert.sh
source "$ROOT/tests/lib/assert.sh"

BUILD="${BUILD_DIR:?BUILD_DIR not set}"
SEVERITY="${SHELLCHECK_SEVERITY:-warning}"

echo "20-shellcheck: linting all shell layers (severity>=${SEVERITY})"

# Collect the real files plus the extracted ones in a single directory so the
# container invocation stays simple.
cp "$ROOT/install-arch.sh" "$ROOT/purge_fastfetch.sh" "$BUILD/"
cp "$ROOT/.shellcheckrc" "$BUILD/" 2>/dev/null || true

run_shellcheck() {
  if command -v shellcheck >/dev/null 2>&1; then
    (cd "$BUILD" && shellcheck -s bash --severity="$SEVERITY" -f gcc ./*.sh)
  elif command -v docker >/dev/null 2>&1; then
    # --network none: linting needs no network, and it keeps the suite working
    # on hosts where docker's veth setup is broken.
    docker run --rm --network none -v "$BUILD:/mnt" -w /mnt koalaman/shellcheck:stable \
      -s bash --severity="$SEVERITY" -f gcc ./*.sh
  else
    return 127
  fi
}

out=""
if out=$(run_shellcheck 2>&1); then
  pass "shellcheck clean across all layers"
else
  rc=$?
  if ((rc == 127)); then
    skip "shellcheck" "no shellcheck binary and no docker"
  else
    # Map extracted-file line numbers back to install-arch.sh so the report
    # points at the file you actually edit.
    chroot_off=$(grep -nE "<< 'CHROOT_SCRIPT'" "$ROOT/install-arch.sh" | cut -d: -f1)
    setup_off=$(grep -nE "<< 'SETUP_EOF'" "$ROOT/install-arch.sh" | cut -d: -f1)
    mapped=$(echo "$out" | awk -v c="$chroot_off" -v s="$setup_off" -F: '
      /^\.\/chroot-config\.sh:/ { printf "install-arch.sh:%d: (in CHROOT_SCRIPT)%s\n", $2 + c, substr($0, index($0, $4)); next }
      /^\.\/setup\.sh:/         { printf "install-arch.sh:%d: (in SETUP_EOF)%s\n",     $2 + s, substr($0, index($0, $4)); next }
      { print }')
    fail "shellcheck clean across all layers" "$mapped"
  fi
fi

suite_summary
