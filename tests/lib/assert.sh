#!/usr/bin/env bash
# Minimal assertion helpers. No bats dependency: the suites need to run on a
# bare Arch ISO shell as easily as in CI.
set -euo pipefail

: "${TESTS_PASSED:=0}"
: "${TESTS_FAILED:=0}"

_g() { printf '\033[0;32m'; }
_r() { printf '\033[0;31m'; }
_y() { printf '\033[1;33m'; }
_x() { printf '\033[0m'; }

pass() {
  TESTS_PASSED=$((TESTS_PASSED + 1))
  echo -e "  $(_g)✓$(_x) $1"
}

fail() {
  TESTS_FAILED=$((TESTS_FAILED + 1))
  echo -e "  $(_r)✗$(_x) $1"
  [[ -n "${2:-}" ]] && echo "      $2"
  return 0
}

skip() {
  echo -e "  $(_y)−$(_x) $1 (skipped: ${2:-no reason given})"
}

# assert_ok <description> <command...>
assert_ok() {
  local desc="$1"; shift
  local out
  if out=$("$@" 2>&1); then
    pass "$desc"
  else
    fail "$desc" "$(echo "$out" | head -20)"
  fi
}

# assert_grep <description> <pattern> <file> -- file must contain pattern (ERE)
assert_grep() {
  local desc="$1" pattern="$2" file="$3"
  if grep -qE "$pattern" "$file"; then
    pass "$desc"
  else
    fail "$desc" "pattern not found in ${file}: $pattern"
  fi
}

# assert_not_grep <description> <pattern> <file>
assert_not_grep() {
  local desc="$1" pattern="$2" file="$3"
  local hits
  if hits=$(grep -nE "$pattern" "$file"); then
    fail "$desc" "unexpected match in ${file}:"$'\n'"$(echo "$hits" | head -10)"
  else
    pass "$desc"
  fi
}

suite_summary() {
  echo ""
  if ((TESTS_FAILED > 0)); then
    echo -e "$(_r)FAIL$(_x)  ${TESTS_PASSED} passed, ${TESTS_FAILED} failed"
    return 1
  fi
  echo -e "$(_g)PASS$(_x)  ${TESTS_PASSED} passed"
  return 0
}
