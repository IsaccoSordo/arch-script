# arch-script

An opinionated Arch Linux installer, run from the live ISO. It partitions and
formats disks, installs a base system, and deploys a HyDE/Hyprland desktop.

**It destroys data by design.** Treat every change to the disk, partition, or
filesystem path as high-risk, and never make one without a corresponding test.

## Layout

| Path | What |
| :--- | :--- |
| [install-arch.sh](install-arch.sh) | The installer, and still the one that runs. Three executable layers — see [tests/README.md](tests/README.md) |
| [src/arch_installer/](src/arch_installer/) | The port. Scaffolding only; no behaviour yet |
| [purge_fastfetch.sh](purge_fastfetch.sh) | Unrelated utility |
| [tests/](tests/) | Suites, shims, extraction and parity harnesses |
| [HANDOFF.md](HANDOFF.md) | The port's phase plan and current status |
| [docs/python-style.md](docs/python-style.md) | Style rules that tooling cannot enforce |

## Commands

```bash
tests/run.sh                  # everything; needs docker + shellcheck
tests/run.sh 10 40            # only suites matching 10 or 40
SKIP_NETWORK=1 tests/run.sh   # offline subset
KEEP_BUILD=1 tests/run.sh     # keep extracted layers for inspection

ruff check . && ruff format --check . && mypy && pytest
```

Config for all four Python tools is in [pyproject.toml](pyproject.toml). They
are dev dependencies (`pip install '.[dev]'`) and nothing shipped imports them.

## Working here

**Read [tests/README.md](tests/README.md) before editing the installer.** It
explains why the script is three layers, why extraction runs before every suite,
and what each safety invariant protects against. Most non-obvious constraints in
this repo are documented there rather than at the call site.

**Bash edits only reach two of the three layers.** Layers 2 and 3 live in quoted
heredocs, invisible to `bash -n` and shellcheck. Run `tests/run.sh 10 20` after
touching either — nothing else will catch a syntax error there before a user
does, on a fresh machine, after a reboot.

**Prompt before you wipe.** Every value the installer needs is collected before
the first destructive step, so a typo or a Ctrl-C cannot leave a wiped disk and
no system. `40-invariants` asserts this. Do not add a prompt after
`partition_disk`.

**Package names are load-bearing and Arch is rolling.** A name can be renamed
upstream and survive only as a `provides` — `nvidia-dkms` and
`libva-mesa-driver` both already have. Add new packages to the sets
`30-packages` scrapes, and read its `note:` output rather than ignoring it.

**Comments explain why, not what.** Match the existing density. A hardware or
packaging quirk with no comment will be "cleaned up" by the next reader.

## Python migration

Phase 0 has landed: the package skeleton, `Config`/`Step`/`run`, and the parity
harness. No install step has moved, and `install-arch.sh` is still what a user
runs. See [HANDOFF.md](HANDOFF.md) for the phases and their acceptance criteria.

**The port is verified by trace, not by review.** `pytest tests/test_parity.py`
runs a function of the bash under shims and keeps the commands it issued;
Phase 1's plan has to reproduce that list. Before porting a function, trace it
and read what comes out. Two rules that apply from the first commit:

- The installer imports the **standard library only**. It runs on a stock ISO
  with no pip and no network. Dev tools are not exempt from this — they are
  simply never imported by shipped code.
- `plan()` is pure: `Config` in, `list[Step]` out, no side effects. This is what
  makes the destructive path testable without a disk. Do not weaken it for
  convenience.

Style rules live in [docs/python-style.md](docs/python-style.md), and it is
deliberately short — formatting, typing, imports and subprocess discipline are
enforced by ruff and mypy via [pyproject.toml](pyproject.toml), so do not
restate them anywhere.
