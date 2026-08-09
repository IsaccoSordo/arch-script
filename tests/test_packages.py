"""Every package name the installer asks for must still be installable.

Arch is rolling: packages get renamed, merged into another package, or dropped.
When that happens the installer dies partway through -- after partitioning, on
a machine with no desktop yet. This is the cheapest check for it and needs no
VM.

"Installable" is not the same as "exists". pacman resolves a target through
`provides`, so a name can outlive its own package: `nvidia-dkms` is gone as a
package and is provided by `nvidia-open-dkms`, and `libva-mesa-driver` is only
a provide of `mesa`. Both still install. Those are reported as warnings rather
than failures -- they are the early warning that a rename already happened, and
that the provide is the only thing holding the name up.

Needs network, and either a local pacman or docker. Skips loudly when it has
neither, and when SKIP_NETWORK is set.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import urllib.parse
import urllib.request
import warnings
from pathlib import Path

import pytest

from arch_installer.packages import AUR, EDITORS, SETS, WHEEL_DRIVERS

AUR_RPC = "https://aur.archlinux.org/rpc/v5/info"

# One shell fragment, run either on the host or in a container. Silent for a
# real package, PROVIDES for a name that only survives as someone else's, and
# MISSING for neither.
CLASSIFY = """
for p in {names}; do
  if pacman -Si "$p" >/dev/null 2>&1; then
    continue
  elif pacman -S --print --noconfirm "$p" >/dev/null 2>&1; then
    echo "PROVIDES $p"
  else
    echo "MISSING $p"
  fi
done
"""

# The archlinux image ships no multilib section at all, so it has to be added
# rather than uncommented -- unlike a real Arch pacman.conf, which carries the
# block commented out. Without it every lib32- name looks missing.
CONTAINER = """
printf '\\n[multilib]\\nInclude = /etc/pacman.d/mirrorlist\\n' >> /etc/pacman.conf
pacman -Sy --noconfirm >/dev/null 2>&1 || exit 90
"""


def every_name() -> list[str]:
    """Every package name in data/packages.toml, deduplicated and sorted."""
    names: set[str] = set()
    for group in SETS.values():
        names.update(group)
    for group in AUR.values():
        names.update(group)
    names.update(WHEEL_DRIVERS.values())
    names.update(editor.package for editor in EDITORS)
    return sorted(names)


def on_arch() -> bool:
    return shutil.which("pacman") is not None and Path("/etc/arch-release").is_file()


def classify(names: list[str]) -> str:
    """Ask pacman about every name at once, on the host or in a container."""
    script = CLASSIFY.format(names=" ".join(names))
    if on_arch():
        # Against the local sync database: faster than a container, and it
        # works where docker networking does not. Uses whatever the database
        # already has, because syncing it needs root.
        return subprocess.run(
            ["sh", "-c", script], capture_output=True, text=True, check=False
        ).stdout

    completed = subprocess.run(
        ["docker", "run", "--rm", "archlinux:base", "sh", "-c", CONTAINER + script],
        capture_output=True,
        text=True,
        check=False,
    )
    if completed.returncode == 90:
        pytest.fail("pacman -Sy failed in the container (network or mirror problem)")
    return completed.stdout


def in_aur(names: list[str]) -> set[str]:
    """Which of these the AUR knows about.

    Whatever the official repos do not have should be here -- those are the
    ones the installer hands to yay.
    """
    if not names:
        return set()
    query = urllib.parse.urlencode([("arg[]", name) for name in names])
    with urllib.request.urlopen(f"{AUR_RPC}?{query}", timeout=30) as response:  # noqa: S310
        payload = json.load(response)
    return {entry["Name"] for entry in payload.get("results", [])}


needs_repos = pytest.mark.skipif(
    bool(os.environ.get("SKIP_NETWORK")) or not (on_arch() or shutil.which("docker")),
    reason="needs network, and either a local pacman or docker",
)


def test_there_are_names_to_check() -> None:
    """A test that passes because it found nothing is not a test."""
    assert len(every_name()) > 50


@needs_repos
def test_every_package_is_installable() -> None:
    names = every_name()
    report = classify(names)

    provides = [
        line.split()[1] for line in report.splitlines() if line.startswith("PROVIDES ")
    ]
    not_in_repos = [
        line.split()[1] for line in report.splitlines() if line.startswith("MISSING ")
    ]
    missing = sorted(set(not_in_repos) - in_aur(not_in_repos))

    if provides:
        warnings.warn(
            "installed via provides, not as themselves: "
            + ", ".join(sorted(provides))
            + ". These were renamed or merged upstream. They still install "
            "today; the provide is what is keeping them working.",
            stacklevel=1,
        )

    assert not missing, (
        f"not in any repo, not in the AUR, not provided by anything: {missing}. "
        "Arch renamed or dropped them; find what replaced them and update "
        "src/arch_installer/data/packages.toml."
    )
