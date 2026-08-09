"""Golden argv traces of install-arch.sh, for the port to diff against.

Not a test module: this is the harness tests/test_parity.py drives. It runs a
function of the bash installer with every external command replaced by
tests/shims/shim, and returns what the shim logged -- the ordered list of
commands the bash would have issued.

Phase 1 onwards, the same list is what `plan()` has to produce for the same
`Config`. Comparing them is stronger than any hand-written expectation,
because nobody writes the expectation: the bash does.
"""

from __future__ import annotations

import os
import shutil
import subprocess
from collections.abc import Mapping, Sequence
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
INSTALLER = REPO / "install-arch.sh"
TRACE = REPO / "tests" / "lib" / "trace.sh"

HAVE_BASH = shutil.which("bash") is not None

# Device paths that parse exactly like the real thing and cannot resolve to it:
# nvme9n9 takes the "p" partition suffix, sdz takes none. Using /dev/nvme0n1
# here would put a real disk one missing shim away from wipefs, on the machine
# of whoever runs the tests. trace.sh refuses a path that is a block device.
FAKE_NVME = "/dev/nvme9n9"
FAKE_SATA = "/dev/sdz"

# install-arch.sh:74-95. Passed in full on every trace: several of these are
# also shell variables bash sets for itself, so leaving one out means the trace
# quietly picks up the host's value.
DEFAULTS: dict[str, str] = {
    "DISK": FAKE_NVME,
    "EFI_MODE": "true",
    "SWAP_SIZE": "8G",
    "ROOT_LABEL": "arch",
    "HOSTNAME": "archbox",
    "USERNAME": "user",
    "TIMEZONE": "Europe/Zurich",
    "LOCALE": "en_US.UTF-8",
    "KEYMAP": "us",
}

# partition_disk asks before it wipes, and that prompt is an invariant
# (40-invariants). Answering it is the harness's job, not a reason to add an
# unattended flag to the bash.
CONFIRM_WIPE = "yes\n"


class TraceFailed(RuntimeError):
    """The traced bash exited non-zero, so its trace means nothing."""


def bash_trace(
    functions: Sequence[str],
    work: Path,
    *,
    config: Mapping[str, str] | None = None,
    stdin: str = "",
) -> list[str]:
    """Run `functions` of install-arch.sh under shims; return the argv trace."""
    work.mkdir(parents=True, exist_ok=True)
    env = {
        "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
        "HOME": str(work),
        **DEFAULTS,
        **(config or {}),
    }
    completed = subprocess.run(
        ["bash", str(TRACE), str(INSTALLER), str(work), *functions],
        env=env,
        input=stdin,
        capture_output=True,
        text=True,
        check=False,
    )
    if completed.returncode != 0:
        raise TraceFailed(
            f"tracing {' '.join(functions)} exited {completed.returncode}\n"
            f"{completed.stderr.strip()}"
        )
    return normalise((work / "shim.log").read_text(encoding="utf-8"), work)


def normalise(log: str, work: Path) -> list[str]:
    """Strip what changes between two identical runs.

    Only the temp directory, which is different on every run and appears in
    nothing the installer issues today. Nothing is sorted: order is half of
    what the trace exists to check.
    """
    lines = []
    for raw in log.splitlines():
        line = raw.replace(str(work), "<work>").rstrip()
        if line:
            lines.append(line)
    return lines
