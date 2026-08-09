#!/usr/bin/env bash
# =============================================================================
#  Arch Linux Install Script
#  Author: Isacco Sordo <https://github.com/IsaccoSordo>
#
#  ─────────────────────────────────────────────────────────────────────────────
#  DISCLAIMER. READ BEFORE RUNNING
#  ─────────────────────────────────────────────────────────────────────────────
#  This script is provided "AS IS", without warranty of any kind, express or
#  implied, including but not limited to the warranties of merchantability,
#  fitness for a particular purpose, and noninfringement. It performs
#  DESTRUCTIVE operations including (but not limited to) partitioning and
#  formatting disks, installing system packages, and modifying bootloader
#  and system configuration.
#
#  By proceeding, you acknowledge that:
#    • You are solely responsible for any outcome of running this script,
#      including data loss, hardware issues, or system instability.
#    • You have reviewed the source code and understand what it does.
#    • The author and contributors are NOT liable for any direct, indirect,
#      incidental, special, consequential, or punitive damages arising from
#      the use or inability to use this script.
#
#  The script is open source and visible to you. Use at your own risk.
# =============================================================================

set -euo pipefail

RED='\033[0;31m'; GREEN='\033[0;32m'; YELLOW='\033[1;33m'
CYAN='\033[0;36m'; BOLD='\033[1m'; RESET='\033[0m'

info()    { echo -e "${CYAN}[•]${RESET} $*"; }
success() { echo -e "${GREEN}[✓]${RESET} $*"; }
warn()    { echo -e "${YELLOW}[!]${RESET} $*"; }
die()     { echo -e "${RED}[✗]${RESET} $*" >&2; exit 1; }
header()  { echo -e "\n${BOLD}${CYAN}══ $* ══${RESET}\n"; }

# ─── Disclaimer & consent gate ───────────────────────────────────────────────
require_consent() {
  echo -e "${BOLD}${YELLOW}"
  cat <<'EOF'
═══════════════════════════════════════════════════════════════════════════════
                              ⚠  DISCLAIMER  ⚠
═══════════════════════════════════════════════════════════════════════════════

This script is provided "AS IS", WITHOUT WARRANTY OF ANY KIND, express or
implied. It performs DESTRUCTIVE operations including partitioning and
formatting disks, installing system packages, and modifying bootloader and
system configuration.

By continuing you acknowledge that:
  • You are SOLELY RESPONSIBLE for any outcome, data loss, hardware issues,
    system instability or anything else.
  • You have reviewed the source code and understand what it does.
  • The author and contributors are NOT LIABLE for any damages of any kind
    arising from the use or inability to use this script.

The source is open and visible to you. Use at your own risk.

═══════════════════════════════════════════════════════════════════════════════
EOF
  echo -e "${RESET}"
  echo -ne "${BOLD}Type ${GREEN}yes${RESET}${BOLD} to accept and continue, anything else to abort: ${RESET}"
  local reply
  read -r reply
  if [[ "$reply" != "yes" ]]; then
    die "Consent not given, aborting."
  fi
  success "Consent recorded. Proceeding."
}

require_consent

# ─── Defaults (overridden by interactive prompts) ─────────────────────────────
HOSTNAME="archbox"
USERNAME="user"
TIMEZONE="Europe/Zurich"
LOCALE="en_US.UTF-8"
KEYMAP="us"
SWAP_SIZE="8G"           # set to 0 to skip swap
ROOT_LABEL="arch"        # filesystem label for the root partition

# DISK is auto-detected below. Override here to skip the picker:
# DISK="/dev/nvme0n1"

# Secondary disks (set interactively via select_secondary_disks).
# Parallel arrays, one entry per extra disk to be auto-mounted at boot.
SECONDARY_DISKS=()       # whole-disk path (only meaningful in 'format' mode)
SECONDARY_PARTS=()       # partition path (set in 'keep' mode; computed in 'format' mode)
SECONDARY_LABELS=()      # filesystem label / "name"
SECONDARY_MOUNTS=()      # post-install mount point, e.g. /data
SECONDARY_FORMATS=()     # "ext4" | "btrfs" | "keep" (keep = mount existing partition)

EFI_MODE=false
[[ -d /sys/firmware/efi ]] && EFI_MODE=true

# ─── Disk auto-detection ──────────────────────────────────────────────────────
# Returns the partition suffix for a given disk:
#   /dev/nvme0n1  →  "p"   (partitions: nvme0n1p1, nvme0n1p2 …)
#   /dev/sda      →  ""    (partitions: sda1, sda2 …)
part_suffix() {
  [[ "$1" == *nvme* ]] && echo "p" || echo ""
}

# Swap size in MiB from the human-readable SWAP_SIZE. "0" yields 0, which is
# what suppresses the swap partition entirely rather than creating a
# zero-length one. A bare number is read as GiB, matching the "8G" default.
# Returns non-zero on anything it cannot parse, so a typo fails before the
# disk is touched instead of producing a nonsense partition table.
swap_mib() {
  local v="${1:-0}"
  case "$v" in
    ""|0|0G)   echo 0 ;;
    *[!0-9G]*) return 1 ;;
    *G*G*)     return 1 ;;
    *G)        echo $(( ${v%G} * 1024 )) ;;
    *)         echo $(( v * 1024 )) ;;
  esac
}

select_disk() {
  header "Disk Selection"

  # Use a pipe-delimited awk pass so model names with spaces don't break parsing.
  # We detect the live boot device and exclude it automatically.
  local live_dev=""
  local live_src
  live_src=$(findmnt -n -o SOURCE /run/archiso/bootmnt 2>/dev/null || true)
  if [[ -n "$live_src" ]]; then
    live_dev="/dev/$(lsblk -no PKNAME "$live_src" 2>/dev/null || true)"
  fi

  local names=() sizes=() models=() transports=()
  while IFS='|' read -r name size model tran type; do
    [[ "$type" != "disk" ]]      && continue
    [[ "$name" == loop* ]]       && continue
    [[ -n "$live_dev" && "$name" == "$live_dev" ]] && continue
    names+=("$name")
    sizes+=("$size")
    models+=("${model:-Unknown}")
    transports+=("${tran:-unknown}")
  done < <(lsblk -dpno NAME,SIZE,MODEL,TRAN,TYPE 2>/dev/null \
           | awk 'BEGIN{OFS="|"}{
               name=$1; size=$2; type=$NF; tran=$(NF-1);
               model="";
               for(i=3;i<=NF-2;i++) model=model (i>3?" ":"") $i;
               print name,size,model,tran,type
             }')

  # Fallback: nothing excluded, warn user not to pick USB
  if [[ ${#names[@]} -eq 0 ]]; then
    warn "Auto-exclude failed, showing all disks. Do NOT select your USB drive."
    while IFS='|' read -r name size model tran type; do
      [[ "$type" != "disk" ]] && continue
      [[ "$name" == *loop* ]] && continue
      names+=("$name")
      sizes+=("$size")
      models+=("${model:-Unknown}")
      transports+=("${tran:-unknown}")
    done < <(lsblk -dpno NAME,SIZE,MODEL,TRAN,TYPE 2>/dev/null \
             | awk 'BEGIN{OFS="|"}{
                 name=$1; size=$2; type=$NF; tran=$(NF-1);
                 model="";
                 for(i=3;i<=NF-2;i++) model=model (i>3?" ":"") $i;
                 print name,size,model,tran,type
               }')
  fi

  [[ ${#names[@]} -eq 0 ]] && die "No installable disks found"

  echo -e "  Available disks:\n"
  local i
  for i in "${!names[@]}"; do
    local label tran="${transports[$i]}" dev="${names[$i]}"
    if [[ "$dev" == *nvme* || "$tran" == "nvme" ]]; then
      label="${GREEN}NVMe${RESET}"
    elif [[ "$tran" == "sata" || "$tran" == "ata" ]]; then
      label="${YELLOW}SATA${RESET}"
    elif [[ "$tran" == "usb" ]]; then
      label="${RED}USB ${RESET}"
    else
      label="${CYAN}DISK${RESET}"
    fi
    printf "  ${CYAN}[%d]${RESET} %-15s %8s  ${label}  %s\n" \
      "$((i+1))" "$dev" "${sizes[$i]}" "${models[$i]}"
  done

  echo ""
  read -rp "  Select disk number [1-${#names[@]}]: " choice

  [[ "$choice" =~ ^[0-9]+$ ]] && (( choice >= 1 && choice <= ${#names[@]} )) \
    || die "Invalid selection: $choice"

  local idx=$(( choice - 1 ))
  # names[] already contains full /dev/ path from lsblk -p; use as-is
  DISK="${names[$idx]}"

  echo ""
  success "Selected: $DISK  (${sizes[$idx]}  ${models[$idx]})"
  if [[ "$DISK" == *nvme* || "${transports[$idx]}" == "nvme" ]]; then
    info "NVMe. Partitions: ${DISK}p1  ${DISK}p2  ${DISK}p3"
  else
    info "SATA. Partitions: ${DISK}1  ${DISK}2  ${DISK}3"
  fi

  echo ""
  local input
  read -rp "  Label/name for root partition [${ROOT_LABEL}]: " input
  if [[ -n "$input" ]]; then
    if [[ "$input" =~ ^[a-zA-Z0-9_-]{1,16}$ ]]; then
      ROOT_LABEL="$input"
    else
      warn "Invalid label, keeping default '$ROOT_LABEL' (max 16 chars: a-z, 0-9, _, -)"
    fi
  fi
  success "Root label: $ROOT_LABEL"
}

# ─── Secondary disk selection ─────────────────────────────────────────────────
# Optional. Each selected disk will be formatted (or have an existing partition
# mounted), labelled, and added to /etc/fstab with `nofail` so it auto-mounts
# at boot but doesn't block boot if it's missing.
select_secondary_disks() {
  header "Secondary Disks (Optional)"
  info "These extra disks will be auto-mounted at boot via /etc/fstab."
  info "Press Enter at the prompt to skip / finish."
  echo ""

  local live_dev=""
  local live_src
  live_src=$(findmnt -n -o SOURCE /run/archiso/bootmnt 2>/dev/null || true)
  [[ -n "$live_src" ]] && live_dev="/dev/$(lsblk -no PKNAME "$live_src" 2>/dev/null || true)"

  while true; do
    local names=() sizes=() models=()
    while IFS='|' read -r name size model tran type; do
      [[ "$type" != "disk" ]] && continue
      [[ "$name" == loop* ]] && continue
      [[ "$name" == "$DISK" ]] && continue
      [[ -n "$live_dev" && "$name" == "$live_dev" ]] && continue
      # skip disks already added as secondary
      local already=false s
      for s in "${SECONDARY_DISKS[@]}"; do [[ "$name" == "$s" ]] && already=true; done
      for s in "${SECONDARY_PARTS[@]}"; do [[ "$s" == "$name"* ]] && already=true; done
      $already && continue
      names+=("$name")
      sizes+=("$size")
      models+=("${model:-Unknown}")
    done < <(lsblk -dpno NAME,SIZE,MODEL,TRAN,TYPE 2>/dev/null \
             | awk 'BEGIN{OFS="|"}{
                 name=$1; size=$2; type=$NF; tran=$(NF-1);
                 model="";
                 for(i=3;i<=NF-2;i++) model=model (i>3?" ":"") $i;
                 print name,size,model,tran,type
               }')

    if [[ ${#names[@]} -eq 0 ]]; then
      info "No more disks available."
      break
    fi

    echo "  Remaining disks:"
    local i
    for i in "${!names[@]}"; do
      printf "    ${CYAN}[%d]${RESET} %-15s %8s  %s\n" \
        "$((i+1))" "${names[$i]}" "${sizes[$i]}" "${models[$i]}"
    done
    echo "    ${CYAN}[0]${RESET} Done, no (more) secondary disks"
    echo ""
    local choice
    read -rp "  Add a secondary disk [0-${#names[@]}]: " choice
    [[ -z "$choice" || "$choice" == "0" ]] && break
    if ! [[ "$choice" =~ ^[0-9]+$ ]] || (( choice < 1 || choice > ${#names[@]} )); then
      warn "Invalid choice"
      continue
    fi
    local dev="${names[$((choice-1))]}"

    echo ""
    info "Configuring $dev"
    echo "    [1] Format the whole disk (wipes ALL data, creates 1 partition)"
    echo "    [2] Mount an existing partition (preserves data)"
    local mode
    read -rp "  Choose [1/2]: " mode

    local part="" fs="" label="" mount=""
    case "$mode" in
      1)
        echo ""
        echo "    [1] ext4"
        echo "    [2] btrfs"
        local fs_choice
        read -rp "  Filesystem [1/2]: " fs_choice
        case "$fs_choice" in
          1) fs="ext4"  ;;
          2) fs="btrfs" ;;
          *) warn "Invalid filesystem, skipping disk"; continue ;;
        esac
        part=""  # filled in during setup_secondary_disks
        ;;
      2)
        local parts=()
        while read -r pname; do
          parts+=("$pname")
        done < <(lsblk -lpno NAME,TYPE "$dev" | awk '$2=="part"{print $1}')
        if [[ ${#parts[@]} -eq 0 ]]; then
          warn "No partitions on $dev, choose option [1] to format"
          continue
        fi
        echo ""
        echo "  Partitions on $dev:"
        local p
        for p in "${!parts[@]}"; do
          local pinfo
          pinfo=$(lsblk -no SIZE,FSTYPE,LABEL "${parts[$p]}" | awk 'NR==1')
          printf "    ${CYAN}[%d]${RESET} %-20s %s\n" "$((p+1))" "${parts[$p]}" "$pinfo"
        done
        local pchoice
        read -rp "  Choose partition [1-${#parts[@]}]: " pchoice
        if ! [[ "$pchoice" =~ ^[0-9]+$ ]] || (( pchoice < 1 || pchoice > ${#parts[@]} )); then
          warn "Invalid partition, skipping disk"
          continue
        fi
        part="${parts[$((pchoice-1))]}"
        fs="keep"
        ;;
      *)
        warn "Invalid choice, skipping disk"
        continue
        ;;
    esac

    while true; do
      read -rp "  Label/name for this disk (e.g. 'data'): " label
      if [[ "$label" =~ ^[a-zA-Z0-9_-]{1,16}$ ]]; then
        break
      fi
      warn "Invalid label (max 16 chars: a-z, A-Z, 0-9, _, -)"
    done

    while true; do
      read -rp "  Mount point [/mnt/$label]: " mount
      [[ -z "$mount" ]] && mount="/mnt/$label"
      # Must be absolute, no '..' traversal, no trailing slash, not a system
      # path. We later chown the mount point to the created user; allowing
      # /etc, /opt, /root etc. here would let that chown clobber system
      # ownership.
      if [[ "$mount" == /* \
            && "$mount" != *".."* \
            && "$mount" != */ \
            && "$mount" != "/" \
            && "$mount" != "/boot"* \
            && "$mount" != "/etc"* \
            && "$mount" != "/usr"* \
            && "$mount" != "/var"* \
            && "$mount" != "/bin"* \
            && "$mount" != "/sbin"* \
            && "$mount" != "/lib"* \
            && "$mount" != "/lib64"* \
            && "$mount" != "/opt"* \
            && "$mount" != "/srv"* \
            && "$mount" != "/root"* \
            && "$mount" != "/home"* \
            && "$mount" != "/tmp"* \
            && "$mount" != "/run"* \
            && "$mount" != "/proc"* \
            && "$mount" != "/sys"* \
            && "$mount" != "/dev"* ]]; then
        break
      fi
      warn "Mount point must be absolute, free of '..', and not a system path. Use /mnt/<name> or /data/<name>."
    done

    SECONDARY_DISKS+=("$dev")
    SECONDARY_PARTS+=("$part")
    SECONDARY_LABELS+=("$label")
    SECONDARY_MOUNTS+=("$mount")
    SECONDARY_FORMATS+=("$fs")

    echo ""
    if [[ "$fs" == "keep" ]]; then
      success "Added: $part → $mount  (label: $label, keep existing FS)"
    else
      success "Added: $dev → $mount  (label: $label, format as $fs)"
    fi
    echo ""
  done

  echo ""
  if [[ ${#SECONDARY_DISKS[@]} -gt 0 ]]; then
    success "Secondary disks configured: ${#SECONDARY_DISKS[@]}"
  else
    info "No secondary disks configured."
  fi
}

# ─── Preflight ────────────────────────────────────────────────────────────────
preflight() {
  header "Preflight Checks"
  [[ $EUID -eq 0 ]]                      || die "Run as root"
  ping -c1 archlinux.org &>/dev/null     || die "No internet connection"
  $EFI_MODE && success "EFI mode detected" || warn "BIOS/Legacy mode detected"
  success "All checks passed"
}

# ─── Partitioning ─────────────────────────────────────────────────────────────
partition_disk() {
  header "Partitioning $DISK"
  warn "This will DESTROY all data on $DISK"
  read -rp "  Type 'yes' to continue: " confirm
  [[ "$confirm" == "yes" ]] || die "Aborted"

  local SEP
  SEP="$(part_suffix "$DISK")"

  # Parse before wiping anything: a bad SWAP_SIZE should abort while the disk
  # is still intact.
  local SWAP_MIB ROOT_START
  SWAP_MIB="$(swap_mib "$SWAP_SIZE")" \
    || die "Invalid SWAP_SIZE '$SWAP_SIZE'. Use e.g. 8G, or 0 to skip swap."
  ROOT_START=$(( 513 + SWAP_MIB ))

  wipefs -af "$DISK"

  # SWAP_SIZE=0 means no swap partition at all -- not a zero-length one. Root
  # then takes partition 2 instead of 3.
  if $EFI_MODE; then
    if (( SWAP_MIB > 0 )); then
      parted -s "$DISK" \
        mklabel gpt \
        mkpart ESP fat32 1MiB 513MiB \
        set 1 esp on \
        mkpart primary linux-swap 513MiB "${ROOT_START}MiB" \
        mkpart primary ext4 "${ROOT_START}MiB" 100%
    else
      parted -s "$DISK" \
        mklabel gpt \
        mkpart ESP fat32 1MiB 513MiB \
        set 1 esp on \
        mkpart primary ext4 513MiB 100%
    fi
  else
    if (( SWAP_MIB > 0 )); then
      parted -s "$DISK" \
        mklabel msdos \
        mkpart primary ext4 1MiB 513MiB \
        set 1 boot on \
        mkpart primary linux-swap 513MiB "${ROOT_START}MiB" \
        mkpart primary ext4 "${ROOT_START}MiB" 100%
    else
      parted -s "$DISK" \
        mklabel msdos \
        mkpart primary ext4 1MiB 513MiB \
        set 1 boot on \
        mkpart primary ext4 513MiB 100%
    fi
  fi

  # Correct suffix: /dev/nvme0n1p1 vs /dev/sda1
  BOOT_PART="${DISK}${SEP}1"
  if (( SWAP_MIB > 0 )); then
    SWAP_PART="${DISK}${SEP}2"
    ROOT_PART="${DISK}${SEP}3"
    info "Partitions: $BOOT_PART  $SWAP_PART  $ROOT_PART"
  else
    SWAP_PART=""
    ROOT_PART="${DISK}${SEP}2"
    info "Partitions: $BOOT_PART  $ROOT_PART  (no swap)"
  fi

  # Small settle delay, NVMe devices occasionally need a moment
  sleep 1
  partprobe "$DISK"
  sleep 1

  # FAT32 labels: uppercase, max 11 chars. ext4: max 16. swap: max 15.
  #
  # An if/else, not `$EFI_MODE && mkfs.fat ... || mkfs.ext4 ...`: in that form
  # a *failing* mkfs.fat also triggers the right-hand side, silently putting
  # ext4 on the ESP. Firmware cannot read it, and set -e does not fire inside
  # an && list, so the install continues to completion and the machine simply
  # never boots.
  if $EFI_MODE; then
    mkfs.fat -F32 -n BOOT "$BOOT_PART"
  else
    mkfs.ext4 -F -L boot "$BOOT_PART"
  fi
  # SWAP_PART is empty exactly when no swap partition was created.
  [[ -n "$SWAP_PART" ]] && { mkswap -L swap "$SWAP_PART"; swapon "$SWAP_PART"; }
  mkfs.ext4 -F -L "$ROOT_LABEL" "$ROOT_PART"

  mount "$ROOT_PART" /mnt
  if $EFI_MODE; then
    mkdir -p /mnt/boot/efi
    mount "$BOOT_PART" /mnt/boot/efi
  else
    mkdir -p /mnt/boot
    mount "$BOOT_PART" /mnt/boot
  fi

  success "Disk ready"
}

# ─── Secondary disk setup (format/label/mount) ────────────────────────────────
# Runs AFTER the primary disk is mounted at /mnt. Mounts each secondary at
# /mnt/<post-install-path> so genfstab in configure_system picks them up.
setup_secondary_disks() {
  [[ ${#SECONDARY_DISKS[@]} -eq 0 ]] && return 0

  header "Setting up Secondary Disks"

  local i
  for i in "${!SECONDARY_DISKS[@]}"; do
    local dev="${SECONDARY_DISKS[$i]}"
    local part="${SECONDARY_PARTS[$i]}"
    local label="${SECONDARY_LABELS[$i]}"
    local mount="${SECONDARY_MOUNTS[$i]}"
    local fs="${SECONDARY_FORMATS[$i]}"

    if [[ "$fs" == "keep" ]]; then
      # Mount-existing mode: relabel (if possible) then mount.
      local existing_fs
      existing_fs=$(lsblk -no FSTYPE "$part" | awk 'NR==1')
      info "Using existing partition $part ($existing_fs) → $mount"

      # Be safe: unmount if currently mounted somewhere
      if findmnt -n "$part" &>/dev/null; then
        umount "$part" || warn "Could not unmount $part, relabel may fail"
      fi

      case "$existing_fs" in
        ext2|ext3|ext4) e2label "$part" "$label" || warn "e2label failed" ;;
        btrfs)          btrfs filesystem label "$part" "$label" || warn "btrfs label failed" ;;
        vfat)           fatlabel "$part" "${label^^}" || warn "fatlabel failed (FAT labels must be uppercase)" ;;
        ntfs)           ntfslabel "$part" "$label" || warn "ntfslabel failed (needs ntfs-3g)" ;;
        xfs)            xfs_admin -L "$label" "$part" || warn "xfs_admin failed" ;;
        "")             warn "No filesystem on $part, skipping relabel" ;;
        *)              warn "Unknown FS '$existing_fs' on $part, skipping relabel" ;;
      esac

      mkdir -p "/mnt$mount"
      mount "$part" "/mnt$mount"
      success "Mounted $part at /mnt$mount (becomes $mount post-reboot)"
    else
      # Format mode: wipe disk, create 1 GPT partition spanning whole disk,
      # format with chosen FS + label, mount.
      warn "About to WIPE $dev. All data will be lost"
      local confirm
      read -rp "  Type 'yes' to wipe $dev: " confirm
      [[ "$confirm" == "yes" ]] || die "Aborted by user"

      # Unmount anything currently mounted from this disk
      while read -r m; do
        [[ -n "$m" ]] && umount "$m" 2>/dev/null || true
      done < <(lsblk -lnpo NAME,MOUNTPOINT "$dev" | awk '$2!=""{print $1}')

      wipefs -af "$dev"
      parted -s "$dev" mklabel gpt mkpart primary 1MiB 100%
      sleep 1
      partprobe "$dev"
      sleep 1

      local sep
      sep="$(part_suffix "$dev")"
      local new_part="${dev}${sep}1"
      SECONDARY_PARTS[$i]="$new_part"

      case "$fs" in
        ext4)  mkfs.ext4  -F -L "$label" "$new_part" ;;
        btrfs) mkfs.btrfs -f -L "$label" "$new_part" ;;
        *)     die "Unknown filesystem: $fs" ;;
      esac

      mkdir -p "/mnt$mount"
      mount "$new_part" "/mnt$mount"
      success "Formatted $new_part as $fs, mounted at /mnt$mount (becomes $mount post-reboot)"
    fi
  done

  success "Secondary disks ready"
}

# ─── Secondary disk ownership ────────────────────────────────────────────────
# Give the created user ownership of each secondary mount.
#   - format mode: filesystem is empty (we just made it), so 'chown -R' is
#     free and gives the user full control over the new disk.
#   - keep mode: existing filesystem with pre-existing UIDs. Only chown the
#     mount point itself (not contents) so existing per-file ownership is
#     preserved. The user can still read/write at the top level and chown
#     subtrees manually if they want.
chown_secondary_disks() {
  [[ ${#SECONDARY_MOUNTS[@]} -eq 0 ]] && return 0
  header "Setting Ownership of Secondary Disks"
  local i
  for i in "${!SECONDARY_MOUNTS[@]}"; do
    local mount="${SECONDARY_MOUNTS[$i]}"
    local fs="${SECONDARY_FORMATS[$i]}"
    if [[ "$fs" == "keep" ]]; then
      arch-chroot /mnt chown "$USERNAME:$USERNAME" "$mount"
      success "Owner set on $mount (top-level only, existing files preserved)"
    else
      arch-chroot /mnt chown -R "$USERNAME:$USERNAME" "$mount"
      success "Owner set recursively on $mount"
    fi
  done
}

# ─── Base install ─────────────────────────────────────────────────────────────
install_base() {
  header "Installing Base System"

  info "Initializing pacman keyring"
  pacman-key --init
  pacman-key --populate archlinux

  pacman -Sy --noconfirm reflector
  reflector --country Switzerland,Germany,France \
            --age 12 --protocol https --sort rate \
            --save /etc/pacman.d/mirrorlist

  # Clear package cache to avoid stale packages
  pacman -Scc --noconfirm

  # linux-headers is REQUIRED for nvidia-dkms to build.
  #
  # python is REQUIRED too, and neither base nor base-devel pulls it: the
  # layer that runs inside arch-chroot is being ported to Python, and it runs
  # in the installed system, not on the ISO.
  pacstrap -K /mnt \
    base base-devel linux linux-firmware linux-headers \
    networkmanager \
    git curl wget \
    zsh python

  success "Base installed"
}

# ─── Collect identity (hostname + username + keymap) ─────────────────────────
collect_identity() {
  header "User & Hostname"

  local input
  read -rp "  Hostname [${HOSTNAME}]: " input
  [[ -n "$input" ]] && HOSTNAME="$input"

  while true; do
    read -rp "  Username [${USERNAME}]: " input
    [[ -n "$input" ]] && USERNAME="$input"
    # Validate: lowercase letters, digits, underscore, hyphen; start with letter
    if [[ "$USERNAME" =~ ^[a-z_][a-z0-9_-]*$ ]] && [[ ${#USERNAME} -le 32 ]]; then
      break
    fi
    warn "Invalid username. Use lowercase letters, digits, _, -. Must start with letter or underscore. Max 32 chars."
    USERNAME="user"
  done

  echo ""
  success "Hostname: ${HOSTNAME}"
  success "Username: ${USERNAME}"

  # ── Keyboard layout ────────────────────────────────────────────────────────
  echo ""
  header "Keyboard Layout"

  local -a KM_NAMES KM_CODES
  KM_NAMES=(
    "us        English (QWERTY)                    [default]"
    "de_CH     Swiss German  (QWERTZ + ä ö ü)"
    "fr_CH     Swiss French  (QWERTZ + é à è)"
    "de        German  (QWERTZ)"
    "fr        French  (AZERTY)"
    "it        Italian / Swiss Italian"
    "es        Spanish (QWERTY + ñ)"
    "pt        Portuguese (Portugal)"
    "br        Portuguese (Brazil)"
    "ru        Russian (Cyrillic)"
    "pl        Polish"
    "nl        Dutch"
    "sv        Swedish"
    "ara       Arabic"
    "jp106     Japanese"
    "kr106     Korean"
    "custom    Enter manually"
  )
  KM_CODES=(
    us de_CH fr_CH de fr it es pt br ru pl nl sv ara jp106 kr106 custom
  )

  echo "  Common keyboard layouts:"
  local i
  for i in "${!KM_NAMES[@]}"; do
    printf "    ${CYAN}[%2d]${RESET} %s\n" "$((i+1))" "${KM_NAMES[$i]}"
  done
  echo ""

  while true; do
    read -rp "  Selection [1]: " input
    [[ -z "$input" ]] && input="1"

    if [[ "$input" =~ ^[0-9]+$ ]] && (( input >= 1 && input <= ${#KM_NAMES[@]} )); then
      local chosen="${KM_CODES[$((input-1))]}"
      if [[ "$chosen" == "custom" ]]; then
        while true; do
          read -rp "  Enter keymap code (e.g. de-latin1, fr-pc): " input
          [[ -z "$input" ]] && { warn "No input, keeping default 'us'"; KEYMAP="us"; break; }

          # Validate against the full list of available keymaps
          if localectl list-keymaps 2>/dev/null | grep -qx "$input"; then
            KEYMAP="$input"
            break
          fi

          # Not found, show substring suggestions
          warn "'$input' is not a valid keymap."
          local suggestions
          suggestions=$(localectl list-keymaps 2>/dev/null | grep -i "$input" | head -10)
          if [[ -n "$suggestions" ]]; then
            info "Did you mean:"
            while IFS= read -r s; do
              echo "      $s"
            done <<< "$suggestions"
          else
            info "No similar keymaps found. Run 'localectl list-keymaps' for the full list."
          fi
          echo ""
        done
      else
        KEYMAP="$chosen"
      fi
      break
    else
      warn "Enter a number between 1 and ${#KM_NAMES[@]}"
    fi
  done

  success "Keymap: ${KEYMAP}"

  # ── Timezone ───────────────────────────────────────────────────────────────
  echo ""
  header "Timezone"

  # Show a short list of common zones; custom falls back to validated input
  local -a TZ_NAMES TZ_CODES
  TZ_NAMES=(
    "Europe/Zurich     Switzerland          [default]"
    "Europe/London     United Kingdom"
    "Europe/Paris      France / Belgium"
    "Europe/Berlin     Germany / Austria"
    "Europe/Rome       Italy"
    "Europe/Madrid     Spain"
    "Europe/Amsterdam  Netherlands"
    "Europe/Warsaw     Poland"
    "Europe/Moscow     Russia"
    "America/New_York  US Eastern"
    "America/Chicago   US Central"
    "America/Denver    US Mountain"
    "America/Los_Angeles US Pacific"
    "America/Sao_Paulo Brazil"
    "Asia/Tokyo        Japan"
    "Asia/Shanghai     China"
    "Asia/Kolkata      India"
    "Asia/Dubai        UAE"
    "Australia/Sydney  Australia"
    "UTC               UTC"
    "custom            Enter manually"
  )
  TZ_CODES=(
    Europe/Zurich Europe/London Europe/Paris Europe/Berlin Europe/Rome
    Europe/Madrid Europe/Amsterdam Europe/Warsaw Europe/Moscow
    America/New_York America/Chicago America/Denver America/Los_Angeles
    America/Sao_Paulo Asia/Tokyo Asia/Shanghai Asia/Kolkata Asia/Dubai
    Australia/Sydney UTC custom
  )

  echo "  Common timezones:"
  local i
  for i in "${!TZ_NAMES[@]}"; do
    printf "    ${CYAN}[%2d]${RESET} %s\n" "$((i+1))" "${TZ_NAMES[$i]}"
  done
  echo ""

  while true; do
    read -rp "  Selection [1]: " input
    [[ -z "$input" ]] && input="1"

    if [[ "$input" =~ ^[0-9]+$ ]] && (( input >= 1 && input <= ${#TZ_NAMES[@]} )); then
      local chosen="${TZ_CODES[$((input-1))]}"
      if [[ "$chosen" == "custom" ]]; then
        while true; do
          read -rp "  Enter timezone (e.g. Europe/Zurich, America/New_York): " input
          [[ -z "$input" ]] && { warn "No input, keeping default '$TIMEZONE'"; break; }

          # Validate against actual zone files
          if [[ -f "/usr/share/zoneinfo/$input" ]]; then
            TIMEZONE="$input"
            break
          fi

          warn "'$input' is not a valid timezone."
          local suggestions
          suggestions=$(find /usr/share/zoneinfo -type f 2>/dev/null \
            | sed 's|/usr/share/zoneinfo/||' \
            | grep -i "$input" | head -10)
          if [[ -n "$suggestions" ]]; then
            info "Did you mean:"
            while IFS= read -r s; do
              echo "      $s"
            done <<< "$suggestions"
          else
            info "No similar timezones found. Browse with: ls /usr/share/zoneinfo/"
          fi
          echo ""
        done
      else
        TIMEZONE="$chosen"
      fi
      break
    else
      warn "Enter a number between 1 and ${#TZ_NAMES[@]}"
    fi
  done

  success "Timezone: ${TIMEZONE}"
}

# ─── Collect passwords (before chroot, where stdin works) ────────────────────
collect_passwords() {
  header "Set Passwords"

  echo -e "${YELLOW}  Set ROOT password:${RESET}"
  while true; do
    read -rs -p "    Password: " ROOT_PW; echo
    read -rs -p "    Confirm:  " ROOT_PW2; echo
    [[ -z "$ROOT_PW" ]] && { echo "    Empty password not allowed."; continue; }
    [[ "$ROOT_PW" == "$ROOT_PW2" ]] && break
    echo "    Passwords do not match, try again."
  done

  echo ""
  echo -e "${YELLOW}  Set password for ${USERNAME}:${RESET}"
  while true; do
    read -rs -p "    Password: " USER_PW; echo
    read -rs -p "    Confirm:  " USER_PW2; echo
    [[ -z "$USER_PW" ]] && { echo "    Empty password not allowed."; continue; }
    [[ "$USER_PW" == "$USER_PW2" ]] && break
    echo "    Passwords do not match, try again."
  done

  export ROOT_PW USER_PW
  success "Passwords captured"
}

# ─── Chroot config ────────────────────────────────────────────────────────────
configure_system() {
  header "Configuring System"

  genfstab -U /mnt >> /mnt/etc/fstab

  # Add `nofail` to secondary mount points so a missing/broken data disk
  # doesn't block boot. We only touch the lines whose mount-point column
  # matches one of the configured secondary mount paths.
  if [[ ${#SECONDARY_MOUNTS[@]} -gt 0 ]]; then
    local tmp=/mnt/etc/fstab.new
    : > "$tmp"
    while IFS= read -r line; do
      if [[ -z "$line" || "$line" =~ ^[[:space:]]*# ]]; then
        printf '%s\n' "$line" >> "$tmp"
        continue
      fi
      # Parse the 6 fstab columns
      local f1 f2 f3 f4 f5 f6 rest
      read -r f1 f2 f3 f4 f5 f6 rest <<< "$line"
      local match=false m
      for m in "${SECONDARY_MOUNTS[@]}"; do
        [[ "$f2" == "$m" ]] && match=true && break
      done
      if $match && [[ "$f4" != *nofail* ]]; then
        f4="${f4},nofail"
        printf '%s\t%s\t%s\t%s\t%s\t%s\n' "$f1" "$f2" "$f3" "$f4" "$f5" "$f6" >> "$tmp"
      else
        printf '%s\n' "$line" >> "$tmp"
      fi
    done < /mnt/etc/fstab
    mv "$tmp" /mnt/etc/fstab
    info "Added 'nofail' to ${#SECONDARY_MOUNTS[@]} secondary mount(s) in /etc/fstab"
  fi

  # Detect GPU vendor(s) from the live environment before entering chroot.
  # PCI vendor IDs: 10de = NVIDIA, 1002 = AMD, 8086 = Intel
  # Multiple can be true (e.g. Intel iGPU + NVIDIA dGPU on a laptop).
  HAS_NVIDIA=false; HAS_AMD=false; HAS_INTEL=false
  if lspci -d 10de: 2>/dev/null | grep -qi 'vga\|3d\|display'; then
    HAS_NVIDIA=true; success "GPU detected: NVIDIA"
  fi
  if lspci -d 1002: 2>/dev/null | grep -qi 'vga\|3d\|display'; then
    HAS_AMD=true;    success "GPU detected: AMD"
  fi
  if lspci -d 8086: 2>/dev/null | grep -qi 'vga\|3d\|display'; then
    HAS_INTEL=true;  success "GPU detected: Intel"
  fi
  if ! $HAS_NVIDIA && ! $HAS_AMD && ! $HAS_INTEL; then
    warn "No recognised GPU detected. Will install mesa as fallback"
  fi

  # Write a chroot script to a file rather than using a heredoc, avoids stdin
  # consumption issues and lets us pass passwords via env vars safely.
  cat > /mnt/root/chroot-config.sh << 'CHROOT_SCRIPT'
#!/usr/bin/env bash
set -euo pipefail

HOSTNAME="$1"; USERNAME="$2"; TIMEZONE="$3"
LOCALE="$4";  KEYMAP="$5";  EFI_MODE="$6"; DISK="$7"
HAS_NVIDIA="$8"; HAS_AMD="$9"; HAS_INTEL="${10}"

# Helper functions, redefined here because this runs as a separate process
# inside arch-chroot and cannot inherit them from the parent script.
GREEN='\033[0;32m'; CYAN='\033[0;36m'; YELLOW='\033[1;33m'; BOLD='\033[1m'; RESET='\033[0m'
info()    { echo -e "${CYAN}[•]${RESET} $*"; }
success() { echo -e "${GREEN}[✓]${RESET} $*"; }
warn()    { echo -e "${YELLOW}[!]${RESET} $*"; }
header()  { echo -e "\n${BOLD}${CYAN}══ $* ══${RESET}\n"; }

  ln -sf "/usr/share/zoneinfo/$TIMEZONE" /etc/localtime
  hwclock --systohc

  sed -i "s/#${LOCALE}/${LOCALE}/" /etc/locale.gen
  locale-gen
  echo "LANG=$LOCALE"   > /etc/locale.conf
  echo "KEYMAP=$KEYMAP" > /etc/vconsole.conf
  echo "$HOSTNAME"      > /etc/hostname
  cat >> /etc/hosts << HOSTS_EOF
127.0.0.1   localhost
::1         localhost
127.0.1.1   ${HOSTNAME}.localdomain  ${HOSTNAME}
HOSTS_EOF

  # Pacman: parallel downloads, color, multilib (needed for lib32-nvidia-utils)
  sed -i 's/^#ParallelDownloads/ParallelDownloads/' /etc/pacman.conf
  sed -i 's/^#Color/Color/'                         /etc/pacman.conf
  sed -i '/\[multilib\]/{n;s/^#Include/Include/}'   /etc/pacman.conf
  sed -i 's/^#\[multilib\]/\[multilib\]/'            /etc/pacman.conf

  # ── GPU drivers ───────────────────────────────────────────────────────────
  # Each vendor is independent. On a hybrid laptop (Intel iGPU + NVIDIA dGPU)
  # both blocks will run.
  GRUB_CMDLINE_EXTRA=""
  pacman -Sy --noconfirm

  if [[ "$HAS_NVIDIA" == "true" ]]; then
    pacman -S --noconfirm --needed \
      nvidia-dkms \
      nvidia-utils \
      lib32-nvidia-utils \
      nvidia-settings \
      libva-nvidia-driver

    # DRM kernel mode-setting, required for Wayland
    sed -i 's/^MODULES=()/MODULES=(nvidia nvidia_modeset nvidia_uvm nvidia_drm)/' /etc/mkinitcpio.conf
    sed -i 's/ kms//' /etc/mkinitcpio.conf   # kms hook conflicts with nvidia_drm

    GRUB_CMDLINE_EXTRA="nvidia_drm.modeset=1 nvidia_drm.fbdev=1"

    # No custom initramfs hook here: mkinitcpio ships 90-mkinitcpio-install.hook,
    # which already triggers on usr/lib/modules/*/vmlinuz (kernel updates),
    # usr/src/*/dkms.conf and usr/lib/modules/*/extramodules/ (driver rebuilds).
    # The hook this replaced targeted the package name `nvidia-dkms`, which no
    # longer exists -- Arch dropped the proprietary module packages and
    # nvidia-open-dkms merely *provides* that name, while pacman hooks match
    # real package names. It fired for nothing, and its Exec ignored every
    # target except `linux` in any case.
    success "NVIDIA drivers installed"
  fi

  if [[ "$HAS_AMD" == "true" ]]; then
    pacman -S --noconfirm --needed \
      mesa \
      lib32-mesa \
      vulkan-radeon \
      lib32-vulkan-radeon \
      xf86-video-amdgpu
    success "AMD drivers installed"
  fi

  if [[ "$HAS_INTEL" == "true" ]]; then
    pacman -S --noconfirm --needed \
      mesa \
      lib32-mesa \
      vulkan-intel \
      lib32-vulkan-intel \
      intel-media-driver    # VA-API hardware video decode (Gen 8+)
    success "Intel drivers installed"
  fi

  if [[ "$HAS_NVIDIA" == "false" && "$HAS_AMD" == "false" && "$HAS_INTEL" == "false" ]]; then
    # Virtual machine or unrecognised GPU. Mesa covers virtio/vmware/qxl
    # (mesa provides libva-mesa-driver, which is no longer its own package)
    pacman -S --noconfirm --needed mesa
    success "Mesa fallback drivers installed"
  fi

  pacman -Scc --noconfirm
  mkinitcpio -P

  # Bootloader
  if [[ "$EFI_MODE" == "true" ]]; then
    pacman -S --noconfirm grub efibootmgr
    grub-install --target=x86_64-efi --efi-directory=/boot/efi --bootloader-id=GRUB
  else
    pacman -S --noconfirm grub
    grub-install "$DISK"
  fi
  # Append GPU kernel params (empty string when no NVIDIA, no-op)
  if [[ -n "$GRUB_CMDLINE_EXTRA" ]]; then
    sed -i "s/GRUB_CMDLINE_LINUX_DEFAULT=\"quiet\"/GRUB_CMDLINE_LINUX_DEFAULT=\"quiet $GRUB_CMDLINE_EXTRA\"/" \
      /etc/default/grub
  fi
  grub-mkconfig -o /boot/grub/grub.cfg

  # Read passwords from temp file, decode, apply
  source /root/.pw_tmp
  echo "root:$(echo "$ROOT_PW" | base64 -d)" | chpasswd
  useradd -m -G wheel,audio,video,input,storage,optical -s /bin/zsh "$USERNAME"
  echo "${USERNAME}:$(echo "$USER_PW" | base64 -d)" | chpasswd

  sed -i 's/^# %wheel ALL=(ALL:ALL) ALL/%wheel ALL=(ALL:ALL) ALL/' /etc/sudoers

  systemctl enable NetworkManager
CHROOT_SCRIPT

  chmod +x /mnt/root/chroot-config.sh

  # Pass passwords via a temp file inside /mnt (arch-chroot doesn't reliably
  # propagate env vars). File is created with restrictive perms and deleted
  # immediately after.
  umask 077
  cat > /mnt/root/.pw_tmp << PW_EOF
ROOT_PW=$(printf '%s' "$ROOT_PW" | base64 -w0)
USER_PW=$(printf '%s' "$USER_PW" | base64 -w0)
PW_EOF
  umask 022

  arch-chroot /mnt /bin/bash /root/chroot-config.sh \
    "$HOSTNAME" "$USERNAME" "$TIMEZONE" "$LOCALE" "$KEYMAP" "$EFI_MODE" "$DISK" \
    "$HAS_NVIDIA" "$HAS_AMD" "$HAS_INTEL"

  shred -u /mnt/root/.pw_tmp 2>/dev/null || rm -f /mnt/root/.pw_tmp
  rm -f /mnt/root/chroot-config.sh

  success "System configured"
}

# ─── Post-install script ──────────────────────────────────────────────────────
write_postinstall() {
  header "Writing Post-Install Script"

  mkdir -p /mnt/home/"$USERNAME"
  cat > /mnt/home/"$USERNAME"/setup.sh << 'SETUP_EOF'
#!/usr/bin/env bash
set -euo pipefail

RED='\033[0;31m'; GREEN='\033[0;32m'; CYAN='\033[0;36m'; BOLD='\033[1m'; YELLOW='\033[1;33m'; RESET='\033[0m'
info()    { echo -e "${CYAN}[•]${RESET} $*"; }
success() { echo -e "${GREEN}[✓]${RESET} $*"; }
warn()    { echo -e "${YELLOW}[!]${RESET} $*"; }
header()  { echo -e "\n${BOLD}${CYAN}══ $* ══${RESET}\n"; }

# ─── AUR Helper (yay), required by HyDE ──────────────────────────────────────
header "AUR Helper (yay)"
if ! command -v yay &>/dev/null; then
  git clone https://aur.archlinux.org/yay.git /tmp/yay
  (cd /tmp/yay && makepkg -si --noconfirm)
  rm -rf /tmp/yay
fi
success "yay ready"

# ─── Dev toolchain (host stays minimal, language runtimes go in containers) ──
header "Developer Toolchain"
sudo pacman -S --noconfirm --needed \
  git \
  docker \
  docker-compose \
  docker-buildx \
  python \
  python-pip \
  jq \
  yq

sudo systemctl enable --now docker
sudo usermod -aG docker "$USER"
success "Dev tools installed"

# ─── Git credential persistence ──────────────────────────────────────────────
# Git uses file helper (~/.git-credentials, mode 600). gnome-keyring is
# installed with the apps batch below for libsecret clients (VS Code,
# Chromium) but git stays on the file helper. Simpler, no PAM/prompter
# dependency for the common HTTPS-clone case.
git config --global credential.helper store
success "Git credential persistence configured (~/.git-credentials)"

# ─── Editor selection ────────────────────────────────────────────────────────
header "Code Editor"

declare -a EDITOR_NAMES EDITOR_PKGS EDITOR_CMDS
EDITOR_NAMES=(
  "VS Code       (visual-studio-code-bin) [default]"
  "VSCodium      (vscodium-bin)           [open-source VS Code build]"
  "Zed           (zed)                    [fast, modern]"
  "Emacs         (emacs)"
  "Sublime Text  (sublime-text-4)"
)
EDITOR_PKGS=( visual-studio-code-bin vscodium-bin zed emacs sublime-text-4 )
EDITOR_CMDS=( code                   codium        zed  emacs subl          )

echo "  Available editors:"
for i in "${!EDITOR_NAMES[@]}"; do
  printf "    ${CYAN}[%d]${RESET} %s\n" "$((i+1))" "${EDITOR_NAMES[$i]}"
done
echo ""
info "Enter numbers separated by spaces or commas, or 'all'."
read -rp "  Selection [1]: " _editor_input
[[ -z "$_editor_input" ]] && _editor_input="1"

_selected=()
if [[ "$_editor_input" == "all" ]]; then
  _selected=( $(seq 1 ${#EDITOR_NAMES[@]}) )
else
  IFS=' ,' read -ra _tokens <<< "$_editor_input"
  for _t in "${_tokens[@]}"; do
    if [[ "$_t" =~ ^[0-9]+$ ]] && (( _t >= 1 && _t <= ${#EDITOR_NAMES[@]} )); then
      _selected+=("$_t")
    else
      warn "Invalid selection '$_t', skipping"
    fi
  done
fi
[[ ${#_selected[@]} -eq 0 ]] && { warn "No valid selection, defaulting to VS Code"; _selected=(1); }

PRIMARY_EDITOR_CMD="${EDITOR_CMDS[$(( ${_selected[0]} - 1 ))]}"

for _idx in "${_selected[@]}"; do
  _pkg="${EDITOR_PKGS[$(( _idx - 1 ))]}"
  info "Installing ${EDITOR_NAMES[$(( _idx - 1 ))]}..."
  yay -S --noconfirm --needed "$_pkg"
done
success "Editor(s) installed. Primary: $PRIMARY_EDITOR_CMD"

# ─── Shell quality-of-life (zsh extras + CLI tools) ──────────────────────────
header "Shell & CLI Tools"
sudo pacman -S --noconfirm --needed \
  zsh \
  starship \
  eza \
  bat \
  fd \
  ripgrep \
  fzf \
  zoxide \
  btop \
  fastfetch

# Starship reads ~/.config/starship.toml directly (independent of ZDOTDIR),
# so we can write the prompt config now. The actual zsh config (zinit,
# aliases, prompt init) waits until after HyDE installs. See the
# "User shell config" section below, because HyDE sets ZDOTDIR=~/.config/zsh,
# which makes zsh ignore ~/.zshrc entirely.
mkdir -p ~/.config
cat > ~/.config/starship.toml << 'STARSHIP'
format = """
$username$hostname$directory$git_branch$git_status$python$docker_context$cmd_duration$line_break$character"""

[character]
success_symbol = "[❯](bold green)"
error_symbol   = "[❯](bold red)"

[directory]
style = "bold blue"
truncation_length = 3

[git_branch]
symbol = " "
style  = "bold purple"
STARSHIP
success "Starship prompt config written (zsh wiring deferred to post-HyDE)"

# ─── Apps not covered by HyDE ────────────────────────────────────────────────
header "Apps (Browser, File Manager, Media)"
sudo pacman -S --noconfirm --needed \
  firefox \
  thunar \
  thunar-archive-plugin \
  thunar-volman \
  tumbler \
  ffmpegthumbnailer \
  gvfs \
  gvfs-mtp \
  file-roller \
  mpv \
  imv \
  gnome-keyring \
  libsecret \
  usbutils

# gnome-keyring PAM auto-unlock: SDDM unlocks login keyring with the user
# password at login (keyring password == user password by default). Without
# this, libsecret clients (VS Code, Chromium) fail with "no valid keyring".
for pamf in /etc/pam.d/sddm /etc/pam.d/login; do
  if [[ -f "$pamf" ]] && ! grep -q 'pam_gnome_keyring.so' "$pamf"; then
    sudo tee -a "$pamf" > /dev/null << 'PAM'
auth     optional  pam_gnome_keyring.so
session  optional  pam_gnome_keyring.so auto_start
PAM
    success "gnome-keyring PAM hooks added to $pamf"
  fi
done

# Firefox: enable Wayland native + VA-API via NVDEC
mkdir -p ~/.config/environment.d
cat > ~/.config/environment.d/firefox.conf << 'FF'
MOZ_ENABLE_WAYLAND=1
MOZ_WEBRENDER=1
FF

success "Apps installed"

# ─── HyDE Project (Hyprland desktop) ─────────────────────────────────────────
# HyDE handles: Hyprland config, Waybar, Rofi, Mako, Kitty, swww wallpaper system,
# fonts, GTK theme, dock, screenshot tools, clipboard manager, hyprlock, hypridle,
# NVIDIA env vars, theme switcher, keybind cheatsheet.
header "HyDE Desktop Setup"
warn "HyDE will overwrite ~/.config. Backing up first..."

if [[ -d "$HOME/.config" ]]; then
  cp -r "$HOME/.config" "$HOME/.config.backup-$(date +%Y%m%d-%H%M%S)"
  success "Backed up ~/.config"
fi

# HyDE tracks master by default, deliberately.
#
# Arch is rolling and Hyprland moves on its own schedule. A frozen desktop
# config eventually stops matching the compositor underneath it -- that is
# precisely how a .conf-era HyDE checkout ends up on a Hyprland that no
# longer reads .conf at all. Newest-wins is the safer default on a rolling
# distro; the check further down verifies the pair that actually landed.
#
# Pin when you want reproducibility instead:
#   HYDE_REF=v26.7.4 bash ~/setup.sh
HYDE_REF="${HYDE_REF:-master}"

if [[ ! -d "$HOME/HyDE/.git" ]]; then
  # Not --depth 1: a shallow branch clone cannot check out an arbitrary ref.
  git clone https://github.com/HyDE-Project/HyDE "$HOME/HyDE"
fi

# Converge an existing checkout on HYDE_REF and bring it up to date. Before
# this, a second run silently redeployed whatever tree was cloned months ago.
git -C "$HOME/HyDE" fetch --tags --prune origin
git -C "$HOME/HyDE" checkout --force "$HYDE_REF"
# Fast-forward when HYDE_REF is a branch; a no-op on a tag or SHA.
git -C "$HOME/HyDE" pull --ff-only origin "$HYDE_REF" 2>/dev/null || true
info "HyDE at ${HYDE_REF} ($(git -C "$HOME/HyDE" rev-parse --short HEAD))"

cd "$HOME/HyDE/Scripts"
info "Launching HyDE installer (interactive)..."
info "  - When prompted about NVIDIA, say YES"
info "  - Default options are fine for everything else"
echo ""
./install.sh

success "HyDE installation finished"

# ─── Hyprland config-format check ────────────────────────────────────────────
# Hyprland deprecated the hyprlang .conf format in 0.55 and removes it in
# 0.57; HyDE answered by moving its entire config to Lua, entry point
# ~/.local/share/hypr/hyde.lua. Arch rolls the compositor and this repo tracks
# HyDE, so the pair that actually landed is verified rather than assumed --
# the failure it guards against is silent, and looks like a black screen with
# a cursor on next boot.
CONFIG_FORMAT_WARNING=""
_hypr_ver="$(pacman -Q hyprland 2>/dev/null | awk '{print $2}' | cut -d- -f1)"
if [[ -z "$_hypr_ver" ]]; then
  warn "Hyprland not installed; skipping config-format check"
else
  _hypr_major="$(cut -d. -f1 <<< "$_hypr_ver")"
  _hypr_minor="$(cut -d. -f2 <<< "$_hypr_ver")"
  _wants_lua=false
  if [[ "$_hypr_major" =~ ^[0-9]+$ && "$_hypr_minor" =~ ^[0-9]+$ ]]; then
    (( _hypr_major > 0 || _hypr_minor >= 55 )) && _wants_lua=true
  fi

  if $_wants_lua && [[ ! -f "$HOME/.local/share/hypr/hyde.lua" ]]; then
    CONFIG_FORMAT_WARNING="Hyprland $_hypr_ver needs the Lua config; HyDE ($HYDE_REF) deployed no hyde.lua"
    warn "$CONFIG_FORMAT_WARNING"
    warn "  This HyDE checkout predates the Lua migration. Hyprland 0.57"
    warn "  removes .conf support entirely, so this desktop will stop"
    warn "  starting after a future 'pacman -Syu'."
    warn "  Fix: HYDE_REF=master bash ~/setup.sh"
  else
    success "Hyprland $_hypr_ver matches the config format HyDE deployed"
  fi
fi

# ─── User shell config (zinit + aliases + Starship/zoxide/fzf init) ──────────
# HyDE sets ZDOTDIR=~/.config/zsh, so zsh sources ~/.config/zsh/.zshrc and
# ignores ~/.zshrc entirely. We write to two HyDE-blessed files:
#   - ~/.config/zsh/user.zsh:  HyDE's plugin/prompt override hooks. We
#     uncomment HYDE_ZSH_NO_PLUGINS=1 and `unset HYDE_ZSH_PROMPT` so HyDE's
#     oh-my-zsh and built-in prompt step out of the way for zinit + Starship.
#   - ~/.config/zsh/.zshrc:    HyDE's user-customization file (its header
#     literally says "Add user configurations here"). We append our zinit
#     setup, aliases, and prompt/fuzzy init.
header "User shell config (zinit + aliases + Starship)"

# Disable HyDE's OMZ plugins and built-in prompt by uncommenting the two
# override lines HyDE ships pre-commented in user.zsh. Idempotent: if the
# lines were renamed in a HyDE update the sed is a no-op (and we warn).
USER_ZSH="$HOME/.config/zsh/user.zsh"
if [[ -f "$USER_ZSH" ]]; then
  sed -i \
    -e 's/^# HYDE_ZSH_NO_PLUGINS=1/HYDE_ZSH_NO_PLUGINS=1/' \
    -e 's/^# unset HYDE_ZSH_PROMPT/unset HYDE_ZSH_PROMPT/' \
    "$USER_ZSH"
  if grep -q '^HYDE_ZSH_NO_PLUGINS=1' "$USER_ZSH" \
     && grep -q '^unset HYDE_ZSH_PROMPT' "$USER_ZSH"; then
    success "HyDE plugin/prompt overrides applied in user.zsh"
  else
    warn "user.zsh override lines not in expected form. Edit ~/.config/zsh/user.zsh manually"
  fi
else
  warn "~/.config/zsh/user.zsh not found. HyDE may have changed its layout"
fi

# Append zinit + aliases + prompt init to HyDE's user .zshrc. We append
# (not overwrite) so HyDE's commented alias suggestions and EDITOR export
# are preserved. Guard against running twice on re-runs.
HYDE_ZSHRC="$HOME/.config/zsh/.zshrc"
if [[ -f "$HYDE_ZSHRC" ]] && ! grep -q '^# === user-shell-config (do not edit marker) ===' "$HYDE_ZSHRC"; then
  cat >> "$HYDE_ZSHRC" << 'ZSHRC_APPEND'

# === user-shell-config (do not edit marker) ===
# Added by install-arch.sh setup. Plugins via zinit; prompt via Starship.

# ── Zinit ────────────────────────────────────────────────
ZINIT_HOME="${XDG_DATA_HOME:-$HOME/.local/share}/zinit/zinit.git"
[[ -d $ZINIT_HOME ]] || git clone https://github.com/zdharma-continuum/zinit.git "$ZINIT_HOME"
source "$ZINIT_HOME/zinit.zsh"

# Initialize zsh completion BEFORE fzf-tab (it depends on _complete being defined)
autoload -Uz compinit && compinit

zinit light zsh-users/zsh-autosuggestions
zinit light zsh-users/zsh-syntax-highlighting
zinit light Aloxaf/fzf-tab

# ── Aliases ──────────────────────────────────────────────
alias ls='eza --icons --group-directories-first'
alias ll='eza -lah --icons --group-directories-first'
alias cat='bat --style=plain'
alias grep='rg'
alias find='fd'
alias cd='z'

# ── Init ─────────────────────────────────────────────────
eval "$(starship init zsh)"
eval "$(zoxide init zsh)"
eval "$(fzf --zsh)"
ZSHRC_APPEND
  success "User shell config appended to ~/.config/zsh/.zshrc"
elif [[ ! -f "$HYDE_ZSHRC" ]]; then
  warn "~/.config/zsh/.zshrc not found. HyDE install may have failed"
else
  info "User shell config already present in ~/.config/zsh/.zshrc, skipping"
fi

# Write EDITOR export separately so it's always set to the chosen editor,
# even on re-runs (the block above is guarded and skipped on re-runs).
if [[ -f "$HYDE_ZSHRC" ]]; then
  sed -i '/^export EDITOR=/d' "$HYDE_ZSHRC"
  echo "export EDITOR=${PRIMARY_EDITOR_CMD}" >> "$HYDE_ZSHRC"
  success "EDITOR set to: $PRIMARY_EDITOR_CMD"
fi

# ─── Optional: racing wheel force feedback ───────────────────────────────────
# Optional and self-skipping: with no wheel plugged in this says so and moves
# on without asking anything.
#
# Which driver a wheel needs is not guessable from the brand. Some wheels are
# plug-and-play, some are claimed by no in-tree module at all and land on
# hid-generic with zero force feedback (the G923 PlayStation edition), and
# some work in-tree but only implement a fraction of the FF API. The mapping
# below follows the compatibility table at
# https://github.com/JacKeTUs/linux-steering-wheels
header "Racing Wheel (optional)"

# Driver token for a "vid:pid" USB id. Non-zero exit for anything unknown.
wheel_driver_for() {
  case "${1,,}" in
    # Logitech G923. The PlayStation edition has no in-tree support at all;
    # this driver also adds TrueForce, which nothing else on Linux offers.
    046d:c266|046d:c267|046d:c26d|046d:c26e) echo "trueforce" ;;
    # Logitech classics: in-tree hid-logitech drives them, but new-lg4ff
    # implements most of the FF API rather than constant force alone.
    046d:c24f|046d:c293|046d:c294|046d:c295|046d:c298|046d:c299|046d:c29a|046d:c29b|046d:c29c|046d:ca03)
      echo "new-lg4ff" ;;
    # G920 and G Pro: hid-logitech-hidpp, already in-tree.
    046d:c262|046d:c272) echo "in-tree" ;;
    # Thrustmaster TMX needs a separate out-of-tree module, unpackaged.
    044f:b67f) echo "tminit" ;;
    # Thrustmaster T248 / T300RS / TX / TS-XV.
    044f:b696|044f:b66d|044f:b66e|044f:b66f|044f:b669) echo "tmff2" ;;
    # Older Thrustmaster wheels are handled by in-tree hid-tmff.
    044f:*) echo "in-tree" ;;
    0eb7:*) echo "fanatecff" ;;
    # Simagic speaks a PID variant with no PID descriptor. VID 0483 is
    # STMicro and is shared, so Simagic and VRS split on product id.
    0483:0522|3670:*) echo "simagic" ;;
    # Everything PID-compliant: Moza, Cammus, Asetek, PXN, Lite Star,
    # FFBeast, OpenFFBoard, Simucube, SimXperience, VRS.
    346e:*|3416:*|2433:*|11ff:*|36e6:*|045b:*|1209:*|16d0:*|1fc9:*|0483:a355)
      echo "pidff" ;;
    *) return 1 ;;
  esac
}

# True when kernel version string $1 is at least $2.$3. Takes the version as
# an argument rather than calling uname, so it can be tested.
kernel_at_least() {
  local maj min
  IFS=. read -r maj min _ <<< "${1%%-*}"
  [[ "$maj" =~ ^[0-9]+$ && "$min" =~ ^[0-9]+$ ]] || return 1
  (( maj > $2 || ( maj == $2 && min >= $3 ) ))
}

# True when a wheel is present and exposing force feedback.
wheel_ff_active() {
  local name ff
  for name in /sys/class/input/event*/device/name; do
    [[ -r "$name" ]] || continue
    grep -qiE "wheel|racing|fanatec|moza|simucube|simagic|thrustmaster" "$name" 2>/dev/null || continue
    ff="${name%/name}/capabilities/ff"
    [[ -r "$ff" && "$(cat "$ff")" != "0" ]] && return 0
  done
  return 1
}

WHEEL_ID=""
if ! command -v lsusb &>/dev/null; then
  info "lsusb not available, skipping wheel detection"
else
  while read -r _id; do
    if wheel_driver_for "$_id" >/dev/null 2>&1; then WHEEL_ID="$_id"; break; fi
  done < <(lsusb 2>/dev/null | grep -oiE "[0-9a-f]{4}:[0-9a-f]{4}")
fi

if [[ -z "$WHEEL_ID" ]]; then
  info "No racing wheel detected, skipping"
else
  WHEEL_DRIVER="$(wheel_driver_for "$WHEEL_ID")"
  success "Racing wheel detected: ${WHEEL_ID} -> ${WHEEL_DRIVER}"

  # hid-universal-pidff landed in 6.15; older kernels need the DKMS build.
  if [[ "$WHEEL_DRIVER" == "pidff" ]] && kernel_at_least "$(uname -r)" 6 15; then
    WHEEL_DRIVER="in-tree"
    info "Kernel $(uname -r) has hid-universal-pidff built in"
  fi

  if [[ "$WHEEL_DRIVER" == "in-tree" ]]; then
    info "This wheel is supported by the kernel already. No driver to install."
  fi

  info "Installs the force feedback driver where one is needed, plus jstest and evtest."
  read -rp "  Set up the wheel now? [y/N]: " _wheel_ans

  if [[ "${_wheel_ans,,}" == "y" || "${_wheel_ans,,}" == "yes" ]]; then
    case "$WHEEL_DRIVER" in
      trueforce)  yay -S --noconfirm --needed logi-wheel-gui ;;
      new-lg4ff)  yay -S --noconfirm --needed new-lg4ff-dkms-git ;;
      tmff2)      yay -S --noconfirm --needed hid-tmff2-dkms-git ;;
      fanatecff)  yay -S --noconfirm --needed hid-fanatecff-dkms ;;
      simagic)    yay -S --noconfirm --needed simagic-ff-dkms ;;
      pidff)      yay -S --noconfirm --needed universal-pidff-dkms-git ;;
      tminit)
        warn "Thrustmaster TMX needs a driver that is not packaged for Arch:"
        warn "  https://github.com/NKkrisz/Thrustmaster_TMX_Linux_Driver"
        ;;
      in-tree)    : ;;
    esac

    # Axis and force feedback test tools, useful whatever the wheel.
    sudo pacman -S --noconfirm --needed joyutils evtest
    # Oversteer configures Logitech wheels specifically.
    if [[ "$WHEEL_ID" == 046d:* ]]; then
      yay -S --noconfirm --needed oversteer
    fi

    warn "Unplug and replug the wheel so the new driver claims it."
    read -rp "  Press Enter once done: " _

    if wheel_ff_active; then
      success "Wheel bound, force feedback active"
    else
      warn "No force feedback detected yet. A reboot usually settles a fresh DKMS build."
      warn "  Check with: cat /sys/class/input/event*/device/capabilities/ff"
    fi

    info "Test axes and forces with: jstest /dev/input/js0   and   fftest /dev/input/event*"
    info "Wheels also need Steam Input turned OFF per game (Properties > Controller)"
  else
    info "Skipped. Re-run any time with: bash ~/setup.sh"
  fi
fi

# ─── Auto-launch Hyprland via uwsm on TTY1 (HyDE installs uwsm) ──────────────
header "Auto-launch Configuration"
cat > ~/.zprofile << 'ZPROFILE'
# Auto-start Hyprland via uwsm (proper systemd user session)
if [[ -z $WAYLAND_DISPLAY && $(tty) = /dev/tty1 ]]; then
  if command -v uwsm &>/dev/null && uwsm check may-start 2>/dev/null; then
    exec uwsm start hyprland-uwsm.desktop
  else
    # HYPRLAND_CONFIG is exported by HyDE's uwsm env drop-in, which this
    # branch skips. HyDE's entry point is hyde.lua; ~/.config/hypr/hyprland.lua
    # is loaded *by* it and is not startable on its own. Without -c you get a
    # bare session: black screen, cursor, nothing else.
    exec Hyprland -c "${XDG_DATA_HOME:-$HOME/.local/share}/hypr/hyde.lua"
  fi
fi
ZPROFILE
success "TTY1 auto-launch configured"

# ─── Done ────────────────────────────────────────────────────────────────────
echo ""
echo -e "\033[1m\033[0;32m"
echo "╔══════════════════════════════════════════════════════╗"
echo "║         Setup complete! Enjoy your Arch              ║"
echo "║                                                      ║"
echo "║  • Reboot. Hyprland (HyDE) auto-launches on login    ║"
echo "║  • Theme switcher:  SUPER + Shift + T                ║"
echo "║  • Wallpaper:       SUPER + Shift + W                ║"
echo "║  • Keybind help:    SUPER + H                        ║"
echo "║  • App launcher:    SUPER + Space                    ║"
echo "║  • Terminal:        SUPER + Return                   ║"
echo "║  • Editor:          $PRIMARY_EDITOR_CMD                                  ║"
echo "║  • Browser:         Firefox (Wayland native)         ║"
echo "║  • Dev:             Docker + Python on host          ║"
echo "║  • NVIDIA check:    nvidia-smi                       ║"
echo "╚══════════════════════════════════════════════════════╝"
echo -e "\033[0m"

# Repeated here because the check runs ~200 lines earlier, behind HyDE's own
# output. This is the last thing on screen before the reboot that would
# otherwise come up to a black screen.
if [[ -n "$CONFIG_FORMAT_WARNING" ]]; then
  echo ""
  warn "BEFORE REBOOTING: $CONFIG_FORMAT_WARNING"
  warn "Run: HYDE_REF=master bash ~/setup.sh"
fi
SETUP_EOF

  chmod +x /mnt/home/"$USERNAME"/setup.sh
  chown 1000:1000 /mnt/home/"$USERNAME"/setup.sh
  success "Post-install script written to ~/setup.sh"
}

# ─── Main ─────────────────────────────────────────────────────────────────────
main() {
  clear
  echo -e "${BOLD}${CYAN}"
  echo "  ╔══════════════════════════════════════════════╗"
  echo "  ║  Arch Linux, Hyprland / NVIDIA / Dev         ║"
  echo "  ║  Install Script                    ║"
  echo "  ╚══════════════════════════════════════════════╝"
  echo -e "${RESET}"

  preflight
  select_disk
  select_secondary_disks
  collect_identity
  collect_passwords
  partition_disk
  setup_secondary_disks
  install_base
  configure_system
  chown_secondary_disks
  write_postinstall

  header "Installation Complete"
  success "Base system installed on $DISK"
  echo ""
  info "Next steps:"
  echo "  1. umount -R /mnt && reboot"
  echo "  2. Log in as $USERNAME"
  echo "  3. bash ~/setup.sh"
  echo "  4. Reboot. Hyprland launches automatically on login"
}

main "$@"