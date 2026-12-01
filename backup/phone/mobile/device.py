"""手机本地设备层。

和服务器版的区别：不经过 adb，直接用 root shell 调 screencap / input，
接口刻意和 werss.adb.Adb 保持一致，这样 discover 等模块可以原样复用。
"""
from __future__ import annotations

import io
import os
import re
import struct
import subprocess
import time

from PIL import Image


class LocalDevice:
    def __init__(self, su: str = "su"):
        self.su = su

    # ---------- 底层 ----------
    def sh(self, command: str, binary: bool = False, timeout: float = 40.0):
        # APK 内嵌 Python 会带 LD_LIBRARY_PATH/PYTHONHOME；不能让它传给 system/bin 的
        # screencap/input/wm/dumpsys，否则系统二进制会加载 Termux 的 libc++/libpython 失败。
        env = os.environ.copy()
        for key in ("LD_LIBRARY_PATH", "PYTHONHOME", "PYTHONPATH"):
            env.pop(key, None)
        p = subprocess.run([self.su, "-c", command], capture_output=True, timeout=timeout, env=env)
        return p.stdout if binary else p.stdout.decode("utf-8", "replace")

    # 兼容 Adb 的接口
    def shell(self, command: str, su: bool = False, timeout: float | None = None) -> str:
        return self.sh(command, timeout=timeout or 40.0)

    def raw(self, args, timeout=None) -> bytes:
        raise NotImplementedError("LocalDevice 不支持 adb 参数形式")

    # ---------- 屏幕 ----------
    def screencap(self) -> Image.Image:
        """优先 raw：同一张图 raw 0.4s、PNG 1.2s（实测本机）。失败再退回 PNG。"""
        try:
            data = self.sh("screencap", binary=True)
            # Android 10 screencap raw：16 字节头（w,h,format,?），format=1 为 RGBA_8888
            if len(data) >= 16:
                w, h, fmt, _ = struct.unpack("<IIII", data[:16])
                need = w * h * 4
                if fmt == 1 and w > 0 and h > 0 and len(data) >= 16 + need:
                    img = Image.frombytes("RGBA", (w, h), data[16:16 + need], "raw", "RGBA")
                    return img.convert("RGB")
        except Exception:
            pass
        data = self.sh("screencap -p", binary=True)
        if not data.startswith(b"\x89PNG"):
            raise RuntimeError("screencap 失败")
        return Image.open(io.BytesIO(data)).convert("RGB")

    def screen_size(self) -> tuple[int, int]:
        out = self.shell("wm size")
        m = re.findall(r"(\d+)x(\d+)", out)
        if not m:
            raise RuntimeError(f"无法获取分辨率: {out!r}")
        w, h = m[-1]
        return int(w), int(h)

    def wakefulness(self) -> str:
        out = self.shell("dumpsys power | grep -a mWakefulness= || true")
        m = re.search(r"mWakefulness=(\w+)", out)
        return m.group(1) if m else ""

    def wake(self, timeout: float = 6.0) -> bool:
        if self.wakefulness() == "Awake":
            return True
        self.shell("input keyevent 224")
        time.sleep(1.0)
        self.shell("wm dismiss-keyguard")
        deadline = time.time() + timeout
        while time.time() < deadline:
            if self.wakefulness() == "Awake":
                return True
            self.shell("input keyevent 224")
            time.sleep(0.8)
        return False

    def keep_awake(self, seconds: int = 1800) -> None:
        self.shell(f"settings put system screen_off_timeout {seconds * 1000}")

    def screen_off(self) -> None:
        self.shell("input keyevent 224")

    # ---------- 输入 ----------
    def tap(self, x: int, y: int) -> None:
        self.shell(f"input tap {int(x)} {int(y)}")

    def swipe(self, x1, y1, x2, y2, duration_ms: int = 300) -> None:
        self.shell(f"input swipe {int(x1)} {int(y1)} {int(x2)} {int(y2)} {int(duration_ms)}")

    def keyevent(self, code) -> None:
        self.shell(f"input keyevent {code}")

    # ---------- 前台 ----------
    def current_activity(self) -> str:
        return self.activity()

    def activity(self) -> str:
        out = self.shell("dumpsys activity activities | grep -a mResumedActivity || true")
        m = re.search(r"([\w.]+/[\w.$]+)", out)
        return m.group(1) if m else ""
