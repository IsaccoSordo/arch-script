# arch-script

Opinionated Arch Linux installer, run from live ISO.
Partitions and formats disks, installs base system, deploys HyDE/Hyprland desktop.

**Destroys data by design.**
Every change to disk, partition, or filesystem path is high-risk.
Never make one without a test.

## Layout

| Path | What |
| :--- | :--- |
| [plan/](src/arch_installer/plan/) | `Config` in, `list[Step]` out. Pure |
| [run.py](src/arch_installer/run.py) | Only module spawning a process or reading the machine |
| [prompts.py](src/arch_installer/prompts.py) | Only module calling `input()` |
| [data/](src/arch_installer/data/) | Package names, dotfile bodies |
| [docs/python-style.md](docs/python-style.md) | Rules tooling cannot enforce |
| [docs/writing-style.md](docs/writing-style.md) | Prose rules + checks |

## Commands

```bash
ruff check . && ruff format --check . && mypy && pytest

pytest -m qemu                # a real install in a VM; slow, excluded above
SKIP_NETWORK=1 pytest         # skips the package-resolution test
PYTHONPATH=src python3 -m arch_installer --dry-run --config install.toml
```

Tool config in [pyproject.toml](pyproject.toml).
Dev deps (`pip install '.[dev]'`), never imported by shipped code.

## Working here

**Read [tests/README.md](tests/README.md) before editing the installer.**
Lists what each safety invariant protects against.
Most non-obvious constraints documented there, not at the call site.

**Plan is data, and it is pure.**
`plan()`: `Config` in, `list[Step]` out, nothing else.
No subprocess, no filesystem, no clock, no prompting.
Buys `--dry-run`, unattended installs, destructive-path tests with no disk attached.
Break it, lose all three.
Outranks convenience.

**No step depends on an earlier step's result.**
Machine reads (disks present, filesystem on a partition, GPUs on the bus) go in `run.py`, answers into `Config`, before planning starts.
Mid-plan lookup means info missing from `Config`.

One explicit exception: post-install layer.
Hyprland version unknowable until HyDE's installer has run.
That layer is stages with an `Observed` between them.
Every mid-run read is a named field, never a call buried in a branch.
Do not widen.

**Prompt before wiping.**
All values collected before the first destructive step.
Typo or Ctrl-C must never leave a wiped disk and no system.
`tests/test_invariants.py` asserts this.
Never add a prompt to a plan or to `run.py`.

**Secrets never in argv.**
`/proc/<pid>/cmdline` is world-readable, `--dry-run` prints argv in full.
Passwords go through `Step.stdin`, which nothing prints.
Not `Config` fields: a `Config` gets printed, saved to a file, committed next to a fixture.

**Package names are load-bearing, and Arch rolls.**
A name can be renamed upstream and survive only as a `provides`.
`nvidia-dkms` and `libva-mesa-driver` both already did.
Names go in [data/packages.toml](src/arch_installer/data/packages.toml).
Read the warning `tests/test_packages.py` emits.

**Comments say why, not what.**
Match existing density.
An uncommented hardware or packaging quirk gets "cleaned up" by the next reader.

**Prose has a style guide, and it is enforceable.**
Read [docs/writing-style.md](docs/writing-style.md) before editing the README or any doc.
Its rules govern prose you write.
It is itself compressed for agent reading: apply its rules, never imitate its style.
