#!/usr/bin/env bash
# Is this computer fit to be the server? Part of cm.sh, and it changes nothing.

good() { say "  [ĐẠT]     $1"; }
look() { LOOK=$((LOOK + 1)); say "  [NÊN XEM] $1"; }
bad() { BAD=$((BAD + 1)); say "  [CẦN SỬA] $1"; }

# What a command that ends with `fail` would say, without ending here.
complaint() { # command
  local said
  said=$("$@" 2>&1 >/dev/null) && return 1
  said=${said#*LỖI: }
  printf '%s\n' "${said//$'\n'/$'\n            '}"
}

check_system() {
  local name version
  # shellcheck disable=SC1091  # a file of the computer
  name=$(. /etc/os-release && echo "$ID") version=$(. /etc/os-release && echo "$VERSION_ID")
  if [ "$name" = ubuntu ] && [[ $version =~ ^(22|24|26)\.04$ ]] && [ "$(getconf LONG_BIT)" = 64 ]; then
    good "Ubuntu $version, 64-bit"
  else
    look "Hệ điều hành là $name $version. Bộ cài được viết cho Ubuntu 22.04 trở lên, bản LTS 64-bit."
  fi
}

check_docker() { # returns 1 if there is none to ask
  local problem
  if [[ $(command -v docker) == /snap/* ]]; then
    bad "Docker cài bằng Snap không dùng được. Gỡ ra rồi cài theo docs/DEPLOY_SERVER_VI.md"
    return 1
  fi
  if problem=$(complaint require_docker); then
    bad "$problem"
    return 1
  fi
  good "Docker $(docker version --format '{{.Server.Version}}')"
  if [ -d /run/systemd/system ] && ! systemctl is-enabled --quiet docker 2>/dev/null; then
    look "Docker chưa tự chạy khi bật máy. Lệnh install sẽ bật."
  fi
}

check_space() { # yes if Docker can be asked
  local low="" folders=("$HOME_DIR") folder cache
  if [ "$1" = yes ]; then
    mapfile -t -O 1 folders < <(folders_of_docker)
    low=$(low_space)
  elif [ "$(free_gb "$HOME_DIR")" -lt "$NEEDED_GB" ]; then
    low="  $HOME_DIR"
  fi
  for folder in "${folders[@]}"; do
    if grep -qF "  $folder" <<<"$low"; then
      bad "Còn $(free_gb "$folder") GB trống ở $folder, cần ít nhất $NEEDED_GB GB"
    else
      good "Còn $(free_gb "$folder") GB trống ở $folder"
    fi
  done
  [ "$1" = yes ] || return 0
  cache=$(docker system df --format '{{.Type}}={{.Size}}' 2>/dev/null | sed -n 's/^Build Cache=//p')
  if [[ $cache =~ ^([0-9]+)(\.[0-9]+)?([GT])B$ ]] && { [ "${BASH_REMATCH[3]}" = T ] || [ "${BASH_REMATCH[1]}" -ge 5 ]; }; then
    look "Docker giữ $cache bộ nhớ đệm từ những lần tạo bản mới, nằm ở ${folders[1]}.
            Dọn bằng: sudo docker builder prune
            Lệnh này không đụng tới dữ liệu và server đang chạy; lần nâng cấp sau chỉ lâu hơn."
  else
    good "Bộ nhớ đệm tạo bản của Docker: ${cache:-0B}"
  fi
}

check_partition() {
  local type mount source options problem
  if [ -f "$CONFIG" ] && [ "$HOME_DIR" = "$(value "$CONFIG" DATA)" ] \
    && problem=$(complaint require_same_disk); then
    bad "$problem"
    return
  fi
  type=$(on_disk "$HOME_DIR" FSTYPE) mount=$(on_disk "$HOME_DIR" TARGET)
  source=$(on_disk "$HOME_DIR" SOURCE)
  case $type in
    ext4 | xfs | btrfs) good "Thư mục dữ liệu $HOME_DIR nằm trên phân vùng $type, gắn ở $mount" ;;
    ntfs* | fuseblk | vfat | msdos | exfat) bad "Thư mục dữ liệu $HOME_DIR nằm trên phân vùng $type của Windows. Cần ext4." ;;
    *) look "Thư mục dữ liệu $HOME_DIR nằm trên hệ tệp ${type:-lạ}. Nên dùng ext4." ;;
  esac
  if [ "$mount" != / ]; then
    options=$(findmnt --fstab --noheadings --output OPTIONS --mountpoint "$mount" 2>/dev/null)
    if [ -z "$options" ]; then
      bad "Phân vùng $mount không có trong /etc/fstab, nên không tự gắn khi bật máy"
    elif [[ ,$options, == *,noauto,* ]]; then
      look "Phân vùng $mount không tự gắn. Sau mỗi lần bật máy phải mở khóa, gắn nó, rồi chạy: sudo deploy/cm.sh start"
    else
      good "Phân vùng $mount tự gắn khi bật máy"
    fi
  fi
  if lsblk --noheadings --inverse --output TYPE "${source%%[*}" 2>/dev/null | grep -q crypt; then
    good "Phân vùng dữ liệu được mã hóa"
  else
    look "Phân vùng dữ liệu chưa được mã hóa: ai lấy được laptop thì đọc được dữ liệu. Xem docs/GO_LIVE_SERVER_VI.md"
  fi
}

check_clock() {
  if [ "$(timedatectl show --property NTPSynchronized --value 2>/dev/null)" = yes ]; then
    good "Đồng hồ được chỉnh qua mạng"
  else
    bad "Đồng hồ chưa được chỉnh qua mạng. Chạy: sudo timedatectl set-ntp true, chờ vài phút rồi kiểm lại"
  fi
}

check_sleep() {
  if [ -z "$(sleepy_targets)" ]; then
    good "Chế độ ngủ đã tắt"
  else
    look "Máy có thể ngủ, khi đó không ai vào được server. Lệnh install sẽ hỏi để tắt."
  fi
}

check_updates() {
  if [ "$(apt-config shell ON APT::Periodic::Unattended-Upgrade 2>/dev/null)" = "ON='1'" ] \
    && [ -x /usr/bin/unattended-upgrade ]; then
    good "Tự cập nhật bảo mật đang bật"
  else
    bad "Tự cập nhật bảo mật đang tắt. Chạy: sudo apt install unattended-upgrades && sudo dpkg-reconfigure -plow unattended-upgrades"
  fi
}

# The entry that the menu of GRUB starts by itself.
default_of_grub() {
  local menu=/boot/grub/grub.cfg wanted entries
  [ -r "$menu" ] || return 1
  # Only what is not inside a submenu, in the order in which GRUB counts.
  entries=$(sed -nE "s/^(menuentry|submenu) ['\"]([^'\"]*)['\"].*/\2/p" "$menu")
  wanted=$(sed -n "s/^GRUB_DEFAULT=//p" /etc/default/grub 2>/dev/null | tail -n 1 | tr -d "\"'")
  [ "$wanted" != saved ] || wanted=$(grub-editenv list 2>/dev/null | sed -n 's/^saved_entry=//p')
  wanted=${wanted:-0}
  if [[ $wanted =~ ^[0-9]+ ]]; then
    sed -n "$((BASH_REMATCH[0] + 1))p" <<<"$entries"
  else
    printf '%s\n' "$wanted"
  fi
}

default_of_firmware() {
  local listed first
  listed=$(efibootmgr 2>/dev/null) || return 1
  first=$(sed -n 's/^BootOrder: *\([0-9A-Fa-f]*\).*/\1/p' <<<"$listed")
  [ -n "$first" ] && sed -nE "s/^Boot$first\*? +([^\t]*).*/\1/p" <<<"$listed"
}

check_boot() {
  local grub firmware
  grub=$(default_of_grub) firmware=$(default_of_firmware)
  if [[ $grub$firmware == *[Ww]indows* ]]; then
    bad "Bật máy lên thì vào Windows, nên mất điện xong server không tự chạy. Đặt Ubuntu làm mặc định, xem docs/GO_LIVE_SERVER_VI.md"
  elif [ -n "$grub" ]; then
    good "Bật máy lên thì vào $grub"
  else
    look "Không đọc được hệ điều hành mặc định. Khởi động lại máy, không bấm gì, và xem nó có vào Ubuntu không."
  fi
}

check_ports() {
  local open ours
  # Protocol, port and program of everything that another computer could reach.
  open=$(ss --no-header --listening --tcp --udp --numeric --processes 2>/dev/null \
    | awk '$5 !~ /^(127\.|\[::1\]|\[::ffff:127\.)/ && $5 !~ /%lo:/ {
        port = $5; sub(/.*:/, "", port)
        program = "?"; if (match($0, /\(\("[^"]*"/)) program = substr($0, RSTART + 3, RLENGTH - 4)
        print $1 " " port " (" program ")" }' | sort -u -k1,1 -k2,2n)
  ours=$(value "$ENV_FILE" CM_PORT)
  if grep -qE "^tcp (5432|${ours:-8000}) " <<<"$open"; then
    bad "Máy khác có thể vào thẳng cổng của server hoặc database. Tắt chương trình đang mở cổng này."
  elif [ -z "$open" ]; then
    good "Không có cổng nào mở cho máy khác"
  fi
  if [ -n "$open" ]; then
    look "Các cổng đang mở cho máy khác, server không cần cổng nào trong số này:
            $(tr '\n' ',' <<<"$open" | sed 's/,$//; s/,/, /g')"
  fi
}

command_check() {
  local docker=yes
  [ $# -le 1 ] || fail "Cách dùng: sudo deploy/cm.sh check [thư mục dữ liệu]"
  use_folder "${1:-${HOME_DIR:-$DEFAULT_FOLDER}}"
  [[ $HOME_DIR == /* ]] || fail "Thư mục phải là đường dẫn đầy đủ."
  export LC_ALL=C.UTF-8
  BAD=0 LOOK=0
  say "Kiểm tra máy, không thay đổi gì:"
  check_system
  check_docker || docker=no
  check_space "$docker"
  check_partition
  check_clock
  check_sleep
  check_updates
  check_boot
  check_ports
  say ""
  if [ "$BAD" -gt 0 ]; then
    say "Có $BAD mục cần sửa trước khi dùng thật, $LOOK mục nên xem."
    return 1
  fi
  say "Không có mục nào phải sửa, $LOOK mục nên xem."
}
