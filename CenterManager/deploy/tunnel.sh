#!/usr/bin/env bash
# The way out to the Internet through Cloudflare Tunnel. Part of cm.sh.
# Guide: docs/GO_LIVE_SERVER_VI.md
#
#   tunnel/token         what lets this computer be the tunnel, mode 600
#   tunnel/settings      the address of the app, mode 600
#   tunnel/gateway.conf  what may pass, a copy of deploy/gateway.conf
#   compose.d/tunnel.yml the two services, a copy of deploy/tunnel.yml

readonly TUNNEL_CHECK=centermanager-tunnel-check TUNNEL_UID=65532
readonly TUNNEL_SERVICE=http://gateway:8080 TUNNEL_SECONDS=60 OUTSIDE_SECONDS=90
readonly CALLER_HEADER=CF-Connecting-IP

use_tunnel_folder() { TUNNEL=$HOME_DIR/tunnel TUNNEL_COMPOSE=$HOME_DIR/compose.d/tunnel.yml; }

has_tunnel() { [ -s "$TUNNEL/settings" ] && [ -s "$TUNNEL/token" ]; }

tunnel_host() { value "$TUNNEL/settings" HOST; }

tunnel_container() { # service
  docker ps "${@:2}" --quiet --filter "label=com.docker.compose.project=$PROJECT" \
    --filter "label=com.docker.compose.oneoff=False" \
    --filter "label=com.docker.compose.service=$1" 2>/dev/null
}

# Asks cloudflared itself, which knows whether Cloudflare has accepted it.
is_connected() { # container
  [ -n "$1" ] && timeout 10 docker exec "$1" cloudflared tunnel --metrics 127.0.0.1:2000 ready \
    >/dev/null 2>&1
}

wait_for_connection() { # container
  local waited=0
  until is_connected "$1"; do
    [ "$waited" -lt "$TUNNEL_SECONDS" ] || return 1
    [ "$(docker inspect --format '{{.State.Status}}' "$1" 2>/dev/null)" = running ] || return 1
    sleep 1
    waited=$((waited + 1))
  done
}

# ----- Setup -----

ask_for_host() {
  local known
  known=$(tunnel_host)
  say "Địa chỉ của app, là tên miền dành riêng cho app hoặc một địa chỉ con của nó, ví dụ app.tenmien.com${known:+
(Enter để giữ $known)}:"
  read -r HOST || HOST=""
  HOST=$(xargs -0 <<<"$HOST")
  HOST=${HOST:-$known}
  HOST=${HOST,,} HOST=${HOST#https://} HOST=${HOST%/}
  [[ ${#HOST} -le 253 && $HOST =~ ^([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z][a-z0-9-]*[a-z0-9]$ ]] \
    || fail "Địa chỉ không đúng dạng. Chưa thay đổi gì."
}

ask_for_token() {
  local content
  say "Mã tunnel, hoặc cả dòng lệnh mà Cloudflare hiện (không hiện khi dán)$(has_tunnel && echo ", Enter để giữ mã đang dùng"):"
  read -rs TOKEN || TOKEN=""
  if [ -z "$TOKEN" ] && has_tunnel; then
    TOKEN=$(cat "$TUNNEL/token")
  fi
  # The command around it is dropped; the token is base64 and starts like this.
  TOKEN=$(grep -oE 'eyJ[A-Za-z0-9+/_=-]+' <<<"$TOKEN" | tail -n 1)
  content=$(base64 --decode <<<"$TOKEN" 2>/dev/null | tr -d '\0')
  [[ $content == *'"a"'* && $content == *'"t"'* && $content == *'"s"'* ]] \
    || fail "Đây không phải mã tunnel. Mã bắt đầu bằng eyJ. Chưa thay đổi gì."
}

write_token() { # file; only cloudflared's own user can read it
  (umask 077 && printf '%s\n' "$TOKEN" >"$1") && chown "$TUNNEL_UID" "$1"
}

# With the new token, beside a tunnel that may be running, before anything changes.
try_token() {
  local image said
  image=$(sed -n 's/^ *image: *\(cloudflare\/.*\)/\1/p' "$DEPLOY/tunnel.yml")
  docker image inspect "$image" >/dev/null 2>&1 || quietly docker pull "$image" \
    || { see_log; fail "Không tải được phần mềm của tunnel. Kiểm tra mạng. Chưa thay đổi gì."; }
  trap 'docker rm --force "$TUNNEL_CHECK" >/dev/null 2>&1; rm -f "$TUNNEL/token.new"; rmdir "$TUNNEL" 2>/dev/null' EXIT
  quietly docker rm --force "$TUNNEL_CHECK"
  install -d -m 700 "$TUNNEL" && write_token "$TUNNEL/token.new" || fail "Không ghi được vào $TUNNEL"
  quietly docker run --detach --name "$TUNNEL_CHECK" --cap-drop ALL --read-only \
    --mount "type=bind,source=$TUNNEL/token.new,target=/run/tunnel-token,readonly" \
    "$image" tunnel --metrics 127.0.0.1:2000 run --token-file /run/tunnel-token \
    || { see_log; fail "Không chạy được phần mềm của tunnel. Chưa thay đổi gì."; }
  wait_for_connection "$TUNNEL_CHECK" && return
  said=$(docker logs --tail 100 "$TUNNEL_CHECK" 2>&1)
  printf '%s\n' "$said" >>"$LOG"
  if grep -qiE 'token is not valid|unauthorized|invalid tunnel secret|tunnel not found' <<<"$said"; then
    fail "Cloudflare không nhận mã này. Chép lại mã trên trang của tunnel. Chưa thay đổi gì."
  fi
  see_log
  fail "Chưa nối được tới Cloudflare. Kiểm tra mạng; máy cần đi ra được cổng 7844. Chưa thay đổi gì."
}

set_in_env() { # NAME=value...; every other line stays
  local lines line given found
  mapfile -t lines <"$ENV_FILE" || return 1
  for given in "$@"; do
    found=0
    for line in "${!lines[@]}"; do
      [[ ${lines[line]} != "${given%%=*}="* ]] || { lines[line]=$given; found=1; }
    done
    [ "$found" = 1 ] || lines+=("$given")
  done
  save "$ENV_FILE" "${lines[@]}"
}

# Docker chooses a range that neither its other networks nor this computer use.
free_subnet() {
  local network=centermanager-subnet found
  quietly docker network rm "$network"
  quietly docker network create "$network" || return 1
  found=$(docker network inspect --format '{{range .IPAM.Config}}{{println .Subnet}}{{end}}' "$network" \
    | grep -m 1 -E '^[0-9.]+/[0-9]+$')
  quietly docker network rm "$network"
  [ -n "$found" ] && printf '%s\n' "$found"
}

put_tunnel_files() {
  # The folder is closed to others; the file itself is read by the user of nginx.
  install -m 644 "$DEPLOY/gateway.conf" "$TUNNEL/gateway.conf" \
    && install -m 644 "$DEPLOY/tunnel.yml" "$TUNNEL_COMPOSE"
}

start_tunnel() {
  quietly compose "$(value "$STATE" CURRENT)" up --detach --force-recreate cloudflared gateway
}

# After an update of the clone the tunnel gets its new versions too.
refresh_tunnel() {
  has_tunnel || return 0
  if cmp --silent "$DEPLOY/gateway.conf" "$TUNNEL/gateway.conf" \
    && cmp --silent "$DEPLOY/tunnel.yml" "$TUNNEL_COMPOSE"; then
    return 0
  fi
  say "- Cập nhật đường ra Internet"
  put_tunnel_files && start_tunnel || say "  Cảnh báo: chưa cập nhật được đường ra Internet. Xem $LOG"
}

command_tunnel_setup() {
  local subnet known
  command -v curl >/dev/null || fail "Thiếu curl. Chạy: sudo apt install curl"
  say "Làm trước phần tạo tunnel trong docs/GO_LIVE_SERVER_VI.md."
  ask_for_host
  ask_for_token
  say "- Thử nối tới Cloudflare"
  try_token
  # Only now, so that a scheduled backup never waits for somebody who is typing.
  only_one_command "tunnel setup"
  recover_if_unfinished
  subnet=$(value "$ENV_FILE" CM_TUNNEL_SUBNET)
  [ -n "$subnet" ] || subnet=$(free_subnet) || { see_log; fail "Docker không tạo được mạng. Chưa thay đổi gì."; }
  known=$(tunnel_host)
  say "- Đưa server ra Internet qua tunnel"
  set_in_env "CM_TUNNEL_SUBNET=$subnet" "CM_SERVER_TRUSTED_PROXIES=${subnet%.*}.200" \
    "CM_SERVER_CLIENT_IP_HEADER=$CALLER_HEADER" \
    && save "$TUNNEL/settings" "HOST=$HOST" \
    && mv -f "$TUNNEL/token.new" "$TUNNEL/token" && put_tunnel_files \
    && sync "$TUNNEL" "$HOME_DIR/compose.d" \
    || fail "Không ghi được vào $HOME_DIR. Hãy chạy lại."
  quietly docker rm --force "$TUNNEL_CHECK"
  start_server "$(value "$STATE" CURRENT)" || { see_log; fail "Server không chạy. Sửa rồi chạy lại, hoặc bỏ tunnel bằng: sudo deploy/cm.sh tunnel remove"; }
  start_tunnel || { see_log; fail "Tunnel không chạy. Sửa rồi chạy lại."; }
  wait_for_connection "$(tunnel_container cloudflared)" \
    || { see_log; fail "Tunnel chưa nối được. Xem lại bằng: sudo deploy/cm.sh tunnel status"; }
  exec 9>&-

  if [ "$known" != "$HOST" ] || ! check_from_outside; then
    say ""
    say "Máy này đã nối với Cloudflare. Bây giờ trên trang của tunnel, thêm route loại Published application:"
    say "  Hostname:     $HOST"
    say "  Service URL:  $TUNNEL_SERVICE"
    say "Đã có rồi, hoặc vừa thêm xong, thì bấm Enter:"
    read -r _ || true
  fi
  say "- Kiểm tra từ ngoài Internet"
  wait_for_outside || fail "$(explain_outside)
Tunnel vẫn được giữ. Sửa xong thì xem lại bằng: sudo deploy/cm.sh tunnel status"
  say "Xong. App dùng địa chỉ: https://$HOST"
}

# ----- Looking from outside -----

outside() { curl --silent --show-error --max-time 20 "$@" 2>>"$LOG"; }

# The answer goes the whole way: this computer, the Internet, Cloudflare, the tunnel.
check_from_outside() {
  local host answer code seen real
  host=$(tunnel_host)
  answer=$(outside --write-out '\n%{http_code}' "https://$host/api/v1/health")
  code=$?
  case $code in
    0) ;;
    6) OUTSIDE=NO_NAME; return 1 ;;
    35 | 51 | 60) OUTSIDE=NO_HTTPS; return 1 ;;
    *) OUTSIDE=NO_ANSWER; return 1 ;;
  esac
  code=${answer##*$'\n'}
  if [ "$code" != 200 ] || [[ $answer != *'"status":"ok"'* ]]; then
    OUTSIDE=$code
    return 1
  fi
  # In one connection, so both name the same address of this computer.
  answer=$(outside "https://$host/cdn-cgi/trace" "https://$host/api/v1/caller")
  real=$(sed -n 's/^ip=//p' <<<"$answer")
  seen=$(sed -n 's/.*{"address":"\([^"]*\)"}.*/\1/p' <<<"$answer")
  if [ -z "$seen" ]; then
    OUTSIDE=OLD_SERVER
  elif [ "$seen" = "$(value "$ENV_FILE" CM_SERVER_TRUSTED_PROXIES)" ] \
    || { [ -n "$real" ] && [ "$seen" != "$real" ]; }; then
    OUTSIDE=WRONG_CALLER
  else
    OUTSIDE=ok
  fi
  [ "$OUTSIDE" = ok ]
}

wait_for_outside() {
  local end=$((SECONDS + OUTSIDE_SECONDS))
  until check_from_outside; do
    [ "$SECONDS" -lt "$end" ] || return 1
    sleep 5
  done
}

explain_outside() {
  local host
  host=$(tunnel_host)
  case $OUTSIDE in
    NO_NAME) echo "Chưa có địa chỉ $host trên Internet, hoặc máy này mất mạng. Kiểm tra route trên trang của tunnel; tên mới có thể cần vài phút." ;;
    NO_HTTPS) echo "Địa chỉ $host chưa có chứng chỉ HTTPS dùng được. Tên mới có thể cần chờ thêm; địa chỉ con chỉ nên có một cấp, ví dụ app.tenmien.com." ;;
    NO_ANSWER) echo "Không kết nối được tới https://$host. Kiểm tra mạng." ;;
    OLD_SERVER) echo "App vào được, nhưng bản server này chưa cho kiểm địa chỉ người dùng. Hãy nâng cấp server." ;;
    WRONG_CALLER) echo "App vào được, nhưng server không thấy địa chỉ thật của người dùng, nên một người gõ sai mật khẩu nhiều lần có thể khóa cả trung tâm. Trên Cloudflare, tắt \"Remove visitor IP headers\" và \"Pseudo IPv4\"." ;;
    403 | 429) echo "Cloudflare chặn lời gọi (mã $OUTSIDE). Tắt Bot Fight Mode và các quy tắc chặn của tên miền này." ;;
    404) echo "Cloudflare chưa chuyển $host tới server. Kiểm tra route: Service URL phải là $TUNNEL_SERVICE, không điền Path." ;;
    502 | 503 | 504 | 5[23]?) echo "Cloudflare không gọi được server (mã $OUTSIDE). Kiểm tra Service URL là $TUNNEL_SERVICE, rồi xem: sudo deploy/cm.sh status" ;;
    *) echo "https://$host trả lời không đúng (mã $OUTSIDE)." ;;
  esac
}

# ----- Status and removal -----

# No lock: this must also answer while a backup runs.
command_tunnel_status() {
  local connected=1
  has_tunnel || { say "Chưa cài tunnel, server chỉ dùng được trên máy này. Chạy: sudo deploy/cm.sh tunnel setup"; return 1; }
  say "Địa chỉ của app:   https://$(tunnel_host)"
  if is_connected "$(tunnel_container cloudflared)"; then
    say "Cloudflare:        đã nối"
  else
    connected=0
    say "Cloudflare:        CHƯA NỐI. Có mạng lại thì tự nối trong vài phút. Chi tiết: sudo deploy/cm.sh logs cloudflared"
  fi
  if check_from_outside; then
    say "Từ Internet:       vào được, server thấy đúng địa chỉ người dùng"
  else
    say "Từ Internet:       CÓ LỖI. $(explain_outside)"
    return 1
  fi
  [ "$connected" = 1 ]
}

tunnel_line_of_status() {
  if ! has_tunnel; then
    say "Đường ra Internet: chưa cài, chỉ máy này truy cập được"
  elif is_connected "$(tunnel_container cloudflared)"; then
    say "Đường ra Internet: https://$(tunnel_host), đã nối với Cloudflare"
  else
    say "Đường ra Internet: https://$(tunnel_host), CHƯA NỐI. Xem: sudo deploy/cm.sh tunnel status"
  fi
}

command_tunnel_remove() {
  local service found
  only_one_command "tunnel remove"
  recover_if_unfinished
  if [ ! -d "$TUNNEL" ] && [ ! -f "$TUNNEL_COMPOSE" ]; then
    say "Chưa cài tunnel, không có gì để bỏ."
    return
  fi
  say "- Ngắt khỏi Internet"
  # By their labels, so that it also ends what an earlier, interrupted removal left.
  for service in cloudflared gateway; do
    found=$(tunnel_container "$service" --all)
    [ -z "$found" ] || quietly docker rm --force $found || fail "Không dừng được tunnel. Xem $LOG"
  done
  rm -f "$TUNNEL_COMPOSE" \
    && set_in_env CM_TUNNEL_SUBNET= CM_SERVER_TRUSTED_PROXIES= CM_SERVER_CLIENT_IP_HEADER= \
    || fail "Không ghi được vào $HOME_DIR. Hãy chạy lại."
  say "- Chạy lại server chỉ cho máy này"
  start_server "$(value "$STATE" CURRENT)" || { see_log; fail "Server không chạy. Sửa rồi chạy lại lệnh này."; }
  quietly docker network rm "${PROJECT}_inside" "${PROJECT}_outside"
  rm -rf "$TUNNEL"
  say "Xong. Server chạy tại $(address), chỉ máy này truy cập được. Dữ liệu còn nguyên."
  say "Mã tunnel vẫn còn hiệu lực ở Cloudflare. Không dùng nữa thì xóa tunnel trên trang của Cloudflare."
}

command_tunnel() {
  local name=${1:-}
  [ $# -le 1 ] || name=""
  case $name in
    setup | status | remove) ;;
    *) fail "Cách dùng: sudo deploy/cm.sh tunnel setup | status | remove" ;;
  esac
  require_docker
  require_installed
  "command_tunnel_$name"
}
