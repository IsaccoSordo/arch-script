"""The runner, from the two sides that matter: dry runs and secrets."""

from __future__ import annotations

from pathlib import Path

import pytest

from arch_installer.run import StepFailed, execute, format_plan, usb_ids
from arch_installer.steps import Step

PLAN = [
    Step(argv=["wipefs", "-af", "/dev/sdz"], why="Erase /dev/sdz", destructive=True),
    Step(argv=["mkfs.ext4", "-F", "-L", "arch", "/dev/sdz1"], why="Format root"),
]


def test_a_plan_renders_as_comments_and_commands() -> None:
    """A reason, then the command it explains, then the next."""
    lines = format_plan(PLAN)
    commands = [line for line in lines if not line.startswith("#")]
    assert commands == ["wipefs -af /dev/sdz", "mkfs.ext4 -F -L arch /dev/sdz1"]


def test_a_redirection_is_shown() -> None:
    """`genfstab -U /mnt` alone reads as a no-op; the point is where it goes."""
    step = Step(
        argv=["genfstab", "-U", "/mnt"],
        why="Record the mounted filesystems",
        stdout_append="/mnt/etc/fstab",
    )
    assert step.display() == "genfstab -U /mnt >> /mnt/etc/fstab"
    # ...and stays out of the trace, which is compared against a shim log, and
    # the shim sees an argv rather than a shell.
    assert step.trace() == "genfstab -U /mnt"


def test_a_command_is_rendered_so_it_can_be_pasted() -> None:
    """Half the plan is sed scripts. Unquoted, they are a different program."""
    step = Step(
        argv=["sed", "-i", "s/^#Color/Color/", "/etc/pacman.conf"],
        why="Colour pacman's output",
    )
    assert step.display() == "sed -i 's/^#Color/Color/' /etc/pacman.conf"


def test_destructive_steps_are_marked() -> None:
    """A user skimming --dry-run should not have to know what wipefs does."""
    lines = format_plan(PLAN)
    assert lines[0] == "# Erase /dev/sdz  [DESTRUCTIVE]"
    assert "[DESTRUCTIVE]" not in lines[2]


def test_a_dry_run_spawns_nothing(capsys: pytest.CaptureFixture[str]) -> None:
    """The plan above would destroy a disk. Nothing here may reach one.

    `false` is in the plan for that reason: it exits non-zero, so a dry run
    that quietly executed would fail this test rather than pass it.
    """
    execute([*PLAN, Step(argv=["false"], why="Prove nothing ran")], dry_run=True)
    out = capsys.readouterr().out
    assert "wipefs -af /dev/sdz" in out
    assert "Erase /dev/sdz" in out


def test_a_password_never_reaches_a_dry_run(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Rule 4, as a test: argv is printed in full, so secrets go through stdin.

    /proc/<pid>/cmdline is world-readable, and --dry-run output ends up in
    terminals, screenshots and bug reports.
    """
    step = Step(
        argv=["chpasswd", "--root", "/mnt"],
        why="Set the root password",
        stdin="root:hunter2\n",
    )
    execute([step], dry_run=True)
    captured = capsys.readouterr()
    assert "hunter2" not in captured.out + captured.err
    assert "hunter2" not in "\n".join(format_plan([step]))


def test_a_failed_step_names_what_it_was_for() -> None:
    """An installer that stops halfway has to say where, in the user's terms."""
    step = Step(argv=["false"], why="Prove failures are reported")
    with pytest.raises(StepFailed, match="Prove failures are reported"):
        execute([step])


def test_a_step_runs_for_real_when_it_is_not_a_dry_run() -> None:
    """The other half of the dry-run test: this walks the whole path."""
    execute([Step(argv=["true"], why="Prove execution works")])


def test_usb_ids_come_from_sysfs_not_lsusb(tmp_path: Path) -> None:
    """The wheel default is read before anything is installed, usbutils
    included. lsusb not being there crashed setup.sh before its first question.

    Interfaces sit beside devices and have no ids; they are skipped.
    """
    for name, vendor, product in (("1-1", "046d", "c267"), ("1-2", "05ac", "024f")):
        (tmp_path / name).mkdir()
        (tmp_path / name / "idVendor").write_text(f"{vendor}\n")
        (tmp_path / name / "idProduct").write_text(f"{product}\n")
    (tmp_path / "1-1:1.0").mkdir()
    assert usb_ids(tmp_path) == ["046d:c267", "05ac:024f"]
