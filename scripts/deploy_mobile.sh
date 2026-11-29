#!/usr/bin/env bash
# 部署手机端代码：python 包 + UI，然后重启服务
# 用法: scripts/deploy_mobile.sh [adb_host]
set -euo pipefail
HOST="${1:-192.168.2.189:5555}"
APP=/data/data/com.termux/files/home/werss_app
cd "$(dirname "$0")/.."

adb connect "$HOST" >/dev/null 2>&1 || true
adb shell "su -c 'mkdir -p $APP/mobile $APP/werss $APP/feed'"

for f in mobile/*.py mobile/ui.html; do
  adb push "$f" "$APP/mobile/" >/dev/null
done
for f in werss/*.py; do
  adb push "$f" "$APP/werss/" >/dev/null
done

adb shell "su -c 'chown -R 10173:10173 $APP/mobile $APP/werss; find $APP -name __pycache__ -type d -exec rm -rf {} + 2>/dev/null; true'"

echo "已推送，重启服务..."
adb shell "su -c 'sh /data/adb/service.d/00-werss.sh'" || true
sleep 20
code=$(adb shell "su -c 'curl -s -m 5 -o /dev/null -w %{http_code} http://127.0.0.1:8765/api/state'" | tr -d '\r')
echo "/api/state -> HTTP ${code:-无响应}"
