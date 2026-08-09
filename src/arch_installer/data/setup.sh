#!/usr/bin/env bash
# Deploy the desktop. Written by the installer; run this after the first login.
#
#   bash ~/setup.sh                 deploy
#   bash ~/setup.sh --dry-run       print what it would do, run nothing
#
# Safe to run again: every step is guarded, so a run that failed halfway can be
# fixed and repeated. Pin HyDE to a tag instead of tracking master with:
#   HYDE_REF=v26.7.4 bash ~/setup.sh
set -euo pipefail

# The installer copied its own package here rather than expecting a checkout to
# survive the reboot.
export PYTHONPATH="$HOME/.local/lib${PYTHONPATH:+:$PYTHONPATH}"
exec python3 -m arch_installer post "$@"
