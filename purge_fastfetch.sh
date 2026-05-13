#!/usr/bin/env bash
# =============================================================================
#  Purge Fastfetch Script
#  Surgically removes fastfetch from HyDE's hyde-shell and zsh config files
#  Author: Isacco Sordo <https://github.com/IsaccoSordo>
#
#  ─────────────────────────────────────────────────────────────────────────────
#  DISCLAIMER. READ BEFORE RUNNING
#  ─────────────────────────────────────────────────────────────────────────────
#  This script is provided "AS IS", without warranty of any kind, express or
#  implied, including but not limited to the warranties of merchantability,
#  fitness for a particular purpose, and noninfringement. It performs
#  DESTRUCTIVE operations including (but not limited to) editing shell
#  startup files, modifying the hyde-shell binary, uninstalling system
#  packages, and deleting configuration directories.
#
#  By proceeding, you acknowledge that:
#    • You are solely responsible for any outcome of running this script,
#      including data loss or broken shell configuration.
#    • You have reviewed the source code and understand what it does.
#    • The author and contributors are NOT liable for any direct, indirect,
#      incidental, special, consequential, or punitive damages arising from
#      the use or inability to use this script.
#
#  The script is open source and visible to you. Use at your own risk.
# =============================================================================
#
#  Usage:
#    chmod +x purge_fastfetch.sh
#    ./purge_fastfetch.sh          # dry-run (safe preview)
#    ./purge_fastfetch.sh --apply  # actually make changes
# =============================================================================

RED='\033[0;31m'; YEL='\033[0;33m'; GRN='\033[0;32m'
CYN='\033[0;36m'; BLD='\033[1m'; RST='\033[0m'
info()  { echo -e "${CYN}[info]${RST}  $*"; }
ok()    { echo -e "${GRN}[done]${RST}  $*"; }
warn()  { echo -e "${YEL}[warn]${RST}  $*"; }
die()   { echo -e "${RED}[fail]${RST}  $*" >&2; exit 1; }

# ─── Disclaimer & consent gate ───────────────────────────────────────────────
require_consent() {
  echo -e "${BLD}${YEL}"
  cat <<'EOF'
═══════════════════════════════════════════════════════════════════════════════
                              ⚠  DISCLAIMER  ⚠
═══════════════════════════════════════════════════════════════════════════════

This script is provided "AS IS", WITHOUT WARRANTY OF ANY KIND, express or
implied. It performs DESTRUCTIVE operations including editing shell startup
files, modifying the hyde-shell binary, uninstalling system packages, and
deleting configuration directories.

By continuing you acknowledge that:
  • You are SOLELY RESPONSIBLE for any outcome, data loss, broken shell
    configuration or anything else.
  • You have reviewed the source code and understand what it does.
  • The author and contributors are NOT LIABLE for any damages of any kind
    arising from the use or inability to use this script.

The source is open and visible to you. Use at your own risk.

═══════════════════════════════════════════════════════════════════════════════
EOF
  echo -e "${RST}"
  echo -ne "${BLD}Type ${GRN}yes${RST}${BLD} to accept and continue, anything else to abort: ${RST}"
  local reply
  read -r reply
  if [[ "$reply" != "yes" ]]; then
    die "Consent not given, aborting."
  fi
  ok "Consent recorded. Proceeding."
}

require_consent

APPLY=false
[[ "${1:-}" == "--apply" ]] && APPLY=true

if ! $APPLY; then
  echo -e "\n${YEL}╔══════════════════════════════════════════╗"
  echo -e "║  DRY-RUN. Nothing will be changed yet    ║"
  echo -e "║  Re-run with --apply to execute          ║"
  echo -e "╚══════════════════════════════════════════╝${RST}\n"
fi

patch_file() {
  local file="$1"
  [[ -f "$file" ]] || { warn "Not found: $file"; return; }
  local hits
  hits=$(grep -n 'fastfetch' "$file" 2>/dev/null || true)
  [[ -z "$hits" ]] && { info "Clean: $file"; return; }

  warn "fastfetch references in $file:"
  echo "$hits" | sed 's/^/        /'

  if $APPLY; then
    cp "$file" "${file}.bak_nokill"
    # 1. Delete lines containing fastfetch (not comment, avoids breaking syntax)
    # 2. Also delete any preceding line that ends with \ (continuation into the deleted line)
    sed -i -E '/fastfetch/{
      # remove the fastfetch line itself
      d
    }' "$file"
    # Clean up any orphaned trailing backslash on the line before where fastfetch was
    # (e.g.  somevar='foo' \  followed by  fastfetch=... \, the \ is now dangling)
    sed -i -E ':loop; N; s/\\\n[[:space:]]*\n/\n/; t loop' "$file" 2>/dev/null || true
    # Simpler pass: remove lines that are now just a bare trailing backslash
    sed -i -E '/^[[:space:]]*\\[[:space:]]*$/d' "$file"
    ok "Patched: $file  (backup → ${file}.bak_nokill)"
  else
    echo "        → would DELETE those lines (not comment, avoids broken continuations)"
  fi
}

# ═══════════════════════════════════════════════════════════════
#  1. THE REAL CULPRIT: hyde-shell binary
#     It's a shell script. Patch the fastfetch call inside it
# ═══════════════════════════════════════════════════════════════
echo -e "\n${BLD}── 1. hyde-shell script ──────────────────────────${RST}"

HYDE_SHELL_BIN="$HOME/.local/bin/hyde-shell"

# Also check PATH
if ! [[ -f "$HYDE_SHELL_BIN" ]]; then
  HYDE_SHELL_BIN=$(command -v hyde-shell 2>/dev/null || true)
fi

if [[ -z "$HYDE_SHELL_BIN" || ! -f "$HYDE_SHELL_BIN" ]]; then
  warn "hyde-shell not found, skipping"
else
  info "Found hyde-shell at: $HYDE_SHELL_BIN"
  # Show what's in it related to fastfetch
  hits=$(grep -n 'fastfetch' "$HYDE_SHELL_BIN" 2>/dev/null || true)
  if [[ -z "$hits" ]]; then
    info "No fastfetch references inside hyde-shell binary"
  else
    warn "fastfetch calls inside hyde-shell:"
    echo "$hits" | sed 's/^/        /'
    if $APPLY; then
      cp "$HYDE_SHELL_BIN" "${HYDE_SHELL_BIN}.bak_nokill"
      sed -i '/fastfetch/d' "$HYDE_SHELL_BIN"
      sed -i -E '/^[[:space:]]*\\[[:space:]]*$/d' "$HYDE_SHELL_BIN"
      ok "Patched hyde-shell  (backup → ${HYDE_SHELL_BIN}.bak_nokill)"
    else
      echo "        → would comment out those lines"
    fi
  fi
fi

# ═══════════════════════════════════════════════════════════════
#  2. Search for hyde-shell calls anywhere that invoke fastfetch
#     e.g.  hyde-shell fastfetch logo
# ═══════════════════════════════════════════════════════════════
echo -e "\n${BLD}── 2. Any config calling 'hyde-shell fastfetch' ──${RST}"
SEARCH_DIRS=(
  "$HOME/.config/zsh"
  "$HOME/.config/hyde"
  "$HOME/.config/hypr"
  "$HOME/.config/kitty"
)
for dir in "${SEARCH_DIRS[@]}"; do
  [[ -d "$dir" ]] || continue
  while IFS= read -r f; do
    if grep -qI 'fastfetch\|hyde-shell.*fetch' "$f" 2>/dev/null; then
      patch_file "$f"
    fi
  done < <(find "$dir" -type f 2>/dev/null)
done

# Also patch top-level dotfiles
for f in "$HOME"/.zshrc "$HOME"/.zprofile "$HOME"/.zshenv "$HOME"/.bashrc; do
  patch_file "$f"
done

# ═══════════════════════════════════════════════════════════════
#  3. Remove fastfetch package + config dir
# ═══════════════════════════════════════════════════════════════
echo -e "\n${BLD}── 3. Package & config dir ───────────────────────${RST}"

if $APPLY; then
  if pacman -Qi fastfetch &>/dev/null; then
    sudo pacman -Rns --noconfirm fastfetch && ok "fastfetch removed via pacman"
  fi
  for aur in yay paru; do
    if command -v "$aur" &>/dev/null && "$aur" -Qi fastfetch &>/dev/null 2>&1; then
      "$aur" -Rns --noconfirm fastfetch && ok "fastfetch removed via $aur"
    fi
  done
  rm -rf "$HOME/.config/fastfetch" && ok "Deleted ~/.config/fastfetch/"
else
  info "Would uninstall fastfetch package and delete ~/.config/fastfetch/"
fi

# ═══════════════════════════════════════════════════════════════
#  4. Delete stale zsh completion dumps
# ═══════════════════════════════════════════════════════════════
echo -e "\n${BLD}── 4. Zsh completion dumps ───────────────────────${RST}"
for dump in "$HOME/.config/zsh"/.zcompdump* "$HOME"/.zcompdump*; do
  [[ -e "$dump" ]] || continue
  if $APPLY; then
    rm -f "$dump" && ok "Deleted: $dump"
  else
    info "Would delete: $dump"
  fi
done

# ═══════════════════════════════════════════════════════════════
#  5. Strip fastfetch from zsh history
# ═══════════════════════════════════════════════════════════════
echo -e "\n${BLD}── 5. Zsh history ────────────────────────────────${RST}"
for hist in "$HOME/.config/zsh/.zsh_history" "$HOME/.zsh_history" "${HISTFILE:-}"; do
  [[ -f "$hist" ]] || continue
  if grep -q 'fastfetch' "$hist" 2>/dev/null; then
    if $APPLY; then
      grep -v 'fastfetch' "$hist" > "${hist}.tmp" && mv "${hist}.tmp" "$hist"
      ok "Cleaned: $hist"
    else
      info "Would strip fastfetch entries from $hist"
    fi
  fi
done

# ═══════════════════════════════════════════════════════════════
#  SUMMARY
# ═══════════════════════════════════════════════════════════════
echo ""
echo -e "${GRN}${BLD}══════════════════════════════════════════════════${RST}"
if $APPLY; then
  echo -e "${GRN}${BLD}  Done! Now open a NEW terminal window to verify.${RST}"
  echo -e "${GRN}${BLD}  If still showing, run:${RST}"
  echo -e "${GRN}${BLD}    grep -rn 'fastfetch' ~/.config/zsh ~/.config/hyde ~/.local/bin/hyde-shell${RST}"
else
  echo -e "${YEL}${BLD}  Dry-run complete. Run with --apply when ready:${RST}"
  echo -e "${YEL}${BLD}    ./kill_fastfetch.sh --apply${RST}"
fi
echo -e "${GRN}${BLD}══════════════════════════════════════════════════${RST}"