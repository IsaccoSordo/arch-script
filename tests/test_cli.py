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


def test_a_dry_run_says_nothing_has_been_ported(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Phase 0 ships no behaviour, and the CLI is not allowed to imply it did.

    Exit 3 rather than 0: a wrapper script that treated this as success would
    report an install that never happened.
    """
    assert main(["--dry-run"]) == 3
    assert "install-arch.sh" in capsys.readouterr().err


def test_a_config_is_loaded_and_shown(
    capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    path = tmp_path / "install.toml"
    path.write_text('disk = "/dev/nvme0n1"\nefi = true\nswap = "0"\n', encoding="utf-8")
    assert main(["--dry-run", "--config", str(path)]) == 3
    assert "swap='0'" in capsys.readouterr().out
