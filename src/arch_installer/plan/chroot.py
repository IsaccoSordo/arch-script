"""Configuring the installed system, from inside it.

Every line of it is an ordinary `Step` that happens to start with
`arch-chroot /mnt`, so the plan shows all of them and `--dry-run` prints them.
The alternative -- writing a script into the target and running that -- costs a
plan nobody can read before it runs.

Passwords reach `chpasswd` through `Step.stdin`, so no secret is ever written
to the target's filesystem, even briefly, and none appears in argv.
"""

from __future__ import annotations

from arch_installer.config import Config
from arch_installer.packages import SETS
from arch_installer.steps import Step

# Groups the created user needs to be a normal desktop user: wheel for sudo,
# the rest for hardware access without a seat manager in the way.
USER_GROUPS = "wheel,audio,video,input,storage,optical"

# Wayland needs DRM kernel mode-setting from the NVIDIA modules, which means
# they have to be in the initramfs rather than loaded later.
NVIDIA_MODULES = "nvidia nvidia_modeset nvidia_uvm nvidia_drm"
NVIDIA_CMDLINE = "nvidia_drm.modeset=1 nvidia_drm.fbdev=1"


def _chroot(argv: list[str], why: str, **kwargs: object) -> Step:
    """One command, run inside the system being installed."""
    return Step(argv=["arch-chroot", "/mnt", *argv], why=why, **kwargs)  # type: ignore[arg-type]


def _write(path: str, content: str, why: str) -> Step:
    """Write a file inside the installed system.

    `tee` rather than a shell redirection, so this stays one argv like every
    other step. The content travels on stdin and is named in `why`, which is
    the line a reviewer actually reads.
    """
    return _chroot(["tee", path], why, stdin=content)


def plan_fstab(config: Config) -> list[Step]:
    """Generate /etc/fstab, and make the secondary disks optional at boot.

    `nofail` is the difference between a missing data disk being an
    inconvenience and being an emergency shell at boot.
    """
    steps = [
        Step(
            argv=["genfstab", "-U", "/mnt"],
            why="Record the mounted filesystems in /etc/fstab, by UUID",
            stdout_append="/mnt/etc/fstab",
        )
    ]
    for secondary in config.secondary:
        # Guarded so a second run cannot append `nofail` twice, and anchored on
        # the mount point column so only the intended line is touched.
        mount = secondary.mount.replace("/", r"\/")
        script = (
            f"/^[^#]\\S*\\s\\+{mount}\\s/ {{ /nofail/! s/^\\(\\S\\+\\s\\+\\S\\+\\s\\+"
            f"\\S\\+\\s\\+\\)\\(\\S\\+\\)/\\1\\2,nofail/ }}"
        )
        steps.append(
            Step(
                argv=["sed", "-i", script, "/mnt/etc/fstab"],
                why=(
                    f"Mark {secondary.mount} `nofail`, so a missing disk cannot "
                    "stop the machine booting"
                ),
            )
        )
    return steps


def plan_chroot(config: Config, root_password: str, user_password: str) -> list[Step]:
    """Everything that happens inside the installed system, in order."""
    return [
        *_plan_locale(config),
        *_plan_pacman(),
        *_plan_drivers(config),
        *_plan_bootloader(config),
        *_plan_users(config, root_password, user_password),
    ]


def _plan_locale(config: Config) -> list[Step]:
    """Clock, locale, console keymap, hostname."""
    return [
        _chroot(
            ["ln", "-sf", f"/usr/share/zoneinfo/{config.timezone}", "/etc/localtime"],
            f"Set the timezone to {config.timezone}",
        ),
        _chroot(
            ["hwclock", "--systohc"],
            "Write the system clock to the hardware clock, in UTC",
        ),
        _chroot(
            ["sed", "-i", f"s/#{config.locale}/{config.locale}/", "/etc/locale.gen"],
            f"Enable {config.locale} in /etc/locale.gen",
        ),
        _chroot(["locale-gen"], "Build the enabled locales"),
        _write(
            "/etc/locale.conf",
            f"LANG={config.locale}\n",
            f"Write LANG={config.locale} to /etc/locale.conf",
        ),
        _write(
            "/etc/vconsole.conf",
            f"KEYMAP={config.keymap}\n",
            f"Write KEYMAP={config.keymap} to /etc/vconsole.conf, for the console",
        ),
        _write(
            "/etc/hostname",
            f"{config.hostname}\n",
            f"Name the machine {config.hostname}",
        ),
        _chroot(
            ["tee", "-a", "/etc/hosts"],
            f"Add localhost, ::1 and {config.hostname}.localdomain to /etc/hosts",
            stdin=(
                "127.0.0.1   localhost\n"
                "::1         localhost\n"
                f"127.0.1.1   {config.hostname}.localdomain  {config.hostname}\n"
            ),
        ),
    ]


def _plan_pacman() -> list[Step]:
    """Turn on parallel downloads, colour, and the multilib repository.

    multilib is not a preference: `lib32-nvidia-utils` and the other 32-bit
    driver halves live there, and Steam will not run without them.
    """
    edits = [
        ("s/^#ParallelDownloads/ParallelDownloads/", "Download packages in parallel"),
        ("s/^#Color/Color/", "Colour pacman's output"),
        (
            r"/\[multilib\]/{n;s/^#Include/Include/}",
            "Uncomment multilib's Include line",
        ),
        (r"s/^#\[multilib\]/\[multilib\]/", "Enable the multilib repository"),
    ]
    return [
        _chroot(["sed", "-i", script, "/etc/pacman.conf"], why) for script, why in edits
    ]


def _plan_drivers(config: Config) -> list[Step]:
    """Install a driver set per GPU vendor present, or mesa if none is."""
    steps = [
        _chroot(
            ["pacman", "-Sy", "--noconfirm"],
            "Refresh the package databases inside the new system",
        )
    ]

    if "nvidia" in config.gpus:
        steps += [
            _chroot(
                ["pacman", "-S", "--noconfirm", "--needed", *SETS["nvidia"]],
                "Install the NVIDIA drivers",
            ),
            _chroot(
                [
                    "sed",
                    "-i",
                    f"s/^MODULES=()/MODULES=({NVIDIA_MODULES})/",
                    "/etc/mkinitcpio.conf",
                ],
                "Put the NVIDIA modules in the initramfs, for Wayland's sake",
            ),
            # The kms hook loads the in-tree driver early, which then owns the
            # display before nvidia_drm can.
            _chroot(
                ["sed", "-i", "s/ kms//", "/etc/mkinitcpio.conf"],
                "Drop the kms hook, which conflicts with nvidia_drm",
            ),
        ]
    if "amd" in config.gpus:
        steps.append(
            _chroot(
                ["pacman", "-S", "--noconfirm", "--needed", *SETS["amd"]],
                "Install the AMD drivers",
            )
        )
    if "intel" in config.gpus:
        steps.append(
            _chroot(
                ["pacman", "-S", "--noconfirm", "--needed", *SETS["intel"]],
                "Install the Intel drivers",
            )
        )
    if not config.gpus:
        steps.append(
            _chroot(
                ["pacman", "-S", "--noconfirm", "--needed", *SETS["fallback"]],
                "Install mesa, which covers a virtual machine or an unknown GPU",
            )
        )

    steps += [
        _chroot(["pacman", "-Scc", "--noconfirm"], "Clear the package cache"),
        _chroot(["mkinitcpio", "-P"], "Rebuild every initramfs with the new modules"),
    ]
    return steps


def _plan_bootloader(config: Config) -> list[Step]:
    """Install GRUB where the firmware will look for it."""
    if config.efi:
        steps = [
            _chroot(
                ["pacman", "-S", "--noconfirm", *SETS["grub_efi"]],
                "Install GRUB and efibootmgr",
            ),
            _chroot(
                [
                    "grub-install",
                    "--target=x86_64-efi",
                    "--efi-directory=/boot/efi",
                    "--bootloader-id=GRUB",
                ],
                "Install GRUB into the EFI system partition",
            ),
            # Some firmware never keeps the NVRAM entry the step above writes
            # (an MSI X570 board came up with no boot device at all), and then
            # nothing points at EFI/GRUB. EFI/BOOT/BOOTX64.EFI is the path every
            # UEFI firmware reads without an entry. --removable leaves NVRAM
            # alone, so it runs second and the named entry stays first in line.
            _chroot(
                [
                    "grub-install",
                    "--target=x86_64-efi",
                    "--efi-directory=/boot/efi",
                    "--removable",
                ],
                "Install GRUB at the fallback path EFI/BOOT/BOOTX64.EFI",
            ),
        ]
    else:
        steps = [
            _chroot(
                ["pacman", "-S", "--noconfirm", *SETS["grub_bios"]],
                "Install GRUB",
            ),
            _chroot(
                ["grub-install", config.disk],
                f"Install GRUB into the boot sector of {config.disk}",
                destructive=True,
            ),
        ]

    if "nvidia" in config.gpus:
        steps.append(
            _chroot(
                [
                    "sed",
                    "-i",
                    f's/GRUB_CMDLINE_LINUX_DEFAULT="quiet"/'
                    f'GRUB_CMDLINE_LINUX_DEFAULT="quiet {NVIDIA_CMDLINE}"/',
                    "/etc/default/grub",
                ],
                "Add the NVIDIA kernel parameters to the boot command line",
            )
        )

    steps.append(
        _chroot(
            ["grub-mkconfig", "-o", "/boot/grub/grub.cfg"],
            "Generate GRUB's configuration",
        )
    )
    return steps


def _plan_users(config: Config, root_password: str, user_password: str) -> list[Step]:
    """Set the root password, create the user, and let wheel use sudo.

    An empty password plans no `chpasswd` at all, rather than one fed an empty
    line. Given one, `chpasswd` answers "No password has been supplied" and
    exits 1, which stops the plan two steps from the end -- on a disk that has
    already been wiped, installed onto and given a bootloader. That is the
    unattended path every time: a config file carries no passwords and never
    will, so it has none to hand over. The account is left locked, the way
    `pacstrap` left root, and `install()` says so on the way out.
    """
    steps: list[Step] = []
    if root_password:
        steps.append(
            Step(
                argv=["arch-chroot", "/mnt", "chpasswd"],
                why="Set the root password",
                stdin=f"root:{root_password}\n",
            )
        )
    steps.append(
        _chroot(
            [
                "useradd",
                "-m",
                "-G",
                USER_GROUPS,
                "-s",
                "/bin/zsh",
                config.username,
            ],
            f"Create {config.username}, with a home directory and zsh",
        )
    )
    if user_password:
        steps.append(
            Step(
                argv=["arch-chroot", "/mnt", "chpasswd"],
                why=f"Set the password for {config.username}",
                stdin=f"{config.username}:{user_password}\n",
            )
        )
    steps += [
        _chroot(
            [
                "sed",
                "-i",
                r"s/^# %wheel ALL=(ALL:ALL) ALL/%wheel ALL=(ALL:ALL) ALL/",
                "/etc/sudoers",
            ],
            "Let members of wheel use sudo",
        ),
        _chroot(
            ["systemctl", "enable", "NetworkManager"],
            "Start NetworkManager at boot, so the machine has a network",
        ),
    ]
    return steps
