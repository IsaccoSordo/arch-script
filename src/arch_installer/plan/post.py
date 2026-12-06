"""The desktop, deployed after the first reboot.

This layer is unlike the two before it, in three ways that shape the code.

It runs **as the user, on the installed machine**, not from the ISO. The
installer only delivers it.

It is **re-run by design**. Someone fixes one failed step and runs it again,
so every part of it is guarded: the guards are the feature, not an accident,
and `tests/test_post.py` plans it twice to prove it.

And it **cannot know everything up front**. Which Hyprland version landed is a
question only answerable after HyDE's own installer has run, and whether a
wheel bound is only answerable after its driver was installed and the wheel
replugged. The rule that no step may depend on an earlier step's result does
not survive that, so rather than being quietly broken it is made explicit: the
layer is a sequence of stages, `Observed` is what the runner reads between
them, and each stage stays a pure function of what it is handed.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from arch_installer.config import Config
from arch_installer.packages import AUR, EDITORS, SETS, WHEEL_DRIVERS, Editor
from arch_installer.steps import Step

from .templates import FIREFOX_ENV, PAM_KEYRING, STARSHIP, ZPROFILE, ZSHRC_BLOCK

# HyDE tracks master by default, deliberately. Arch is rolling and Hyprland
# moves on its own schedule; a frozen desktop config eventually stops matching
# the compositor underneath it. Pin it for reproducibility instead:
#   HYDE_REF=v26.7.4
DEFAULT_HYDE_REF = "master"
HYDE_URL = "https://github.com/HyDE-Project/HyDE"
YAY_URL = "https://aur.archlinux.org/yay.git"
YAY_BUILD_DIR = "/tmp/yay"  # noqa: S108 - a build tree, removed when the build is done

# Hyprland deprecated the hyprlang .conf format in 0.55 and removed it in 0.57;
# HyDE answered by moving its whole config to Lua. The failure when the two
# disagree is silent, and looks like a black screen with a cursor.
LUA_FROM = (0, 55)
HYDE_LUA_ENTRY = ".local/share/hypr/hyde.lua"
# Where the checkout keeps the zsh files HyDE's installer would deploy.
HYDE_ZSH_TEMPLATES = "Configs/.config/zsh"

# The marker that makes the .zshrc append idempotent. Someone who has run this
# twice has this line once.
ZSHRC_MARKER = "# === user-shell-config (do not edit marker) ==="

# Force-feedback driver per USB id, from the compatibility table at
# https://github.com/JacKeTUs/linux-steering-wheels. Not guessable from the
# brand: some wheels are plug-and-play, some are claimed by no in-tree module
# at all and land on hid-generic with no force feedback (the G923 PlayStation
# edition), and some work in-tree but implement a fraction of the FF API.
#
# Exact ids first, then vendor prefixes, and the order matters: VID 0483 is
# STMicro and shared, so Simagic (0522) and VRS (a355) split on product id.
WHEEL_EXACT: dict[str, str] = {
    # Logitech G923. The PlayStation edition has no in-tree support at all, and
    # this driver is also the only source of TrueForce on Linux.
    **dict.fromkeys(["046d:c266", "046d:c267", "046d:c26d", "046d:c26e"], "trueforce"),
    # Logitech classics: in-tree hid-logitech drives them, but new-lg4ff
    # implements most of the FF API rather than constant force alone.
    **dict.fromkeys(
        [
            "046d:c24f",
            "046d:c293",
            "046d:c294",
            "046d:c295",
            "046d:c298",
            "046d:c299",
            "046d:c29a",
            "046d:c29b",
            "046d:c29c",
            "046d:ca03",
        ],
        "new-lg4ff",
    ),
    # G920 and G Pro: hid-logitech-hidpp, already in-tree.
    **dict.fromkeys(["046d:c262", "046d:c272"], "in-tree"),
    # Thrustmaster TMX needs an out-of-tree module nobody has packaged.
    "044f:b67f": "tminit",
    # Thrustmaster T248 / T300RS / TX / TS-XV.
    **dict.fromkeys(
        ["044f:b696", "044f:b66d", "044f:b66e", "044f:b66f", "044f:b669"], "tmff2"
    ),
    # Simagic speaks a PID variant with no PID descriptor.
    "0483:0522": "simagic",
    "0483:a355": "pidff",
}

WHEEL_BY_VENDOR: dict[str, str] = {
    # Older Thrustmaster wheels are handled by in-tree hid-tmff.
    "044f": "in-tree",
    "0eb7": "fanatecff",
    "3670": "simagic",
    # Everything PID-compliant: Moza, Cammus, Asetek, PXN, Lite Star, FFBeast,
    # OpenFFBoard, Simucube, SimXperience.
    **dict.fromkeys(
        ["346e", "3416", "2433", "11ff", "36e6", "045b", "1209", "16d0", "1fc9"],
        "pidff",
    ),
}

USB_ID = re.compile(r"^[0-9a-f]{4}:[0-9a-f]{4}$")


@dataclass(frozen=True)
class Wheel:
    """One line of the wheel menu: a family that shares a driver."""

    name: str
    # A driver token, as the tables above give it.
    driver: str
    # Set where the token alone is ambiguous: "in-tree" is both the Logitech
    # G920 and the older Thrustmasters. Also how Oversteer, which configures
    # Logitech wheels only, knows whether to come along.
    vendor: str = ""


# What the wheel question offers. Asked whether or not anything is plugged in:
# at install time the wheel usually is not, and the driver does not need it to
# be. A wheel that is plugged in only picks the default.
WHEELS: tuple[Wheel, ...] = (
    Wheel("Logitech G923 (PlayStation and Xbox)", "trueforce", "046d"),
    Wheel("Logitech G29, G27, G25, DFGT, MOMO, Driving Force", "new-lg4ff", "046d"),
    Wheel("Logitech G920, G Pro", "in-tree", "046d"),
    Wheel("Thrustmaster T248, T300RS, TX, TS-XV", "tmff2", "044f"),
    Wheel("Thrustmaster TMX", "tminit", "044f"),
    Wheel("Thrustmaster, older models", "in-tree", "044f"),
    Wheel("Fanatec CSL, DD, ClubSport, Podium", "fanatecff"),
    Wheel("Simagic Alpha, EVO", "simagic"),
    Wheel("Moza, Cammus, Asetek, PXN, Simucube, VRS, FFBeast, OpenFFBoard", "pidff"),
)

# hid-universal-pidff landed in-tree in 6.15; below that the DKMS build is
# what a PID-compliant wheel needs.
PIDFF_IN_TREE_FROM = (6, 15)


@dataclass(frozen=True)
class PostAnswers:
    """What the user chose, before anything runs."""

    # Packages, in menu order, of the editors to install. The first is the one
    # EDITOR ends up pointing at.
    editors: tuple[str, ...] = (EDITORS[0].package,)
    hyde_ref: str = DEFAULT_HYDE_REF
    # The wheel to set up, from WHEELS. None is no wheel, and the default.
    wheel: Wheel | None = None


@dataclass(frozen=True)
class Observed:
    """What only the machine can answer, and only once something has run.

    Naming each question, and the stage boundary it sits on, is what keeps
    every stage a pure function instead of the whole layer being one.
    """

    # Before anything: is yay already built, is HyDE already cloned, does the
    # .zshrc already carry the marker from a previous run.
    has_yay: bool = False
    has_hyde_checkout: bool = False
    zshrc_configured: bool = False
    # PAM files that exist and do not yet reference pam_gnome_keyring.
    pam_files: tuple[str, ...] = ()
    # After HyDE's installer: which Hyprland landed, and whether HyDE's Lua
    # entry point came with it.
    hyprland_version: str = ""
    has_hyde_lua: bool = False
    # Before the questions: what is plugged in, and what kernel is running.
    wheel_id: str = ""
    kernel: str = ""


def wheel_driver_for(usb_id: str) -> str | None:
    """The force-feedback driver token for a "vid:pid", or None if unknown.

    Unknown means "not a wheel this installer recognises", which includes every
    mouse and keyboard `lsusb` also lists -- a Logitech mouse (046d:c084)
    shares a vendor with the wheels and must not match.
    """
    lowered = usb_id.lower()
    if not USB_ID.match(lowered):
        return None
    if lowered in WHEEL_EXACT:
        return WHEEL_EXACT[lowered]
    return WHEEL_BY_VENDOR.get(lowered.split(":")[0])


def wheel_for(usb_id: str) -> Wheel | None:
    """The menu entry a plugged-in "vid:pid" belongs to, or None."""
    driver = wheel_driver_for(usb_id)
    if driver is None:
        return None
    vendor = usb_id.lower().split(":")[0]
    return next(
        (w for w in WHEELS if w.driver == driver and w.vendor in ("", vendor)), None
    )


def kernel_at_least(version: str, major: int, minor: int) -> bool:
    """Whether a `uname -r` string is at least major.minor."""
    head = version.split("-")[0].split(".")
    if len(head) < 2 or not all(part.isdigit() for part in head[:2]):
        return False
    return (int(head[0]), int(head[1])) >= (major, minor)


def wants_lua_config(hyprland_version: str) -> bool:
    """Whether this Hyprland reads Lua rather than hyprlang .conf."""
    head = hyprland_version.split("-")[0].split(".")
    if len(head) < 2 or not all(part.isdigit() for part in head[:2]):
        return False
    return (int(head[0]), int(head[1])) >= LUA_FROM


def editor_for(package: str) -> Editor:
    return next(editor for editor in EDITORS if editor.package == package)


def home_of(username: str) -> str:
    """Where this user's files live.

    Spelled out rather than left as `~`: steps are spawned without a shell, so
    a tilde in an argv reaches the command as a literal `~` and creates a
    directory of that name in the working directory.
    """
    return f"/home/{username}"


def hyde_checkout(config: Config) -> str:
    """Where HyDE is cloned. Two stages read it, and they must agree."""
    return f"{home_of(config.username)}/HyDE"


def _write(path: str, content: str, why: str, *, append: bool = False) -> list[Step]:
    """Write, or append to, a file, creating the directory it goes in.

    The `mkdir` is not defensive tidiness. `tee` does not create directories,
    and on a machine that has just been installed most of these do not exist
    yet: `~/.config/environment.d` is the one that stopped this layer dead on
    every fresh install, at the first thing the user is told to run. It read
    as a Firefox problem and was a missing directory.
    """
    directory = path.rsplit("/", 1)[0]
    flag = ["-a"] if append else []
    return [
        Step(argv=["mkdir", "-p", directory], why=f"Create {directory}"),
        Step(argv=["tee", *flag, path], why=why, stdin=content),
    ]


# ── Stage 1: tools, before HyDE ─────────────────────────────────────────────


def plan_tools(config: Config, answers: PostAnswers, observed: Observed) -> list[Step]:
    """The AUR helper, the toolchain, the editors, the shell tools, the apps.

    Everything here is `--needed` or guarded, because this stage is what a
    second run repeats in full.
    """
    home = home_of(config.username)
    steps: list[Step] = []

    # yay builds from source and takes minutes; skipped when it is already
    # there, which on a second run it is.
    if not observed.has_yay:
        steps += [
            Step(
                argv=["git", "clone", YAY_URL, YAY_BUILD_DIR],
                why="Clone yay, the AUR helper HyDE needs",
            ),
            Step(
                argv=["makepkg", "-si", "--noconfirm"],
                why="Build and install yay",
                cwd=YAY_BUILD_DIR,
            ),
            Step(
                argv=["rm", "-rf", YAY_BUILD_DIR],
                why="Remove the yay build tree",
                destructive=True,
            ),
        ]

    steps += [
        Step(
            argv=["sudo", "pacman", "-S", "--noconfirm", "--needed", *SETS["dev"]],
            why="Install the developer toolchain",
        ),
        Step(
            argv=["sudo", "systemctl", "enable", "--now", "docker"],
            why="Start Docker now and at every boot",
        ),
        Step(
            argv=["sudo", "usermod", "-aG", "docker", config.username],
            why=f"Let {config.username} talk to the Docker daemon without sudo",
        ),
        # The file helper, not the keyring: gnome-keyring is installed below
        # for libsecret clients, but git stays on ~/.git-credentials (mode
        # 600). Simpler, and no PAM prompter in the way of an HTTPS clone.
        Step(
            argv=["git", "config", "--global", "credential.helper", "store"],
            why="Remember git credentials in ~/.git-credentials",
        ),
    ]

    for package in answers.editors:
        editor = editor_for(package)
        steps.append(
            Step(
                argv=["yay", "-S", "--noconfirm", "--needed", package],
                why=f"Install {editor.name.split('(')[0].strip()}",
            )
        )

    steps += [
        Step(
            argv=["sudo", "pacman", "-S", "--noconfirm", "--needed", *SETS["cli"]],
            why="Install the shell and CLI tools",
        ),
        *_write(
            f"{home}/.config/starship.toml",
            STARSHIP,
            "Write the Starship prompt config",
        ),
        Step(
            argv=["sudo", "pacman", "-S", "--noconfirm", "--needed", *SETS["apps"]],
            why="Install the apps HyDE does not bring: browser, files, media",
        ),
    ]

    # Only the PAM files that exist and do not already have the hooks. Adding
    # them twice is how a login stops working.
    for pam_file in observed.pam_files:
        steps.append(
            Step(
                argv=["sudo", "tee", "-a", pam_file],
                why=f"Unlock the login keyring at login, through {pam_file}",
                stdin=PAM_KEYRING,
            )
        )

    steps += _write(
        f"{home}/.config/environment.d/firefox.conf",
        FIREFOX_ENV,
        "Run Firefox natively on Wayland",
    )
    return steps


# ── Stage 2: the HyDE checkout, without running it ──────────────────────────


def plan_hyde_checkout(
    config: Config, answers: PostAnswers, observed: Observed
) -> list[Step]:
    """Put the checkout on the wanted ref. Its installer runs last, on its own.

    Fetched this early because the shell stage seeds HyDE's zsh files from it.
    """
    checkout = hyde_checkout(config)
    steps: list[Step] = []
    if not observed.has_hyde_checkout:
        # Not --depth 1: a shallow branch clone cannot check out an arbitrary
        # ref afterwards, and HYDE_REF may well be a tag.
        steps.append(Step(argv=["git", "clone", HYDE_URL, checkout], why="Clone HyDE"))

    steps += [
        # Converge an existing checkout rather than redeploying whatever tree
        # was cloned months ago, which is what a second run used to do.
        Step(
            argv=["git", "-C", checkout, "fetch", "--tags", "--prune", "origin"],
            why="Fetch HyDE's refs",
        ),
        Step(
            argv=["git", "-C", checkout, "checkout", "--force", answers.hyde_ref],
            why=f"Move the checkout onto {answers.hyde_ref}",
            destructive=True,
        ),
        Step(
            argv=[
                "git",
                "-C",
                checkout,
                "pull",
                "--ff-only",
                "origin",
                answers.hyde_ref,
            ],
            why=f"Fast-forward {answers.hyde_ref}; a no-op on a tag or a SHA",
        ),
    ]
    return steps


# ── Stage 3: shell config, on HyDE's zsh files before HyDE runs ─────────────


def plan_shell(config: Config, answers: PostAnswers, observed: Observed) -> list[Step]:
    """Wire zinit, the aliases and Starship into HyDE's zsh config.

    HyDE sets ZDOTDIR=~/.config/zsh, so zsh sources ~/.config/zsh/.zshrc and
    ignores ~/.zshrc entirely. Both files this touches are HyDE's, and both
    edits are guarded: the seds are no-ops if HyDE renames its override lines,
    and the append happens once.
    """
    home = home_of(config.username)
    zsh_dir = f"{home}/.config/zsh"
    user_zsh = f"{zsh_dir}/user.zsh"
    hyde_zshrc = f"{zsh_dir}/.zshrc"
    templates = f"{hyde_checkout(config)}/{HYDE_ZSH_TEMPLATES}"
    steps = [
        Step(argv=["mkdir", "-p", zsh_dir], why=f"Create {zsh_dir}"),
        # This runs before HyDE's installer, so on a fresh machine neither file
        # exists yet. HyDE's restore list marks both P: copied only when
        # missing. So the copies seeded here from the same checkout, with the
        # edits below, are the ones HyDE keeps. --update=none leaves a file
        # from an earlier run alone, and still exits 0.
        Step(
            argv=[
                "cp",
                "--update=none",
                f"{templates}/.zshrc",
                f"{templates}/user.zsh",
                f"{zsh_dir}/",
            ],
            why="Seed HyDE's .zshrc and user.zsh from the checkout, if missing",
        ),
        # Uncomment the two overrides HyDE ships pre-commented, so its oh-my-zsh
        # plugins and built-in prompt step out of the way for zinit and
        # Starship.
        Step(
            argv=[
                "sed",
                "-i",
                "-e",
                "s/^# HYDE_ZSH_NO_PLUGINS=1/HYDE_ZSH_NO_PLUGINS=1/",
                "-e",
                "s/^# unset HYDE_ZSH_PROMPT/unset HYDE_ZSH_PROMPT/",
                user_zsh,
            ],
            why="Turn off HyDE's own plugins and prompt, in favour of zinit",
        ),
    ]

    if not observed.zshrc_configured:
        steps += _write(
            hyde_zshrc,
            ZSHRC_BLOCK,
            "Append zinit, the aliases and the prompt setup to HyDE's .zshrc",
            append=True,
        )

    primary = editor_for(answers.editors[0]).command
    steps += [
        # Deleted and rewritten rather than appended, so the export cannot
        # accumulate across runs and so it follows a changed editor choice.
        Step(
            argv=["sed", "-i", "/^export EDITOR=/d", hyde_zshrc],
            why="Drop any EDITOR line from a previous run",
        ),
        *_write(
            hyde_zshrc,
            f"export EDITOR={primary}\n",
            f"Set EDITOR to {primary}",
            append=True,
        ),
    ]
    return steps


def config_format_warning(answers: PostAnswers, observed: Observed) -> str:
    """The mismatch between the Hyprland installed and the config HyDE deployed.

    Empty when they agree. This is not a step: nothing is run, and the point of
    it is a sentence repeated at the end of the run, where someone about to
    reboot will actually read it. Getting this wrong is a black screen with a
    cursor on the next boot.
    """
    if not observed.hyprland_version:
        return ""
    if not wants_lua_config(observed.hyprland_version):
        return ""
    if observed.has_hyde_lua:
        return ""
    return (
        f"Hyprland {observed.hyprland_version} needs the Lua config; "
        f"HyDE ({answers.hyde_ref}) deployed no hyde.lua"
    )


# ── Stage 4: the wheel, and stage 5: auto-launch ────────────────────────────


def wheel_driver_to_install(wheel: Wheel | None, kernel: str) -> str | None:
    """The driver token for the chosen wheel, or None if none is needed.

    None covers three cases that all mean "install nothing": no wheel, a wheel
    the kernel already drives, and a PID-compliant wheel on 6.15 or later,
    where hid-universal-pidff is in-tree.
    """
    if wheel is None or wheel.driver == "in-tree":
        return None
    driver = wheel.driver
    if driver == "pidff" and kernel_at_least(kernel, *PIDFF_IN_TREE_FROM):
        return None
    return driver


def plan_wheel(answers: PostAnswers, observed: Observed) -> list[Step]:
    """Install force feedback for the wheel the user picked, if any.

    Whether one is plugged in does not matter here: a DKMS module builds
    without the device, and claims it the next time it is connected.
    """
    if answers.wheel is None:
        return []

    steps: list[Step] = []
    driver = wheel_driver_to_install(answers.wheel, observed.kernel)
    if driver == "tminit":
        # Nobody has packaged this one. The plan says so and installs nothing,
        # rather than pretending.
        pass
    elif driver is not None:
        steps.append(
            Step(
                argv=["yay", "-S", "--noconfirm", "--needed", WHEEL_DRIVERS[driver]],
                why=f"Install the {driver} force-feedback driver",
            )
        )

    steps.append(
        Step(
            argv=[
                "sudo",
                "pacman",
                "-S",
                "--noconfirm",
                "--needed",
                *SETS["wheel_tools"],
            ],
            why="Install the axis and force-feedback test tools",
        )
    )
    # Oversteer configures Logitech wheels specifically.
    if answers.wheel.vendor == "046d":
        steps.append(
            Step(
                argv=["yay", "-S", "--noconfirm", "--needed", *AUR["oversteer"]],
                why="Install Oversteer, which configures Logitech wheels",
            )
        )
    return steps


def plan_autolaunch(config: Config) -> list[Step]:
    """Start Hyprland on TTY1, and only there.

    In ZDOTDIR, not ~/.zprofile: HyDE's ~/.zshenv sets ZDOTDIR=~/.config/zsh,
    and from then on a login zsh reads its .zprofile there and never looks at
    ~/.zprofile. That also keeps the file inert until HyDE's zsh setup has
    landed, so a failed HyDE install does not leave TTY1 exec'ing a Hyprland
    that is not there, which drops straight back to the login prompt.
    """
    return _write(
        f"{home_of(config.username)}/.config/zsh/.zprofile",
        ZPROFILE,
        "Start Hyprland automatically on a TTY1 login, through uwsm",
    )


# ── Stage 6: HyDE's own installer, last ─────────────────────────────────────


def plan_hyde(config: Config, backup: str) -> list[Step]:
    """Back up ~/.config, then run HyDE's installer.

    Last, because it ends by offering to reboot, and a yes there kills this
    run on the spot. Everything above used to come after it and never ran.

    `backup` is the timestamped destination. It is passed in rather than
    computed because a plan may not read the clock -- the same reason it may
    not read a disk.
    """
    home = home_of(config.username)
    return [
        Step(
            argv=["cp", "-r", f"{home}/.config", backup],
            why=f"Back up {home}/.config to {backup}; HyDE overwrites it wholesale",
        ),
        # Run from its own directory: HyDE's installer resolves its assets
        # relative to where it was started.
        Step(
            argv=["./install.sh"],
            why="Run HyDE's own installer, which asks its own questions",
            cwd=f"{hyde_checkout(config)}/Scripts",
        ),
    ]


def plan_post(
    config: Config,
    answers: PostAnswers,
    observed: Observed,
    backup: str,
) -> list[Step]:
    """Every stage in order, for a run where nothing needs re-observing.

    The real runner interleaves reads between the stages -- whether the wheel
    took its driver, and which Hyprland HyDE's installer landed. This is the
    whole-layer view, and what `--dry-run` prints.
    """
    return [
        *plan_tools(config, answers, observed),
        *plan_wheel(answers, observed),
        *plan_hyde_checkout(config, answers, observed),
        *plan_shell(config, answers, observed),
        *plan_autolaunch(config),
        *plan_hyde(config, backup),
    ]
