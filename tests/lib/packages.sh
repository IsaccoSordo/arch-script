#!/usr/bin/env bash
# Pull every literal package name the installer hands to pacman/pacstrap/yay.
#
# The lists are plain backslash-continued argument lists, plus the EDITOR_PKGS
# array. Anything containing a $ is a runtime value and is skipped.
set -euo pipefail

# collect_packages <file...>
collect_packages() {
  awk '
    function emit(line,   n, i, parts) {
      sub(/#.*$/, "", line)              # strip trailing comments
      gsub(/\\$/, "", line)              # strip continuation backslash
      n = split(line, parts, /[ \t]+/)
      for (i = 1; i <= n; i++) {
        t = parts[i]
        if (t == "") continue
        if (t ~ /^-/) continue           # flags
        if (t ~ /\$/) continue           # runtime values
        if (t ~ /^(sudo|pacman|pacstrap|yay|paru)$/) continue
        if (t ~ /^\/mnt$/) continue      # pacstrap target
        if (t !~ /^[a-z0-9][a-z0-9._+-]*$/) continue
        print t
      }
    }
    # Start of an install command.
    /(pacstrap|pacman -S |yay -S |paru -S )/ && !/-Si|-Ss|-Scc|-Syu|-Sy / {
      line = $0
      sub(/^.*(pacstrap[^ ]*|pacman -S[^ ]*|yay -S[^ ]*|paru -S[^ ]*)/, "", line)
      emit(line)
      cont = ($0 ~ /\\[ \t]*$/)
      next
    }
    cont { emit($0); cont = ($0 ~ /\\[ \t]*$/); next }
    # Literal package arrays, e.g. EDITOR_PKGS=( a b c )
    /^[A-Z_]+_PKGS=\(/ {
      line = $0
      sub(/^[^(]*\(/, "", line); sub(/\).*$/, "", line)
      emit(line)
    }
  ' "$@" | sort -u
}

if [[ "${BASH_SOURCE[0]}" == "${0}" ]]; then
  collect_packages "$@"
fi
