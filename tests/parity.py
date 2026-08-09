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
from collections.abc import Iterable, Mapping, Sequence
from pathlib import Path

from arch_installer.config import Config
from arch_installer.steps import Step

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


# Commands that only ask the machine a question. The bash runs them mid-install
# and branches on the answer; the Python reads them while building its `Config`
# and plans from data. That relocation is the point of the port, so a trace is
# compared with them removed -- what has to match is the commands that change
# something.
QUERIES = ("lsblk", "findmnt", "lspci", "blkid")


def commands_only(trace: list[str]) -> list[str]:
    """A trace with the read-only queries dropped."""
    return [line for line in trace if line.split(" ")[0] not in QUERIES]


def plan_trace(steps: Iterable[Step]) -> list[str]:
    """A plan in the same shape as a trace, ready to diff against one."""
    return [step.trace() for step in steps]


def bash_env(config: Config) -> dict[str, str]:
    """The environment that makes the bash see the same install as `config`.

    Both sides then answer the same question, which is the only way the diff
    means anything. Two parts to it: the globals the installer would have
    filled in from its prompts, and the machine state the shims stand in for --
    what is already on a partition, and what is mounted from it.
    """
    env = {
        "DISK": config.disk,
        "EFI_MODE": "true" if config.efi else "false",
        "SWAP_SIZE": config.swap,
        "ROOT_LABEL": config.root_label,
        "USERNAME": config.username,
        "HOSTNAME": config.hostname,
    }
    if not config.secondary:
        return env

    env["SECONDARY_SPEC"] = ";".join(
        "|".join([s.device, s.partition, s.label, s.mount, s.fs])
        for s in config.secondary
    )
    # One shim, one answer: a Config mixing two kept partitions with different
    # filesystems cannot be traced. Nothing needs to yet, and a wrong answer
    # here would show up as a diff rather than as a silent pass.
    kept = [s for s in config.secondary if s.fs == "keep"]
    if kept:
        env["SHIM_FSTYPE"] = kept[0].existing_fs
        # `findmnt -n <part>` is a yes/no question in the bash. The shim
        # answers no by exiting non-zero, which it does when this is empty.
        env["SHIM_LIVE_SRC"] = kept[0].mounted[0] if kept[0].mounted else ""
    formatted = [s for s in config.secondary if s.fs != "keep"]
    if formatted:
        env["SHIM_MOUNTED"] = "\n".join(
            f"{device} /somewhere" for device in formatted[0].mounted
        )
    return env
