#!/usr/bin/env bash
# The data of the old app comes into the server. Part of cm.sh. Guide: docs/MOVE_DATA_VI.md
#
#   import/          the transfer file and its database while a command runs, both encrypted
#   import-reports/  one folder for each run with the comparison of both sides, mode 700
#
# Everything is loaded into a second database and compared there; the last step is the
# same exchange as in a restore (see replace_data). The password is typed and goes to the
# container through a pipe, so it is in no file, variable of a process, log or command line.

readonly IMPORT_CONFIRMATION="NHAP DU LIEU"
readonly WRONG_PASSWORD=3  # exit code of `centermanager_migrate import`

use_import_folder() {
  IMPORT=$HOME_DIR/import IMPORT_REPORTS=$HOME_DIR/import-reports
}

read_transfer_file() { # version, options...; what it says is in $IMPORT/said
  local version=$1
  shift
  # shellcheck disable=SC2016  # for the shell in the container
  printf '%s\n' "$PASSWORD" | compose "$version" run --rm --no-deps -T \
    --volume "$IMPORT:/import" server sh -c '
      CM_MIGRATE_TARGET_URL=${CM_SERVER_DATABASE_URL%/*}/$0 exec python -m centermanager_migrate \
        import --file /import/data --work /import/work --report /import/report "$@"' \
    "$RESTORED" "$@" >"$IMPORT/said" 2>>"$LOG"
}

require_space_to_import() { # version, file
  local size database
  size=$(stat --dereference -c %s "$2")
  database=$(sql "$1" "$DATABASE" "SELECT pg_database_size('$DATABASE')") \
    || fail "Không đọc được database. Xem $LOG"
  # Two copies of the file, a database that may be larger, a dump of the present one, 1 GB.
  [ "$(df --output=avail -B1 "$HOME_DIR" | tail -n 1)" -gt $((size * 7 + database * 2 + 1024 * 1024 * 1024)) ] \
    || fail "Ổ đĩa không đủ chỗ để nhập file này. Chưa thay đổi gì."
}

copy_transfer_file() { # file
  rm -rf "$IMPORT"
  install -d -m 700 -o "$FILES_UID" -g "$FILES_UID" "$IMPORT" "$IMPORT/work" "$IMPORT/report" \
    && install -m 600 -o "$FILES_UID" -g "$FILES_UID" "$1" "$IMPORT/data" 2>>"$LOG"
}

ask_for_password() { # version
  local tries code
  for tries in 1 2 3; do
    say "Mật khẩu của file (không hiện khi gõ; chữ hoa, chữ thường và dấu gạch đều được):"
    read -rs PASSWORD || PASSWORD=""
    say "- Kiểm tra file và mật khẩu"
    interruptible read_transfer_file "$1" --open-only
    code=$?
    [ "$code" != 0 ] || return 0
    [ "$code" = "$WRONG_PASSWORD" ] || return 1
    [ "$tries" = 3 ] || say "  $(cat "$IMPORT/said")"
  done
  return 1
}

# The folder of the container belongs to its user; the reports are for root only.
keep_import_report() {
  local folder
  [ -n "$(ls -A "$IMPORT/report" 2>/dev/null)" ] || return 0
  folder=$IMPORT_REPORTS/$(date +%Y%m%d-%H%M%S)
  install -d -m 700 "$IMPORT_REPORTS" && mv "$IMPORT/report" "$folder" \
    && chown -R root:root "$folder" && say "Báo cáo được giữ ở $folder"
}

end_import() {
  trap '' INT TERM HUP
  PASSWORD=""
  remove_temporary_containers
  drop_restored "$(value "$STATE" CURRENT)"
}

import_failed() {
  trap '' INT TERM HUP
  if [ "$INTERRUPTED" = 1 ]; then
    say "Đã bị ngắt giữa chừng."
  elif [ -s "$IMPORT/said" ]; then
    say ""
    cat "$IMPORT/said"
  else
    say "Bước trên bị lỗi."
  fi
  keep_import_report
  see_log
  fail "Không nhập được file. Dữ liệu đang có không thay đổi, server vẫn chạy.
Sửa điều nêu ở trên rồi chạy lại lệnh này. Xem mục \"Khi có lỗi\" trong docs/MOVE_DATA_VI.md"
}

command_import() {
  local testing="" file version made answer="" before
  if [ "${1:-}" = --test ]; then testing=yes; shift; fi
  [ $# = 1 ] && [[ -n $1 && $1 != -* ]] \
    || fail "Cách dùng: sudo deploy/cm.sh import --test <file>, rồi sudo deploy/cm.sh import <file>"
  file=$1
  [ -f "$file" ] || fail "Không thấy file $file. Hãy cắm USB, kiểm lại đường dẫn."
  [ -t 0 ] || fail "Mật khẩu phải được gõ bằng bàn phím. Hãy chạy lệnh này trong cửa sổ lệnh."
  require_docker
  require_installed
  if [ -z "$testing" ]; then
    require_configured
    [ "$(backup_setting SCHEDULED)" = yes ] \
      || fail "Máy này chưa tự sao lưu. Chạy trước: sudo deploy/cm.sh backup now"
  fi
  only_one_command "import${testing:+ --test}"
  recover_if_unfinished
  version=$(value "$STATE" CURRENT)
  [ -f "$HOME_DIR/releases/$version/src/centermanager_migrate/import_data.py" ] \
    || fail "Server đang chạy bản chưa nhập được dữ liệu. Hãy nâng cấp trước: sudo deploy/cm.sh update <bản>"
  start_database "$version" || fail "PostgreSQL không chạy. Xem $LOG"
  require_space_to_import "$version" "$file"
  trap end_import EXIT
  copy_transfer_file "$file" || fail "Không chép được file. Kiểm tra USB và ổ đĩa. Chưa thay đổi gì."

  ask_for_password "$version" || import_failed
  made=$(cat "$IMPORT/said")
  say "  $made"
  trap 'INTERRUPTED=1' INT TERM HUP
  rm -f "$IMPORT/said"
  step "Tạo database tạm" create_second_database "$version" \
    && step "Tạo cấu trúc database" migrate "$version" "$RESTORED" \
    && step "Nạp dữ liệu và đối chiếu từng dòng, có thể mất vài phút" \
      interruptible read_transfer_file "$version" \
    || import_failed
  PASSWORD=""
  say ""
  cat "$IMPORT/said"
  say ""
  keep_import_report
  if [ -n "$testing" ]; then
    say "Xong. File này nhập được. Đây là lần thử, dữ liệu trên server không thay đổi."
    return
  fi

  say ""
  say "NHẬP THẬT SẼ THAY TOÀN BỘ DỮ LIỆU TRÊN SERVER BẰNG DỮ LIỆU APP CŨ. $made"
  say "Tài khoản cũng được thay: sau đó mọi người đăng nhập lại, bằng tên và mật khẩu của APP CŨ."
  say "File đính kèm trên server không bị xóa."
  say "Gõ $IMPORT_CONFIRMATION rồi Enter để tiếp tục, gõ gì khác để thôi:"
  trap - INT TERM HUP
  read -r answer || answer=""
  [ "$answer" = "$IMPORT_CONFIRMATION" ] || fail "Đã hủy. Chưa thay đổi gì."

  say "Sao lưu dữ liệu đang có trên server:"
  make_backup || fail "Chưa sao lưu được nên chưa nhập. $(explain "$PROBLEM")
Dữ liệu đang có không thay đổi, server vẫn chạy."
  before=$(snapshots | tail -n 1)
  trap 'INTERRUPTED=1' INT TERM HUP
  say "Nhập dữ liệu:"
  replace_data import "$version" "Thay dữ liệu bằng dữ liệu app cũ" swap_database \
    || fail "Nhập không thành công, dữ liệu vẫn như trước khi chạy lệnh."
  say "Xong. Server chạy với dữ liệu của app cũ. Đăng nhập bằng tài khoản của app cũ."
  say "Việc tiếp theo: chép file đính kèm theo docs/MIGRATE_FILES_VI.md, rồi sudo deploy/cm.sh backup now"
  say "Muốn quay về trước lần nhập này: sudo deploy/cm.sh restore ${before%% *}"
  say "Dữ liệu ngay trước khi nhập cũng được giữ ở $DUMP"
}
