#!/usr/bin/env bash
# 扫描局域网里已开启 adb tcpip(5555) 的手机并尝试连接
# 用法: ./scripts/find_phone.sh [网段前缀，默认 192.168.2]
set -u
SUBNET=${1:-192.168.2}
PORT=${2:-5555}
found=0

echo "扫描 ${SUBNET}.0/24 :${PORT} ..."
for i in $(seq 1 254); do
  (
    if timeout 0.4 bash -c "echo > /dev/tcp/${SUBNET}.${i}/${PORT}" 2>/dev/null; then
      echo "FOUND ${SUBNET}.${i}"
    fi
  ) &
done
wait

for ip in $(seq 1 254); do
  if timeout 0.4 bash -c "echo > /dev/tcp/${SUBNET}.${ip}/${PORT}" 2>/dev/null; then
    adb connect "${SUBNET}.${ip}:${PORT}" >/dev/null 2>&1
    if adb devices | grep -q "^${SUBNET}.${ip}:${PORT}[[:space:]]*device"; then
      echo "已连接 ${SUBNET}.${ip}:${PORT}"
      found=1
    fi
  fi
done

if [ "$found" = "0" ]; then
  echo "没找到。确认手机已执行 scripts/phone_bootstrap.sh，且与服务器在同一网段。"
  exit 1
fi
