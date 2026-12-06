"""The post-install layer: the pure helpers, and the guards that re-run safely.

The wheel cases earn their space: picking the wrong driver means a wheel with
no force feedback, and the ids come from a compatibility table that nothing
else in this repo checks.
"""

from __future__ import annotations

import pytest

from arch_installer.config import Config
from arch_installer.packages import EDITORS, WHEEL_DRIVERS
from arch_installer.plan.post import (
    WHEELS,
    Observed,
    PostAnswers,
    config_format_warning,
    kernel_at_least,
    plan_hyde_checkout,
    plan_post,
    plan_shell,
    plan_tools,
    plan_wheel,
    wants_lua_config,
    wheel_driver_for,
    wheel_driver_to_install,
    wheel_for,
)

CONFIG = Config(disk="/dev/nvme9n9", efi=True, username="tester")
HOME = "/home/tester"
BACKUP = f"{HOME}/.config.backup-20260809-120000"


# ── Wheels ──────────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("usb_id", "driver"),
    [
        ("046d:c267", "trueforce"),  # G923 PlayStation edition
        ("046d:c266", "trueforce"),  # G923 PC
        ("046d:c26e", "trueforce"),  # G923 Xbox
        ("046d:c24f", "new-lg4ff"),  # G29
        ("046d:c29b", "new-lg4ff"),  # G27
        ("046d:c262", "in-tree"),  # G920
        ("044f:b66e", "tmff2"),  # T300RS
        ("044f:b696", "tmff2"),  # T248
        ("044f:b67f", "tminit"),  # TMX
        ("044f:b654", "in-tree"),  # older Thrustmaster
        ("0eb7:0020", "fanatecff"),  # Fanatec DD
        ("0eb7:0e03", "fanatecff"),  # Fanatec CSL
        ("346e:0002", "pidff"),  # Moza R9
        ("3416:0301", "pidff"),  # Cammus C5
        ("16d0:0d60", "pidff"),  # Simucube 2 Pro
        ("11ff:3245", "pidff"),  # PXN V10
        ("2433:f301", "pidff"),  # Asetek Forte
        ("3670:0501", "simagic"),  # Simagic EVO
        ("046D:C267", "trueforce"),  # uppercase is handled
    ],
)
def test_each_wheel_family_maps_to_its_driver(usb_id: str, driver: str) -> None:
    assert wheel_driver_for(usb_id) == driver


def test_vid_0483_is_split_on_product_id() -> None:
    """0483 is STMicro and shared. Two vendors, two entirely different drivers."""
    assert wheel_driver_for("0483:0522") == "simagic"
    assert wheel_driver_for("0483:a355") == "pidff"


@pytest.mark.parametrize(
    "usb_id",
    [
        "046d:c084",  # a Logitech *mouse* -- same vendor, not a wheel
        "1234:5678",
        "not-an-id",
        "",
        "046d:c26",  # too short
    ],
)
def test_anything_that_is_not_a_wheel_is_refused(usb_id: str) -> None:
    """`lsusb` lists every device on the bus, most of which are not wheels."""
    assert wheel_driver_for(usb_id) is None


@pytest.mark.parametrize("version", ["7.1.5-arch1-2", "6.15.0-arch1", "6.16.2"])
def test_pidff_is_in_tree_from_6_15(version: str) -> None:
    assert kernel_at_least(version, 6, 15)


@pytest.mark.parametrize("version", ["6.14.9-arch1", "6.1.0", "5.15.140", "garbage"])
def test_older_kernels_need_the_dkms_build(version: str) -> None:
    assert not kernel_at_least(version, 6, 15)


def test_a_pid_wheel_on_a_new_kernel_installs_nothing() -> None:
    """hid-universal-pidff is already there; a DKMS build would fight it."""
    assert wheel_driver_to_install(wheel_for("346e:0002"), "6.16.2-arch1") is None


def test_a_pid_wheel_on_an_old_kernel_gets_the_dkms_build() -> None:
    assert wheel_driver_to_install(wheel_for("346e:0002"), "6.14.9-arch1") == "pidff"


def test_every_driver_token_has_a_package() -> None:
    """A token with no package installs nothing, silently, forever."""
    tokens = {
        driver
        for driver in (
            wheel_driver_for(i)
            for i in (
                "046d:c267",
                "046d:c24f",
                "044f:b66e",
                "0eb7:0020",
                "0483:0522",
                "346e:0002",
            )
        )
        if driver is not None
    }
    assert tokens <= set(WHEEL_DRIVERS)


def test_every_wheel_in_the_menu_has_a_driver() -> None:
    """A menu entry whose token has no package installs nothing, silently."""
    for wheel in WHEELS:
        assert wheel.driver in {*WHEEL_DRIVERS, "in-tree", "tminit"}, wheel.name


@pytest.mark.parametrize(
    ("usb_id", "name"),
    [
        ("046d:c267", "Logitech G923 (PlayStation and Xbox)"),
        ("046d:c262", "Logitech G920, G Pro"),
        ("044f:b65d", "Thrustmaster, older models"),
        ("0483:a355", "Moza, Cammus, Asetek, PXN, Simucube, VRS, FFBeast, OpenFFBoard"),
        ("046d:c084", None),
    ],
)
def test_a_plugged_in_wheel_finds_its_menu_entry(usb_id: str, name: str | None) -> None:
    """Detection only sets the default, but it has to set the right one.

    "in-tree" is two entries, told apart by vendor. The last id is a Logitech
    mouse, which shares the vendor and is not a wheel.
    """
    found = wheel_for(usb_id)
    assert (found.name if found else None) == name


def test_a_wheel_is_set_up_with_nothing_plugged_in() -> None:
    """The usual case. The DKMS module builds without the device."""
    traces = [s.trace() for s in plan_wheel(PostAnswers(wheel=WHEELS[0]), Observed())]
    assert "yay -S --noconfirm --needed logi-wheel-gui" in traces


def test_nothing_is_planned_when_the_user_says_no_wheel() -> None:
    observed = Observed(wheel_id="046d:c267", kernel="6.16.2")
    assert plan_wheel(PostAnswers(wheel=None), observed) == []


def test_a_logitech_wheel_also_gets_oversteer() -> None:
    observed = Observed(kernel="6.16.2")
    answers = PostAnswers(wheel=wheel_for("046d:c267"))
    traces = [s.trace() for s in plan_wheel(answers, observed)]
    assert "yay -S --noconfirm --needed logi-wheel-gui" in traces
    assert "yay -S --noconfirm --needed oversteer" in traces
    assert any("joyutils" in t for t in traces)


def test_a_non_logitech_wheel_does_not() -> None:
    answers = PostAnswers(wheel=wheel_for("0eb7:0020"))
    traces = [s.trace() for s in plan_wheel(answers, Observed(kernel="6.16.2"))]
    assert not any("oversteer" in t for t in traces)
    assert "yay -S --noconfirm --needed hid-fanatecff-dkms" in traces


def test_the_unpackaged_driver_installs_nothing_and_says_so() -> None:
    """The Thrustmaster TMX driver is not in the AUR. Pretending is worse."""
    answers = PostAnswers(wheel=wheel_for("044f:b67f"))
    traces = [s.trace() for s in plan_wheel(answers, Observed(kernel="6.16.2"))]
    assert not any(t.startswith("yay ") for t in traces)
    # The test tools still land: they are what someone debugs the wheel with.
    assert any("evtest" in t for t in traces)


# ── The Hyprland config-format check ────────────────────────────────────────


@pytest.mark.parametrize("version", ["0.55.0", "0.57.0", "1.0.0"])
def test_hyprland_055_and_later_want_lua(version: str) -> None:
    assert wants_lua_config(version)


@pytest.mark.parametrize("version", ["0.54.0", "0.41.2", "", "garbage"])
def test_older_hyprland_reads_conf(version: str) -> None:
    assert not wants_lua_config(version)


def test_a_pre_lua_hyde_on_a_lua_hyprland_is_caught() -> None:
    """The failure this exists for is silent: a black screen with a cursor.

    Hyprland 0.57 removed .conf support entirely, so a checkout from before
    HyDE's Lua migration produces a desktop that stops starting after a future
    `pacman -Syu`.
    """
    warning = config_format_warning(
        PostAnswers(hyde_ref="v26.0.0"),
        Observed(hyprland_version="0.57.0", has_hyde_lua=False),
    )
    assert "0.57.0" in warning
    assert "hyde.lua" in warning
    assert "v26.0.0" in warning


def test_a_matching_pair_says_nothing() -> None:
    assert not config_format_warning(
        PostAnswers(), Observed(hyprland_version="0.57.0", has_hyde_lua=True)
    )


def test_hyprland_not_installed_says_nothing() -> None:
    """Nothing to check against, and a warning would be a guess."""
    assert not config_format_warning(PostAnswers(), Observed())


# ── Writing files ───────────────────────────────────────────────────────────


def test_every_write_creates_the_directory_it_writes_into() -> None:
    """`tee` does not create directories, and on a fresh machine none of these
    exist yet.

    This is what stopped the whole layer on the first run of `~/setup.sh`:
    `~/.config/environment.d` was not there, `tee` exited 1, and the plan
    stopped before HyDE was even cloned. The message named Firefox, so it read
    as a Firefox problem.
    """
    steps = plan_post(CONFIG, PostAnswers(), Observed(), BACKUP)
    made = {s.argv[-1] for s in steps if s.command == "mkdir"}
    for step in steps:
        if step.command != "tee":
            continue
        directory = step.argv[-1].rsplit("/", 1)[0]
        assert directory in made, (
            f"{step.argv[-1]} is written into an unmade {directory}"
        )


def test_the_jack_provider_is_named_rather_than_defaulted() -> None:
    """`mpv` depends on `jack`, and two packages provide it.

    An unattended pacman takes the first, jack2. HyDE installs pipewire-jack
    afterwards, they conflict, and the transaction that would have carried
    `lua` is abandoned -- so HyDE's installer fails looking for a Lua
    interpreter, several steps away from the package that caused it.
    """
    traces = [s.trace() for s in plan_tools(CONFIG, PostAnswers(), Observed())]
    apps = next(t for t in traces if "mpv" in t)
    assert "pipewire-jack" in apps


# ── Running it twice ────────────────────────────────────────────────────────


def test_a_second_run_does_not_rebuild_yay() -> None:
    """Building yay from source is minutes. It is there or it is not."""
    first = [s.trace() for s in plan_tools(CONFIG, PostAnswers(), Observed())]
    second = [
        s.trace() for s in plan_tools(CONFIG, PostAnswers(), Observed(has_yay=True))
    ]
    assert any("aur.archlinux.org/yay.git" in t for t in first)
    assert not any("yay.git" in t for t in second)


def test_a_second_run_does_not_reclone_hyde() -> None:
    answers = PostAnswers()
    first = [s.trace() for s in plan_hyde_checkout(CONFIG, answers, Observed())]
    second = [
        s.trace()
        for s in plan_hyde_checkout(CONFIG, answers, Observed(has_hyde_checkout=True))
    ]
    assert any(t.startswith("git clone") for t in first)
    assert not any(t.startswith("git clone") for t in second)
    # ...but it is still moved onto the wanted ref and brought up to date.
    # Before that, a second run silently redeployed a months-old tree.
    assert any("checkout --force" in t for t in second)
    assert any("fetch --tags" in t for t in second)


def test_hydes_zsh_files_are_seeded_before_they_are_edited() -> None:
    """The shell stage runs before HyDE's installer, so on a fresh machine
    neither file exists. The seed comes from the checkout, never overwrites,
    and the checkout is fetched before the seed reads it."""
    steps = plan_post(CONFIG, PostAnswers(), Observed(), BACKUP)
    traces = [s.trace() for s in steps]
    seed = next(i for i, t in enumerate(traces) if t.startswith("cp --update=none"))
    assert "/home/tester/HyDE/Configs/.config/zsh/user.zsh" in traces[seed]
    assert any(i < seed for i, t in enumerate(traces) if "checkout --force" in t)
    assert seed < next(i for i, t in enumerate(traces) if "HYDE_ZSH_NO_PLUGINS" in t)
    assert seed < next(
        i for i, s in enumerate(steps) if "ZINIT_HOME" in (s.stdin or "")
    )


def test_the_zshrc_block_is_appended_exactly_once() -> None:
    """The guarded block. A second copy is a shell that sources zinit twice."""
    fresh = plan_shell(CONFIG, PostAnswers(), Observed())
    again = plan_shell(CONFIG, PostAnswers(), Observed(zshrc_configured=True))
    assert sum("ZINIT_HOME" in (s.stdin or "") for s in fresh) == 1
    assert sum("ZINIT_HOME" in (s.stdin or "") for s in again) == 0


def test_the_editor_export_is_replaced_rather_than_appended() -> None:
    """Otherwise every run leaves another `export EDITOR=` in the file.

    The delete comes first for the same reason: it also lets someone change
    their editor by re-running.
    """
    steps = plan_shell(
        CONFIG, PostAnswers(editors=("zed",)), Observed(zshrc_configured=True)
    )
    traces = [s.trace() for s in steps]
    delete = next(i for i, t in enumerate(traces) if "/^export EDITOR=/d" in t)
    write = next(
        i for i, s in enumerate(steps) if "export EDITOR=zed" in (s.stdin or "")
    )
    assert delete < write


def test_the_pam_hooks_are_added_only_where_they_are_missing() -> None:
    """Twice in one PAM file is a login that stops working."""
    none = plan_tools(CONFIG, PostAnswers(), Observed())
    both = plan_tools(
        CONFIG,
        PostAnswers(),
        Observed(pam_files=("/etc/pam.d/sddm", "/etc/pam.d/login")),
    )
    assert not any("pam.d" in s.trace() for s in none)
    assert sum("pam.d" in s.trace() for s in both) == 2


# ── Editors ─────────────────────────────────────────────────────────────────


def test_the_first_editor_chosen_is_the_one_editor_points_at() -> None:
    answers = PostAnswers(editors=("zed", "emacs"))
    steps = plan_shell(CONFIG, answers, Observed(zshrc_configured=True))
    assert any("export EDITOR=zed" in (s.stdin or "") for s in steps)


def test_every_editor_chosen_is_installed() -> None:
    answers = PostAnswers(editors=("zed", "emacs", "sublime-text-4"))
    traces = [s.trace() for s in plan_tools(CONFIG, answers, Observed())]
    for package in answers.editors:
        assert any(t.endswith(package) for t in traces)


def test_every_editor_has_a_package_and_a_command() -> None:
    """The bash held these in three arrays indexed by the same number, and an
    invariant asserted the lengths matched. A table cannot drift, but a typo
    still can."""
    for editor in EDITORS:
        assert editor.package and editor.command and editor.name
    assert len({e.package for e in EDITORS}) == len(EDITORS)
