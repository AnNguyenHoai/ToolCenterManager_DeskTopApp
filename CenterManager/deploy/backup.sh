#!/usr/bin/env bash
# Encrypted copies of the data outside this computer, and the way back. Part of cm.sh.
# Guide: docs/BACKUP_RESTORE_VI.md
#
#   backup/key          the password of the store, mode 600
#   backup/settings     where the store is, and whether the schedule is on
#   backup/rclone/      the access to Google Drive, mode 600; never part of a backup
#   backup/stage/       what is being sent; hard links, so the files take no space
#   backup/restored/    a backup that was fetched and is being checked
#   backup-status/      one file about the last runs, which the server may read
#
# One restic repository holds the database and the files of each run as one snapshot.
# restic and rclone run in a container; only they ever see the key.

readonly BACKUP_CONTAINER=centermanager-backup DRIVE_FOLDER=CenterManager-Backup
readonly RESTORED=${DATABASE}_restore
readonly SECONDS_PER_DAY=86400 CHECK_DAYS=7 CHECK_PARTS=10
readonly TOOLS=/usr/local/lib/centermanager UNITS=/etc/systemd/system
readonly GOOGLE_SIGN_IN=https://accounts.google.com/o/oauth2/v2/auth
readonly GOOGLE_TOKEN=https://oauth2.googleapis.com/token
readonly GOOGLE_SCOPE=https://www.googleapis.com/auth/drive.file
# Nothing listens there: the person copies the address that the browser cannot open.
readonly GOOGLE_RETURN=http://127.0.0.1:53682/
readonly BACKUP_CONFIRMATION="SAO LUU"

use_backup_folder() {
  BACKUP=$HOME_DIR/backup BACKUP_STATUS=$HOME_DIR/backup-status/status
  STAGE=$BACKUP/stage FETCHED=$BACKUP/restored ERRORS=$BACKUP/errors
  STORE_CONFIG=$BACKUP  # `backup setup` tries a new store before it replaces this one
}

backup_setting() { value "$STORE_CONFIG/settings" "$1"; }

is_configured() { [ -s "$BACKUP/settings" ] && [ -s "$BACKUP/key" ]; }

require_configured() { is_configured || fail "Chưa cài sao lưu. Chạy: sudo deploy/cm.sh backup setup"; }

at_time() { TZ=$(center_timezone) date -d "@$1" '+%H:%M ngày %d/%m/%Y'; }

readable_size() { numfmt --to=iec --suffix=B "${1:-0}"; }

# ----- What the last runs came to -----

note() { # NAME=value...
  local file=$BACKUP_STATUS name line lines=()
  for name in SUCCESS ATTEMPT RESULT CHECKED CHECK TESTED STORE_BYTES FREE_BYTES; do
    line=$name=$(value "$file" "$name")
    for given in "$@"; do [ "${given%%=*}" != "$name" ] || line=$given; done
    lines+=("$line")
  done
  # The server runs as another user, so this one file is open to read.
  (umask 022 && mkdir -p "${file%/*}" && printf '%s\n' "${lines[@]}" >"$file.new") \
    && sync "$file.new" && mv -f "$file.new" "$file"
}

explain() { # code
  case $1 in
    NO_STORE) echo "Không thấy kho sao lưu. Ổ rời chưa cắm, hoặc thư mục trên Google Drive đã bị xóa hay đổi tên." ;;
    WRONG_KEY) echo "Khóa trên máy này không mở được kho sao lưu." ;;
    NO_ACCESS) echo "Google không còn cho phép ghi vào Drive. Chạy lại: sudo deploy/cm.sh backup setup" ;;
    NO_NETWORK) echo "Không kết nối được tới nơi lưu bản sao. Kiểm tra mạng." ;;
    STORE_FULL) echo "Nơi lưu bản sao đã đầy." ;;
    LOCAL_FULL) echo "Ổ đĩa của máy này không đủ chỗ để chuẩn bị bản sao." ;;
    DATABASE) echo "Không chép được database." ;;
    FILES) echo "Không đọc được thư mục file đính kèm." ;;
    UNFINISHED) echo "Có lần đổi phiên bản, khôi phục hoặc nhập dữ liệu chưa xong. Chạy: sudo deploy/cm.sh start" ;;
    INTERRUPTED) echo "Bị ngắt giữa chừng." ;;
    damaged) echo "Kho sao lưu có phần bị hỏng. Xem docs/BACKUP_RESTORE_VI.md" ;;
    *) echo "Có lỗi, xem $LOG" ;;
  esac
}

# ----- restic and rclone -----

backup_image() { echo "centermanager-backup:$(sha256sum "$DEPLOY/backup.Dockerfile" | cut -c1-12)"; }

prepare_tools() {
  docker image inspect "$(backup_image)" >/dev/null 2>&1 && return
  say "Đang tải công cụ sao lưu, chỉ một lần..."
  docker build --tag "$(backup_image)" - <"$DEPLOY/backup.Dockerfile" >>"$LOG" 2>&1
}

# Paths and rows can name a student, so neither gets into the log.
without_names() {
  sed -E 's#/(data|restored)/[^":]*#<file>#g; s/(DETAIL|CONTEXT|LINE [0-9]+):.*/\1: .../'
}

in_tools() { # docker options... -- command...
  local options=() folder
  while [ "$1" != -- ]; do options+=("$1"); shift; done
  shift
  mkdir -p "$BACKUP/cache"
  if [ "$(backup_setting KIND)" = folder ]; then
    folder=$(backup_setting FOLDER)
    # --mount, unlike --volume, makes no folder where a drive is missing.
    options+=(--network none --mount "type=bind,source=$folder,target=/store"
      --env RESTIC_REPOSITORY=/store)
  else
    options+=(--mount "type=bind,source=$STORE_CONFIG/rclone,target=/access"
      --env RCLONE_CONFIG=/access/rclone.conf
      --env "RESTIC_REPOSITORY=rclone:drive:$DRIVE_FOLDER")
  fi
  # Without a log driver Docker keeps no second copy of what restic says.
  setsid --wait docker run --rm --init --log-driver none --name "$BACKUP_CONTAINER" \
    --hostname "$(backup_setting MACHINE)" --env "TZ=$(center_timezone)" \
    --mount "type=bind,source=$STORE_CONFIG/key,target=/key,readonly" \
    --mount "type=bind,source=$BACKUP/cache,target=/cache" \
    --env RESTIC_PASSWORD_FILE=/key --env RESTIC_CACHE_DIR=/cache \
    "${options[@]}" "$(backup_image)" "$@" </dev/null 2>"$ERRORS"
}

center_timezone() {
  local zone
  zone=$(value "$ENV_FILE" CM_SERVER_TIMEZONE)
  echo "${zone:-Asia/Ho_Chi_Minh}"
}

# Runs a command of in_tools and keeps in PROBLEM why it failed.
tools() {
  local code
  interruptible in_tools "$@"
  code=$?
  [ "$code" = 0 ] || PROBLEM=$(reason "$code")
  without_names <"$ERRORS" >>"$LOG"
  rm -f "$ERRORS"
  return "$code"
}

reason() { # exit code of restic
  local folder
  if [ "$INTERRUPTED" = 1 ] || [ "$1" = 130 ]; then echo INTERRUPTED; return; fi
  if [ "$(backup_setting KIND)" = folder ]; then
    folder=$(backup_setting FOLDER)
    [ -f "$folder/config" ] || { echo NO_STORE; return; }
  fi
  if grep -qiE 'no space left|storageQuotaExceeded|disk quota exceeded|insufficient storage' "$ERRORS"; then
    if [ "$(free_gb "$HOME_DIR")" -lt 1 ]; then echo LOCAL_FULL; else echo STORE_FULL; fi
  elif grep -qiE 'invalid_grant|invalid_client|unauthorized_client|deleted_client|empty token|insufficientPermissions|accessNotConfigured' "$ERRORS"; then
    echo NO_ACCESS
  elif grep -qiE 'dial tcp|no such host|connection re(fused|set)|network is unreachable|i/o timeout|TLS handshake|no route to host' "$ERRORS"; then
    echo NO_NETWORK
  else
    case $1 in
      10) echo NO_STORE ;;
      12) echo WRONG_KEY ;;
      *) echo OTHER ;;
    esac
  fi
}

# What a killed run left behind. Only one command runs at a time, so locks of this
# computer are dead; those of another computer are left to restic, which knows their age.
clear_leftovers() {
  quietly docker rm --force "$BACKUP_CONTAINER"
  rm -rf "$STAGE"
  # shellcheck disable=SC2016  # for the shell in the container
  tools -- sh -c '
    locks=$(restic list locks --no-lock --quiet) || exit
    [ -n "$locks" ] || exit 0
    all=--remove-all
    for lock in $locks; do
      owner=$(restic cat lock "$lock" --no-lock --quiet | jq -r .hostname)
      [ "$owner" = "$(hostname)" ] || all=
    done
    restic unlock --quiet $all >&2'
}

# ----- Making a backup -----

# Hard links: a file that the app deletes meanwhile is still here. No file changes under
# its name, because the server writes each one completely before it gets its name.
link_files() {
  local errors
  # cp complains about files that go while it looks; the ones that matter are in the
  # other pass (see collect).
  if errors=$(LC_ALL=C cp --archive --link --force "$HOME_DIR/files/Attachment" "$STAGE/files/" 2>&1); then
    return 0
  fi
  [ "$(printf '%s\n' "$errors" | grep -vc 'No such file or directory')" = 0 ]
}

collect() { # version
  local version=$1 size running
  PROBLEM=FILES
  [ -d "$HOME_DIR/files/Attachment" ] || return 1
  rm -rf "$STAGE"
  install -d -m 700 "$STAGE" && install -d -m 700 -o "$FILES_UID" -g "$FILES_UID" "$STAGE/files" \
    || return 1
  PROBLEM=DATABASE
  running=$(compose "$version" ps --status running --quiet postgres 2>>"$LOG")
  start_database "$version" || return 1
  size=$(sql "$version" "$DATABASE" "SELECT pg_database_size('$DATABASE') / 1024") || return 1
  if [ "$(df --output=avail -k "$HOME_DIR" | tail -n 1)" -lt $((size + 1024 * 1024)) ]; then
    PROBLEM=LOCAL_FULL
    return 1
  fi
  # Files are saved before their row and deleted after it. So the ones that the dump names
  # were there when it began: the first pass has them, or the second if they are newer.
  PROBLEM=FILES
  link_files || return 1
  TAKEN=$(date +%s)
  PROBLEM=DATABASE
  # Not compressed: then restic finds what has not changed, and compresses it itself.
  dump_database "$version" "$STAGE/database.dump" --compress=0 || return 1
  PROBLEM=FILES
  link_files || return 1
  find "$STAGE/files" -name '.storing_*' -delete
  note_known_problems "$version" || return 1
  printf '%s\n' "VERSION=$version" "NAME=$(cat "$HOME_DIR/releases/$version/VERSION")" \
    >"$STAGE/about" || return 1
  # A server that was stopped on purpose stays stopped.
  [ -n "$running" ] || quietly compose "$version" stop postgres
}

# Records that have no file already now, so that a restore is not blamed for them. People
# go on working: a document that was just deleted is still in the stage, and one that was
# just added is in the folder of the server. What both lack was lost before.
note_known_problems() { # version
  local known=$STAGE/known-problems
  interruptible file_problems "$1" "$DATABASE" "$HOME_DIR/files" "$known" || return 1
  [ -s "$known" ] || return 0
  interruptible file_problems "$1" "$DATABASE" "$STAGE/files" "$STAGE/again" \
    && LC_ALL=C comm -12 "$known" "$STAGE/again" >"$known.both" \
    && mv -f "$known.both" "$known" && rm "$STAGE/again"
}

# The same check as `centermanager_migrate files --check`, one line for each problem.
file_problems() { # version, database, folder of the files, output
  # shellcheck disable=SC2016  # for the shell in the container
  compose "$1" run --rm --no-deps -T --volume "$3:/checked:ro" server sh -c '
    mkdir /tmp/report
    CM_MIGRATE_TARGET_URL=${CM_SERVER_DATABASE_URL%/*}/$0 python -m centermanager_migrate files \
      --check --files-dir /checked --report /tmp/report >&2
    [ $? = 0 ] || [ $? = 2 ] || [ -s /tmp/report/files-report.json ] || exit 1
    python -c "
import json
for item in json.load(open(\"/tmp/report/files-report.json\"))[\"problems\"]:
    print(item[\"kind\"], item[\"id\"], item[\"problem\"])"' "$2" </dev/null 2>>"$LOG" \
    | LC_ALL=C sort >"$4"
}

send() {
  local out=$BACKUP/answer
  tools --mount "type=bind,source=$STAGE,target=/data,readonly" -- \
    restic backup --host centermanager --ignore-ctime --no-scan --quiet /data >>"$LOG" || return 1
  # The backup is complete here; what follows only tidies up and measures.
  note "SUCCESS=$TAKEN"
  tools -- restic forget --host centermanager --group-by '' --quiet \
    --keep-within 2d --keep-daily 7 --keep-weekly 4 --keep-monthly 12 >>"$LOG" \
    || say "  Cảnh báo: chưa bỏ được các bản quá cũ."
  if tools -- restic stats --mode raw-data --json >"$out"; then
    note "STORE_BYTES=$(sed -n 's/.*"total_size":\([0-9]*\).*/\1/p' "$out")"
  fi
  note "FREE_BYTES=$(free_in_store)"
  rm -f "$out"
}

free_in_store() {
  if [ "$(backup_setting KIND)" = folder ]; then
    df --output=avail -B1 "$(backup_setting FOLDER)" | tail -n 1 | xargs
  else
    in_tools -- rclone about drive: --json | tr -d ' \n' | sed -n 's/.*"free":\([0-9]*\).*/\1/p'
  fi
}

check_store() { # all, or nothing for one part
  local part=()
  [ "${1:-}" = all ] || part=(--read-data-subset "$((10#$(date +%V) % CHECK_PARTS + 1))/$CHECK_PARTS")
  [ "${1:-}" != all ] || part=(--read-data)
  if tools -- restic check --quiet "${part[@]}" >"$BACKUP/answer"; then
    note "CHECKED=$(date +%s)" CHECK=ok
    # Only a healthy store is tidied up.
    tools -- restic prune --quiet >>"$LOG" || say "  Cảnh báo: chưa dọn được kho sao lưu."
    return 0
  fi
  if [ "$PROBLEM" = OTHER ]; then
    PROBLEM=damaged
    note "CHECKED=$(date +%s)" CHECK=damaged
  fi
  return 1
}

end_backup() {
  trap '' INT TERM HUP
  rm -rf "$STAGE" "$BACKUP/answer" "$ERRORS"
}

make_backup() { # returns 0 only if a new backup is in the store
  local version checked
  version=$(value "$STATE" CURRENT)
  PROBLEM=OTHER INTERRUPTED=0
  trap 'INTERRUPTED=1' INT TERM HUP
  trap '' PIPE
  if [ -f "$PENDING" ]; then
    PROBLEM=UNFINISHED
  elif prepare_tools \
    && step "Mở kho sao lưu" clear_leftovers \
    && step "Chép database và file đính kèm" collect "$version" \
    && step "Mã hóa và gửi tới nơi lưu" send; then
    PROBLEM=""
  fi
  if [ -n "$PROBLEM" ]; then
    [ "$INTERRUPTED" = 0 ] || PROBLEM=INTERRUPTED
    end_backup
    note "ATTEMPT=$(date +%s)" "RESULT=$PROBLEM"
    return 1
  fi
  note "ATTEMPT=$(date +%s)" RESULT=ok
  checked=$(value "$BACKUP_STATUS" CHECKED)
  if [ $(($(date +%s) - ${checked:-0})) -ge $((CHECK_DAYS * SECONDS_PER_DAY)) ]; then
    step "Kiểm tra kho sao lưu, mỗi tuần một lần" check_store || say "  $(explain "$PROBLEM")"
  fi
  end_backup
}

# ----- The schedule -----

# A copy that only root can change, which stays when the clone is moved or updated.
install_schedule() {
  install -d "$TOOLS/deploy" \
    && install -m 644 "$DEPLOY"/{backup,import,tunnel,check}.sh "$DEPLOY/backup.Dockerfile" "$TOOLS/deploy/" \
    && install -m 755 "$DEPLOY/cm.sh" "$TOOLS/deploy/cm.sh" || return 1
  if [ ! -d /run/systemd/system ]; then
    say "Máy này không có systemd, nên không tự sao lưu theo lịch."
    return 0
  fi
  # `mixed`: the script itself ends the containers and notes what happened.
  printf '%s\n' "[Unit]" "Description=CenterManager: encrypted backup" \
    "Wants=network-online.target" "After=docker.service network-online.target" \
    "" "[Service]" "Type=oneshot" "ExecStart=$TOOLS/deploy/cm.sh backup now" \
    "TimeoutStartSec=12h" "TimeoutStopSec=3min" "KillMode=mixed" "Nice=10" \
    >"$UNITS/centermanager-backup.service" \
    && printf '%s\n' "[Unit]" "Description=CenterManager: four backups a day" \
      "" "[Timer]" "OnCalendar=*-*-* 00/6:20:00" "Persistent=true" \
      "" "[Install]" "WantedBy=timers.target" >"$UNITS/centermanager-backup.timer" \
    && quietly systemctl daemon-reload \
    && quietly systemctl enable --now centermanager-backup.timer
}

turn_schedule_on() {
  save "$BACKUP/settings" "KIND=$(backup_setting KIND)" "FOLDER=$(backup_setting FOLDER)" \
    "MACHINE=$(backup_setting MACHINE)" SCHEDULED=yes \
    && install_schedule || fail "Không cài được lịch sao lưu. Xem $LOG"
}

# After an update of the clone the schedule has to run the new scripts too.
refresh_schedule() {
  [ "$DEPLOY" != "$TOOLS/deploy" ] || return 0
  is_configured && [ "$(backup_setting SCHEDULED)" = yes ] || return 0
  install_schedule || say "Cảnh báo: chưa cập nhật được lịch sao lưu. Xem $LOG"
}

# ----- Setup -----

ask() { # question; the answer is in ANSWER
  say "$1"
  read -r ANSWER || fail "Đã dừng. Chưa thay đổi cài đặt sao lưu."
  ANSWER=$(xargs -0 <<<"$ANSWER")
}

choose_folder_store() {
  local folder
  ask "Đường dẫn đầy đủ tới thư mục trên ổ rời, ví dụ /media/sao-luu/centermanager:"
  folder=${ANSWER%/}
  [[ $folder =~ ^(/[^/,]+)+$ ]] || fail "Cần đường dẫn đầy đủ tới một thư mục, không có dấu phẩy."
  [ -d "$folder" ] || fail "Không có thư mục $folder. Hãy cắm ổ và tạo thư mục trước."
  [[ $folder/ != "$HOME_DIR"/* ]] || fail "Bản sao không được nằm trong thư mục dữ liệu của server."
  if [ "$(on_disk "$folder" SOURCE)" = "$(on_disk "$HOME_DIR" SOURCE)" ]; then
    say "CẢNH BÁO: thư mục này nằm cùng ổ đĩa với dữ liệu. Hỏng ổ là mất cả hai."
  fi
  STORE_KIND=folder STORE_FOLDER=$folder
}

part_of_address() { # name; from ANSWER, decoded
  local found
  found=$(sed -n "s/.*[?&]$1=\([^&#]*\).*/\1/p" <<<"$ANSWER")
  printf '%b' "${found//%/\\x}"
}

connect_drive() {
  local id secret state code answer refresh
  command -v curl >/dev/null || fail "Thiếu curl. Chạy: sudo apt install curl"
  say "Làm trước phần \"Tạo OAuth client\" trong docs/BACKUP_RESTORE_VI.md."
  ask "Client ID:"
  id=$ANSWER
  [[ $id =~ ^[A-Za-z0-9._-]+\.apps\.googleusercontent\.com$ ]] || fail "Client ID phải có đuôi .apps.googleusercontent.com"
  say "Client secret (không hiện khi gõ hoặc dán):"
  read -rs secret || secret=""
  [[ $secret =~ ^[A-Za-z0-9_-]+$ ]] || fail "Client secret không đúng dạng."
  state=$(random_hex)
  say ""
  say "1. Mở địa chỉ sau trên máy bất kỳ có trình duyệt, đăng nhập tài khoản Google giữ bản sao và bấm cho phép:"
  say ""
  say "$GOOGLE_SIGN_IN?response_type=code&access_type=offline&prompt=consent&client_id=$id&redirect_uri=${GOOGLE_RETURN//:/%3A}&scope=${GOOGLE_SCOPE//:/%3A}&state=$state"
  say ""
  say "2. Sau đó trình duyệt báo không mở được trang 127.0.0.1. Đúng như vậy."
  ask "3. Chép toàn bộ địa chỉ trên thanh địa chỉ của trang đó, dán vào đây:"
  [ "$(part_of_address state)" = "$state" ] || fail "Địa chỉ này không phải của lần nối vừa rồi. Hãy chạy lại."
  code=$(part_of_address code)
  [[ $code =~ ^[A-Za-z0-9/._~-]+$ ]] || fail "Google chưa cho phép: trong địa chỉ không có mã. Hãy chạy lại."
  # From standard input, so that no secret is in the list of processes.
  answer=$(printf 'data-urlencode = "%s"\n' "grant_type=authorization_code" "code=$code" \
    "client_id=$id" "client_secret=$secret" "redirect_uri=$GOOGLE_RETURN" \
    | curl --silent --show-error --max-time 60 --config - "$GOOGLE_TOKEN" 2>>"$LOG" | tr -d ' \n')
  refresh=$(sed -n 's/.*"refresh_token":"\([^"]*\)".*/\1/p' <<<"$answer")
  if [ -z "$refresh" ]; then
    fail "Google không cấp quyền ($(sed -n 's/.*"error":"\([a-z_]*\)".*/\1/p' <<<"$answer")). Kiểm lại Client ID, Client secret rồi chạy lại."
  fi
  [[ $answer == *"$GOOGLE_SCOPE"* ]] || fail "Bạn chưa đánh dấu cho phép lưu file vào Drive. Hãy chạy lại."
  # rclone gets the short-lived token itself, because this one has expired.
  (umask 077 && mkdir -p "$STORE_CONFIG/rclone" && printf '%s\n' "[drive]" "type = drive" \
    "client_id = $id" "client_secret = $secret" "scope = drive.file" \
    "token = {\"access_token\":\"none\",\"token_type\":\"Bearer\",\"refresh_token\":\"$refresh\",\"expiry\":\"2020-01-01T00:00:00Z\"}" \
    >"$STORE_CONFIG/rclone/rclone.conf") || fail "Không ghi được $STORE_CONFIG"
  STORE_KIND=drive STORE_FOLDER=""
}

# 32 characters out of 32, so 160 bits; none that look alike.
random_key() { LC_ALL=C tr -dc 'A-HJ-NP-Z2-9' </dev/urandom 2>/dev/null | head -c 32; }

write_key() { (umask 077 && printf '%s\n' "$1" >"$STORE_CONFIG/key"); }

read_key() { ANSWER=${ANSWER//[[:space:]-]/} ANSWER=${ANSWER^^}; }

show_new_key() { # key
  local tries
  say ""
  say "KHÓA MÃ HÓA CỦA BẢN SAO LƯU"
  say ""
  say "    $(sed 's/..../&-/g; s/-$//' <<<"$1")"
  say ""
  say "Cất khóa này NGOÀI máy này ngay bây giờ: trình quản lý mật khẩu, và một bản in cất ở chỗ khác."
  say "MẤT KHÓA THÌ KHÔNG AI MỞ ĐƯỢC BẢN SAO LƯU. Khóa chỉ hiện một lần này."
  for tries in 1 2 3; do
    ask "Mở nơi vừa cất và gõ lại khóa từ đó (không cần dấu gạch):"
    read_key
    [ "$ANSWER" != "$1" ] || return 0
    [ "$tries" = 3 ] || say "Chưa đúng."
  done
  fail "Khóa gõ lại không đúng. Chưa cài sao lưu, khóa trên không dùng nữa. Hãy chạy lại."
}

ask_for_key_of_store() {
  local tries
  say "Nơi này đã có bản sao lưu của CenterManager."
  for tries in 1 2 3; do
    ask "Khóa mã hóa đã cất:"
    read_key
    write_key "$ANSWER"
    tools -- restic cat config --quiet >/dev/null && return
    [ "$PROBLEM" = WRONG_KEY ] || fail "$(explain "$PROBLEM")"
    say "Khóa không đúng."
  done
  fail "Không mở được kho sao lưu. Chưa thay đổi cài đặt sao lưu."
}

command_backup_setup() {
  local key="" scheduled=yes machine
  only_one_command "backup setup"
  recover_if_unfinished
  prepare_tools || fail "Không tải được công cụ sao lưu. Xem $LOG"
  install -d -m 700 "$BACKUP"
  machine=$(value "$BACKUP/settings" MACHINE)
  STORE_CONFIG=$BACKUP/new
  rm -rf "$STORE_CONFIG"
  install -d -m 700 "$STORE_CONFIG" || fail "Không ghi được vào $BACKUP"
  trap 'rm -rf "$BACKUP/new"' EXIT

  ask "Lưu bản sao ở đâu? Gõ 1 cho Google Drive, 2 cho thư mục hoặc ổ rời:"
  case $ANSWER in
    1) connect_drive ;;
    2) choose_folder_store ;;
    *) fail "Hãy gõ 1 hoặc 2." ;;
  esac
  save "$STORE_CONFIG/settings" "KIND=$STORE_KIND" "FOLDER=$STORE_FOLDER" \
    "MACHINE=${machine:-centermanager-$(random_hex | cut -c1-12)}" || fail "Không ghi được vào $BACKUP"

  # With the key of this computer, or with a new one that opens nothing yet.
  if [ -s "$BACKUP/key" ]; then
    cp "$BACKUP/key" "$STORE_CONFIG/key" && chmod 600 "$STORE_CONFIG/key" || fail "Không đọc được khóa."
  else
    key=$(random_key)
    [ "${#key}" = 32 ] && write_key "$key" || fail "Không tạo được khóa."
  fi
  quietly docker rm --force "$BACKUP_CONTAINER"
  if tools -- restic cat config --quiet >/dev/null; then
    say "Kho sao lưu đã có, dùng lại khóa của máy này."
    [ "$(value "$BACKUP/settings" SCHEDULED)" != no ] || scheduled=no
  elif [ "$PROBLEM" = WRONG_KEY ]; then
    ask_for_key_of_store
    # This may be a new computer: its empty database must not become the newest backup.
    scheduled=no
  elif [ "$PROBLEM" = NO_STORE ]; then
    [ "$STORE_KIND" != folder ] || [ -z "$(ls -A "$STORE_FOLDER")" ] \
      || fail "Thư mục $STORE_FOLDER đang có file khác. Hãy chọn một thư mục trống."
    if [ -n "$key" ]; then
      show_new_key "$key"
    else
      say "Dùng lại khóa mã hóa đã cất trước đây."
    fi
    tools -- restic init --quiet >>"$LOG" || fail "Không tạo được kho sao lưu. $(explain "$PROBLEM")"
  else
    fail "$(explain "$PROBLEM")"
  fi

  save "$STORE_CONFIG/settings" "KIND=$STORE_KIND" "FOLDER=$STORE_FOLDER" \
    "MACHINE=$(backup_setting MACHINE)" "SCHEDULED=$scheduled" \
    && rm -rf "$BACKUP/rclone" "$BACKUP/cache" \
    && { [ "$STORE_KIND" = folder ] || mv "$STORE_CONFIG/rclone" "$BACKUP/rclone"; } \
    && mv -f "$STORE_CONFIG/key" "$BACKUP/key" && mv -f "$STORE_CONFIG/settings" "$BACKUP/settings" \
    && sync "$BACKUP" || fail "Không ghi được vào $BACKUP. Hãy chạy lại."
  STORE_CONFIG=$BACKUP
  if [ "$scheduled" = no ]; then
    say "Đã nối với kho sao lưu. Máy này CHƯA tự sao lưu, để dữ liệu ở đây không thành bản mới nhất."
    say "Xem các bản:        sudo deploy/cm.sh backup list"
    say "Khôi phục một bản:  sudo deploy/cm.sh restore <bản>   (sau đó máy này tự sao lưu)"
    return
  fi
  turn_schedule_on
  say "Đã cài. Mỗi ngày máy tự sao lưu 4 lần. Đang chép bản đầu tiên, có thể lâu nếu nhiều file..."
  make_backup || fail "Chưa có bản sao lưu nào. $(explain "$PROBLEM")"
  say "Xong. Hãy khôi phục thử: sudo deploy/cm.sh restore --test"
}

# ----- Commands -----

command_backup() {
  local name=${1:-}
  [ $# -le 1 ] || name=""
  case $name in
    setup | now | list | check) ;;
    *) fail "Cách dùng: sudo deploy/cm.sh backup setup | now | list | check" ;;
  esac
  require_docker
  require_installed
  [ "$name" = setup ] || require_configured
  "command_backup_$name"
}

command_backup_now() {
  only_one_command "backup now"
  if [ "$(backup_setting SCHEDULED)" != yes ]; then
    say "Máy này vừa nối với kho sao lưu của một server đã có và chưa khôi phục bản nào."
    say "Nếu sao lưu bây giờ, dữ liệu ĐANG CÓ TRÊN MÁY NÀY thành bản mới nhất."
    ask "Gõ $BACKUP_CONFIRMATION rồi Enter để tiếp tục, gõ gì khác để thôi:"
    [ "$ANSWER" = "$BACKUP_CONFIRMATION" ] || fail "Đã hủy. Chưa thay đổi gì."
    turn_schedule_on
  fi
  make_backup || fail "Chưa sao lưu được. $(explain "$PROBLEM")
Các bản sao lưu cũ không bị ảnh hưởng, server vẫn chạy. Lần sau theo lịch sẽ tự thử lại."
  say "Xong. Đã có bản sao lưu lúc $(at_time "$(value "$BACKUP_STATUS" SUCCESS)")."
}

snapshots() { # prints "id time" for each, the oldest first
  # shellcheck disable=SC2016  # for the shell in the container
  tools -- sh -c 'restic snapshots --host centermanager --json --no-lock >/tmp/found || exit
    jq -r "sort_by(.time)[] | [.short_id, (.time | sub(\"[.].*\"; \"\") | sub(\"T\"; \" \"))] | join(\" \")" /tmp/found'
}

command_backup_list() {
  local found
  only_one_command "backup list"
  prepare_tools || fail "Không tải được công cụ sao lưu. Xem $LOG"
  snapshots >"$BACKUP/answer" || fail "$(explain "$PROBLEM")"
  found=$(cat "$BACKUP/answer")
  rm -f "$BACKUP/answer"
  [ -n "$found" ] || { say "Chưa có bản sao lưu nào."; return; }
  say "Bản       Thời điểm"
  say "$found"
}

command_backup_check() {
  only_one_command "backup check"
  trap 'INTERRUPTED=1' INT TERM HUP
  prepare_tools || fail "Không tải được công cụ sao lưu. Xem $LOG"
  if step "Mở kho sao lưu" clear_leftovers \
    && step "Đọc lại và kiểm tra toàn bộ kho, có thể lâu" check_store all; then
    end_backup
    say "Xong. Kho sao lưu nguyên vẹn."
    return
  fi
  end_backup
  fail "$(explain "$PROBLEM")"
}

backup_lines_of_status() {
  local success result attempt store free sizes
  if ! is_configured; then
    say "Sao lưu ra ngoài:  CHƯA CÀI. Chạy: sudo deploy/cm.sh backup setup"
    return
  fi
  success=$(value "$BACKUP_STATUS" SUCCESS) result=$(value "$BACKUP_STATUS" RESULT)
  attempt=$(value "$BACKUP_STATUS" ATTEMPT)
  store=$(value "$BACKUP_STATUS" STORE_BYTES) free=$(value "$BACKUP_STATUS" FREE_BYTES)
  if [ -n "$success" ]; then
    sizes=${store:+; kho dùng $(readable_size "$store")}${free:+; nơi lưu còn trống $(readable_size "$free")}
    say "Sao lưu ra ngoài:  $(at_time "$success")$sizes"
  else
    say "Sao lưu ra ngoài:  chưa có bản nào"
  fi
  if [ $(($(date +%s) - ${success:-0})) -gt "$SECONDS_PER_DAY" ]; then
    say "CẢNH BÁO: đã quá 24 giờ chưa sao lưu được ra ngoài máy."
  fi
  [ "$(backup_setting SCHEDULED)" = yes ] || say "CẢNH BÁO: máy này chưa tự sao lưu, hãy khôi phục một bản trước."
  [ -z "$result" ] || [ "$result" = ok ] || say "Lần sao lưu $(at_time "$attempt") bị lỗi: $(explain "$result")"
  [ "$(value "$BACKUP_STATUS" CHECK)" != damaged ] || say "CẢNH BÁO: $(explain damaged)"
}

# ----- Restoring -----

fetch() { # snapshot
  rm -rf "$FETCHED"
  install -d -m 700 "$FETCHED" || return 1
  tools --mount "type=bind,source=$FETCHED,target=/restored" -- \
    restic restore "$1:/data" --target /restored --verify --quiet >>"$LOG"
}

require_space_for() { # snapshot, version
  local size database
  tools -- restic stats "$1" --mode restore-size --json --no-lock >"$BACKUP/answer" || return 1
  size=$(sed -n 's/.*"total_size":\([0-9]*\).*/\1/p' "$BACKUP/answer")
  rm -f "$BACKUP/answer"
  database=$(sql "$2" "$DATABASE" "SELECT pg_database_size('$DATABASE')") || return 1
  PROBLEM=LOCAL_FULL
  # The files, a database that is at most as large again, a dump of the present one, and 1 GB.
  [ "$(df --output=avail -B1 "$HOME_DIR" | tail -n 1)" -gt $((size * 2 + database + 1024 * 1024 * 1024)) ]
}

rows_in_dump() { # version, file
  compose "$1" exec -T postgres pg_restore --data-only --file=- <"$2" 2>>"$LOG" | LC_ALL=C awk '
    inside && $0 == "\\." { print name, rows; inside = 0; next }
    inside { rows++; next }
    /^COPY public\..* FROM stdin;$/ {
      name = $2; sub(/^public\./, "", name); gsub(/"/, "", name); rows = 0; inside = 1
    }' | LC_ALL=C sort
}

rows_in_database() { # version, database
  sql "$1" "$2" "SELECT table_name || ' ' || (xpath('/row/n/text()', query_to_xml(format(
    'SELECT count(*) AS n FROM public.%I', table_name), false, true, '')))[1]::text
    FROM information_schema.tables WHERE table_schema = 'public' AND table_type = 'BASE TABLE'" \
    | LC_ALL=C sort
}

has_every_row() { # version
  rows_in_dump "$1" "$FETCHED/database.dump" >"$FETCHED/rows" && [ -s "$FETCHED/rows" ] \
    && rows_in_database "$1" "$RESTORED" | cmp --silent - "$FETCHED/rows"
}

migrate_restored() { # version
  migrate "$1" "$RESTORED" && return
  say "  Bản sao lưu này thuộc phiên bản $(value "$FETCHED/about" NAME). Nếu server ở bản cũ hơn, hãy chạy trước:"
  say "  sudo deploy/cm.sh update $(value "$FETCHED/about" VERSION | cut -c1-12)"
  return 1
}

has_every_file() { # version
  local lost known
  interruptible file_problems "$1" "$RESTORED" "$FETCHED/files" "$FETCHED/problems" || return 1
  lost=$(LC_ALL=C comm -13 "$FETCHED/known-problems" "$FETCHED/problems" | tee -a "$LOG" | wc -l)
  known=$(wc -l <"$FETCHED/known-problems")
  [ "$known" = 0 ] || say "  Lưu ý: $known bản ghi đã thiếu hoặc sai file từ trước khi sao lưu."
  [ "$lost" = 0 ] || say "  Thiếu hoặc sai file của $lost bản ghi."
  [ "$lost" = 0 ]
}

# Everything that can go wrong with a backup shows here, before any present data changes.
fetch_and_check() { # snapshot, version
  PROBLEM=OTHER
  step "Mở kho sao lưu" clear_leftovers \
    && start_database "$2" \
    && require_space_for "$1" "$2" \
    && PROBLEM=OTHER \
    && step "Tải bản sao và giải mã" fetch "$1" \
    && PROBLEM=OTHER \
    && step "Nạp database vào chỗ tạm" load_database "$2" "$FETCHED/database.dump" \
    && step "So số dòng của từng bảng" has_every_row "$2" \
    && step "Cập nhật cấu trúc database" migrate_restored "$2" \
    && step "Kiểm tra từng file đính kèm" has_every_file "$2"
}

drop_restored() { # version
  sql "$1" postgres "DROP DATABASE IF EXISTS $RESTORED WITH (FORCE)" >/dev/null
  rm -rf "$FETCHED" "$STAGE" "$ERRORS" "$BACKUP/answer" "$IMPORT"
}

command_restore() {
  local wanted=${1:-} version found id taken kept
  [ $# = 1 ] && [[ $wanted =~ ^(--test|latest|[0-9a-f]{8})$ ]] \
    || fail "Cách dùng: sudo deploy/cm.sh restore --test | latest | <bản>
Xem các bản bằng: sudo deploy/cm.sh backup list"
  require_docker
  require_installed
  require_configured
  only_one_command "restore $wanted"
  recover_if_unfinished
  prepare_tools || fail "Không tải được công cụ sao lưu. Xem $LOG"
  version=$(value "$STATE" CURRENT)
  snapshots >"$BACKUP/answer" || fail "$(explain "$PROBLEM")"
  found=$(tail -n 1 "$BACKUP/answer")
  [[ $wanted =~ ^(--test|latest)$ ]] || found=$(grep "^$wanted " "$BACKUP/answer")
  [ -n "$found" ] || fail "Không có bản sao lưu này. Xem: sudo deploy/cm.sh backup list"
  id=${found%% *} taken=${found#* }

  if [ "$wanted" = --test ]; then
    say "Khôi phục thử bản $id lúc $taken vào chỗ tạm. Dữ liệu đang chạy không bị đụng tới."
    trap 'INTERRUPTED=1' INT TERM HUP
    if fetch_and_check "$id" "$version"; then
      kept=$(awk '{ rows += $2 } END { print NR " bảng, " rows " dòng" }' "$FETCHED/rows")
      kept="$kept, $(find "$FETCHED/files" -type f | wc -l) file"
      trap '' INT TERM HUP
      drop_restored "$version"
      note "TESTED=$(date +%s)"
      say "Xong. Bản sao lưu dùng được: $kept."
      return
    fi
    trap '' INT TERM HUP
    drop_restored "$version"
    [ "$INTERRUPTED" = 0 ] || PROBLEM=INTERRUPTED
    fail "Khôi phục thử không thành công. $(explain "$PROBLEM")"
  fi

  say "Khôi phục bản $id lúc $taken."
  say "MỌI DỮ LIỆU NHẬP SAU THỜI ĐIỂM ĐÓ SẼ KHÔNG CÒN TRONG APP: học sinh, điểm danh, thu chi, file, tài khoản..."
  ask "Gõ $CONFIRMATION rồi Enter để tiếp tục, gõ gì khác để thôi:"
  [ "$ANSWER" = "$CONFIRMATION" ] || fail "Đã hủy. Chưa thay đổi gì."
  trap 'INTERRUPTED=1' INT TERM HUP
  if ! fetch_and_check "$id" "$version"; then
    trap '' INT TERM HUP
    drop_restored "$version"
    [ "$INTERRUPTED" = 0 ] || PROBLEM=INTERRUPTED
    fail "Không khôi phục được. $(explain "$PROBLEM")
Dữ liệu đang có không thay đổi, server vẫn chạy."
  fi
  replace_data restore "$version" "Thay dữ liệu bằng bản sao lưu" put_restored_data_in_place \
    || fail "Khôi phục không thành công, dữ liệu vẫn như trước khi chạy lệnh."
  say "Xong. Server chạy với dữ liệu lúc $taken."
  say "Dữ liệu ngay trước khi khôi phục được giữ ở $DUMP và ${DUMP%.dump}-files"
  if [ "$(backup_setting SCHEDULED)" != yes ]; then
    turn_schedule_on
    say "Từ bây giờ máy này tự sao lưu 4 lần mỗi ngày. Đừng để máy cũ chạy tiếp cùng kho."
  fi
}

put_restored_data_in_place() { # version
  local kept=${DUMP%.dump}-files
  swap_database "$1" && mv "$HOME_DIR/files" "$kept" && mv "$FETCHED/files" "$HOME_DIR/files" \
    && sync "$HOME_DIR" "$HOME_DIR/backups"
}

# Undo the exchange of the files, as far as it got.
put_files_back() { # where to keep the present ones, or nothing
  local kept=${DUMP%.dump}-files
  [ -d "$kept" ] || return 0
  if [ -d "$HOME_DIR/files" ]; then
    if [ -n "$1" ]; then mv "$HOME_DIR/files" "$1"; else rm -rf "$HOME_DIR/files"; fi || return 1
  fi
  mv "$kept" "$HOME_DIR/files" && sync "$HOME_DIR"
}
