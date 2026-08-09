"""The installer imports the standard library and nothing else.

It runs on a stock Arch ISO: no pip, no wheel cache, and no network it is
allowed to assume. A third-party import is not a slow install, it is an
installer that does not start. pytest, ruff and mypy are dev dependencies and
never appear below because nothing under src/ imports them.
"""

from __future__ import annotations

import ast
import sys
from pathlib import Path

SOURCE = Path(__file__).resolve().parents[1] / "src" / "arch_installer"
PACKAGE = "arch_installer"


def modules() -> list[Path]:
    return sorted(SOURCE.rglob("*.py"))


def imported_roots(path: Path) -> set[str]:
    """Top-level module names imported by one file, relative imports aside."""
    roots: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            roots.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            roots.add(node.module.split(".")[0])
    return roots


def test_the_package_has_modules_to_check() -> None:
    """A test that passes because it found nothing is not a test."""
    assert modules()


def test_only_the_standard_library_is_imported() -> None:
    offenders: dict[str, set[str]] = {}
    for path in modules():
        third_party = {
            name
            for name in imported_roots(path)
            if name != PACKAGE and name not in sys.stdlib_module_names
        }
        if third_party:
            offenders[path.name] = third_party
    assert not offenders, (
        f"third-party imports in the installer: {offenders}. It runs on a stock "
        "ISO with no pip; move the dependency into a dev tool or drop it."
    )
