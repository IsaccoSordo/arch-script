#!/usr/bin/env bash
# Execute the post-install layer for real, against stubbed commands.
#
# ~/setup.sh is 303 lines of the installer -- the HyDE deploy, the zsh
# rewiring, the Hyprland auto-launch -- and none of it runs until a user has
# already installed Arch and rebooted. Running it in a container with pacman,
# yay, git and friends stubbed out exercises the actual control flow: the
# idempotency guards, the seds against HyDE's files, the heredocs it writes.
#
# What this catches: unbound variables, guards that never fire, seds that no
# longer match, files written to the wrong path, a second run that corrupts
# what the first run wrote.
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$(cd "$HERE/../.." && pwd)"
# shellcheck source=../lib/assert.sh
source "$ROOT/tests/lib/assert.sh"

BUILD="${BUILD_DIR:?BUILD_DIR not set}"

echo "50-dryrun: executing the post-install layer against stubs"

if ! command -v docker >/dev/null 2>&1; then
  skip "post-install dry run" "docker not available"
  suite_summary
  exit 0
fi

WORK="$BUILD/dryrun"
rm -rf "$WORK"
mkdir -p "$WORK/shims"
cp "$BUILD/setup.sh" "$WORK/setup.sh"
cp "$ROOT/tests/shims/shim" "$WORK/shims/shim"
chmod +x "$WORK/shims/shim"

cat > "$WORK/run.sh" <<'RUNNER'
#!/usr/bin/env bash
# Runs inside the container.
set -uo pipefail

export HOME=/home/tester
export USER=tester
export SHIM_BIN=/work/shims
export SHIM_LOG=/work/shim.log
mkdir -p "$HOME" /work
: > "$SHIM_LOG"

for c in sudo pacman yay git systemctl usermod chsh makepkg swww fc-cache flatpak lsusb; do
  cp /work/shims/shim "/work/shims/$c"
  chmod +x "/work/shims/$c"
done
export PATH="/work/shims:$PATH"

# The one interactive prompt is the editor picker; "1" is the documented default.
echo "1" | bash /work/setup.sh > /work/run1.log 2>&1
echo "run1=$?" > /work/status

# Re-running has to be safe: the script is meant to be idempotent, and a second
# run is exactly what happens when someone fixes one step and re-invokes it.
cp -a "$HOME" /work/home-after-run1
echo "1" | bash /work/setup.sh > /work/run2.log 2>&1
echo "run2=$?" >> /work/status
cp -a "$HOME" /work/home-after-run2

# Third run, clean HOME, simulating a HyDE checkout from before the Lua
# migration on a Hyprland that no longer reads .conf. The config-format check
# is supposed to catch exactly this and say so.
export HOME=/home/tester-nolua
export HYDE_STUB_NO_LUA=1
export SHIM_HYPRLAND_VERSION=0.57.0-1
mkdir -p "$HOME"
echo "1" | bash /work/setup.sh > /work/run3.log 2>&1
echo "run3=$?" >> /work/status

# Fourth run: a wheel *is* plugged in and the user says yes. Exercises the
# detection, the driver mapping and the install calls, all against stubs.
export HOME=/home/tester-wheel
export SHIM_WHEEL=1
export SHIM_LOG=/work/shim-wheel.log
unset HYDE_STUB_NO_LUA
export SHIM_HYPRLAND_VERSION=0.57.0-1
mkdir -p "$HOME"; : > "$SHIM_LOG"
printf '1\ny\n\n' | bash /work/setup.sh > /work/run4.log 2>&1
echo "run4=$?" >> /work/status

# The container runs as root on a bind mount; without this the caller cannot
# clean up its own temp directory.
chmod -R a+rwX /work 2>/dev/null || true
RUNNER
chmod +x "$WORK/run.sh"

# --network none: every external command is stubbed, so the run needs no
# network -- and this keeps the suite working where docker's veth is broken.
docker run --rm --network none -v "$WORK:/work" archlinux:base bash /work/run.sh >/dev/null 2>&1 || true

if [[ ! -f "$WORK/status" ]]; then
  fail "post-install layer runs to completion" "container produced no result"
  suite_summary
  exit 1
fi

# shellcheck disable=SC1091
source "$WORK/status"

if [[ "${run1:-1}" == "0" ]]; then
  pass "first run exits 0"
else
  fail "first run exits 0" "$(tail -25 "$WORK/run1.log" 2>/dev/null)"
fi

if [[ "${run2:-1}" == "0" ]]; then
  pass "second run exits 0 (idempotent)"
else
  fail "second run exits 0 (idempotent)" "$(tail -25 "$WORK/run2.log" 2>/dev/null)"
fi

H="$WORK/home-after-run1"

# The files the installer is responsible for producing.
if [[ -f "$H/.zprofile" ]]; then
  pass "~/.zprofile written"
  assert_grep "auto-launch is gated on TTY1" 'tty\) = /dev/tty1' "$H/.zprofile"
  # The written file, not the source: this is the string that actually runs at
  # login, after the heredoc decided what to expand and what to leave alone.
  assert_grep "fallback launch names HyDE's Lua entry point" \
    'exec Hyprland -c "\$\{XDG_DATA_HOME:-\$HOME/\.local/share\}/hypr/hyde\.lua"' "$H/.zprofile"
else
  fail "~/.zprofile written" "not created"
fi

if [[ -f "$H/.config/zsh/.zshrc" ]]; then
  pass "HyDE's ~/.config/zsh/.zshrc still present after edits"
  assert_grep "zinit block appended" 'ZINIT_HOME' "$H/.config/zsh/.zshrc"
  assert_grep "EDITOR exported" '^export EDITOR=' "$H/.config/zsh/.zshrc"
else
  fail "HyDE's ~/.config/zsh/.zshrc still present after edits" "missing"
fi

# The proof of idempotency is the state after the second run: the guarded
# block must appear once, and the EDITOR export must not accumulate.
AFTER2="$WORK/home-after-run2/.config/zsh/.zshrc"
if [[ -f "$AFTER2" ]]; then
  markers=$(grep -c 'user-shell-config (do not edit marker)' "$AFTER2" || true)
  editors=$(grep -c '^export EDITOR=' "$AFTER2" || true)
  if [[ "$markers" == "1" ]]; then
    pass "guarded zshrc block still appears once after a second run"
  else
    fail "guarded zshrc block still appears once after a second run" "found $markers copies"
  fi
  if [[ "$editors" == "1" ]]; then
    pass "EDITOR export does not accumulate across runs"
  else
    fail "EDITOR export does not accumulate across runs" "found $editors copies"
  fi
else
  fail "zshrc survives a second run" "missing after run 2"
fi

if [[ -f "$H/.config/zsh/user.zsh" ]]; then
  assert_grep "HYDE_ZSH_NO_PLUGINS uncommented by sed" '^HYDE_ZSH_NO_PLUGINS=1' "$H/.config/zsh/user.zsh"
  assert_grep "HYDE_ZSH_PROMPT unset uncommented by sed" '^unset HYDE_ZSH_PROMPT' "$H/.config/zsh/user.zsh"
else
  fail "~/.config/zsh/user.zsh present" "missing"
fi

# The config-format check: silent when the pair matches, loud when it does not.
if [[ -f "$WORK/run1.log" ]]; then
  if grep -q "matches the config format HyDE deployed" "$WORK/run1.log"; then
    pass "config-format check confirms a matching Hyprland/HyDE pair"
  else
    fail "config-format check confirms a matching Hyprland/HyDE pair" \
      "$(grep -i 'hyprland\|config format' "$WORK/run1.log" | head -5)"
  fi
fi

if [[ -f "$WORK/run3.log" ]]; then
  if grep -q "needs the Lua config" "$WORK/run3.log" && grep -q "BEFORE REBOOTING" "$WORK/run3.log"; then
    pass "a pre-Lua HyDE on Hyprland 0.57 is caught, and repeated at the end"
  else
    fail "a pre-Lua HyDE on Hyprland 0.57 is caught, and repeated at the end" \
      "no warning in run3: $(tail -15 "$WORK/run3.log")"
  fi
  if [[ "${run3:-1}" == "0" ]]; then
    pass "the mismatch warns rather than aborting the run"
  else
    fail "the mismatch warns rather than aborting the run" "run3 exited ${run3:-?}"
  fi
fi

# The wheel section: silent skip when nothing is plugged in, and no prompt --
# an optional section must never block an unattended run.
if [[ -f "$WORK/run1.log" ]]; then
  if grep -q "No racing wheel detected" "$WORK/run1.log"; then
    pass "wheel section skips cleanly when no wheel is present"
  else
    fail "wheel section skips cleanly when no wheel is present" \
      "$(grep -iA2 "Racing Wheel" "$WORK/run1.log" | head -8)"
  fi
fi

# With a G923 PS plugged in and the user saying yes: detected, mapped to the
# right driver, and the install actually issued.
if [[ -f "$WORK/run4.log" ]]; then
  if grep -q "046d:c267 -> trueforce" "$WORK/run4.log"; then
    pass "G923 PS is detected and mapped to the trueforce driver"
  else
    fail "G923 PS is detected and mapped to the trueforce driver" \
      "$(grep -iA3 "Racing Wheel" "$WORK/run4.log" | head -10)"
  fi

  if grep -q "yay -S --noconfirm --needed logi-wheel-gui" "$WORK/shim-wheel.log" 2>/dev/null; then
    pass "the driver package install is actually issued"
  else
    fail "the driver package install is actually issued" \
      "$(grep -E "^yay" "$WORK/shim-wheel.log" 2>/dev/null | head -5)"
  fi

  if grep -q "yay -S --noconfirm --needed oversteer" "$WORK/shim-wheel.log" 2>/dev/null; then
    pass "Oversteer is installed for a Logitech wheel"
  else
    fail "Oversteer is installed for a Logitech wheel" "not found in shim log"
  fi

  if [[ "${run4:-1}" == "0" ]]; then
    pass "the wheel path completes without aborting the run"
  else
    fail "the wheel path completes without aborting the run" "$(tail -15 "$WORK/run4.log")"
  fi
fi

# Warnings in the log mean a guard did not match -- usually because HyDE
# changed its layout underneath the installer.
if [[ -f "$WORK/run1.log" ]] && grep -q 'HyDE may have changed its layout\|HyDE install may have failed' "$WORK/run1.log"; then
  fail "no HyDE-layout warnings on a clean run" "$(grep 'HyDE' "$WORK/run1.log" | head -5)"
else
  pass "no HyDE-layout warnings on a clean run"
fi

suite_summary
