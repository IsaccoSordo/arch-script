#!/usr/bin/env bash
# Parse every layer with bash -n, including the two scripts that only exist
# as heredoc text until install time. Catches the failure mode that is
# otherwise invisible until after a full install and reboot: a syntax error
# in ~/setup.sh, discovered by the user, on a fresh machine.
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$(cd "$HERE/../.." && pwd)"
# shellcheck source=../lib/assert.sh
source "$ROOT/tests/lib/assert.sh"

BUILD="${BUILD_DIR:?BUILD_DIR not set}"

echo "10-syntax: parsing all shell layers"

for f in "$ROOT/install-arch.sh" "$ROOT/purge_fastfetch.sh"; do
  assert_ok "bash -n $(basename "$f")" bash -n "$f"
done

for f in "$BUILD"/*.sh; do
  assert_ok "bash -n $(basename "$f") (extracted)" bash -n "$f"
done

# Every heredoc that the installer opens must be terminated. An unterminated
# heredoc still parses (bash reads to EOF) but silently truncates the script
# it was supposed to write.
missing=""
while read -r delim; do
  grep -qE "^${delim}$" "$ROOT/install-arch.sh" || missing+=" $delim"
done < <(grep -oE "<<-? *'[A-Z_]+'" "$ROOT/install-arch.sh" | grep -oE "[A-Z_]+" | sort -u)

if [[ -z "$missing" ]]; then
  pass "every heredoc delimiter is terminated at column 0"
else
  fail "every heredoc delimiter is terminated at column 0" "unterminated:$missing"
fi

suite_summary
