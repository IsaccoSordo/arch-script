"""Two containment rules, asserted independently of the linter.

ruff enforces both through banned-api and per-file-ignores, which is the fast
feedback. These exist because the rules are load-bearing rather than tidy: a
stray `input()` hangs an unattended install forever on a tty nobody is
watching, and a stray `subprocess.run` runs for real during `--dry-run`.
"""

from __future__ import annotations

import ast
from pathlib import Path

SOURCE = Path(__file__).resolve().parents[1] / "src" / "arch_installer"

PROMPTS = "prompts.py"
RUNNER = "run.py"

# Names that spawn a process. os.system and subprocess.* are the ones
# pyproject.toml bans; os.exec*/os.spawn* are not banned there because nothing
# has ever reached for them, and this catches it if something does.
PROCESS_MODULES = {"subprocess", "multiprocessing"}
PROCESS_CALLS = {"system", "popen", "execv", "execvp", "spawnv", "fork"}


def modules() -> list[Path]:
    return sorted(SOURCE.rglob("*.py"))


def called_names(tree: ast.AST) -> set[str]:
    """Bare function names called anywhere in a module."""
    return {
        node.func.id
        for node in ast.walk(tree)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
    }


def attribute_calls(tree: ast.AST) -> set[str]:
    """`module.attr(...)` call targets, as "module.attr"."""
    found: set[str] = set()
    for node in ast.walk(tree):
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and isinstance(node.func.value, ast.Name)
        ):
            found.add(f"{node.func.value.id}.{node.func.attr}")
    return found


def test_input_is_confined_to_prompts() -> None:
    stray = [
        path.name
        for path in modules()
        if path.name != PROMPTS
        and "input" in called_names(ast.parse(path.read_text(encoding="utf-8")))
    ]
    assert not stray, (
        f"input() called outside {PROMPTS}: {stray}. Prompting from planning code "
        "is what makes an install unrepeatable; put the answer in Config."
    )


def test_processes_are_confined_to_the_runner() -> None:
    stray: dict[str, set[str]] = {}
    for path in modules():
        if path.name == RUNNER:
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"))
        calls = {
            call
            for call in attribute_calls(tree)
            if call.split(".")[0] in PROCESS_MODULES
            or call.split(".")[1] in PROCESS_CALLS
        }
        if calls:
            stray[path.name] = calls
    assert not stray, (
        f"process spawning outside {RUNNER}: {stray}. Everything external goes "
        "through run.execute(), or --dry-run stops being a dry run."
    )


def test_the_runner_is_not_imported_by_the_data_layer() -> None:
    """Config and Step describe an install; they never perform one.

    The dependency arrow points one way -- run.py imports steps.py -- and
    keeping it that way is what lets a plan be built and asserted on a machine
    with no disk attached.
    """
    for name in ("config.py", "steps.py", "prompts.py"):
        source = (SOURCE / name).read_text(encoding="utf-8")
        assert "from .run" not in source, f"{name} imports the runner"
        assert "import run" not in source, f"{name} imports the runner"
