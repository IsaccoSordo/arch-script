# arch-script

An opinionated Arch Linux installer, run from the live ISO. It partitions and
formats disks, installs a base system, and deploys a HyDE/Hyprland desktop.

**It destroys data by design.** Treat every change to the disk, partition, or
filesystem path as high-risk, and never make one without a corresponding test.

## Layout

| Path | What |
| :--- | :--- |
| [src/arch_installer/](src/arch_installer/) | The installer |
| [plan/](src/arch_installer/plan/) | `Config` in, `list[Step]` out. Pure |
| [run.py](src/arch_installer/run.py) | The only module that spawns a process, or reads the machine |
| [prompts.py](src/arch_installer/prompts.py) | The only module that calls `input()` |
| [data/](src/arch_installer/data/) | Package names and dotfile bodies, as data |
| [tests/](tests/) | See [tests/README.md](tests/README.md) |
| [docs/python-style.md](docs/python-style.md) | Style rules that tooling cannot enforce |

## Commands

```bash
ruff check . && ruff format --check . && mypy && pytest

pytest -m qemu                # a real install in a VM; slow, excluded above
SKIP_NETWORK=1 pytest         # skips the package-resolution test
PYTHONPATH=src python3 -m arch_installer --dry-run --config install.toml
```

Config for all four tools is in [pyproject.toml](pyproject.toml). They are dev
dependencies (`pip install '.[dev]'`) and nothing shipped imports them.

## Working here

**Read [tests/README.md](tests/README.md) before editing the installer.** It
explains what each safety invariant protects against. Most non-obvious
constraints in this repo are documented there rather than at the call site.

**The plan is data, and it is pure.** `plan()` turns a `Config` into a list of
`Step`s and does nothing else: no subprocess, no filesystem, no clock, no
prompting. That is what buys `--dry-run`, unattended installs, and tests that
assert the destructive path with no disk attached. Breaking it takes all three
away, so it outranks convenience.

**No step may depend on the result of an earlier one.** Where the machine has
to be read — which disks exist, what filesystem is on a partition, which GPUs
are on the bus — that read belongs in `run.py` and its answer in `Config`,
before planning starts. Reaching for a mid-plan lookup means information is
missing from `Config`.

The post-install layer is the one exception, and it is explicit: which Hyprland
landed cannot be known until HyDE's installer has run. That layer is a sequence
of stages with an `Observed` between them, and every mid-run read is a named
field on it rather than a call buried in a branch. Do not widen this.

**Prompt before you wipe.** Every value the installer needs is collected before
the first destructive step, so a typo or a Ctrl-C cannot leave a wiped disk and
no system. `tests/test_invariants.py` asserts this. Do not add a prompt to a
plan or to `run.py`.

**Secrets never reach argv.** `/proc/<pid>/cmdline` is world-readable and
`--dry-run` prints argv in full, so passwords go through `Step.stdin`, which
nothing prints. They are not `Config` fields — a `Config` gets printed, written
to a file, and committed next to a fixture.

**Package names are load-bearing and Arch is rolling.** A name can be renamed
upstream and survive only as a `provides` — `nvidia-dkms` and
`libva-mesa-driver` both already have. Names live in
[data/packages.toml](src/arch_installer/data/packages.toml); add new ones
there, and read the warning `tests/test_packages.py` emits rather than ignoring
it.

**Comments explain why, not what.** Match the existing density. A hardware or
packaging quirk with no comment will be "cleaned up" by the next reader.
