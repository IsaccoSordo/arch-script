#!/usr/bin/env bash
# Test runner for install-arch.sh.
#
#   tests/run.sh              run everything
#   tests/run.sh 10 40        run only the suites whose number matches
#   SKIP_NETWORK=1 tests/run.sh    offline subset (no repo resolution)
#
# Suites are ordered cheapest-first: syntax, lint, package resolution,
# invariants, then the containerised dry run.
set -uo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
BUILD_DIR="${BUILD_DIR:-$(mktemp -d "${TMPDIR:-/tmp}/arch-script-tests.XXXXXX")}"
export BUILD_DIR
CLEAN_BUILD="${KEEP_BUILD:-}"

cleanup() { [[ -z "$CLEAN_BUILD" ]] && rm -rf "$BUILD_DIR" 2>/dev/null; return 0; }
trap cleanup EXIT

BOLD='\033[1m'; GREEN='\033[0;32m'; RED='\033[0;31m'; RESET='\033[0m'

# Every suite works from the extracted layers, so extraction happens once here.
# shellcheck source=lib/extract.sh
source "$ROOT/tests/lib/extract.sh"
if ! extract_all "$ROOT/install-arch.sh" "$BUILD_DIR" >/dev/null; then
  echo -e "${RED}extraction failed -- the embedded heredocs could not be read${RESET}" >&2
  exit 1
fi

filters=("$@")
matches() {
  ((${#filters[@]} == 0)) && return 0
  local f
  for f in "${filters[@]}"; do [[ "$1" == *"$f"* ]] && return 0; done
  return 1
}

failed=()
for suite in "$ROOT"/tests/suites/*.sh; do
  name="$(basename "$suite" .sh)"
  matches "$name" || continue
  echo ""
  echo -e "${BOLD}── $name ──${RESET}"
  bash "$suite" || failed+=("$name")
done

echo ""
if ((${#failed[@]} == 0)); then
  echo -e "${GREEN}${BOLD}all suites passed${RESET}"
  exit 0
fi
echo -e "${RED}${BOLD}failing suites: ${failed[*]}${RESET}"
exit 1
