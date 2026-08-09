"""The dotfile bodies this installer writes, read from `data/`.

They live as files rather than as Python strings for two reasons. They are
shell and TOML, so an editor highlights them, a linter can be pointed at them,
and a diff of a change to one reads as a change to a config file rather than to
a string literal. And several contain `${XDG_DATA_HOME:-$HOME/.local/share}`,
which has to reach the target verbatim -- kept in Python they would be one
careless f-string away from being expanded at plan time.

Read once at import, so planning stays pure.
"""

from __future__ import annotations

from pathlib import Path

_DATA = Path(__file__).resolve().parent.parent / "data"


def _read(name: str) -> str:
    return (_DATA / name).read_text(encoding="utf-8")


# Starship reads ~/.config/starship.toml directly, independently of ZDOTDIR,
# so this can be written before HyDE has decided where zsh's config lives.
STARSHIP = _read("starship.toml.tmpl")

# Appended to HyDE's ~/.config/zsh/.zshrc, which is the file whose own header
# says "Add user configurations here". Appended rather than written: HyDE's
# commented alias suggestions and its EDITOR export are worth keeping.
ZSHRC_BLOCK = _read("zshrc-block.zsh")

# ~/.zprofile. Gated on TTY1 so an ssh login or a second console does not try
# to start a compositor.
ZPROFILE = _read("zprofile.zsh")

# Firefox on Wayland natively, rather than through XWayland.
FIREFOX_ENV = _read("firefox.conf")

# SDDM unlocks the login keyring with the user's password at login, because by
# default they are the same password. Without these two lines libsecret clients
# -- VS Code, Chromium -- fail with "no valid keyring".
PAM_KEYRING = _read("pam-gnome-keyring.conf")
