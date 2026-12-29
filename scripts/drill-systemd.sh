#!/usr/bin/env bash
# 本地演练。仅管理本次创建的临时用户单元，不读取企业文件或已部署实例的环境。
set -euo pipefail
cd "$(dirname "$0")/../apps/server"
dist=../web/dist
test -s "$dist/index.html"
systemctl --user show --property=Version >/dev/null
sample=../../deploy/codebuddy-console.service
start_timeout="$(sed -n 's/^TimeoutStartSec=//p' "$sample")"
restart_policy="$(sed -n 's/^Restart=//p' "$sample")"
test -n "$start_timeout"
test -n "$restart_policy"
tmp="$(mktemp -d)"
unit="codebuddy-drill-$(cat /proc/sys/kernel/random/uuid).service"
timeout_unit="codebuddy-timeout-$(cat /proc/sys/kernel/random/uuid).service"
started=false
checking_timeout=false
cleanup() {
  if "$checking_timeout"; then
    systemctl --user stop "$timeout_unit" 2>/dev/null || true
    systemctl --user reset-failed "$timeout_unit" 2>/dev/null || true
  fi
  if "$started"; then
    systemctl --user stop "$unit" || true
  fi
  rm -rf -- "$tmp"
}
trap cleanup EXIT
# 仅在独立临时单元中缩短启动超时。限制尝试次数，防止回归时反复重启。
systemd-run --user --quiet --no-block --unit="$timeout_unit" \
  --property="Restart=$restart_policy" --property=StartLimitBurst=2 \
  --property=TimeoutStartSec=500ms --property="ExecStartPre=/usr/bin/sleep 5" /usr/bin/true
checking_timeout=true
for _ in {1..50}; do
  if systemctl --user is-failed --quiet "$timeout_unit"; then break; fi
  sleep 0.1
done
test "$(systemctl --user show "$timeout_unit" --property=Result --value)" = timeout
test "$(systemctl --user show "$timeout_unit" --property=NRestarts --value)" = 0
systemctl --user is-failed --quiet "$timeout_unit"
systemctl --user reset-failed "$timeout_unit"
checking_timeout=false
echo "模拟启动前检查超时，临时单元保持失败，自动重启次数为零"

UV_PROJECT_ENVIRONMENT="$tmp/venv" uv sync --locked --no-dev
python="$tmp/venv/bin/python"
isolated=(/usr/bin/env -i PATH=/usr/bin:/bin "CODEBUDDY_DATA_DIR=$tmp/data" "$python")
"${isolated[@]}" -m alembic upgrade head
"${isolated[@]}" -m alembic check
"${isolated[@]}" -m scripts.check_release

port="$("$python" -c 'import socket
with socket.socket() as s:
    s.bind(("127.0.0.1", 0))
    print(s.getsockname()[1])')"
url="http://127.0.0.1:$port"
fetch() {
  curl -q --noproxy '*' --max-time 3 --silent --fail "$url$1"
}
verify() {
  for _ in {1..120}; do
    if fetch /api/v1/health > "$tmp/health"; then break; fi
    sleep 0.25
  done
  grep -q '"status":"ok"' "$tmp/health"
  fetch /login | cmp - "$dist/index.html"
  fetch / | cmp - "$dist/index.html"
  grep -oE '/assets/[A-Za-z0-9_.-]+\.(js|css)' "$dist/index.html" > "$tmp/assets"
  grep -q '\.js$' "$tmp/assets"
  grep -q '\.css$' "$tmp/assets"
  while read -r asset; do
    fetch "$asset" | cmp - "$dist$asset"
  done < "$tmp/assets"
  systemctl --user is-active --quiet "$unit"
}
systemd-run --user --quiet --collect --unit="$unit" --working-directory="$PWD" \
  --property="Restart=$restart_policy" --property="TimeoutStartSec=$start_timeout" \
  --property="ExecStartPre=/usr/bin/env -i PATH=/usr/bin:/bin 'CODEBUDDY_DATA_DIR=$tmp/data' '$python' -m scripts.check_release" \
  --property=RuntimeMaxSec=180 "${isolated[@]}" -m uvicorn app.main:app \
  --lifespan on --workers 1 --host 127.0.0.1 --port "$port"
started=true
verify
first="$(systemctl --user show "$unit" --property=MainPID --value)"
systemctl --user restart "$unit"
verify
second="$(systemctl --user show "$unit" --property=MainPID --value)"
test "$first" -gt 0 && test "$second" -gt 0 && test "$first" != "$second" || exit 1
systemctl --user stop "$unit"
started=false
"${isolated[@]}" -m scripts.check_release
echo "临时 systemd 用户服务启动、重启、健康响应、首页、登录页和静态资源核对通过，已停服"
