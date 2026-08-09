"""Putting the installer on the machine it just installed.

The desktop is deployed after the first reboot, by which time the live
environment is gone and the checkout the installer ran from with it. So the
package is *copied* onto the target rather than fetched again, and a launcher
is left where the closing message tells people to look: `~/setup.sh`.
"""

from __future__ import annotations

from pathlib import Path

from arch_installer.config import Config
from arch_installer.steps import Step

from .post import home_of

# Where the package lands on the target. Under the user's home rather than
# site-packages: no pip runs during an install, and a file the user owns is one
# they can read before agreeing to run it.
LIB = ".local/lib"
LAUNCHER = "setup.sh"

_DATA = Path(__file__).resolve().parent.parent / "data"
LAUNCHER_BODY = (_DATA / "setup.sh").read_text(encoding="utf-8")


def package_source() -> str:
    """The directory holding this package, to be copied onto the target.

    A path, not a read: nothing here opens anything, so planning stays pure.
    """
    return str(Path(__file__).resolve().parent.parent)


def plan_delivery(config: Config, source: str) -> list[Step]:
    """Copy the package into the new system and leave a launcher in ~."""
    home = home_of(config.username)
    owner = f"{config.username}:{config.username}"
    return [
        Step(
            argv=["mkdir", "-p", f"/mnt{home}/{LIB}"],
            why=f"Create {home}/{LIB} in the new system",
        ),
        Step(
            argv=["cp", "-r", source, f"/mnt{home}/{LIB}/arch_installer"],
            why="Copy the installer's own package onto the target",
        ),
        Step(
            argv=["tee", f"/mnt{home}/{LAUNCHER}"],
            why=f"Write {home}/{LAUNCHER}, which deploys the desktop after reboot",
            stdin=LAUNCHER_BODY,
        ),
        Step(
            argv=["chmod", "+x", f"/mnt{home}/{LAUNCHER}"],
            why=f"Make {home}/{LAUNCHER} executable",
        ),
        # Through the chroot, so the name resolves to the uid the new system
        # gave it rather than to whatever that name means on the ISO.
        Step(
            argv=["arch-chroot", "/mnt", "chown", "-R", owner, home],
            why=f"Give {config.username} their home directory",
        ),
    ]
