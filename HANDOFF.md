# Handoff: migrating `install-arch.sh` to Python

Status: **Phase 0 landed.** Scaffolding, the interpreter preflight and the
golden-trace parity harness exist. No install behaviour has moved: the bash is
still the installer. Next up is Phase 1.

## Start here

Read in this order, then begin Phase 1:

1. [tests/README.md](tests/README.md) — why the script is three layers, and
   which safety properties exist. Non-negotiable context.
2. The Architecture section below — one design decision drives everything.
3. [docs/python-style.md](docs/python-style.md) — the nine rules ruff and mypy
   cannot enforce.
4. `pytest tests/test_parity.py -v` — the harness Phase 1 is measured against.
   `EFI_SWAP_TRACE` in that file is literally what `plan_partitions()` has to
   produce.

Phase 0 shipped no behaviour. If you find yourself porting `partition_disk`
alongside anything else, stop: one phase, one PR, and the phase's parity test
green before the bash it replaces is deleted.

Update the status line above as phases land.

## Why

`install-arch.sh` is 1591 lines of bash in three executable layers, and 652 of
them (41%) live inside quoted heredocs. [tests/README.md](tests/README.md)
already names both consequences:

> because they live in quoted heredocs neither `bash -n` nor `shellcheck` sees
> them — to those tools they are inert strings.

> No suite partitions a disk, runs `pacstrap`, or boots the result. Everything
> in `main()` before `write_postinstall` is checked only by lint and by the
> invariants above. Closing that gap needs an unattended mode (the script has 33
> interactive `read` calls) plus a QEMU run against the Arch ISO.

The heredoc problem has a bash-only fix (split the source, concatenate at build
time). The coverage gap does not. Closing it needs the destructive path to be
callable without a disk attached, and that is an architecture change, not a
language change — but it is far cheaper to make while changing language than
after.

Language choice is settled: **Python 3.11+, standard library only.** Rationale
and the rejected alternatives are in the discussion that produced this document;
the short version is that a compiled binary breaks the script's own promise that
readers can audit it before running it, and Python is the only other thing
present on a stock ISO.

## Architecture

One idea carries the whole migration:

```
Config  ──plan()──▶  list[Step]  ──execute()──▶  the machine
 (frozen)             (pure data)                (side effects)
```

`plan()` is a pure function. It touches no disk, spawns no process, reads no
clock. It turns configuration into an ordered list of commands with reasons
attached.

Four things fall out of that for free. After Phase 0 the plumbing for all four
exists; what is missing is a plan to put through it:

| Falls out | Today |
| :--- | :--- |
| `--dry-run` that prints the exact argv it would run | flag and renderer land; the plan is empty until Phase 1 |
| Unattended mode (`Config` from TOML instead of prompts) | `Config`, the TOML loader and `--config` land; prompts not ported |
| Tests asserting the destructive path with no mock and no disk | absent until there is a plan to assert |
| Parity checking against the bash it replaces | landed — see below |

```python
def test_gpt_layout_with_swap() -> None:
    steps = plan_partitions(Config(disk="/dev/nvme0n1", efi=True, swap="8G"))
    assert [s.argv for s in steps] == [
        ["wipefs", "-af", "/dev/nvme0n1"],
        ["parted", "-s", "/dev/nvme0n1", "mklabel", "gpt",
         "mkpart", "ESP", "fat32", "1MiB", "513MiB", "set", "1", "esp", "on",
         "mkpart", "primary", "linux-swap", "513MiB", "8705MiB",
         "mkpart", "primary", "ext4", "8705MiB", "100%"],
    ]
```

No `unittest.mock`. No fixture. A pure function compared against a list.

### Layout

```
src/arch_installer/
  __main__.py        CLI: --dry-run, --unattended, --config
  config.py          frozen dataclasses; TOML loader (tomllib, stdlib)
  prompts.py         the only module allowed to call input()
  plan/
    disk.py          partitioning, filesystems, secondary disks
    base.py          pacstrap, mirrors, keyring
    chroot.py        replaces the CHROOT_SCRIPT heredoc
    post.py          replaces the SETUP_EOF heredoc
  steps.py           Step dataclass
  run.py             the only module allowed to call subprocess
  data/
    packages.toml    every package name, as data
tests/
  test_plan_*.py     pure-function argv assertions
  test_parity.py     golden-trace diff against the bash (transitional)
  test_stdlib_only.py
  test_layering.py
```

## De-risking: golden argv traces

The port must not silently transpose a `parted` argument. The existing harness
already makes this checkable, and reusing it is the single most important idea
in this plan.

[tests/shims/shim](tests/shims/shim) logs every intercepted call:

```bash
echo "$cmd $*" >> "${SHIM_LOG:-/dev/null}"
```

So for each layer:

1. Run the **bash** under shims. `$SHIM_LOG` is the golden trace.
2. Run the **Python** with `--dry-run`, same `Config`.
3. Normalise both (strip absolute temp paths, sort nothing) and diff.

A green diff means the Python issues byte-identical commands to the bash it
replaces. That is a stronger acceptance criterion than any hand-written test,
and it costs one new suite.

Built in Phase 0:

- [tests/lib/trace.sh](tests/lib/trace.sh) lifts a function out of the
  installer, puts a shim in front of every command it reaches, and runs it.
  Configuration comes from the environment, prompts from stdin.
- [tests/parity.py](tests/parity.py) drives that from pytest and normalises the
  log. [tests/test_parity.py](tests/test_parity.py) asserts against it.
- No root, no disk, no container. Two guards keep it that way: the harness
  refuses a `DISK` that is a real block device, and refuses to run as root
  unless `TRACE_ALLOW_ROOT=1`. The fake devices `/dev/nvme9n9` and `/dev/sdz`
  parse exactly like the real thing and resolve to nothing.

`--dry-run` output is shaped so step 3 is a plain diff: reasons are `#`
comments, and dropping them leaves exactly the shim's `$cmd $*` format.

Layer 1's commands are shimmed. Layers 2 and 3 write to `/mnt` before they run
anything, so tracing them needs the container `50-dryrun-setup` already uses;
the shims are there, the driver is not.

## Phases

Each phase lands in one PR. Bash stays authoritative until that PR's parity
test is green; the same PR deletes the bash it replaces. Two live
implementations of one layer never outlive a single review.

### Phase 0 — scaffolding ✅

- ✅ `pyproject.toml`, `src/arch_installer/` skeleton, CI job for
  `ruff check`, `ruff format --check`, `mypy`, `pytest`
- ✅ `run.py`, `steps.py`, `config.py` with the `Step` and `Config` types
- ✅ `tests/shims/shim` covers the layer-1 commands listed above
- ✅ `tests/test_parity.py` harness, comparing bash against bash: one traced
  configuration twice, and four configurations that must not collide
- ✅ Preflight in `__main__.py`: refuses to start below Python 3.11 or without
  `python3` on PATH, naming `pacman -Sy python` as the fix — see Risks

Acceptance: CI green, parity harness runs, no behaviour ported. **Met.**
`arch-installer --dry-run` prints an empty plan and exits 3 with a pointer to
the bash, which is the honest answer until Phase 1.

Two things worth knowing before Phase 1:

- `tests/test_parity.py::EFI_SWAP_TRACE` is the default install's trace, written
  out in full. It is the list `plan_partitions()` has to produce.
- The layering rules are tests, not conventions: `test_stdlib_only.py`,
  `test_layering.py`. `input()` outside `prompts.py` and `subprocess` outside
  `run.py` both fail the suite as well as the linter.

### Phase 1 — outer installer (`install-arch.sh:1-902`)

Consent gate, disk selection, secondary disks, partitioning, base install,
identity and password collection. All destructive logic lives here, so this is
where the test payoff is largest and where the port is most dangerous.

Port the [40-invariants](tests/README.md#40-invariants) suite to pytest
**first**, before any behaviour. Those properties are the reason the script is
safe to run; they must be asserted continuously across the transition, not
re-derived at the end.

Acceptance: parity trace matches for the EFI/BIOS × swap/no-swap matrix
(4 cases minimum); invariants suite green in pytest; `--dry-run` output
reviewed by hand against the bash.

### Phase 2 — chroot layer (`install-arch.sh:903-1048`, 145 lines)

Runs inside `arch-chroot`, so the target system needs an interpreter. Add
`python` to the [pacstrap set](install-arch.sh#L625) in the same PR —
`base` and `base-devel` do not pull it.

Acceptance: parity trace matches; `python` present in the pacstrap invariant
test.

### Phase 3 — post-install layer (`install-arch.sh:1053-1560`, 507 lines)

Largest block, smallest logic. It is mostly `pacman -S --needed <list>` plus
dotfile writes — data wearing code's clothes. Split it:

- package sets → `data/packages.toml`, consumed by `30-packages` directly
  instead of being scraped out of shell with awk
- dotfile bodies → `data/` template files
- what remains (HyDE deployment, Hyprland version check, wheel driver
  detection) → `plan/post.py`

The idempotency guarantee that `50-dryrun-setup` asserts — run twice, second
run is a no-op — is a property of this layer and must survive verbatim.

Acceptance: parity trace matches across all four existing dry-run scenarios
(no wheel, wheel present, pre-Lua HyDE, second run).

### Phase 4 — retire the bash

- Delete `install-arch.sh`, `tests/lib/extract.sh`, the shellcheck suite
- README and install instructions point at the Python entry point
- Add the QEMU suite that Phase 1's unattended mode made possible, marked
  `@pytest.mark.qemu` and excluded from the default run

Acceptance: the coverage gap quoted at the top of this document is closed.

## Risks

**Python on the ISO is held by a transitive dependency.** The
[releng package list](https://github.com/archlinux/archiso/blob/master/configs/releng/packages.x86_64)
contains `archinstall`, not `python`; the interpreter arrives as archinstall's
dependency. This is the same provide-versus-package distinction the
`30-packages` suite already tracks for `nvidia-dkms`. Unlikely to break, and
cheap to survive: the preflight in Phase 0 fails with a one-line fix rather
than a `NameError`.

**No pip, no network assumptions.** The installer imports stdlib only, enforced
by `tests/test_stdlib_only.py`. pytest, ruff and mypy are dev dependencies and
never ship.

**Prompt wording is a user-visible contract.** 33 interactive reads. Port the
strings verbatim; `prompts.py` should read as a translation, not a redesign.
Improvements to the flow belong in a separate PR after parity is proven.

**The parity trace proves argv, not effect.** Identical commands under stubs is
strong evidence, not proof — it cannot catch a wrong order of two independent
steps or a missing `sync`. The QEMU suite in Phase 4 is what closes that, and
until it exists, Phase 1 and 2 need one real install on real hardware before
release.

## Not in scope

- Redesigning the installer's flow, prompts, or defaults
- `purge_fastfetch.sh` — unrelated, leave in bash
- Any third-party dependency, including a TUI library
