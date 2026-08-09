# Python style

This file holds only the rules that a linter and a test cannot enforce. That is
the whole point of its length. Before adding anything here, try to move it into
`pyproject.toml` or into a test — a rule that runs is worth more than a rule
that is read, and it costs no context.

Already enforced elsewhere, so absent here:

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

`plan.py` turns a `Config` into `list[Step]` and does nothing else. No
subprocess, no filesystem, no clock, no prompting. Every function in it must be
callable in a test with no mock, no fixture, and no patch.

This single rule buys `--dry-run`, unattended installs, and argv-level tests at
once. Breaking it takes all three away, so it outranks convenience.

```python
def test_gpt_layout_with_swap() -> None:
    steps = plan_partitions(Config(disk="/dev/nvme0n1", efi=True, swap="8G"))
    assert [s.argv for s in steps] == [
        ["wipefs", "-af", "/dev/nvme0n1"],
        ["parted", "-s", "/dev/nvme0n1", "mklabel", "gpt", ...],
    ]
```

Side effects live in `execute.py`, which walks a plan it did not build.

## 2. Validate the whole plan before running any of it

Building the plan must raise on bad input. Executing it must not. A malformed
`swap` value has to fail while the disk is intact, and the only way to
guarantee that is to finish planning before the first destructive step runs.

Corollary: no step may depend on the observed result of an earlier step. If you
reach for that, the missing information belongs in `Config`.

## 3. Mark destructive steps, and say what they destroy

```python
@dataclass(frozen=True)
class Step:
    argv: list[str]
    why: str  # shown by --dry-run; user-facing, not a comment
    destructive: bool = False
```

`why` is prose a person reads before agreeing to wipe a disk. "Create GPT label
and three partitions on /dev/nvme0n1" — not "run parted".

## 4. Secrets never reach argv

`/proc/<pid>/cmdline` is world-readable. Passwords go through stdin or a file
written under `umask 077` and shredded after. `Step.argv` is logged in full by
`--dry-run`, which makes this a leak, not a style question.

## 5. Config is frozen, and it is the only input

```python
@dataclass(frozen=True)
class Config: ...
```

Everything the installer needs comes from one immutable `Config`. Interactive
prompts are one way to build it; a TOML file is another. Neither is privileged.
Any state that lives outside `Config` cannot be replayed, tested, or handed to
`--unattended`.

## 6. Errors name the fix

`die("Invalid swap size")` is a dead end. `die("Invalid swap '4.5G': use an
integer with a G or M suffix, e.g. 8G, or 0 to skip swap")` is not. If you write
an error you cannot end with a concrete next action, the validation is in the
wrong place.

## 7. Comment the reasoning, never the mechanism

The bash this replaces got this right; keep the bar. Comments explain why a line
exists and what breaks without it. `install-arch.sh:418` is the model:

> Parse before wiping anything: a bad SWAP_SIZE should abort while the disk is
> still intact.

Do not annotate what the code plainly says. Do not leave a non-obvious
constraint uncommented — especially package quirks (`nvidia-dkms` is a provide,
not a package) and hardware quirks (VID `0483` is shared between vendors).

## 8. Package lists are data

Package names live in `data/packages.toml`, never in Python literals scattered
through the code. `tests/test_packages.py` resolves every name against a real
Arch container; it can only do that if the names sit in one place it can read.

## 9. Prefer a test to a rule

If you catch yourself about to add a rule to this file, ask whether a test in
`tests/` could assert it instead. The safety properties in
[tests/README.md](../tests/README.md#40-invariants) are all of this shape, and
they survived the language change because they were executable, not written
down.
