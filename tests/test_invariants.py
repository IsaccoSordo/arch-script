"""The properties that make this installer safe to run.

Asserted against the plan rather than against the source, which is the
stronger position: reading the code tells you a line exists, and a plan tells
you what the installer would actually do.

They are listed in [tests/README.md](README.md#safety-invariants) with what
each one protects against. Nothing here is a style rule -- every assertion
below corresponds to a way a real install could hurt someone.
"""

from __future__ import annotations

import subprocess
from dataclasses import replace
from pathlib import Path

import pytest

from arch_installer.config import Config, ConfigError, SecondaryDisk
from arch_installer.plan import (
    PlanError,
    plan,
    plan_base,
    plan_chroot,
    plan_fstab,
    plan_partitions,
    plan_secondary_disks,
)
from arch_installer.plan.post import (
    WHEELS,
    PostAnswers,
    plan_autolaunch,
    plan_hyde,
    plan_hyde_checkout,
    plan_post,
)
from arch_installer.plan.post import Observed as PostObserved
from arch_installer.run import StepFailed, execute, format_plan
from arch_installer.steps import Step

POST_CONFIG = Config(disk="/dev/nvme9n9", efi=True, username="tester")
BACKUP = "/home/tester/.config.backup-20260809-120000"

LAYOUTS = [
    Config(disk="/dev/nvme9n9", efi=True, swap="8G"),
    Config(disk="/dev/nvme9n9", efi=True, swap="0"),
    Config(disk="/dev/sdz", efi=False, swap="8G"),
    Config(disk="/dev/sdz", efi=False, swap="0"),
]

DESTRUCTIVE_COMMANDS = {
    "wipefs",
    "parted",
    "mkfs.ext4",
    "mkfs.fat",
    "mkfs.btrfs",
    "mkswap",
    "pacstrap",
}


# ── Planning happens before anything runs ───────────────────────────────────


@pytest.mark.parametrize("swap", ["8GB", "abc", "8 G", "-4G", "4.5G", "8G8G"])
def test_a_bad_swap_size_fails_before_a_single_step_exists(swap: str) -> None:
    """The invariant the whole architecture is arranged around.

    It is structural rather than a matter of ordering: planning raises, so
    there is no list to execute and nothing has been touched.
    """
    with pytest.raises(PlanError, match="8G"):
        plan_partitions(Config(disk="/dev/nvme9n9", efi=True, swap=swap))


def test_the_error_names_the_way_out() -> None:
    """Read on a live ISO, by someone with no browser open."""
    with pytest.raises(PlanError) as caught:
        plan_partitions(Config(disk="/dev/nvme9n9", efi=True, swap="4.5G"))
    message = str(caught.value)
    assert "4.5G" in message
    assert "8G" in message
    assert "0 to skip swap" in message


@pytest.mark.parametrize("config", LAYOUTS, ids=lambda c: f"efi={c.efi},swap={c.swap}")
def test_planning_is_repeatable(config: Config) -> None:
    """Same Config, same plan: no clock, no disk, no ambient state.

    If this ever fails, something in planning has started reading the machine,
    and `--dry-run` has stopped predicting what a run would do.
    """
    assert [s.argv for s in plan(config)] == [s.argv for s in plan(config)]


# ── Destructive steps ───────────────────────────────────────────────────────


@pytest.mark.parametrize("config", LAYOUTS, ids=lambda c: f"efi={c.efi},swap={c.swap}")
def test_nothing_destructive_happens_before_the_wipe(config: Config) -> None:
    """The first destructive step is the one the user is warned about."""
    steps = plan(config)
    assert steps[0].argv[0] == "wipefs"
    assert steps[0].destructive


@pytest.mark.parametrize("config", LAYOUTS, ids=lambda c: f"efi={c.efi},swap={c.swap}")
def test_every_destructive_step_says_so(config: Config) -> None:
    """`destructive` drives what --dry-run flags, so an unmarked wipe is a lie."""
    unmarked = [
        s.trace()
        for s in plan(config)
        if s.command in DESTRUCTIVE_COMMANDS and not s.destructive
    ]
    assert not unmarked


@pytest.mark.parametrize("config", LAYOUTS, ids=lambda c: f"efi={c.efi},swap={c.swap}")
def test_no_step_carries_an_empty_argument(config: Config) -> None:
    """An empty argument is an unset variable that reached the command line.

    This is the Python shape of "no `rm -rf` on a bare variable": in bash the
    damage came from `$VAR` expanding to nothing and the command applying to
    something else. Here it would be a plan built from a half-filled Config.
    """
    for step in plan(config):
        assert all(step.argv), step.trace()


# ── Disk layout ─────────────────────────────────────────────────────────────


@pytest.mark.parametrize("config", LAYOUTS, ids=lambda c: f"efi={c.efi},swap={c.swap}")
def test_each_partition_is_formatted_exactly_once(config: Config) -> None:
    """The other half of "no `A && mkfs.X || mkfs.Y`".

    That chain reads as if/else but runs mkfs.Y when mkfs.X *fails*, which on
    the ESP means ext4 where FAT32 belongs and a machine that never boots. A
    plan cannot express it -- but it can still name one partition twice.
    """
    formatted = [
        s.argv[-1] for s in plan(config) if s.command.startswith(("mkfs.", "mkswap"))
    ]
    assert len(formatted) == len(set(formatted))


def test_the_esp_is_fat32_and_root_is_ext4() -> None:
    """Firmware reads FAT32 and nothing else."""
    steps = plan_partitions(Config(disk="/dev/nvme9n9", efi=True, swap="8G"))
    assert "mkfs.fat -F32 -n BOOT /dev/nvme9n9p1" in [s.trace() for s in steps]
    assert "mkfs.ext4 -F -L arch /dev/nvme9n9p3" in [s.trace() for s in steps]


def test_bios_boots_from_ext4() -> None:
    """No ESP on an MBR layout; the boot partition is a plain ext4 one."""
    traces = [s.trace() for s in plan_partitions(Config(disk="/dev/sdz", efi=False))]
    assert "mkfs.ext4 -F -L boot /dev/sdz1" in traces
    assert not any(t.startswith("mkfs.fat") for t in traces)


@pytest.mark.parametrize("efi", [True, False])
def test_zero_swap_drops_the_partition_rather_than_shrinking_it(efi: bool) -> None:
    """A zero-length swap partition is what parted chokes on.

    Both firmware paths need the no-swap variant, and root moves up to
    partition 2 when there is no swap between it and boot.
    """
    disk = "/dev/nvme9n9" if efi else "/dev/sdz"
    sep = "p" if efi else ""
    traces = [s.trace() for s in plan_partitions(Config(disk=disk, efi=efi, swap="0"))]
    assert not any(t.startswith(("mkswap", "swapon")) for t in traces)
    assert f"mkfs.ext4 -F -L arch {disk}{sep}2" in traces


@pytest.mark.parametrize("config", LAYOUTS, ids=lambda c: f"efi={c.efi},swap={c.swap}")
def test_swap_is_formatted_only_when_the_partition_exists(config: Config) -> None:
    """`mkswap` keys off the partition, never off re-reading the size."""
    traces = [s.trace() for s in plan_partitions(config)]
    has_mkswap = any(t.startswith("mkswap") for t in traces)
    has_swapon = any(t.startswith("swapon") for t in traces)
    assert has_mkswap == has_swapon == (config.swap not in ("0", ""))


@pytest.mark.parametrize("config", LAYOUTS, ids=lambda c: f"efi={c.efi},swap={c.swap}")
def test_root_is_mounted_before_anything_is_mounted_inside_it(
    config: Config,
) -> None:
    """Mounting boot first would put it under a directory root then hides."""
    mounts = [s.argv[-1] for s in plan(config) if s.command == "mount"]
    assert mounts[0] == "/mnt"
    assert all(later.startswith("/mnt/") for later in mounts[1:])


# ── Secondary disks ─────────────────────────────────────────────────────────


def test_secondary_disks_are_mounted_under_the_new_root() -> None:
    """`genfstab` reads /mnt. A secondary mounted elsewhere never reaches fstab."""
    config = Config(
        disk="/dev/nvme9n9",
        efi=True,
        secondary=(
            SecondaryDisk(label="data", mount="/data", fs="ext4", device="/dev/sdy"),
        ),
    )
    mounts = [s.argv[-1] for s in plan_secondary_disks(config) if s.command == "mount"]
    assert mounts == ["/mnt/data"]


@pytest.mark.parametrize(
    "mount", ["/etc", "/usr/local", "/", "/home/isacco", "/data/../etc", "/data/"]
)
def test_a_secondary_disk_cannot_claim_a_system_path(mount: str) -> None:
    """Each secondary mount point is later chowned to the created user.

    Pointing one at /etc or /usr would hand the system to a normal account, so
    the refusal happens while the Config is built -- long before a chown.
    """
    with pytest.raises(ConfigError, match="system path"):
        SecondaryDisk(label="data", mount=mount, fs="ext4", device="/dev/sdy")


def test_an_adopted_disk_is_never_wiped() -> None:
    """ "keep" means the data survives. Nothing in that path may be destructive."""
    config = Config(
        disk="/dev/nvme9n9",
        efi=True,
        secondary=(
            SecondaryDisk(
                label="archive",
                mount="/archive",
                fs="keep",
                partition="/dev/sdx1",
                existing_fs="ext4",
            ),
        ),
    )
    steps = plan_secondary_disks(config)
    assert not any(s.destructive for s in steps)
    assert not any(s.command in DESTRUCTIVE_COMMANDS for s in steps)


# ── Base install ────────────────────────────────────────────────────────────


def test_the_headers_ship_with_the_kernel() -> None:
    """nvidia-dkms builds a module at install time.

    Without linux-headers already on the disk that build fails inside the
    chroot, on a machine that then has no GPU driver at all.
    """
    pacstrap = next(s for s in plan_base(LAYOUTS[0]) if s.command == "pacstrap")
    assert "linux-headers" in pacstrap.argv
    assert "linux" in pacstrap.argv


def test_a_btrfs_disk_brings_its_tools_with_it() -> None:
    """The kernel mounts btrfs. Nothing else about it works without the tools.

    So an install that formats or adopts a btrfs disk boots fine and looks
    fine, and the gap only shows up on the day someone wants to scrub or
    repair the disk the installer made for them. `mkfs.btrfs` runs from the
    ISO, which has btrfs-progs; the installed system is what does not.
    """
    formatted = replace(
        LAYOUTS[0],
        secondary=(
            SecondaryDisk(label="games", mount="/games", fs="btrfs", device="/dev/sdb"),
        ),
    )
    adopted = replace(
        LAYOUTS[0],
        secondary=(
            SecondaryDisk(
                label="games",
                mount="/games",
                fs="keep",
                partition="/dev/sdb1",
                existing_fs="btrfs",
            ),
        ),
    )
    for config in (formatted, adopted):
        pacstrap = next(s for s in plan_base(config) if s.command == "pacstrap")
        assert "btrfs-progs" in pacstrap.argv

    # And not otherwise: an ext4-only install has no use for them.
    plain = next(s for s in plan_base(LAYOUTS[0]) if s.command == "pacstrap")
    assert "btrfs-progs" not in plain.argv


def test_the_interpreter_ships_with_the_base_system() -> None:
    """The chroot layer is Python now, and runs in the installed system.

    Neither `base` nor `base-devel` pulls python, and on the ISO it arrives
    only as a dependency of archinstall. Nothing carries it onto the disk
    except this.
    """
    pacstrap = next(s for s in plan_base(LAYOUTS[0]) if s.command == "pacstrap")
    assert "python" in pacstrap.argv


# ── The installed system ────────────────────────────────────────────────────


def chroot_for(config: Config) -> list[str]:
    return [s.trace() for s in plan_chroot(config, "root-pw", "user-pw")]


@pytest.mark.parametrize("config", LAYOUTS, ids=lambda c: f"efi={c.efi},swap={c.swap}")
def test_everything_in_the_chroot_runs_in_the_chroot(config: Config) -> None:
    """One `arch-chroot /mnt` short of this and the command configures the ISO.

    The live system is thrown away at reboot, so a step that lands there does
    nothing at all -- silently, and only discovered on the machine that comes
    up unconfigured.
    """
    for step in plan_chroot(config, "", ""):
        assert step.argv[:2] == ["arch-chroot", "/mnt"], step.trace()


@pytest.mark.parametrize("config", LAYOUTS, ids=lambda c: f"efi={c.efi},swap={c.swap}")
def test_a_bootloader_is_always_installed(config: Config) -> None:
    """A partitioned disk with no bootloader is a machine that will not start."""
    traces = chroot_for(config)
    assert any("grub-install" in t for t in traces)
    assert any("grub-mkconfig -o /boot/grub/grub.cfg" in t for t in traces)


def test_efi_and_bios_install_grub_differently() -> None:
    """The ESP for firmware that reads one; the boot sector for firmware that
    does not. Getting this backwards is a machine that never boots."""
    efi = chroot_for(Config(disk="/dev/nvme9n9", efi=True))
    bios = chroot_for(Config(disk="/dev/sdz", efi=False))
    assert any("--efi-directory=/boot/efi" in t for t in efi)
    assert any("efibootmgr" in t for t in efi)
    assert "arch-chroot /mnt grub-install /dev/sdz" in bios
    assert not any("efibootmgr" in t for t in bios)


def test_efi_also_installs_grub_at_the_removable_path() -> None:
    """Some firmware drops the NVRAM entry, and then only EFI/BOOT/BOOTX64.EFI
    boots. The named install goes first, so its entry is the one in use where
    the firmware keeps it. BIOS has no fallback path and gets one install."""
    efi = [
        s.argv[2:]
        for s in plan_chroot(Config(disk="/dev/nvme9n9", efi=True), "", "")
        if s.argv[2:3] == ["grub-install"]
    ]
    assert len(efi) == 2
    named, removable = efi
    assert "--removable" not in named
    assert "--bootloader-id=GRUB" in named
    assert "--removable" in removable
    assert all("--efi-directory=/boot/efi" in argv for argv in efi)

    bios = [
        s.argv[2:]
        for s in plan_chroot(Config(disk="/dev/sdz", efi=False), "", "")
        if s.argv[2:3] == ["grub-install"]
    ]
    assert bios == [["grub-install", "/dev/sdz"]]


def test_a_machine_with_no_recognised_gpu_still_gets_a_driver() -> None:
    """A virtual machine reports no vendor. mesa covers virtio, vmware and qxl."""
    traces = chroot_for(Config(disk="/dev/nvme9n9", efi=True, gpus=()))
    assert any(t.endswith("pacman -S --noconfirm --needed mesa") for t in traces)


def test_a_hybrid_laptop_gets_both_driver_sets() -> None:
    """Intel iGPU plus NVIDIA dGPU is one machine that needs two driver sets."""
    traces = chroot_for(Config(disk="/dev/nvme9n9", efi=True, gpus=("nvidia", "intel")))
    assert any("nvidia-utils" in t for t in traces)
    assert any("vulkan-intel" in t for t in traces)


def test_nvidia_gets_kernel_mode_setting() -> None:
    """Without DRM kms in the initramfs, Wayland comes up to a black screen.

    The kms hook has to go with it: it loads the in-tree nouveau driver early
    and takes the display before nvidia_drm can.
    """
    traces = chroot_for(Config(disk="/dev/nvme9n9", efi=True, gpus=("nvidia",)))
    assert any(
        "MODULES=(nvidia nvidia_modeset nvidia_uvm nvidia_drm)" in t for t in traces
    )
    assert any("s/ kms//" in t for t in traces)
    assert any("nvidia_drm.modeset=1" in t for t in traces)


def test_no_kernel_parameters_are_added_without_nvidia() -> None:
    """The bash left GRUB_CMDLINE_EXTRA empty and skipped the sed. So does this."""
    traces = chroot_for(Config(disk="/dev/nvme9n9", efi=True, gpus=("amd",)))
    assert not any("GRUB_CMDLINE" in t for t in traces)


def test_the_user_can_use_sudo_and_the_machine_has_a_network() -> None:
    """Both are how someone finishes the install after the first reboot."""
    traces = chroot_for(LAYOUTS[0])
    assert any("%wheel ALL=(ALL:ALL) ALL" in t for t in traces)
    assert "arch-chroot /mnt systemctl enable NetworkManager" in traces
    assert any(
        t.startswith("arch-chroot /mnt useradd ") and "wheel" in t for t in traces
    )


# ── fstab ───────────────────────────────────────────────────────────────────


FSTAB = """\
# Static information about the filesystems.
UUID=1111  /          ext4  rw,relatime  0 1
UUID=2222  /boot/efi  vfat  rw,fmask=0022  0 2
UUID=3333  /data      ext4  rw,relatime  0 2
UUID=4444  /archive   ext4  rw,relatime,nofail  0 2
"""


def test_secondary_mounts_are_marked_nofail(tmp_path: Path) -> None:
    """The sed, run for real against a real fstab.

    Without `nofail` a data disk that is missing, dying or simply slower to
    appear drops the boot into an emergency shell. With it, the machine boots
    without the disk. The rewrite is asserted by running it rather than by
    reading it, because a sed script is exactly the kind of thing that looks
    right and matches nothing.
    """
    config = Config(
        disk="/dev/nvme9n9",
        efi=True,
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
    fstab = tmp_path / "fstab"
    fstab.write_text(FSTAB, encoding="utf-8")

    for step in plan_fstab(config):
        if step.command != "sed":
            continue
        argv = [arg.replace("/mnt/etc/fstab", str(fstab)) for arg in step.argv]
        subprocess.run(argv, check=True)

    lines = {
        parts[1]: parts[3]
        for parts in (line.split() for line in fstab.read_text().splitlines())
        if len(parts) >= 4 and not parts[0].startswith("#")
    }
    assert "nofail" in lines["/data"]
    # Already had it. Adding a second one is how an fstab ends up unparseable.
    assert lines["/archive"].count("nofail") == 1
    # The system's own filesystems must never be optional: root not mounting
    # is not something to boot through.
    assert "nofail" not in lines["/"]
    assert "nofail" not in lines["/boot/efi"]


def test_fstab_is_generated_after_everything_is_mounted() -> None:
    """`genfstab` writes down what is mounted, so nothing may mount after it."""
    steps = plan(LAYOUTS[0])
    genfstab = next(i for i, s in enumerate(steps) if s.command == "genfstab")
    assert not any(s.command == "mount" for s in steps[genfstab:])


# ── Secrets ─────────────────────────────────────────────────────────────────


SECRETS = ("s3cret-root-pw", "s3cret-user-pw")


def planned_with_passwords() -> list[Step]:
    return plan(LAYOUTS[0], *SECRETS)


def test_a_password_never_reaches_argv() -> None:
    """/proc/<pid>/cmdline is world-readable for the life of the process.

    Anyone logged in during the install can read it, and on a shared machine
    that is the whole point of the file existing.
    """
    for step in planned_with_passwords():
        assert not any(secret in " ".join(step.argv) for secret in SECRETS)


def test_a_password_is_never_printed() -> None:
    """--dry-run output ends up in terminals, screenshots and bug reports."""
    rendered = "\n".join(format_plan(planned_with_passwords()))
    for secret in SECRETS:
        assert secret not in rendered
    for step in planned_with_passwords():
        assert not any(secret in repr(step) for secret in SECRETS)
        assert not any(secret in step.display() for secret in SECRETS)
        assert not any(secret in step.trace() for secret in SECRETS)


def test_the_passwords_do_reach_the_install() -> None:
    """The other half: a test that only checks absence passes on an empty plan.

    Two `chpasswd` calls, each fed on stdin, each with the password the caller
    handed to `plan()`.
    """
    fed = [s.stdin for s in planned_with_passwords() if s.argv[-1] == "chpasswd"]
    assert fed == ["root:s3cret-root-pw\n", "user:s3cret-user-pw\n"]


def test_no_password_plans_no_chpasswd() -> None:
    """An empty password is not a password, and chpasswd says so late.

    Handed an empty line it answers "No password has been supplied" and exits
    1, which stops the plan with the disk already wiped, installed onto and
    given a bootloader. That is every unattended run, since a config file
    carries no passwords. So the step is not planned, the account is left
    locked, and the user is still created.
    """
    steps = plan(LAYOUTS[0], "", "")
    assert [s for s in steps if s.argv[-1] == "chpasswd"] == []
    assert any("useradd" in step.argv for step in steps)


# ── Structure ───────────────────────────────────────────────────────────────
#
# Properties of how the installer is put together rather than of one plan: what
# runs first, what stops a run, and what never appears in one at all.


def test_a_failed_step_stops_the_plan() -> None:
    """The Python shape of `set -euo pipefail`.

    Without it a failed pacstrap is followed by a chroot into a system that was
    never installed, and the run ends "successfully" on a machine that does not
    boot.
    """
    ran: list[str] = []
    plan = [
        Step(argv=["true"], why="first"),
        Step(argv=["false"], why="this one fails"),
        Step(argv=["true"], why="must not run"),
    ]
    with pytest.raises(StepFailed):
        for step in plan:
            ran.append(step.why)
            execute([step])
    assert ran == ["first", "this one fails"]


def test_the_consent_gate_comes_before_anything_else(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Nothing runs, and nothing is even asked, before the disclaimer.

    It is the first statement of `collect()`, and an abort there means no
    plan is ever built.
    """
    from arch_installer import __main__, prompts

    def refuse() -> None:
        raise prompts.Aborted("Consent not given, aborting.")

    def too_early(*_args: object, **_kwargs: object) -> None:
        pytest.fail("a question was asked before consent was given")

    monkeypatch.setattr(prompts, "require_consent", refuse)
    monkeypatch.setattr(prompts, "select_disk", too_early)
    with pytest.raises(prompts.Aborted):
        __main__.collect()


def test_no_pacman_hook_is_written() -> None:
    """`nvidia-dkms` is a provide, not a package, and hooks match real names.

    The bash once shipped a hook targeting it, which therefore never fired.
    mkinitcpio's own 90-mkinitcpio-install.hook already covers kernel and DKMS
    rebuilds through path triggers, so the right number of hooks is none.
    """
    config = Config(disk="/dev/nvme9n9", efi=True, gpus=("nvidia",))
    for step in plan(config):
        assert "pacman.d/hooks" not in step.trace()


def test_the_config_is_backed_up_before_hyde_overwrites_it() -> None:
    """HyDE deploys over ~/.config wholesale. The backup is the only way back."""
    steps = plan_hyde(POST_CONFIG, BACKUP)
    traces = [s.trace() for s in steps]
    backup = next(i for i, t in enumerate(traces) if t.startswith("cp -r"))
    install = next(i for i, s in enumerate(steps) if s.argv[0] == "./install.sh")
    assert backup < install


def test_hydes_installer_is_the_last_step() -> None:
    """It ends by offering to reboot, and a yes kills the run on the spot.

    The shell config, the wheel and the auto-launch used to come after it, and
    on a real machine none of them ran.
    """
    steps = plan_post(
        POST_CONFIG,
        PostAnswers(wheel=WHEELS[0]),
        PostObserved(wheel_id="046d:c267", kernel="6.1.0"),
        BACKUP,
    )
    installers = [i for i, s in enumerate(steps) if s.argv == ["./install.sh"]]
    assert installers == [len(steps) - 1]


def test_hyde_tracks_master_and_stays_overridable() -> None:
    """Rolling distro, rolling desktop: newest-wins is the safer default.

    A frozen config eventually stops matching the compositor underneath it,
    which is exactly how a .conf-era checkout ends up on a Hyprland that reads
    only Lua. Pinning stays possible for when reproducibility matters more.
    """
    assert PostAnswers().hyde_ref == "master"
    pinned = plan_hyde_checkout(
        POST_CONFIG, PostAnswers(hyde_ref="v26.7.4"), PostObserved()
    )
    assert any("checkout --force v26.7.4" in s.trace() for s in pinned)


def test_the_autolaunch_is_gated_on_tty1_and_names_hydes_entry_point() -> None:
    """Two failures in one file.

    Without the TTY1 gate an ssh login tries to start a compositor. Without
    `-c .../hyde.lua` the non-uwsm fallback starts Hyprland with no config at
    all: a black screen with a cursor.
    """
    written = next(s for s in plan_autolaunch(POST_CONFIG) if s.command == "tee")
    # HyDE sets ZDOTDIR, and a login zsh then reads only $ZDOTDIR/.zprofile.
    assert written.argv[-1] == "/home/tester/.config/zsh/.zprofile"
    body = written.stdin or ""
    assert "$(tty) = /dev/tty1" in body
    assert (
        'exec Hyprland -c "${XDG_DATA_HOME:-$HOME/.local/share}/hypr/hyde.lua"' in body
    )


def test_nothing_in_the_post_plan_carries_an_empty_argument() -> None:
    """The same property as for the install plan, on the layer that runs later."""
    steps = plan_post(
        POST_CONFIG,
        PostAnswers(editors=("zed",), wheel=WHEELS[0]),
        PostObserved(wheel_id="046d:c267", kernel="6.1.0", pam_files=("/etc/pam.d/x",)),
        BACKUP,
    )
    for step in steps:
        assert all(step.argv), step.trace()


def test_the_installer_delivers_itself() -> None:
    """The layer that runs after the reboot has to still exist after it.

    The live environment is gone by then, and with it whatever checkout the
    installer was run from -- so the package is copied onto the target rather
    than fetched again.
    """
    traces = [s.trace() for s in plan(LAYOUTS[0])]
    assert any(t.startswith("cp -r ") and t.endswith("arch_installer") for t in traces)
    assert any("setup.sh" in t for t in traces)


def test_a_password_is_not_a_config_field() -> None:
    """A Config is printed, written to a file, and committed next to fixtures.

    Passwords are arguments to `plan()` instead, which is what keeps them out
    of all three.
    """
    assert not any(
        "pass" in name or "secret" in name for name in Config.__dataclass_fields__
    )
