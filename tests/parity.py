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
from pathlib import Path, PurePosixPath

from arch_installer.config import GPU_VENDORS, Config
from arch_installer.steps import Step

REPO = Path(__file__).resolve().parents[1]
INSTALLER = REPO / "install-arch.sh"
TRACE = REPO / "tests" / "lib" / "trace.sh"
EXTRACT = REPO / "tests" / "lib" / "extract.sh"
SHIM = REPO / "tests" / "shims" / "shim"

HAVE_BASH = shutil.which("bash") is not None
HAVE_DOCKER = shutil.which("docker") is not None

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


# Commands the chroot script reaches. `base64` is deliberately absent: the bash
# decodes the passwords with it, and a stub would break the decode rather than
# observe it.
CHROOT_SHIMS = [
    "ln",
    "hwclock",
    "sed",
    "locale-gen",
    "pacman",
    "mkinitcpio",
    "grub-install",
    "grub-mkconfig",
    "chpasswd",
    "useradd",
    "systemctl",
]

CHROOT_RUNNER = """#!/usr/bin/env bash
# Runs inside the container: shims on PATH, then the chroot layer, verbatim.
set -uo pipefail

export SHIM_LOG=/work/shim.log
: > "$SHIM_LOG"
for c in {shims}; do
  cp /work/shims/shim "/work/shims/$c"
  chmod +x "/work/shims/$c"
done
export PATH="/work/shims:$PATH"

# configure_system writes this before entering the chroot; the script sources
# it and decodes the two passwords out of it. Without it, `set -e` ends the run
# on line one and the trace is empty.
mkdir -p /root
umask 077
cat > /root/.pw_tmp <<PW
ROOT_PW=$(printf '%s' "root-secret" | base64 -w0)
USER_PW=$(printf '%s' "user-secret" | base64 -w0)
PW

mapfile -t args < /work/args
bash /work/chroot-config.sh "${{args[@]}}" > /work/run.log 2>&1
echo "status=$?" > /work/status
chmod -R a+rwX /work 2>/dev/null || true
"""


def chroot_trace(config: Config, work: Path) -> list[str]:
    """Trace the chroot layer -- `install-arch.sh`'s second executable layer.

    It has to run in a container: every line writes to /etc or /root of the
    system it is configuring, and as a normal user the first redirection fails
    and `set -e` ends the run. `50-dryrun-setup` reaches for the same container
    for the same reason.

    The passwords are not arguments to it. The bash passes them in a 0600 file
    it shreds afterwards, and the container fabricates one -- what comes back
    in the trace is `chpasswd` with an empty argv, which is the property worth
    checking.
    """
    work.mkdir(parents=True, exist_ok=True)
    shims = work / "shims"
    shims.mkdir(exist_ok=True)
    shutil.copy(SHIM, shims / "shim")
    (shims / "shim").chmod(0o755)

    extracted = subprocess.run(
        ["bash", str(EXTRACT), str(INSTALLER), str(work)],
        capture_output=True,
        text=True,
        check=False,
    )
    if extracted.returncode != 0:
        raise TraceFailed(f"extraction failed: {extracted.stderr.strip()}")

    # The ten positional arguments configure_system hands the script, in its
    # order. Written to a file rather than the command line so a hostname with
    # a space in it cannot rewrite the argument list.
    (work / "args").write_text(
        "\n".join(
            [
                config.hostname,
                config.username,
                config.timezone,
                config.locale,
                config.keymap,
                "true" if config.efi else "false",
                config.disk,
                *("true" if v in config.gpus else "false" for v in GPU_VENDORS),
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    (work / "run.sh").write_text(
        CHROOT_RUNNER.format(shims=" ".join(CHROOT_SHIMS)), encoding="utf-8"
    )

    # --network none: everything external is stubbed, so the run needs no
    # network, and it keeps this working where docker's veth setup is broken.
    subprocess.run(
        [
            "docker",
            "run",
            "--rm",
            "--network",
            "none",
            "-v",
            f"{work}:/work",
            "archlinux:base",
            "bash",
            "/work/run.sh",
        ],
        capture_output=True,
        text=True,
        check=False,
    )

    status = work / "status"
    if not status.is_file():
        raise TraceFailed("the container produced no result")
    if status.read_text(encoding="utf-8").strip() != "status=0":
        log = (work / "run.log").read_text(encoding="utf-8")
        raise TraceFailed(f"the chroot layer exited non-zero:\n{log[-2000:]}")
    return normalise((work / "shim.log").read_text(encoding="utf-8"), work)


def chroot_plan_trace(steps: Iterable[Step]) -> list[str]:
    """A chroot plan in the shape the traced script produces.

    Two adjustments, both of them the port rather than a discrepancy in it:

    The `arch-chroot /mnt` prefix comes off, because the bash is *already*
    inside the chroot by the time the shim sees anything -- it wrote a script
    and entered once, where the plan enters per step.

    `tee` steps are dropped. They are file writes, and the bash does its file
    writes with shell redirections, which no shim can observe: `echo x > /etc/f`
    spawns nothing. What is written is asserted directly instead, in
    test_parity.py, since a trace cannot speak for it either way.
    """
    lines = []
    for step in steps:
        argv = step.argv
        if argv[:2] == ["arch-chroot", "/mnt"]:
            argv = argv[2:]
        if PurePosixPath(argv[0]).name == "tee":
            continue
        lines.append(" ".join([PurePosixPath(argv[0]).name, *argv[1:]]))
    return lines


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
