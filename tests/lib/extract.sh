#!/usr/bin/env bash
# Extract the scripts that install-arch.sh embeds in quoted heredocs.
#
# The installer is three executable layers: the outer script, the chroot
# script it writes to /mnt/root/chroot-config.sh, and the post-install
# script it writes to ~/setup.sh. The last two live inside <<'DELIM'
# heredocs, so bash -n and shellcheck see them as inert strings and check
# nothing. Extracting them to real files is what makes them checkable.
set -euo pipefail

# delimiter:output-filename, one per embedded script.
EMBEDDED=(
  "CHROOT_SCRIPT:chroot-config.sh"
  "SETUP_EOF:setup.sh"
)

# extract_embedded <source-script> <delimiter> <dest-file>
extract_embedded() {
  local src="$1" delim="$2" dest="$3"

  awk -v delim="$delim" '
    # Opening line: cat > ... << '\''DELIM'\''
    !inblock && index($0, "<< " q delim q) { inblock = 1; next }
    # Terminator must sit alone at column 0, exactly as bash requires.
    inblock && $0 == delim { inblock = 0; found = 1; exit }
    inblock { print }
    END { if (!found) exit 1 }
  ' q="'" "$src" > "$dest"
}

# extract_all <source-script> <dest-dir> -- writes every embedded script,
# echoes the paths it produced.
extract_all() {
  local src="$1" dir="$2" entry delim name
  mkdir -p "$dir"
  for entry in "${EMBEDDED[@]}"; do
    delim="${entry%%:*}"
    name="${entry##*:}"
    if ! extract_embedded "$src" "$delim" "$dir/$name"; then
      echo "extract: heredoc '$delim' not found or unterminated in $src" >&2
      return 1
    fi
    if [[ ! -s "$dir/$name" ]]; then
      echo "extract: heredoc '$delim' extracted empty" >&2
      return 1
    fi
    chmod +x "$dir/$name"
    echo "$dir/$name"
  done
}

# Allow running standalone: tests/lib/extract.sh <src> <destdir>
if [[ "${BASH_SOURCE[0]}" == "${0}" ]]; then
  extract_all "$1" "$2"
fi
