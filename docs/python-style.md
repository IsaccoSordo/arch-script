# Python style

Only rules a linter and a test cannot enforce.
Before adding one here, try moving it into `pyproject.toml` or a test.
A rule that runs beats a rule that is read, and costs no context.

Prose covered separately: [writing-style.md](writing-style.md).

Enforced elsewhere, so absent here:

| Concern | Enforced by |
| :--- | :--- |
| Formatting, line length, import order, naming | `ruff format`, `ruff check` (`E`, `W`, `I`) |
| Modern syntax, `X \| None`, f-strings | ruff `UP` |
| Mutable defaults, bare `except`, wildcard imports | ruff `B`, `E722`, `F403` |
| `shell=True`, unsanitised argv | ruff `S` |
| Type hints on every signature, no `Any` | ruff `ANN` + mypy strict |
| Calling `subprocess` outside `run.py` | ruff `TID251` banned-api |
| Third-party imports in the installer package | `tests/test_stdlib_only.py` |
| `input()` outside `prompts.py` | `tests/test_layering.py` |

---

## 1. The plan is data, and it is pure

`plan.py`: `Config` in, `list[Step]` out, nothing else.
No subprocess, no filesystem, no clock, no prompting.
Every function callable in a test with no mock, no fixture, no patch.

Buys `--dry-run`, unattended installs, argv-level tests.
Break it, lose all three.
Outranks convenience.

Side effects live in `execute.py`, which walks a plan it did not build.

## 2. Validate the whole plan before running any of it

Building the plan raises on bad input.
Executing it does not.
A malformed `swap` must fail while the disk is intact.
Only guarantee: finish planning before the first destructive step.

Corollary: no step depends on an earlier step's observed result.
Need that?
The missing info belongs in `Config`.

## 3. Mark destructive steps, and say what they destroy

```python
@dataclass(frozen=True)
class Step:
    argv: list[str]
    why: str  # shown by --dry-run; user-facing, not a comment
    destructive: bool = False
```

`why` is prose read before someone agrees to wipe a disk.
"Create GPT label and three partitions on /dev/nvme0n1", not "run parted".

## 4. Secrets never reach argv

`/proc/<pid>/cmdline` is world-readable.
Passwords go through stdin, or a file under `umask 077`, shredded after.
`--dry-run` logs `Step.argv` in full.
This is a leak, not a style question.

## 5. Config is frozen, and it is the only input

Everything the installer needs comes from one immutable `Config`.
Prompts build it; a TOML file builds it.
Neither privileged.
State outside `Config` cannot be replayed, tested, or handed to `--unattended`.

## 6. Errors name the fix

Dead end: `die("Invalid swap size")`.
Not: `die("Invalid swap '4.5G': use an integer with a G or M suffix, e.g. 8G, or 0 to skip swap")`.
Cannot end an error with a concrete next action?
Validation is in the wrong place.

## 7. Comment the reasoning, never the mechanism

Say why a line exists and what breaks without it.
Model:

> The kms hook loads the in-tree driver early, which then owns the display before nvidia_drm can.

Never annotate what the code plainly says.
Never leave a non-obvious constraint uncommented, especially package quirks (`nvidia-dkms` is a provide, not a package) and hardware quirks (VID `0483` shared between vendors).

## 8. Package lists are data

Names live in `data/packages.toml`, never in Python literals scattered through the code.
`tests/test_packages.py` resolves every name against a real Arch container, which needs them in one readable place.

## 9. Prefer a test to a rule

About to add a rule here?
Ask whether a test in `tests/` could assert it instead.
Safety properties in [tests/README.md](../tests/README.md#safety-invariants) are all this shape.
They survived a rewrite of the whole installer because they were executable, not written down.
