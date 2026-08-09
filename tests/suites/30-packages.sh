#!/usr/bin/env bash
# Every package name the installer asks for must still be installable.
#
# Arch is rolling: packages get renamed, merged into another package, or
# dropped. When that happens the installer dies partway through -- after
# partitioning, on a machine with no desktop yet. This is the cheapest check
# for it and needs no VM.
#
# "Installable" is not the same as "exists". pacman resolves a target through
# `provides`, so a name can survive its own package's deletion: nvidia-dkms is
# gone as a package but is provided by nvidia-open-dkms, and libva-mesa-driver
# is now only a provide of mesa. Both still install. The suite reports those
# separately -- they are the early warning that a rename already happened.
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$(cd "$HERE/../.." && pwd)"
# shellcheck source=../lib/assert.sh
source "$ROOT/tests/lib/assert.sh"
# shellcheck source=../lib/packages.sh
source "$ROOT/tests/lib/packages.sh"

echo "30-packages: resolving package names against live repos"

if [[ -n "${SKIP_NETWORK:-}" ]]; then
  skip "package resolution" "SKIP_NETWORK set"
  suite_summary
  exit 0
fi

# Both copies, while both exist. The bash is scraped because it is shell; the
# port's data file is read, because it is data. Until Phase 4 deletes the bash
# the two lists overlap almost entirely, and `sort -u` collapses that -- what
# matters is that a name reachable by either implementation is checked.
DATA="$ROOT/src/arch_installer/data/packages.toml"
mapfile -t PKGS < <(
  {
    collect_packages "$ROOT/install-arch.sh"
    collect_packages_toml "$DATA"
  } | sort -u
)

if ((${#PKGS[@]} == 0)); then
  fail "extracted at least one package name" "the extractor matched nothing -- did the install command syntax change?"
  suite_summary
  exit 1
fi
pass "extracted ${#PKGS[@]} package names"

# A name only the port asks for is one the bash scraper would never see. If
# this ever prints nothing, the TOML reader has silently stopped working.
if [[ -f "$DATA" ]]; then
  only_data=$(comm -13 \
    <(collect_packages "$ROOT/install-arch.sh") \
    <(collect_packages_toml "$DATA") | tr '\n' ' ')
  if [[ -n "$only_data" ]]; then
    echo "  … from data/packages.toml and nowhere else: ${only_data% }"
  fi
fi

# Classify one package: silent if it is a real package, PROVIDES if it only
# survives as someone else's `provides`, MISSING if neither.
CLASSIFY='for p in PKGLIST; do
    if pacman -Si "$p" >/dev/null 2>&1; then
      continue
    elif pacman -S --print --noconfirm "$p" >/dev/null 2>&1; then
      echo "PROVIDES $p"
    else
      echo "MISSING $p"
    fi
  done'

rc=0
if command -v pacman >/dev/null 2>&1 && [[ -f /etc/arch-release ]]; then
  # On an Arch host, resolve against the local sync database directly. Faster
  # than a container, and it works when docker networking is unavailable.
  # Uses whatever the db already has -- syncing needs root.
  echo "  … resolving against the host pacman database"
  report=$(eval "${CLASSIFY/PKGLIST/${PKGS[*]}}") || rc=$?
elif command -v docker >/dev/null 2>&1; then
  # The archlinux image ships no multilib section at all, so it has to be
  # added rather than uncommented -- the installer's own sed targets a real
  # Arch pacman.conf, which does carry the commented block.
  report=$(docker run --rm archlinux:base sh -c "
    printf '\n[multilib]\nInclude = /etc/pacman.d/mirrorlist\n' >> /etc/pacman.conf
    pacman -Sy --noconfirm >/dev/null 2>&1 || exit 90
    ${CLASSIFY/PKGLIST/${PKGS[*]}}
  ") || rc=$?
else
  skip "repo resolution" "no pacman and no docker"
  suite_summary
  exit 0
fi

if ((rc == 90)); then
  fail "sync repos in container" "pacman -Sy failed (network or mirror problem)"
  suite_summary
  exit 1
fi

mapfile -t not_in_repos < <(grep '^MISSING ' <<< "$report" | cut -d' ' -f2-)
provides=$(grep '^PROVIDES ' <<< "$report" | cut -d' ' -f2- | tr '\n' ' ')

# Whatever the official repos do not have should be in the AUR -- those are the
# ones the installer hands to yay.
missing=()
if ((${#not_in_repos[@]} > 0)); then
  query=""
  for p in "${not_in_repos[@]}"; do query+="&arg[]=$p"; done
  aur_json=$(curl -sS --max-time 30 "https://aur.archlinux.org/rpc/v5/info?${query#&}") || aur_json=""
  compact="${aur_json//[[:space:]]/}"
  for p in "${not_in_repos[@]}"; do
    grep -q "\"Name\":\"$p\"" <<< "$compact" || missing+=("$p")
  done
  aur_found=$((${#not_in_repos[@]} - ${#missing[@]}))
  ((aur_found > 0)) && echo "  … ${aur_found} package(s) resolved from the AUR"
fi

if ((${#missing[@]} == 0)); then
  pass "all ${#PKGS[@]} packages are installable (official repos + AUR)"
else
  fail "all packages are installable" "not in any repo, not in the AUR, not provided by anything: ${missing[*]}"
fi

if [[ -n "$provides" ]]; then
  echo "  note: installed via provides, not as themselves: $provides"
  echo "        these packages were renamed or merged upstream. They still"
  echo "        install today; the provide is what is keeping them working."
fi

suite_summary
