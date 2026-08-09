"""The only module allowed to call `input()`.

Prompt wording is a user-visible contract: someone who has run this installer
before knows what "Type 'yes' to continue" means and answers it without
reading. When install-arch.sh's 33 reads move here they get translated, not
redesigned -- a better flow is a separate change, after parity is proven.

tests/test_layering.py asserts the containment, so a stray `input()` in
planning code is caught rather than discovered by an unattended run that hangs
forever waiting on a tty nobody is watching.
"""

from __future__ import annotations

import getpass


def ask(prompt: str, default: str = "") -> str:
    """Read one line, falling back to `default` on an empty answer."""
    shown = f"{prompt} [{default}]: " if default else f"{prompt}: "
    answer = input(shown).strip()
    return answer or default


def confirm(prompt: str, *, expect: str = "yes") -> bool:
    """Read one line and compare it to `expect`.

    Typed in full, never a bare y/N: the two callers that matter are the
    consent gate and the wipe confirmation, and both are worth a moment's
    friction.
    """
    return input(f"{prompt}: ").strip() == expect


def ask_secret(prompt: str) -> str:
    """Read a password without echoing it."""
    return getpass.getpass(f"{prompt}: ")
