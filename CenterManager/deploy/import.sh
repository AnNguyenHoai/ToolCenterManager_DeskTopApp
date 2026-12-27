#!/usr/bin/env bash
# Bring the data of the old app to the server. Part of cm.sh.
# Guide: docs/MOVE_DATA_VI.md
#
#   import/work/       the file and its database, both encrypted; exists during an import only
#   import/<time>/     the reports of one import
#
# The file is loaded into a second database while the server goes on, and compared there.
# Only then do the two databases change places, in the stages of a restore (see cm.sh).

readonly IMPORT_CONFIRMATION="NHAP DU LIEU"

use_import_folder() { IMPORT=$HOME_DIR/import; }

# The transfer password is in a variable of this shell and on the standard input of the
# container: never in an argument, an environment or a file.
in_import() { # version, step of centermanager_migrate import
  # shellcheck disable=SC2016  # for the shell in the container
  compose "$1" run --rm --no-deps -T --volume "$IMPORT/work:/import" server sh -c \
    'CM_MIGRATE_TARGET_URL=${CM_SERVER_DATABASE_URL%/*}/$0 exec python -m centermanager_migrate import "$1" --work /import' \
    "$RESTORED" "$2" 2>>"$LOG"
}

with_password() { printf '%s\n' "$PASSWORD" | in_import "$@"; }

unpack_import() { interruptible in_import "$1" unpack; } # version

load_import() { interruptible with_password "$1" load; } # version

# While a question waits, a signal ends the command at once; `end_import` tidies up.
stop_at_signal() { trap 'exit 1' INT TERM HUP; }
note_signal() { trap 'INTERRUPTED=1' INT TERM HUP; }

open_import() { # version
  local tries code
  for tries in 1 2 3; do
    stop_at_signal
    say "Gõ mật khẩu mà công cụ xuất đã hiện (chữ không hiện ra khi gõ), rồi Enter:"
    read -rs PASSWORD || PASSWORD=""
    [ -n "$PASSWORD" ] || { say "  Chưa có mật khẩu."; return 1; }
    note_signal
    say "- Mở file, đưa lên phiên bản của server và kiểm tra"
    interruptible with_password "$1" open
    code=$?
    [ "$code" = 3 ] && [ "$INTERRUPTED" = 0 ] || return "$code"
    [ "$tries" = 3 ] || say "  Hãy gõ lại."
  done
  return 1
}

create_import_database() { # version
  sql "$1" postgres "DROP DATABASE IF EXISTS $RESTORED WITH (FORCE)" \
    "CREATE DATABASE $RESTORED TEMPLATE template0" >/dev/null && migrate "$1" "$RESTORED"
}

require_space_for_import() { # version, file
  local size database
  size=$(stat -L -c %s "$2") && database=$(sql "$1" "$DATABASE" "SELECT pg_database_size('$DATABASE')") \
    || fail "Không đọc được file hoặc database. Xem $LOG"
  # The file, its database and the journal of an upgrade; the new database, with indexes;
  # two dumps of the present one, for the backup and to go back; and 1 GB.
  [ "$(df --output=avail -B1 "$HOME_DIR" | tail -n 1)" -gt $((size * 7 + database * 2 + 1024 * 1024 * 1024)) ] \
    || fail "Ổ đĩa của máy này không đủ chỗ để nhập dữ liệu. Chưa thay đổi gì."
}

copy_import_file() { # file
  rm -rf "$IMPORT/work"
  install -d -m 700 "$IMPORT" && install -d -m 700 -o "$FILES_UID" -g "$FILES_UID" "$IMPORT/work" \
    && cp -- "$1" "$IMPORT/work/data.cmdata" 2>>"$LOG" \
    && chown "$FILES_UID:$FILES_UID" "$IMPORT/work/data.cmdata" \
    && chmod 600 "$IMPORT/work/data.cmdata"
}

put_import_in_place() { swap_database "$1"; } # version; the attached files stay

# Nothing in it names a person; it stays, whatever becomes of the import.
keep_import_report() {
  local kept
  [ -n "$(ls -A "$IMPORT/work/reports" 2>/dev/null)" ] || return 0
  kept=$IMPORT/$(date +%Y%m%d-%H%M%S)
  mv "$IMPORT/work/reports" "$kept" && chown -R root:root "$kept" && chmod -R go= "$kept" \
    && say "Báo cáo được giữ ở $kept"
}

end_import() { # version
  trap '' INT TERM HUP PIPE
  PASSWORD=""
  # An exchange that is not finished still needs what is there; `recover` tidies up.
  [ ! -f "$PENDING" ] || return 0
  remove_temporary_containers
  keep_import_report
  drop_restored "$1"
}

# Everything that can be wrong with the file shows here, before any present data changes.
prepare_import() { # version, file
  step "Chép file vào chỗ tạm" copy_import_file "$2" \
    && step "Kiểm tra file" unpack_import "$1" \
    && open_import "$1" \
    && step "Tạo database mới" create_import_database "$1" \
    && step "Nạp dữ liệu và đối chiếu với app cũ, có thể mất vài phút" load_import "$1"
}

import_failed() {
  if [ "$INTERRUPTED" = 1 ]; then
    say "Đã bị ngắt giữa chừng."
  elif [ "$(free_gb "$HOME_DIR")" -lt 1 ]; then
    say "Ổ đĩa của máy này gần hết chỗ."
  fi
  fail "Chưa nhập được. Dữ liệu đang có không thay đổi, server vẫn chạy.
Sửa điều nêu ở trên rồi chạy lại lệnh. Nếu không rõ lý do, xem $LOG"
}

command_import() {
  local test="" file version answer snapshot
  if [ "${1:-}" = --test ]; then test=yes; shift; fi
  [ $# = 1 ] && [[ $1 != -* ]] || fail "Cách dùng: sudo deploy/cm.sh import [--test] <file .cmdata>"
  file=$1
  [ -f "$file" ] && [ -r "$file" ] || fail "Không thấy file $file. Nếu file nằm trên USB, hãy cắm USB và xem lại đường dẫn."
  require_docker
  require_installed
  if [ -z "$test" ]; then
    # The way back to the present data and files is a backup outside this computer.
    require_configured
    [ "$(backup_setting SCHEDULED)" = yes ] \
      || fail "Máy này chưa tự sao lưu. Hãy khôi phục một bản sao lưu hoặc chạy: sudo deploy/cm.sh backup now"
  fi
  only_one_command "import${test:+ --test}"
  recover_if_unfinished
  version=$(value "$STATE" CURRENT)
  [ -f "$HOME_DIR/releases/$version/deploy/import.sh" ] \
    || fail "Server đang ở bản chưa nhập được dữ liệu. Hãy nâng cấp trước: sudo deploy/cm.sh update <bản mới>"
  start_database "$version" || fail "PostgreSQL không chạy. Xem $LOG"
  remove_temporary_containers
  drop_restored "$version"
  require_space_for_import "$version" "$file"

  # shellcheck disable=SC2064  # the version of now
  trap "end_import $version" EXIT
  trap '' PIPE
  note_signal
  prepare_import "$version" "$file" || import_failed
  keep_import_report
  if [ -n "$test" ]; then
    say "Xong. File này nhập được. Đây là chạy thử: dữ liệu đang chạy không thay đổi."
    say "Nhập thật: sudo deploy/cm.sh import $file"
    return
  fi

  stop_at_signal
  say ""
  say "Nhập thật sẽ THAY TOÀN BỘ DỮ LIỆU đang có trên server bằng dữ liệu của file."
  say "Mọi tài khoản và mật khẩu trở thành của app cũ. File đính kèm trên server không bị xóa."
  say "Báo mọi người ngừng dùng app trước khi tiếp tục."
  say "Gõ $IMPORT_CONFIRMATION rồi Enter để tiếp tục, gõ gì khác để thôi:"
  read -r answer || answer=""
  [ "$answer" = "$IMPORT_CONFIRMATION" ] || fail "Đã hủy. Chưa thay đổi gì."

  say "Sao lưu dữ liệu đang có ra ngoài máy, để còn quay lại được:"
  make_backup || fail "Chưa sao lưu được nên chưa nhập. $(explain "$PROBLEM")
Dữ liệu đang có không thay đổi, server vẫn chạy."
  snapshots >"$BACKUP/answer" || fail "$(explain "$PROBLEM") Chưa thay đổi gì."
  snapshot=$(tail -n 1 "$BACKUP/answer")
  note_signal
  replace_data import "$version" || fail "Nhập không thành công, dữ liệu vẫn như trước khi chạy lệnh."
  say "Xong. Server chạy với dữ liệu của app cũ."
  say "Mọi người phải đăng nhập lại, bằng tài khoản và mật khẩu của app cũ."
  say "Việc tiếp theo: chép file đính kèm, xem docs/MOVE_DATA_VI.md"
  say "Quay lại dữ liệu trước khi nhập: sudo deploy/cm.sh restore ${snapshot%% *}"
  say "Dữ liệu ngay trước khi nhập còn được giữ ở $DUMP"
}
