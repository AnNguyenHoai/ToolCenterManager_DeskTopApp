#!/usr/bin/env bash
# Install and run the real CenterManager server on Ubuntu. Guide: docs/DEPLOY_SERVER_VI.md
#
# Everything lives in one folder, /srv/centermanager unless `install` was given another;
# $CONFIG remembers which one, and on which disk it is:
#   .env        the secrets and settings, mode 600
#   postgres/   the database            files/      attached files, owned by uid 10001
#   backups/    dumps made here         releases/   the code of the kept versions
#   compose.d/  own compose files       logs/       what docker said to these commands
#   state       the running version and the one before it
#   pending     exists only while the version or all data is being changed
#   backup/     backups outside this computer, see backup.sh
#   import/     the data of the old app on its way in, see import.sh
#   tunnel/     the way out to the Internet, see tunnel.sh
#
# A change of version, or of all data by a restore or an import, writes each stage to "pending" before it begins. Whatever ends it
# early, a failure, Ctrl+C, a closed terminal or a power cut, `recover` reads that file
# and puts the old version and its data back.

set -uo pipefail

# Settings come from .env alone; a variable of the caller would silently win over it.
unset "${!CM_@}" "${!COMPOSE_@}"
readonly CONFIG=/etc/centermanager.conf DEFAULT_FOLDER=/srv/centermanager
readonly FILES_UID=10001 DATABASE=centermanager PROJECT=centermanager
readonly CHECK=centermanager-check
readonly CONFIRMATION="KHOI PHUC"
readonly HEALTH_SECONDS=180 KEPT_DUMPS=5 NEEDED_GB=10
CLONE=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
readonly CLONE DEPLOY=$CLONE/deploy
INTERRUPTED=0
# shellcheck source-path=SCRIPTDIR
. "$DEPLOY/backup.sh"
# shellcheck source-path=SCRIPTDIR
. "$DEPLOY/import.sh"
# shellcheck source-path=SCRIPTDIR
. "$DEPLOY/tunnel.sh"
# shellcheck source-path=SCRIPTDIR
. "$DEPLOY/check.sh"

use_folder() {
  HOME_DIR=$1
  ENV_FILE=$HOME_DIR/.env STATE=$HOME_DIR/state PENDING=$HOME_DIR/pending
  LOG=$HOME_DIR/logs/cm.log
  use_backup_folder
  use_import_folder
  use_tunnel_folder
}

# ----- Messages -----

# The terminal may be gone while data is being put back, and that must not stop it.
say() { printf '%s\n' "$*" 2>/dev/null || true; }
fail() { printf '\nLỖI: %s\n' "$*" >&2 2>/dev/null || true; exit 1; }
see_log() { say "  Chi tiết nằm trong $LOG"; }

# ----- Small files that survive a power cut -----

value() { [ -f "$1" ] && sed -n "s/^$2=//p" "$1" | head -n 1; }

save() { # file, lines...
  local file=$1
  shift
  (umask 077 && printf '%s\n' "$@" >"$file.new") \
    && sync "$file.new" && mv -f "$file.new" "$file" && sync "$HOME_DIR"
}

set_stage() {
  save "$PENDING" "STAGE=$1" "OPERATION=$OPERATION" "FROM=$FROM" "TO=$TO" \
    "DUMP=$DUMP" "FROM_SCHEMA=$FROM_SCHEMA"
}

# ----- The disk below the data -----

nearest_folder() { # path that may not exist yet
  local path=$1
  while [ ! -d "$path" ]; do path=$(dirname "$path"); done
  printf '%s\n' "$path"
}

on_disk() { findmnt --noheadings --output "$2" --target "$(nearest_folder "$1")" | tail -n 1 | xargs; }

free_gb() { echo $(($(df --output=avail -k "$(nearest_folder "$1")" | tail -n 1) / 1024 / 1024)); }

# Every folder in which this Docker keeps images: its own, or that of containerd.
folders_of_docker() {
  local details
  details=$(docker info --format '{{.DockerRootDir}} {{.DriverStatus}}')
  echo "${details%% *}"
  if [[ $details == *io.containerd.snapshotter* ]]; then
    sed -n "s/^root *= *[\"']\(.*\)[\"'].*/\1/p" /etc/containerd/config.toml 2>/dev/null | grep . \
      || echo /var/lib/containerd
  fi
}

low_space() { # one line for every place with too little
  local folder free
  { echo "$HOME_DIR"; folders_of_docker; } | while read -r folder; do
    free=$(free_gb "$folder")
    [ "$free" -ge "$NEEDED_GB" ] || echo "  $folder: còn $free GB, cần ít nhất $NEEDED_GB GB"
  done
}

require_free_space() {
  local low
  low=$(low_space)
  [ -z "$low" ] || fail "Ổ đĩa không đủ chỗ trống. Chưa thay đổi gì.
$low"
}

# PostgreSQL and the private folders need real Linux owners and permissions.
require_linux_disk() {
  local parent type probe seen
  parent=$(nearest_folder "$HOME_DIR")
  type=$(on_disk "$HOME_DIR" FSTYPE)
  case $type in
    ntfs* | fuseblk | vfat | msdos | exfat) seen="" ;;
    *)
      probe=$(mktemp -d "$parent/.cm-check.XXXXXX") || fail "Không ghi được vào $parent. Chưa thay đổi gì."
      seen=$(chown "$FILES_UID" "$probe" 2>/dev/null && chmod 710 "$probe" && stat -c '%u %a' "$probe")
      rmdir "$probe"
      ;;
  esac
  [ "$seen" = "$FILES_UID 710" ] || fail "Phân vùng chứa $HOME_DIR có hệ tệp ${type:-lạ}, không giữ được quyền và chủ sở hữu file của Linux.
Hãy dùng phân vùng ext4. Chưa thay đổi gì."
}

# Without its partition the folder would look empty, or like a new installation.
require_same_disk() {
  local mount disk now
  mount=$(value "$CONFIG" MOUNT) disk=$(value "$CONFIG" DISK) now=$(on_disk "$HOME_DIR" UUID)
  if [ "$(on_disk "$HOME_DIR" TARGET)" != "$mount" ] \
    || { [ -n "$disk" ] && [ -n "$now" ] && [ "$disk" != "$now" ]; }; then
    fail "Phân vùng chứa dữ liệu chưa được gắn vào $mount, nên không thấy dữ liệu ở $HOME_DIR.
Dữ liệu không mất. Gắn lại phân vùng (sudo mount $mount), rồi chạy: sudo deploy/cm.sh start"
  fi
}

# ----- Docker -----

# In a session of its own, so that Ctrl+C never stops a step half-way.
compose() { # version, arguments...
  local version=$1 file files
  shift
  files=(-f "$HOME_DIR/releases/$version/deploy/compose.yml")
  for file in "$HOME_DIR"/compose.d/*.yml; do
    [ -f "$file" ] || continue
    [ "$file" = "$TUNNEL_COMPOSE" ] && [ -n "${WITHOUT_TUNNEL:-}" ] || files+=(-f "$file")
  done
  CM_HOME=$HOME_DIR CM_COMMIT=$version setsid --wait \
    docker compose --project-name "$PROJECT" --env-file "$ENV_FILE" "${files[@]}" "$@"
}

quietly() { "$@" </dev/null >>"$LOG" 2>&1; }

sql() { # version, database, statement...
  local version=$1 database=$2 statement arguments=()
  shift 2
  for statement in "$@"; do arguments+=(-c "$statement"); done
  compose "$version" exec -T postgres \
    psql -X -q -t -A -v ON_ERROR_STOP=1 -U centermanager -d "$database" "${arguments[@]}" \
    </dev/null 2>>"$LOG"
}

schema_of_database() { sql "$1" "$DATABASE" "SELECT version_num FROM alembic_version"; }

start_database() { quietly compose "$1" up --detach --wait --wait-timeout "$HEALTH_SECONDS" postgres; }

stop_server() { quietly compose "$1" rm --stop --force server; }

start_server() {
  quietly compose "$1" up --detach --wait --wait-timeout "$HEALTH_SECONDS" server || return 1
  # Services of compose.d must not decide whether a version is good.
  if compgen -G "$HOME_DIR/compose.d/*.yml" >/dev/null; then
    quietly compose "$1" up --detach || say "  Cảnh báo: có dịch vụ trong compose.d chưa chạy được."
  fi
}

# Containers of an interrupted migration or check.
remove_temporary_containers() {
  local found
  found=$(docker ps --all --quiet --filter "label=com.docker.compose.project=$PROJECT" \
    --filter "label=com.docker.compose.oneoff=True") || return 1
  [ -z "$found" ] || quietly docker rm --force $found
}

# A signal ends only the waiting for a command, so its containers are ended here.
interruptible() { # command...
  local job code
  "$@" &
  job=$!
  wait "$job"
  code=$?
  [ "$INTERRUPTED" = 1 ] || return "$code"
  while
    quietly docker stop --time 20 "$BACKUP_CONTAINER"
    remove_temporary_containers
    kill -0 "$job" 2>/dev/null
  do sleep 1; done
  return 1
}

migrate() { # version, database if not the real one
  # The address with the password is known in the container only.
  # shellcheck disable=SC2016
  interruptible quietly compose "$1" run --rm --no-deps -T server sh -c \
    'CM_SERVER_DATABASE_URL=${CM_SERVER_DATABASE_URL%/*}/$0 exec alembic -c alembic_server.ini upgrade head' \
    "${2:-$DATABASE}"
}

# The new version runs without a port and out of the tunnel's reach, so nobody can save
# anything before it is accepted.
check_version() { # version
  local waited=0 health
  WITHOUT_TUNNEL=1 quietly compose "$1" run --detach --no-deps --name "$CHECK" server || return 1
  while [ "$waited" -lt "$HEALTH_SECONDS" ] && [ "$INTERRUPTED" = 0 ]; do
    health=$(docker inspect --format '{{.State.Status}}/{{.State.Health.Status}}' "$CHECK" 2>>"$LOG")
    case $health in
      running/healthy) remove_temporary_containers; return ;;
      running/starting) ;;
      *) break ;;
    esac
    sleep 1
    waited=$((waited + 1))
  done
  quietly docker logs --tail 100 "$CHECK"
  return 1
}

# ----- Dumps -----

dump_database() { # version, file, option of pg_dump
  (umask 077 && compose "$1" exec -T postgres \
    pg_dump -U centermanager --format=custom ${3:+"$3"} "$DATABASE" </dev/null >"$2.partial" 2>>"$LOG") \
    && compose "$1" exec -T postgres pg_restore --list <"$2.partial" >/dev/null 2>>"$LOG" \
    && sync "$2.partial" && mv "$2.partial" "$2" && sync "$(dirname "$2")"
}

# Into a second database first; the two change names in one transaction.
restore_database() { load_database "$1" "$2" && swap_database "$1"; } # version, file

create_second_database() { # version
  sql "$1" postgres "DROP DATABASE IF EXISTS $RESTORED WITH (FORCE)" \
    "CREATE DATABASE $RESTORED TEMPLATE template0" >/dev/null
}

load_database() { # version, file
  [ -s "$2" ] || { say "  Không thấy bản dự phòng $2"; return 1; }
  create_second_database "$1" || return 1
  compose "$1" exec -T postgres pg_restore -U centermanager -d "$RESTORED" \
    --exit-on-error --single-transaction <"$2" 2>&1 | without_names >>"$LOG"
}

swap_database() { # version
  sql "$1" postgres "DROP DATABASE IF EXISTS ${DATABASE}_replaced WITH (FORCE)" \
    "SELECT pg_terminate_backend(pid, 10000) FROM pg_stat_activity WHERE datname IN ('$DATABASE', '$RESTORED')" \
    "BEGIN; ALTER DATABASE $DATABASE RENAME TO ${DATABASE}_replaced; ALTER DATABASE $RESTORED RENAME TO $DATABASE; COMMIT" \
    "DROP DATABASE ${DATABASE}_replaced WITH (FORCE)" >/dev/null
}

require_space() { # version
  local size free
  size=$(sql "$1" "$DATABASE" "SELECT pg_database_size('$DATABASE') / 1024") \
    || fail "Không đọc được database. Xem $LOG"
  free=$(df --output=avail -k "$HOME_DIR" | tail -n 1)
  # A dump, a restored copy, and 1 GB in which the server goes on.
  [ "$free" -gt $((size * 2 + 1024 * 1024)) ] \
    || fail "Ổ đĩa không đủ chỗ để chép dự phòng. Chưa thay đổi gì."
}

# ----- Versions -----

as_owner_of_clone() {
  local owner
  owner=$(stat -c %u "$CLONE")
  if [ "$owner" = 0 ]; then
    "$@"
  else
    # Git refuses a clone of another user, and root must leave no files in it.
    setpriv --reuid "$owner" --regid "$(stat -c %g "$CLONE")" --clear-groups \
      env HOME="$(getent passwd "$owner" | cut -d: -f6)" "$@"
  fi
}

in_clone() { as_owner_of_clone git -C "$CLONE" "$@"; }

find_version() { # tag or commit
  local name=$1 found
  if [[ $name =~ ^[0-9a-f]{7,40}$ ]]; then
    found=$(in_clone rev-parse --verify --quiet "$name^{commit}")
  else
    found=$(in_clone rev-parse --verify --quiet "refs/tags/$name^{commit}")
  fi
  [ -n "$found" ] && printf '%s\n' "$found"
}

# The committed code and its image; the running server is not touched.
prepare_version() { # version
  local version=$1 folder=$HOME_DIR/releases/$1
  # An installation from before the backups has no such folder, and compose makes none.
  install -d -m 755 "$HOME_DIR/backup-status" || fail "Không tạo được thư mục trong $HOME_DIR"
  if [ ! -d "$folder" ]; then
    in_clone cat-file -e "$version:CenterManager/deploy/compose.yml" 2>/dev/null \
      || fail "Bản ${version:0:12} chưa có bộ cài server (thư mục deploy)."
    rm -rf "$folder.new"
    (umask 022 && mkdir "$folder.new") || fail "Không tạo được thư mục $folder"
    # From the top folder: git archive would look for the paths below the current one.
    as_owner_of_clone git -C "$CLONE/.." archive "$version:CenterManager" deploy src migrations VERSION alembic.ini alembic_server.ini requirements-server.txt \
      | tar -x --no-same-owner -C "$folder.new" && mv "$folder.new" "$folder" \
      || fail "Không lấy được mã nguồn của bản ${version:0:12}."
  fi
  if ! docker image inspect "centermanager-server:$version" >/dev/null 2>&1; then
    say "Đang tạo bản ${version:0:12}, lần đầu có thể mất vài phút..."
    if ! quietly docker build --file "$folder/deploy/Dockerfile" \
      --tag "centermanager-server:$version" "$folder"; then
      see_log
      fail "Không tạo được bản ${version:0:12}. Server đang chạy không bị ảnh hưởng."
    fi
  fi
}

name_of_version() {
  printf '%s (%s)' "$(cat "$HOME_DIR/releases/$1/VERSION" 2>/dev/null)" "${1:0:12}"
}

remove_old_versions() {
  local current previous kept folder version file
  current=$(value "$STATE" CURRENT)
  previous=$(value "$STATE" PREVIOUS)
  kept=$(value "$STATE" PREVIOUS_DUMP)
  for folder in "$HOME_DIR"/releases/*; do
    version=$(basename "$folder")
    if [ "$version" != "$current" ] && [ "$version" != "$previous" ]; then
      rm -rf "$folder"
      quietly docker image rm "centermanager-server:$version"
    fi
  done
  find "$HOME_DIR/backups" -name 'cm-*.dump' | sort -r | tail -n +$((KEPT_DUMPS + 1)) \
    | while read -r file; do
      [ "$file" = "$kept" ] || rm -f "$file"
    done
}

# ----- Changing the version -----

step() { # what to say, command...
  [ "$INTERRUPTED" = 0 ] || return 1
  say "- $1"
  shift
  "$@" && [ "$INTERRUPTED" = 0 ]
}

name_dump() { DUMP=$HOME_DIR/backups/cm-$(date +%Y%m%d-%H%M%S)-${FROM:0:12}.dump; }

change_version() { # update|rollback, version, dump to go back to or nothing
  local wanted=$3
  OPERATION=$1 TO=$2 FROM=$(value "$STATE" CURRENT)
  start_database "$FROM" || fail "PostgreSQL không chạy. Xem $LOG"
  require_space "$FROM"
  FROM_SCHEMA=$(schema_of_database "$FROM") || fail "Không đọc được database. Xem $LOG"
  name_dump
  trap 'INTERRUPTED=1' INT TERM HUP
  trap '' PIPE
  set_stage stopped || fail "Không ghi được vào $HOME_DIR. Chưa thay đổi gì."
  if step "Dừng server" stop_server "$FROM" \
    && step "Chép dự phòng database" dump_database "$FROM" "$DUMP" \
    && set_stage changing \
    && if [ "$OPERATION" = update ]; then
      step "Cập nhật cấu trúc database" migrate "$TO"
    elif [ -n "$wanted" ]; then
      step "Khôi phục database về lúc trước khi nâng cấp" restore_database "$FROM" "$wanted"
    fi \
    && step "Chạy thử bản $(name_of_version "$TO")" check_version "$TO" \
    && set_stage switched; then
    open_server && return
  fi
  give_up
}

open_server() {
  # From here on people may save data in the new version, so nothing turns back lightly.
  trap '' INT TERM HUP
  say "- Mở server cho mọi người dùng"
  start_server "$TO" && finish_change
}

give_up() {
  if [ "$INTERRUPTED" = 1 ]; then
    say "Đã bị ngắt giữa chừng."
  else
    say "Bước trên bị lỗi."
    see_log
  fi
  recover
}

# Exchange all data for what was prepared and checked in the second database.
replace_data() { # restore|import, version, what to say, command that puts it in place
  local label=$3 put_in_place=$4
  OPERATION=$1 FROM=$2 TO=$2
  FROM_SCHEMA=$(schema_of_database "$FROM") || fail "Không đọc được database. Xem $LOG"
  name_dump
  trap '' PIPE
  set_stage stopped || fail "Không ghi được vào $HOME_DIR. Chưa thay đổi gì."
  if step "Dừng server" stop_server "$FROM" \
    && step "Chép dự phòng dữ liệu đang có" dump_database "$FROM" "$DUMP" \
    && set_stage changing \
    && step "$label" "$put_in_place" "$FROM" \
    && step "Chạy thử với dữ liệu mới" check_version "$TO" \
    && set_stage switched; then
    open_server && return
  fi
  give_up
}

finish_change() {
  if [ "$OPERATION" = restore ]; then
    # The version stays, and with it what `rollback` can go back to.
    drop_restored "$TO"
    find "$HOME_DIR/backups" -maxdepth 1 -name 'cm-*-files' ! -path "${DUMP%.dump}-files" -exec rm -rf {} +
  elif [ "$OPERATION" = import ]; then
    drop_restored "$TO"
  elif [ "$OPERATION" = update ]; then
    save "$STATE" "CURRENT=$TO" "SINCE=$(date '+%Y-%m-%d %H:%M')" \
      "PREVIOUS=$FROM" "PREVIOUS_DUMP=$DUMP" "PREVIOUS_SCHEMA=$FROM_SCHEMA"
  else
    save "$STATE" "CURRENT=$TO" "SINCE=$(date '+%Y-%m-%d %H:%M')"
  fi || fail "Không ghi được vào $HOME_DIR."
  rm -f "$PENDING"
  remove_old_versions
}

# Finish or undo what "pending" describes. Returns 0 only if the new version stays.
recover() {
  local stage new_files="" unfinished="Chưa đưa được server về bản cũ. Dữ liệu cũ còn trong bản dự phòng.
Sửa nguyên nhân rồi chạy lại: sudo deploy/cm.sh start"
  trap '' INT TERM HUP PIPE
  stage=$(value "$PENDING" STAGE)
  OPERATION=$(value "$PENDING" OPERATION) FROM=$(value "$PENDING" FROM)
  TO=$(value "$PENDING" TO) DUMP=$(value "$PENDING" DUMP)
  FROM_SCHEMA=$(value "$PENDING" FROM_SCHEMA)
  remove_temporary_containers || fail "$unfinished"
  if [ "$stage" = switched ]; then
    if start_server "$TO"; then
      finish_change
      return 0
    fi
    stop_server "$TO"
  fi
  say "Đang đưa server về bản $(name_of_version "$FROM")..."
  start_database "$FROM" || fail "$unfinished"
  if [ "$stage" = switched ]; then
    # Somebody may have saved something in the new version.
    dump_database "$FROM" "${DUMP%.dump}-moi.dump" || fail "$unfinished"
    # From here on only going back is right, also for a command that has to finish this.
    set_stage changing || fail "$unfinished"
  fi
  if [ "$OPERATION" = restore ]; then
    [ "$stage" != switched ] || new_files=${DUMP%.dump}-moi-files
    put_files_back "$new_files" || fail "$unfinished"
  fi
  if [ "$stage" != stopped ]; then
    restore_database "$FROM" "$DUMP" || fail "$unfinished"
    # Before the old version starts: what is saved in it must not be replaced again.
    set_stage stopped || fail "$unfinished"
  fi
  rm -f "$HOME_DIR"/backups/*.partial
  [[ $OPERATION != @(restore|import) ]] || drop_restored "$FROM"
  start_server "$FROM" || fail "$unfinished"
  rm -f "$PENDING"
  remove_old_versions
  say "Server đã chạy lại bản $(name_of_version "$FROM") với dữ liệu như trước."
  return 1
}

recover_if_unfinished() {
  [ -f "$PENDING" ] || return 0
  say "Lần nâng cấp, quay lui, khôi phục hoặc nhập dữ liệu trước chưa xong."
  if recover; then say "Đã hoàn tất, server chạy bản $(name_of_version "$TO")."; fi
}

# ----- Commands -----

require_docker() {
  local version
  command -v docker >/dev/null || fail "Chưa cài Docker. Xem docs/DEPLOY_SERVER_VI.md"
  version=$(docker version --format '{{.Server.Version}}' 2>/dev/null) || fail "Docker chưa chạy."
  # Before 28, computers in the same network could reach ports published on 127.0.0.1.
  [ "${version%%.*}" -ge 28 ] 2>/dev/null \
    || fail "Cần Docker 28 trở lên, máy đang có $version. Xem docs/DEPLOY_SERVER_VI.md"
  docker compose version >/dev/null 2>&1 || fail "Thiếu Docker Compose. Xem docs/DEPLOY_SERVER_VI.md"
}

require_installed() { [ -n "$(value "$STATE" CURRENT)" ] || fail "Chưa cài server. Chạy: sudo deploy/cm.sh install"; }

only_one_command() {
  exec 9>>"$HOME_DIR/.lock"
  flock --wait 5 9 || fail "Một lệnh cm.sh khác đang chạy: $(tail -n 1 "$HOME_DIR/.lock"). Chờ lệnh đó xong rồi thử lại.
Nếu là lần sao lưu theo lịch và bạn đang gấp, dừng nó bằng: sudo systemctl stop centermanager-backup"
  printf '%s\n' "$1" >"$HOME_DIR/.lock"
  if [ -f "$LOG" ] && [ "$(stat -c %s "$LOG")" -gt 5000000 ]; then mv -f "$LOG" "$LOG.1"; fi
  (umask 077 && printf '\n===== %s: %s\n' "$(date '+%F %T')" "$1" >>"$LOG")
}

random_hex() { od -An -N32 -tx1 /dev/urandom | tr -d ' \n'; }

create_folders() {
  install -d -m 755 "$HOME_DIR" "$HOME_DIR/releases" "$HOME_DIR/compose.d" \
    && install -d -m 700 "$HOME_DIR/backups" "$HOME_DIR/logs" \
    && install -d -m 700 -o "$FILES_UID" -g "$FILES_UID" "$HOME_DIR/files" \
    && { [ -d "$HOME_DIR/postgres" ] || install -d -m 700 "$HOME_DIR/postgres"; } \
    || fail "Không tạo được thư mục $HOME_DIR"
}

create_secrets() {
  [ ! -f "$ENV_FILE" ] || { chmod 600 "$ENV_FILE"; return; }
  [ -z "$(ls -A "$HOME_DIR/postgres")" ] \
    || fail "Đã có database nhưng mất file $ENV_FILE. Hãy chép lại file đó, đừng tạo khóa mới."
  save "$ENV_FILE" \
    "# Bí mật của server. Không gửi cho ai, không đưa lên Git." \
    "CM_DATABASE_PASSWORD=$(random_hex)" \
    "CM_JWT_SECRET=$(random_hex)" \
    "# Cấu hình. Sửa xong thì chạy: sudo deploy/cm.sh start" \
    "CM_PORT=8000" \
    "CM_SERVER_MEMORY=1g" \
    "CM_POSTGRES_MEMORY=1g" \
    "CM_SERVER_TRUSTED_PROXIES=" \
    "CM_SERVER_CLIENT_IP_HEADER=" || fail "Không ghi được $ENV_FILE"
}

address() { printf 'http://127.0.0.1:%s' "$(value "$ENV_FILE" CM_PORT)"; }

choose_folder() { # the folder given to install, or nothing
  local wanted=$1 known
  [ "$wanted" = / ] || wanted=${wanted%/}
  known=$(value "$CONFIG" DATA)
  if [ -n "$known" ]; then
    [ -z "$wanted" ] || [ "$wanted" = "$known" ] \
      || fail "Server đã được cài ở $known, không cài thêm ở $wanted."
    return
  fi
  use_folder "${wanted:-$DEFAULT_FOLDER}"
  [[ $HOME_DIR =~ ^(/[A-Za-z0-9_-][A-Za-z0-9._-]*)+$ ]] \
    || fail "Thư mục phải là đường dẫn đầy đủ, chỉ gồm chữ không dấu, số và . _ -"
  # The data of an earlier Ubuntu on this computer may be taken over; anything else not.
  [ -f "$ENV_FILE" ] || [ -z "$(ls -A "$HOME_DIR" 2>/dev/null)" ] \
    || fail "Thư mục $HOME_DIR đang có file khác. Hãy chọn một thư mục mới, ví dụ $HOME_DIR/centermanager."
}

sleepy_targets() {
  local target
  [ -d /run/systemd/system ] || return 0
  for target in sleep suspend hibernate hybrid-sleep; do
    [ "$(systemctl is-enabled "$target.target" 2>/dev/null)" = masked ] || printf ' %s.target' "$target"
  done
}

offer_to_stay_awake() {
  local sleepy answer
  sleepy=$(sleepy_targets)
  [ -n "$sleepy" ] || return 0
  say "Máy này có thể ngủ khi gập nắp hoặc không dùng, và khi đó không ai vào được server."
  say "Tắt chế độ ngủ của máy? Gõ C rồi Enter để tắt, gõ gì khác để giữ nguyên:"
  read -r answer || answer=""
  if [[ $answer != [Cc] ]]; then
    say "Giữ nguyên chế độ ngủ. Chạy lại install nếu muốn tắt."
    return 0
  fi
  # shellcheck disable=SC2086  # several names
  mkdir -p /etc/systemd/logind.conf.d \
    && printf '[Login]\nHandleLidSwitch=ignore\nHandleLidSwitchExternalPower=ignore\n' \
      >/etc/systemd/logind.conf.d/centermanager.conf \
    && quietly systemctl mask $sleepy \
    || fail "Không tắt được chế độ ngủ. Xem $LOG"
  say "Đã tắt chế độ ngủ. Phần gập nắp có hiệu lực đầy đủ sau khi khởi động lại máy."
}

command_install() {
  local version
  [ $# -le 1 ] || fail "Cách dùng: sudo deploy/cm.sh install [thư mục dữ liệu]"
  choose_folder "${1:-}"
  require_docker
  require_linux_disk
  require_free_space
  create_folders
  only_one_command install
  [ -f "$CONFIG" ] || printf '%s\n' "DATA=$HOME_DIR" "MOUNT=$(on_disk "$HOME_DIR" TARGET)" \
    "DISK=$(on_disk "$HOME_DIR" UUID)" >"$CONFIG" || fail "Không ghi được $CONFIG"
  offer_to_stay_awake
  create_secrets
  if [ -d /run/systemd/system ] && ! systemctl is-enabled --quiet docker; then
    quietly systemctl enable docker || fail "Không bật được Docker cùng máy."
  fi
  recover_if_unfinished
  version=$(value "$STATE" CURRENT)
  if [ -n "$version" ]; then
    say "Server đã được cài, giữ nguyên khóa, dữ liệu và phiên bản."
  else
    version=$(in_clone rev-parse HEAD) || fail "Hãy chạy từ bản clone của repo."
  fi
  prepare_version "$version"
  say "- Chạy PostgreSQL"
  start_database "$version" || { see_log; fail "PostgreSQL không chạy."; }
  if [ -z "$(value "$STATE" CURRENT)" ]; then
    say "- Tạo cấu trúc database"
    migrate "$version" || { see_log; fail "Không tạo được cấu trúc database. Sửa rồi chạy lại install."; }
  fi
  say "- Chạy server"
  start_server "$version" || { see_log; fail "Server không chạy. Sửa rồi chạy lại install."; }
  [ -n "$(value "$STATE" CURRENT)" ] \
    || save "$STATE" "CURRENT=$version" "SINCE=$(date '+%Y-%m-%d %H:%M')" \
    || fail "Không ghi được vào $HOME_DIR."
  refresh_schedule
  refresh_tunnel
  if has_tunnel; then
    say "Xong. Server chạy bản $(name_of_version "$version") tại $(address) và https://$(tunnel_host)"
  else
    say "Xong. Server chạy bản $(name_of_version "$version") tại $(address), chỉ máy này truy cập được."
  fi
}

command_start() {
  require_installed
  only_one_command start
  recover_if_unfinished
  start_server "$(value "$STATE" CURRENT)" || { see_log; fail "Server không chạy."; }
  refresh_tunnel
  say "Server đang chạy tại $(address)"
}

command_stop() {
  require_installed
  only_one_command stop
  quietly compose "$(value "$STATE" CURRENT)" stop || { see_log; fail "Không dừng được server."; }
  say "Đã dừng server. Dữ liệu còn nguyên. Chạy lại bằng: sudo deploy/cm.sh start"
}

command_status() {
  local current health newest previous container low
  require_installed
  current=$(value "$STATE" CURRENT)
  previous=$(value "$STATE" PREVIOUS)
  say "Phiên bản:         $(name_of_version "$current"), từ $(value "$STATE" SINCE)"
  [ -z "$previous" ] || say "Quay lui được về:  $(name_of_version "$previous")"
  container=$(compose "$current" ps --quiet server 2>/dev/null)
  health=stopped
  # Asked now: Docker itself looks only every 30 seconds.
  if [ -n "$container" ]; then
    health=error
    docker exec "$container" python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/api/v1/health', timeout=4)" \
      >/dev/null 2>&1 && health=ok
  fi
  case $health in
    ok) say "Tình trạng:        đang chạy tốt tại $(address)" ;;
    error) say "Tình trạng:        CÓ LỖI, server hoặc database không trả lời. Xem: sudo deploy/cm.sh logs" ;;
    stopped) say "Tình trạng:        ĐANG DỪNG" ;;
  esac
  say "Thư mục dữ liệu:   $HOME_DIR, còn trống $(free_gb "$HOME_DIR") GB"
  newest=$(find "$HOME_DIR/backups" -name 'cm-*.dump' -printf '%T@ %TY-%Tm-%Td %TH:%TM\n' | sort -n | tail -n 1 | cut -d' ' -f2-)
  say "Chép dự phòng:     ${newest:-chưa có}"
  backup_lines_of_status
  tunnel_line_of_status
  low=$(low_space)
  [ -z "$low" ] || say "CẢNH BÁO: sắp hết chỗ trên ổ đĩa, và chưa nâng cấp được.
$low"
  if [ -f "$PENDING" ]; then
    say "CHÚ Ý: có lần đổi phiên bản, khôi phục hoặc nhập dữ liệu đang chạy hoặc chưa xong. Nếu không có lệnh nào đang chạy, gõ: sudo deploy/cm.sh start"
    return 1
  fi
  [ "$health" = ok ]
}

command_logs() {
  require_installed
  local version arguments=(--tail 200)
  version=$(value "$STATE" CURRENT)
  [ $# -eq 0 ] || arguments=("$@")
  compose "$version" logs "${arguments[@]}"
}

command_update() {
  local version
  [ $# -eq 1 ] || fail "Cần tên bản: sudo deploy/cm.sh update <tag hoặc commit>"
  require_docker
  require_installed
  require_free_space
  only_one_command "update $1"
  recover_if_unfinished
  in_clone fetch --quiet --tags origin >>"$LOG" 2>&1 \
    || say "Không tải được bản mới từ GitHub, chỉ tìm trong máy."
  version=$(find_version "$1") || fail "Không có tag hoặc commit \"$1\". Chưa thay đổi gì."
  if [ "$version" = "$(value "$STATE" CURRENT)" ]; then
    say "Server đang ở đúng bản này, không có gì để nâng cấp."
    return 0
  fi
  prepare_version "$version"
  change_version update "$version" "" \
    || fail "Nâng cấp không thành công, server vẫn ở bản cũ."
  refresh_schedule
  refresh_tunnel
  say "Xong. Server chạy bản $(name_of_version "$version")."
}

command_rollback() {
  local current previous schema dump="" answer
  require_docker
  require_installed
  only_one_command rollback
  recover_if_unfinished
  current=$(value "$STATE" CURRENT)
  previous=$(value "$STATE" PREVIOUS)
  [ -n "$previous" ] || fail "Không có bản liền trước để quay lui."
  prepare_version "$previous"
  start_database "$current" || fail "PostgreSQL không chạy. Xem $LOG"
  schema=$(schema_of_database "$current") || fail "Không đọc được database. Xem $LOG"
  say "Quay lui từ $(name_of_version "$current") về $(name_of_version "$previous")."
  if [ "$schema" != "$(value "$STATE" PREVIOUS_SCHEMA)" ]; then
    dump=$(value "$STATE" PREVIOUS_DUMP)
    [ -s "$dump" ] || fail "Không còn bản dự phòng của bản trước. Chưa thay đổi gì."
    say ""
    say "Bản mới đã đổi cấu trúc database, nên phải khôi phục bản dự phòng lúc $(date -r "$dump" '+%H:%M ngày %d/%m/%Y')."
    say "MỌI DỮ LIỆU NHẬP SAU THỜI ĐIỂM ĐÓ SẼ MẤT: học sinh, điểm danh, thu chi, tài khoản..."
    say "Gõ $CONFIRMATION rồi Enter để tiếp tục, gõ gì khác để thôi:"
    read -r answer || answer=""
    [ "$answer" = "$CONFIRMATION" ] || fail "Đã hủy. Chưa thay đổi gì."
  else
    say "Cấu trúc database không đổi, dữ liệu được giữ nguyên."
  fi
  change_version rollback "$previous" "$dump" \
    || fail "Quay lui không thành công, server vẫn ở bản đang dùng."
  say "Xong. Server chạy bản $(name_of_version "$previous")."
  [ -z "$dump" ] || say "Dữ liệu ngay trước khi quay lui được giữ ở $DUMP"
}

usage() {
  cat <<'TEXT'
Quản lý server CenterManager. Hướng dẫn: docs/DEPLOY_SERVER_VI.md

  sudo deploy/cm.sh check [thư mục]          kiểm tra máy, không thay đổi gì
  sudo deploy/cm.sh install [thư mục]        cài server, chạy lại vẫn giữ khóa và dữ liệu
  sudo deploy/cm.sh start | stop             chạy, dừng
  sudo deploy/cm.sh status                   phiên bản, tình trạng, ổ đĩa, lần chép dự phòng
  sudo deploy/cm.sh logs [-f]                xem log
  sudo deploy/cm.sh update <tag|commit>      nâng cấp, hỏng thì tự về bản cũ
  sudo deploy/cm.sh rollback                 về bản liền trước

  sudo deploy/cm.sh tunnel setup             đưa server ra Internet qua Cloudflare Tunnel
  sudo deploy/cm.sh tunnel status | remove   xem đường ra Internet, bỏ nó

  sudo deploy/cm.sh backup setup             cài sao lưu mã hóa ra Google Drive hoặc ổ rời
  sudo deploy/cm.sh backup now | list        sao lưu ngay, xem các bản
  sudo deploy/cm.sh backup check             đọc lại và kiểm tra toàn bộ kho
  sudo deploy/cm.sh restore --test           khôi phục thử, không đụng dữ liệu đang chạy
  sudo deploy/cm.sh restore <bản>            thay toàn bộ dữ liệu bằng một bản sao lưu

  sudo deploy/cm.sh import --test <file>     nhập thử dữ liệu app cũ và đối chiếu, không thay đổi gì
  sudo deploy/cm.sh import <file>            thay toàn bộ dữ liệu bằng dữ liệu app cũ
TEXT
}

main() {
  local name=${1:-}
  case $name in
    install | start | stop | status | logs | update | rollback | backup | restore | import | tunnel | check) shift ;;
    *) usage; exit 2 ;;
  esac
  [ "$(id -u)" = 0 ] || fail "Hãy chạy bằng sudo: sudo deploy/cm.sh $name"
  use_folder "$(value "$CONFIG" DATA)"
  if [ "$name" = check ]; then
    :  # it reports a missing partition or installation itself
  elif [ -n "$HOME_DIR" ]; then
    require_same_disk
  elif [ "$name" != install ]; then
    fail "Chưa cài server. Chạy: sudo deploy/cm.sh install"
  fi
  "command_$name" "$@"
  exit
}

main "$@"
