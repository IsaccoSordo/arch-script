"""The questions, and what happens when they are answered badly.

Prompts issue no commands, so nothing that inspects a plan can see them. That
makes this the only thing standing between a mistyped answer and an install
built on it, which is why the cases below are the wrong answers rather than the
right ones.
"""

from __future__ import annotations

from collections.abc import Iterator

import pytest

from arch_installer import prompts
from arch_installer.config import Disk
from arch_installer.packages import EDITORS

DISKS = [
    Disk(name="/dev/nvme9n9", size="931.5G", model="Fake NVMe", transport="nvme"),
    Disk(name="/dev/sdz", size="1.8T", model="Fake SATA", transport="sata"),
]


@pytest.fixture
def answers(monkeypatch: pytest.MonkeyPatch) -> Iterator[list[str]]:
    """Feed scripted answers to input(), and fail loudly when they run out.

    Running out means the code asked a question the test did not expect, which
    in an installer is exactly the bug worth catching: an unattended run would
    sit there forever.
    """
    queued: list[str] = []

    def fake_input(prompt: str = "") -> str:
        if not queued:
            raise AssertionError(f"unexpected prompt: {prompt!r}")
        return queued.pop(0)

    monkeypatch.setattr("builtins.input", fake_input)
    yield queued


# ── Consent ─────────────────────────────────────────────────────────────────


def test_consent_needs_the_whole_word(answers: list[str]) -> None:
    answers.append("yes")
    prompts.require_consent()


@pytest.mark.parametrize("reply", ["y", "Yes", "YES", "", "no", " yes please"])
def test_anything_but_yes_aborts(answers: list[str], reply: str) -> None:
    """The gate in front of every destructive step. It does not interpret."""
    answers.append(reply)
    with pytest.raises(prompts.Aborted, match="Consent"):
        prompts.require_consent()


@pytest.mark.parametrize("reply", ["y", "YES", "", "no"])
def test_the_wipe_confirmation_is_just_as_literal(
    answers: list[str], reply: str
) -> None:
    answers.append(reply)
    with pytest.raises(prompts.Aborted):
        prompts.confirm_wipe("/dev/nvme9n9")


def test_a_secondary_wipe_is_confirmed_per_disk(answers: list[str]) -> None:
    answers.append("yes")
    prompts.confirm_secondary_wipe("/dev/sdy")
    answers.append("no")
    with pytest.raises(prompts.Aborted):
        prompts.confirm_secondary_wipe("/dev/sdy")


# ── Disk selection ──────────────────────────────────────────────────────────


def test_the_live_usb_is_not_offered(answers: list[str]) -> None:
    """Installing onto the ISO you booted from destroys the installer mid-run."""
    answers.extend(["1", ""])
    disk, _ = prompts.select_disk(DISKS, live="/dev/nvme9n9")
    assert disk == "/dev/sdz"


def test_every_disk_is_shown_when_the_live_one_is_unknown(
    answers: list[str],
) -> None:
    """Not booted from an ISO is a normal case; refusing to continue is not."""
    answers.extend(["1", ""])
    disk, _ = prompts.select_disk(DISKS, live="")
    assert disk == "/dev/nvme9n9"


def test_no_disks_at_all_is_an_abort() -> None:
    """No question is asked, because there is nothing to ask about."""
    with pytest.raises(prompts.Aborted, match="No installable disks"):
        prompts.select_disk([], live="")


def test_a_selection_out_of_range_is_asked_again(answers: list[str]) -> None:
    answers.extend(["0", "9", "banana", "2", ""])
    disk, _ = prompts.select_disk(DISKS, live="")
    assert disk == "/dev/sdz"


def test_an_empty_answer_takes_the_default_disk(answers: list[str]) -> None:
    answers.extend(["", ""])
    disk, label = prompts.select_disk(DISKS, live="")
    assert (disk, label) == ("/dev/nvme9n9", "arch")


@pytest.mark.parametrize("label", ["Vault 101", "a" * 17, "why/not"])
def test_an_unusable_root_label_is_asked_again(answers: list[str], label: str) -> None:
    """A label with a slash or a space in it is a filesystem that never mounts.

    Asked again, not swapped for the default: the person wanted a name, and
    finding "arch" on the disk after the install is not the one they typed.
    """
    answers.extend(["1", label, "Vault101"])
    _, chosen = prompts.select_disk(DISKS, live="")
    assert chosen == "Vault101"


# ── Identity ────────────────────────────────────────────────────────────────


def test_a_bad_username_is_asked_again(answers: list[str]) -> None:
    """useradd would refuse it later, after the disk had already been wiped."""
    answers.extend(["box", "Isacco", "9lives", "isacco", "1", "1"])
    identity = prompts.collect_identity(["us"], ["Europe/Zurich"])
    assert identity["username"] == "isacco"
    assert identity["hostname"] == "box"


def test_the_defaults_survive_an_empty_answer(answers: list[str]) -> None:
    answers.extend(["", "", "1", "1"])
    identity = prompts.collect_identity(["us"], ["Europe/Zurich"])
    assert identity == {
        "hostname": "archbox",
        "username": "user",
        "keymap": "us",
        "timezone": "Europe/Zurich",
    }


def test_a_custom_keymap_is_checked_against_the_system(answers: list[str]) -> None:
    """A mistyped keymap is not discovered until the first boot.

    By then the keyboard is wrong, which is a bad moment to be typing a
    password. So the answer is checked, and near misses are offered back.
    """
    answers.extend(["", "", "17", "de-latin", "de-latin1", "1"])
    identity = prompts.collect_identity(["us", "de-latin1"], ["Europe/Zurich"])
    assert identity["keymap"] == "de-latin1"


def test_an_empty_custom_answer_keeps_the_default(answers: list[str]) -> None:
    answers.extend(["", "", "17", "", "21", ""])
    identity = prompts.collect_identity(["us"], ["Europe/Zurich"])
    assert identity["keymap"] == "us"
    assert identity["timezone"] == "Europe/Zurich"


# ── Secondary disks ─────────────────────────────────────────────────────────


def test_a_system_mount_point_is_refused_and_asked_again(
    answers: list[str],
) -> None:
    """The mount point is chowned to the created user after install.

    /etc there would hand the system to a normal account, so the question is
    asked again rather than the answer being adjusted.
    """
    answers.extend(["1", "1", "1", "data", "/etc", "/data", "0"])
    chosen = prompts.select_secondary_disks(
        DISKS, primary="/dev/nvme9n9", live="", partitions={}, partition_info={}
    )
    assert [(s.device, s.mount, s.fs) for s in chosen] == [
        ("/dev/sdz", "/data", "ext4")
    ]


def test_zero_finishes_without_adding_anything(answers: list[str]) -> None:
    answers.append("0")
    assert (
        prompts.select_secondary_disks(
            DISKS, primary="/dev/nvme9n9", live="", partitions={}, partition_info={}
        )
        == []
    )


def test_a_disk_with_no_partitions_cannot_be_adopted(answers: list[str]) -> None:
    """ "Keep the data" needs data to keep; offering it would be a dead end."""
    answers.extend(["1", "2", "0"])
    chosen = prompts.select_secondary_disks(
        DISKS,
        primary="/dev/nvme9n9",
        live="",
        partitions={"/dev/sdz": []},
        partition_info={},
    )
    assert chosen == []


def test_an_adopted_partition_records_the_partition_not_the_disk(
    answers: list[str],
) -> None:
    """Wiping is keyed off `device`, so a kept disk must leave it empty."""
    answers.extend(["1", "2", "1", "archive", "/archive", "0"])
    chosen = prompts.select_secondary_disks(
        DISKS,
        primary="/dev/nvme9n9",
        live="",
        partitions={"/dev/sdz": ["/dev/sdz1"]},
        partition_info={"/dev/sdz1": "1.8T ext4 old"},
    )
    assert len(chosen) == 1
    assert chosen[0].fs == "keep"
    assert chosen[0].partition == "/dev/sdz1"
    assert chosen[0].device == ""


def test_a_disk_is_not_offered_twice(answers: list[str]) -> None:
    """Two entries for one disk would have the second wipe the first.

    /dev/sdz is the only candidate -- the other is the install target -- so
    once it is taken the loop has nothing left to offer and ends on its own.
    The drained queue is the assertion: it was never asked again.
    """
    answers.extend(["1", "1", "1", "data", "/data"])
    chosen = prompts.select_secondary_disks(
        DISKS, primary="/dev/nvme9n9", live="", partitions={}, partition_info={}
    )
    assert [s.device for s in chosen] == ["/dev/sdz"]
    assert not answers


# ── Editors ─────────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("answer", "packages"),
    [
        ("", ("visual-studio-code-bin",)),
        ("1", ("visual-studio-code-bin",)),
        ("3", ("zed",)),
        ("1 3", ("visual-studio-code-bin", "zed")),
        ("1,3", ("visual-studio-code-bin", "zed")),
        ("3, 4", ("zed", "emacs")),
        # A repeat installs one editor, not two, and the first still wins.
        ("3 3 1", ("zed", "visual-studio-code-bin")),
    ],
)
def test_the_editor_picker_takes_lists_and_ranges(
    answers: list[str], answer: str, packages: tuple[str, ...]
) -> None:
    answers.append(answer)
    assert prompts.select_editors() == packages


@pytest.mark.parametrize("answer", ["0", "99", "banana", "-1"])
def test_an_unusable_editor_answer_falls_back(answers: list[str], answer: str) -> None:
    """A machine with no editor installed is a machine you cannot fix from."""
    answers.append(answer)
    assert prompts.select_editors() == ("visual-studio-code-bin",)


def test_all_installs_every_editor(answers: list[str]) -> None:
    answers.append("all")
    assert len(prompts.select_editors()) == len(EDITORS)


# ── The wheel ───────────────────────────────────────────────────────────────


WHEEL_NAMES = ["Logitech G923", "Fanatec CSL"]


def test_the_wheel_question_is_asked_with_nothing_plugged_in(
    answers: list[str],
) -> None:
    """At install time the wheel is usually still on the desk. Enter is none."""
    answers.append("")
    assert prompts.select_wheel(WHEEL_NAMES, detected=0) == 0
    answers.append("2")
    assert prompts.select_wheel(WHEEL_NAMES, detected=0) == 2


def test_a_detected_wheel_is_only_the_default(answers: list[str]) -> None:
    answers.append("")
    assert prompts.select_wheel(WHEEL_NAMES, detected=1) == 1
    answers.append("0")
    assert prompts.select_wheel(WHEEL_NAMES, detected=1) == 0


def test_a_wheel_out_of_range_is_asked_again(answers: list[str]) -> None:
    answers.extend(["3", "y", "1"])
    assert prompts.select_wheel(WHEEL_NAMES, detected=0) == 1


# ── Passwords ───────────────────────────────────────────────────────────────


def test_a_mismatched_password_is_asked_again(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Typed twice, never echoed, and never compared against anything else."""
    queued = ["hunter2", "hunter3", "hunter2", "hunter2", "", "", "pw", "pw"]
    monkeypatch.setattr("getpass.getpass", lambda _prompt="": queued.pop(0))
    root, user = prompts.collect_passwords("isacco")
    assert (root, user) == ("hunter2", "pw")
    assert not queued


def test_a_password_is_never_echoed(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    queued = ["hunter2", "hunter2", "pw", "pw"]
    monkeypatch.setattr("getpass.getpass", lambda _prompt="": queued.pop(0))
    prompts.collect_passwords("isacco")
    captured = capsys.readouterr()
    assert "hunter2" not in captured.out + captured.err
