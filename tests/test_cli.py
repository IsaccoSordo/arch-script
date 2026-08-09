"""The entry point: the interpreter preflight, and an honest exit code."""

from __future__ import annotations

import ast
import sys
from pathlib import Path

import pytest

from arch_installer.__main__ import main, preflight

ENTRY_POINT = (
    Path(__file__).resolve().parents[1] / "src" / "arch_installer" / "__main__.py"
)


def test_preflight_passes_on_the_interpreter_running_the_tests() -> None:
    assert preflight() is None


def test_an_old_interpreter_is_told_how_to_fix_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """python reaches the ISO as a dependency of archinstall, not as a package.

    If that ever stops being true the user is on a live ISO with no browser, so
    the message has to carry the command that fixes it.
    """
    monkeypatch.setattr(sys, "version_info", (3, 10, 0, "final", 0))
    problem = preflight()
    assert problem is not None
    assert "pacman -Sy python" in problem


def test_a_missing_python3_is_told_the_same(monkeypatch: pytest.MonkeyPatch) -> None:
    """Layers 2 and 3 invoke `python3` by name, so the symlink has to exist."""
    monkeypatch.setattr("shutil.which", lambda _name: None)
    problem = preflight()
    assert problem is not None
    assert "pacman -Sy python" in problem


def test_the_preflight_runs_before_the_package_is_imported() -> None:
    """__main__.py has to stay parseable by the interpreter it rejects.

    A relative import at module scope would run modern syntax from a sibling
    module before the version check, turning a one-line fix into a traceback.
    """
    tree = ast.parse(ENTRY_POINT.read_text(encoding="utf-8"))
    for node in tree.body:
        if isinstance(node, ast.ImportFrom):
            assert node.level == 0, "relative import at module scope in __main__.py"
            assert node.module != "arch_installer"
        assert not isinstance(node, ast.Match), "match statement in __main__.py"


def test_unattended_without_a_config_names_the_missing_flag(
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert main(["--unattended"]) == 2
    assert "--config PATH" in capsys.readouterr().err


def test_an_unreadable_config_is_a_usage_error(
    capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    assert main(["--config", str(tmp_path / "absent.toml")]) == 2
    assert "cannot read" in capsys.readouterr().err


def config_file(tmp_path: Path, body: str = "") -> str:
    path = tmp_path / "install.toml"
    path.write_text(f'disk = "/dev/nvme9n9"\nefi = true\n{body}', encoding="utf-8")
    return str(path)


def test_a_dry_run_prints_the_plan_and_runs_nothing(
    capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    """The commands, and the reason for each, and not a single process."""
    assert main(["--dry-run", "--config", config_file(tmp_path)]) == 0
    out = capsys.readouterr().out
    assert "wipefs -af /dev/nvme9n9" in out
    assert "# Erase every existing filesystem signature on /dev/nvme9n9" in out
    assert "[DESTRUCTIVE]" in out


def test_a_dry_run_reflects_the_config_it_was_given(
    capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    """No swap in, no swap partition out."""
    assert main(["--dry-run", "--config", config_file(tmp_path, 'swap = "0"\n')]) == 0
    out = capsys.readouterr().out
    assert "mkswap" not in out
    assert "mkfs.ext4 -F -L arch /dev/nvme9n9p2" in out


def test_a_bad_swap_size_stops_before_the_plan_exists(
    capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    """The failure the whole design is arranged around, from the outside."""
    assert (
        main(["--dry-run", "--config", config_file(tmp_path, 'swap = "4.5G"\n')]) == 1
    )
    err = capsys.readouterr().err
    assert "4.5G" in err
    assert "wipefs" not in capsys.readouterr().out


def test_a_real_run_refuses_while_the_port_is_half_done(
    capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    """Phase 1 can plan an install it cannot finish.

    Executing the part that exists would wipe a disk and stop before the
    system had a bootloader or a user, which is worse than not starting. Exit
    3 rather than 0: a wrapper treating this as success would report an
    install that never happened.
    """
    assert main(["--config", config_file(tmp_path)]) == 3
    err = capsys.readouterr().err
    assert "install-arch.sh" in err
    assert "steps planned" in err
