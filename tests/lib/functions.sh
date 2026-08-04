#!/usr/bin/env bash
# Pull individual functions out of install-arch.sh so they can be called
# directly.
#
# The script cannot be sourced: it runs main() at the bottom, demands root and
# starts partitioning. Lifting one function out is the only way to exercise it
# without a disk.
set -euo pipefail

# extract_function <source-script> <function-name>
# Prints the function definition, from `name() {` to the closing brace at
# column 0.
extract_function() {
  local src="$1" fn="$2"
  awk -v fn="$fn" '
    $0 ~ "^" fn "\\(\\) \\{" { infn = 1 }
    infn { print }
    infn && /^\}$/ { exit }
  ' "$src"
}

# load_functions <source-script> <fn>... -- defines the named functions in the
# current shell.
load_functions() {
  local src="$1"; shift
  local fn body
  for fn in "$@"; do
    body="$(extract_function "$src" "$fn")"
    if [[ -z "$body" ]]; then
      echo "load_functions: '$fn' not found in $src" >&2
      return 1
    fi
    eval "$body"
  done
}
