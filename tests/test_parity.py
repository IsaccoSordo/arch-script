"""The port's acceptance criterion: same `Config`, same commands.

Each test traces a function of `install-arch.sh` under shims, builds the
Python plan from the same configuration, and diffs the two lists. A green diff
means the Python issues what the bash issued -- including the order, which is
half of what a partition table is.

The bash-against-bash tests are kept from Phase 0. They are what proves the
harness can still fail: an empty trace compares equal to an empty trace, and a
harness that quietly stopped intercepting would otherwise look like success.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from arch_installer.config import Config, SecondaryDisk
from arch_installer.plan import (
    plan_base,
    plan_chroot,
    plan_partitions,
    plan_secondary_disks,
    plan_secondary_ownership,
)
from arch_installer.plan.post import Observed, PostAnswers, plan_post
from parity import (
    CONFIRM_WIPE,
    FAKE_NVME,
    FAKE_SATA,
    HAVE_BASH,
    HAVE_DOCKER,
    TraceFailed,
    bash_env,
    bash_trace,
    chroot_plan_trace,
    chroot_trace,
    commands_only,
    plan_trace,
    post_plan_trace,
    setup_trace,
)

pytestmark = pytest.mark.skipif(not HAVE_BASH, reason="bash not available")

# The four cases Phase 1 has to match. Firmware decides the partition table
# (gpt/esp versus msdos/boot) and swap decides whether root is partition 2 or
# 3, so between them they cover every layout the installer can produce.
MATRIX: dict[str, Config] = {
    "efi-swap": Config(disk=FAKE_NVME, efi=True, swap="8G"),
    "efi-noswap": Config(disk=FAKE_NVME, efi=True, swap="0"),
    "bios-swap": Config(disk=FAKE_SATA, efi=False, swap="8G"),
    "bios-noswap": Config(disk=FAKE_SATA, efi=False, swap="0"),
}

# What the bash issues for the default install: EFI, 8G of swap, an NVMe disk.
# Written out rather than snapshotted so a change to the destructive path has
# to be typed here too, in front of a reviewer.
EFI_SWAP_TRACE = [
    "wipefs -af /dev/nvme9n9",
    "parted -s /dev/nvme9n9 mklabel gpt mkpart ESP fat32 1MiB 513MiB set 1 esp on"
    " mkpart primary linux-swap 513MiB 8705MiB mkpart primary ext4 8705MiB 100%",
    "sleep 1",
    "partprobe /dev/nvme9n9",
    "sleep 1",
    "mkfs.fat -F32 -n BOOT /dev/nvme9n9p1",
    "mkswap -L swap /dev/nvme9n9p2",
    "swapon /dev/nvme9n9p2",
    "mkfs.ext4 -F -L arch /dev/nvme9n9p3",
    "mount /dev/nvme9n9p3 /mnt",
    "mkdir -p /mnt/boot/efi",
    "mount /dev/nvme9n9p1 /mnt/boot/efi",
]


def trace_partitioning(work: Path, config: Config) -> list[str]:
    return bash_trace(
        ["partition_disk"], work, config=bash_env(config), stdin=CONFIRM_WIPE
    )


# ── The port: Python against bash ───────────────────────────────────────────


@pytest.mark.parametrize("case", sorted(MATRIX))
def test_the_plan_issues_what_the_bash_issues(tmp_path: Path, case: str) -> None:
    """The acceptance criterion, across the whole layout matrix."""
    config = MATRIX[case]
    assert plan_trace(plan_partitions(config)) == trace_partitioning(tmp_path, config)


def test_the_base_install_matches(tmp_path: Path) -> None:
    """Keyring, mirrors, cache, pacstrap -- and the package set with them.

    The set lives in data/packages.toml now and as a literal in the bash until
    Phase 4, so this is what keeps the two copies from drifting apart.
    """
    config = MATRIX["efi-swap"]
    trace = bash_trace(["install_base"], tmp_path, config=bash_env(config))
    assert plan_trace(plan_base(config)) == trace


def test_a_formatted_secondary_disk_matches(tmp_path: Path) -> None:
    config = Config(
        disk=FAKE_NVME,
        efi=True,
        secondary=(
            SecondaryDisk(label="data", mount="/data", fs="ext4", device="/dev/sdy"),
        ),
    )
    trace = bash_trace(
        ["setup_secondary_disks"],
        tmp_path,
        config=bash_env(config),
        stdin=CONFIRM_WIPE,
    )
    assert plan_trace(plan_secondary_disks(config)) == commands_only(trace)


def test_a_btrfs_secondary_disk_matches(tmp_path: Path) -> None:
    """The other formatting branch: btrfs takes -f where ext4 takes -F."""
    config = Config(
        disk=FAKE_NVME,
        efi=True,
        secondary=(
            SecondaryDisk(
                label="scratch", mount="/scratch", fs="btrfs", device="/dev/sdy"
            ),
        ),
    )
    trace = bash_trace(
        ["setup_secondary_disks"],
        tmp_path,
        config=bash_env(config),
        stdin=CONFIRM_WIPE,
    )
    assert plan_trace(plan_secondary_disks(config)) == commands_only(trace)


def test_a_mounted_disk_is_unmounted_before_it_is_wiped(tmp_path: Path) -> None:
    """Wiping under a live mount leaves the kernel holding a stale table."""
    config = Config(
        disk=FAKE_NVME,
        efi=True,
        secondary=(
            SecondaryDisk(
                label="data",
                mount="/data",
                fs="ext4",
                device="/dev/sdy",
                mounted=("/dev/sdy1",),
            ),
        ),
    )
    trace = bash_trace(
        ["setup_secondary_disks"],
        tmp_path,
        config=bash_env(config),
        stdin=CONFIRM_WIPE,
    )
    plan = plan_trace(plan_secondary_disks(config))
    assert plan == commands_only(trace)
    assert plan.index("umount /dev/sdy1") < plan.index("wipefs -af /dev/sdy")


@pytest.mark.parametrize(
    ("existing_fs", "expected"),
    [
        ("ext4", "e2label /dev/sdx1 archive"),
        ("btrfs", "btrfs filesystem label /dev/sdx1 archive"),
        ("vfat", "fatlabel /dev/sdx1 ARCHIVE"),
        ("ntfs", "ntfslabel /dev/sdx1 archive"),
        ("xfs", "xfs_admin -L archive /dev/sdx1"),
    ],
)
def test_an_adopted_partition_is_relabelled_the_same_way(
    tmp_path: Path, existing_fs: str, expected: str
) -> None:
    """One relabel command per filesystem, and none of them agree on a flag.

    Picking the wrong one is not destructive, but it is silent: the disk comes
    up in the installed system under whatever name it already had.
    """
    config = Config(
        disk=FAKE_NVME,
        efi=True,
        secondary=(
            SecondaryDisk(
                label="archive",
                mount="/archive",
                fs="keep",
                partition="/dev/sdx1",
                existing_fs=existing_fs,
                mounted=("/dev/sdx1",),
            ),
        ),
    )
    trace = bash_trace(["setup_secondary_disks"], tmp_path, config=bash_env(config))
    plan = plan_trace(plan_secondary_disks(config))
    assert plan == commands_only(trace)
    assert expected in plan


def test_an_unknown_filesystem_is_left_alone(tmp_path: Path) -> None:
    """A filesystem neither side can label is mounted as it is, not guessed at."""
    config = Config(
        disk=FAKE_NVME,
        efi=True,
        secondary=(
            SecondaryDisk(
                label="archive",
                mount="/archive",
                fs="keep",
                partition="/dev/sdx1",
                existing_fs="zfs",
            ),
        ),
    )
    trace = bash_trace(["setup_secondary_disks"], tmp_path, config=bash_env(config))
    plan = plan_trace(plan_secondary_disks(config))
    assert plan == commands_only(trace)
    assert not any("label" in line for line in plan)


def test_ownership_of_secondary_disks_matches(tmp_path: Path) -> None:
    """A formatted disk is chowned recursively; an adopted one is not.

    The adopted disk carries someone's existing files, and their UIDs with
    them. `chown -R` there would rewrite ownership across data the installer
    did not create.
    """
    config = Config(
        disk=FAKE_NVME,
        efi=True,
        username="isacco",
        secondary=(
            SecondaryDisk(label="data", mount="/data", fs="ext4", device="/dev/sdy"),
            SecondaryDisk(
                label="archive",
                mount="/archive",
                fs="keep",
                partition="/dev/sdx1",
                existing_fs="ext4",
            ),
        ),
    )
    trace = bash_trace(["chown_secondary_disks"], tmp_path, config=bash_env(config))
    assert plan_trace(plan_secondary_ownership(config)) == commands_only(trace)


# ── The chroot layer ────────────────────────────────────────────────────────

chroot = pytest.mark.skipif(
    not HAVE_DOCKER, reason="the chroot layer can only be traced in a container"
)

CHROOT_CASES: dict[str, Config] = {
    "efi-nvidia": Config(disk=FAKE_NVME, efi=True, gpus=("nvidia",)),
    "efi-hybrid": Config(disk=FAKE_NVME, efi=True, gpus=("nvidia", "intel")),
    "efi-amd": Config(disk=FAKE_NVME, efi=True, gpus=("amd",)),
    # No recognised GPU: a virtual machine, and the mesa fallback path.
    "bios-none": Config(disk=FAKE_SATA, efi=False, gpus=()),
}


@chroot
@pytest.mark.parametrize("case", sorted(CHROOT_CASES))
def test_the_chroot_plan_issues_what_the_chroot_script_issues(
    tmp_path: Path, case: str
) -> None:
    """145 lines that no linter has ever seen, command for command.

    The bash hides these inside a quoted heredoc; the plan states them. This is
    the first test in the repo that compares the two.
    """
    config = CHROOT_CASES[case]
    plan = chroot_plan_trace(plan_chroot(config, "root-secret", "user-secret"))
    assert plan == chroot_trace(config, tmp_path)


@chroot
def test_no_password_reaches_the_command_line(tmp_path: Path) -> None:
    """/proc/<pid>/cmdline is world-readable for the life of the process.

    Both sides pass the password on stdin, so `chpasswd` appears in the trace
    with an empty argv. The bash gets there through a base64'd 0600 file it
    shreds afterwards; the plan just puts it in `Step.stdin`.
    """
    config = CHROOT_CASES["efi-nvidia"]
    trace = chroot_trace(config, tmp_path)
    assert trace.count("chpasswd") == 2
    assert not any(
        secret in line for line in trace for secret in ("root-secret", "user-secret")
    )

    steps = plan_chroot(config, "root-secret", "user-secret")
    assert not any("root-secret" in " ".join(s.argv) for s in steps)
    assert [s.stdin for s in steps if s.argv[-1] == "chpasswd"] == [
        "root:root-secret\n",
        "user:user-secret\n",
    ]


# ── The post-install layer ──────────────────────────────────────────────────

# What the container can honestly answer "yes" to. yay is on PATH because the
# shim put it there, HyDE is cloned fresh by the git stub, and the .zshrc it
# writes carries no marker yet.
FIRST_RUN = Observed(has_yay=True, pam_files=("/etc/pam.d/login",))


@chroot
def test_the_post_install_plan_issues_what_the_layer_issues(tmp_path: Path) -> None:
    """507 lines, of which the package installs are the part worth proving.

    Three kinds of line are dropped before comparing, and each is the port
    rather than a discrepancy in it: reads that moved into `Observed`, file
    writes the bash does with shell redirections, and HyDE's own installer,
    which is invoked by path so no shim sees it.
    """
    config = Config(disk=FAKE_NVME, efi=True, username="tester")
    plan = post_plan_trace(
        plan_post(config, PostAnswers(), FIRST_RUN, "/home/tester/.config.backup-x")
    )
    trace = setup_trace(config, tmp_path)
    assert plan == trace


@chroot
def test_the_wheel_path_matches(tmp_path: Path) -> None:
    """A G923 PlayStation edition plugged in, and the user saying yes.

    The case with no in-tree driver at all: without `logi-wheel-gui` the wheel
    lands on hid-generic with no force feedback.
    """
    config = Config(disk=FAKE_NVME, efi=True, username="tester")
    observed = Observed(
        has_yay=True,
        pam_files=("/etc/pam.d/login",),
        wheel_id="046d:c267",
        kernel="6.16.2-arch1",
    )
    answers = PostAnswers(setup_wheel=True)
    plan = post_plan_trace(
        plan_post(config, answers, observed, "/home/tester/.config.backup-x")
    )
    # "1" picks the default editor, "y" accepts the wheel, "" is the Enter
    # after replugging it.
    trace = setup_trace(config, tmp_path, answers="1\ny\n\n", env={"SHIM_WHEEL": "1"})
    assert plan == trace
    assert any("logi-wheel-gui" in line for line in trace)


@chroot
def test_a_second_run_issues_less_than_the_first(tmp_path: Path) -> None:
    """Re-running after fixing one step is the normal way this gets used.

    The second run must not re-clone HyDE or re-append the shell block. What
    the files look like afterwards is `50-dryrun-setup`'s job; this is the
    other half -- what was *run* the second time.
    """
    config = Config(disk=FAKE_NVME, efi=True, username="tester")
    second = setup_trace(config, tmp_path, runs=2)
    # HyDE is cloned once and converged on every run; the marker is in the
    # .zshrc by now, so nothing appends to it again.
    assert not any(line.startswith("git clone") for line in second)
    assert any("checkout --force" in line for line in second)

    plan = post_plan_trace(
        plan_post(
            config,
            PostAnswers(),
            Observed(
                has_yay=True,
                has_hyde_checkout=True,
                zshrc_configured=True,
                pam_files=(),
            ),
            "/home/tester/.config.backup-x",
        )
    )
    assert plan == second


@chroot
def test_the_package_sets_have_not_drifted(tmp_path: Path) -> None:
    """data/packages.toml against the literals still in the bash.

    Two copies of 69 package names exist until Phase 4 deletes one of them.
    This is what stops them diverging in the meantime.
    """
    config = Config(disk=FAKE_NVME, efi=True, username="tester")
    trace = setup_trace(config, tmp_path)
    installs = [
        line for line in trace if "pacman -S" in line or line.startswith("yay ")
    ]
    plan = post_plan_trace(
        plan_post(config, PostAnswers(), FIRST_RUN, "/home/tester/.config.backup-x")
    )
    assert installs == [
        line for line in plan if "pacman -S" in line or line.startswith("yay ")
    ]


# ── The harness: bash against bash ──────────────────────────────────────────


def test_the_default_layout_is_traced_command_for_command(tmp_path: Path) -> None:
    assert trace_partitioning(tmp_path, MATRIX["efi-swap"]) == EFI_SWAP_TRACE


@pytest.mark.parametrize("case", sorted(MATRIX))
def test_bash_matches_bash(tmp_path: Path, case: str) -> None:
    """The no-op diff. Two traces of one configuration are one trace."""
    golden = trace_partitioning(tmp_path / "golden", MATRIX[case])
    candidate = trace_partitioning(tmp_path / "candidate", MATRIX[case])
    assert golden == candidate
    # An empty trace compares equal to an empty trace, so the harness has to
    # prove it intercepted something before its silence means anything.
    assert any(line.startswith("wipefs ") for line in golden)


def test_every_configuration_produces_a_different_trace(tmp_path: Path) -> None:
    """The diff has to be able to fail, or a green one says nothing."""
    traces = {
        case: "\n".join(trace_partitioning(tmp_path / case, MATRIX[case]))
        for case in MATRIX
    }
    assert len(set(traces.values())) == len(MATRIX)


def test_swap_size_reaches_the_partition_table(tmp_path: Path) -> None:
    """8G of swap puts root at 513 + 8192 MiB, and nowhere else."""
    trace = trace_partitioning(tmp_path, MATRIX["efi-swap"])
    parted = next(line for line in trace if line.startswith("parted "))
    assert "linux-swap 513MiB 8705MiB" in parted
    assert "ext4 8705MiB 100%" in parted


def test_no_swap_means_no_swap_partition(tmp_path: Path) -> None:
    """SWAP_SIZE=0 drops the partition rather than creating a zero-length one."""
    trace = trace_partitioning(tmp_path, MATRIX["efi-noswap"])
    assert not any(line.startswith(("mkswap", "swapon")) for line in trace)
    # Root moves up to partition 2, and the ESP is still partition 1.
    assert "mkfs.ext4 -F -L arch /dev/nvme9n9p2" in trace
    assert "mkfs.fat -F32 -n BOOT /dev/nvme9n9p1" in trace


def test_bios_puts_ext4_on_the_boot_partition(tmp_path: Path) -> None:
    """The mkfs if/else, from the other side: msdos boot is ext4, not FAT32."""
    trace = trace_partitioning(tmp_path, MATRIX["bios-swap"])
    assert "mkfs.ext4 -F -L boot /dev/sdz1" in trace
    assert not any(line.startswith("mkfs.fat") for line in trace)
    assert "mount /dev/sdz1 /mnt/boot" in trace


def test_base_install_is_traced(tmp_path: Path) -> None:
    """The other half of Phase 1: keyring, mirrors, pacstrap."""
    trace = bash_trace(["install_base"], tmp_path)
    pacstrap = next(line for line in trace if line.startswith("pacstrap "))
    # nvidia-dkms builds a module at install time, so the headers have to be
    # in the set that lands before the first boot. 40-invariants asserts this
    # against the source; here it is asserted against what actually ran.
    assert "linux-headers" in pacstrap.split()
    assert "pacman-key --init" in trace
    assert any(line.startswith("reflector ") for line in trace)


def test_a_failing_trace_is_not_silently_empty(tmp_path: Path) -> None:
    """Answering the wipe prompt with anything but `yes` aborts, loudly."""
    with pytest.raises(TraceFailed):
        bash_trace(
            ["partition_disk"],
            tmp_path,
            config=bash_env(MATRIX["efi-swap"]),
            stdin="no\n",
        )


def test_a_real_block_device_is_refused(tmp_path: Path) -> None:
    """The guard that makes running this on a laptop safe.

    Every shim would have to be missing for it to matter, and that is exactly
    when a guard has to hold.
    """
    real = next(
        (p for p in sorted(Path("/dev").glob("*")) if p.is_block_device()), None
    )
    if real is None:
        pytest.skip("no block device to point the harness at")
    with pytest.raises(TraceFailed, match="real block device"):
        bash_trace(
            ["partition_disk"],
            tmp_path,
            config={**bash_env(MATRIX["efi-swap"]), "DISK": str(real)},
            stdin=CONFIRM_WIPE,
        )
