#!/system/bin/sh
# 在手机上的 root shell 里执行一次（Termux 或任意终端 app，su 之后运行）。
# 作用：让 adb 常驻 5555 端口，重启后依然可连。

set -e
echo "[1/5] 开启 adb over wifi (持久化)"
setprop persist.adb.tcp.port 5555
setprop service.adb.tcp.port 5555
stop adbd
start adbd

echo "[2/5] 关闭动画（减少 uiautomator dump 卡住）"
settings put global window_animation_scale 0
settings put global transition_animation_scale 0
settings put global animator_duration_scale 0

echo "[3/5] 微信加入 Doze 白名单（防止息屏被冻结）"
dumpsys deviceidle whitelist +com.tencent.mm || true

echo "[4/5] 允许后台读剪贴板（剪贴板取链兜底通道用）"
appops set ca.zgrs.clipper READ_CLIPBOARD allow || echo "  (clipper 未安装，可忽略)"

echo "[5/5] 当前网络地址"
ip -4 addr show wlan0 | grep inet

echo "完成。在服务器上执行: adb connect <上面的IP>:5555"
