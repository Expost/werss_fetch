#!/usr/bin/env bash
# 把 tick 装成 systemd timer（每 10 分钟醒一次，无状态，崩了也不怕）
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
USER_NAME="${1:-$USER}"
PY="$ROOT/.venv/bin/python"

[ -x "$PY" ] || { echo "找不到 $PY"; exit 1; }

sudo tee /etc/systemd/system/werss-tick.service >/dev/null <<EOF
[Unit]
Description=werss_fetch 调度触发
After=network-online.target

[Service]
Type=oneshot
User=$USER_NAME
WorkingDirectory=$ROOT
ExecStart=$PY -m werss.scheduler tick
TimeoutStartSec=3600
EOF

sudo tee /etc/systemd/system/werss-tick.timer >/dev/null <<EOF
[Unit]
Description=每 10 分钟检查一次公众号任务

[Timer]
OnCalendar=*:0/10
AccuracySec=1min
Persistent=true

[Install]
WantedBy=timers.target
EOF

sudo systemctl daemon-reload
sudo systemctl enable --now werss-tick.timer
echo "已安装。查看：systemctl list-timers werss-tick.timer"
echo "日志：journalctl -u werss-tick -f  或  $ROOT/runs.log"
