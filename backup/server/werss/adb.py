"""ADB 设备层。

只依赖宿主机上的 adb 可执行文件，不在手机上驻留任何进程（不装 atx-agent，
不开 HTTP 端口），把可检测面压到最小。
"""
from __future__ import annotations

import re
import shlex
import subprocess
import time
from dataclasses import dataclass


class AdbError(RuntimeError):
    pass


@dataclass
class DeviceInfo:
    serial: str
    model: str
    android: str
    wechat_version: str
    width: int
    height: int
    density: int


class Adb:
    def __init__(self, serial: str | None = None, adb_bin: str = "adb",
                 default_timeout: float = 30.0):
        self.adb_bin = adb_bin
        self.serial = serial
        self.default_timeout = default_timeout
        self._tty_ok: bool | None = None  # uiautomator dump /dev/tty 是否可用（Android 10 上不可用）

    # ---------- 底层 ----------
    def _cmd(self, args: list[str]) -> list[str]:
        cmd = [self.adb_bin]
        if self.serial:
            cmd += ["-s", self.serial]
        return cmd + args

    def _run(self, args, binary: bool = False, timeout: float | None = None) -> bytes:
        """执行 adb 命令。无线连接会抖，遇到断连自动重连重试。"""
        timeout = timeout or self.default_timeout
        last: AdbError | None = None
        for attempt in range(3):
            try:
                p = subprocess.run(self._cmd(args), capture_output=True, timeout=timeout)
            except subprocess.TimeoutExpired:
                last = AdbError(f"adb 超时: {args}")
                self._recover()
                continue

            if p.returncode != 0:
                err = p.stderr.decode("utf-8", "replace").strip()
                last = AdbError(err or f"adb 失败({p.returncode}): {args}")
                if self.serial and any(k in err for k in
                                       ("closed", "offline", "not found", "no devices")):
                    self._recover()
                    continue
                raise last
            return p.stdout

        raise last or AdbError("adb 未知错误")

    def _recover(self) -> None:
        """断线重连。WiFi 抖动时 adb 会直接报 closed/offline。"""
        if not self.serial:
            return
        try:
            subprocess.run([self.adb_bin, "disconnect", self.serial],
                           capture_output=True, timeout=10)
            time.sleep(0.5)
            subprocess.run([self.adb_bin, "connect", self.serial],
                           capture_output=True, timeout=10)
        except Exception:
            pass
        for _ in range(12):
            time.sleep(0.5)
            try:
                out = subprocess.run([self.adb_bin, "-s", self.serial, "get-state"],
                                     capture_output=True, timeout=5)
                if out.stdout.decode(errors="replace").strip() == "device":
                    return
            except Exception:
                pass

    def raw(self, args, timeout=None) -> bytes:
        return self._run(args, timeout=timeout)

    def shell(self, command: str, su: bool = False, timeout: float | None = None) -> str:
        if su:
            command = "su -c " + shlex.quote(command)
        out = self._run(["shell", command], timeout=timeout)
        return out.decode("utf-8", "replace")

    # ---------- 连接 ----------
    def connect(self, host: str, port: int = 5555, wait: float = 10.0) -> str:
        target = host if ":" in host else f"{host}:{port}"
        self.raw(["connect", target], timeout=15)
        deadline = time.time() + wait
        while time.time() < deadline:
            if self.state() == "device":
                self.serial = target
                return target
            time.sleep(0.5)
        raise AdbError(f"无法连接 {target}，当前状态: {self.state()!r}")

    def devices(self) -> list[tuple[str, str]]:
        out = subprocess.run([self.adb_bin, "devices"], capture_output=True,
                             timeout=15).stdout.decode("utf-8", "replace")
        res = []
        for line in out.splitlines()[1:]:
            line = line.strip()
            if not line or line.startswith("*"):
                continue
            parts = line.split()
            if len(parts) >= 2:
                res.append((parts[0], parts[1]))
        return res

    def state(self) -> str:
        try:
            out = self._run(["get-state"], timeout=10).decode().strip()
        except AdbError as e:
            return str(e)
        return out

    # ---------- 设备信息 ----------
    def getprop(self, key: str) -> str:
        return self.shell(f"getprop {key}").strip()

    def screen_size(self) -> tuple[int, int]:
        out = self.shell("wm size")
        m = re.findall(r"(\d+)x(\d+)", out)
        if not m:
            raise AdbError(f"无法获取屏幕尺寸: {out!r}")
        w, h = m[-1]
        return int(w), int(h)

    def density(self) -> int:
        out = self.shell("wm density")
        m = re.findall(r"(\d+)", out)
        return int(m[-1]) if m else 0

    def wechat_version(self) -> str:
        out = self.shell("dumpsys package com.tencent.mm | grep -a versionName || true")
        m = re.search(r"versionName=(\S+)", out)
        return m.group(1) if m else ""

    def info(self) -> DeviceInfo:
        w, h = self.screen_size()
        return DeviceInfo(
            serial=self.serial or "",
            model=self.getprop("ro.product.model"),
            android=self.getprop("ro.build.version.release"),
            wechat_version=self.wechat_version(),
            width=w, height=h, density=self.density(),
        )

    # ---------- 屏幕 ----------
    def screencap(self, path) -> None:
        data = self._run(["exec-out", "screencap -p"], binary=True, timeout=20)
        if not data.startswith(b"\x89PNG"):
            raise AdbError("screencap 返回的不是 PNG")
        with open(path, "wb") as f:
            f.write(data)

    def is_screen_on(self) -> bool:
        out = self.shell("dumpsys power | grep -aE 'mWakefulness=|state=ON' || true")
        return "Awake" in out or "state=ON" in out

    def screen_on(self) -> None:
        if not self.is_screen_on():
            self.shell("input keyevent 224")  # KEYCODE_WAKEUP
            time.sleep(0.8)

    def wakefulness(self) -> str:
        out = self.shell("dumpsys power | grep -a mWakefulness= || true")
        m = re.search(r"mWakefulness=(\w+)", out)
        return m.group(1) if m else ""

    def wake(self, timeout: float = 6.0) -> bool:
        """唤醒并解开锁屏。调度器半夜跑的时候手机一定在睡，不做这步全盘皆输。"""
        if self.wakefulness() == "Awake" and self.is_screen_on():
            return True
        self.shell("input keyevent 224")
        time.sleep(1.0)
        try:
            self.shell("wm dismiss-keyguard")   # 无密码的锁屏也能用
        except AdbError:
            pass
        deadline = time.time() + timeout
        while time.time() < deadline:
            if self.wakefulness() == "Awake" and self.is_screen_on():
                return True
            self.shell("input keyevent 224")
            time.sleep(0.8)
        return False

    def keep_awake(self, seconds: int = 1800) -> None:
        """把息屏时间拉长，避免读到一半屏幕自己灭掉。"""
        try:
            self.shell(f"settings put system screen_off_timeout {seconds * 1000}")
        except AdbError:
            pass

    # ---------- UI 树 ----------
    def dump_xml(self, retries: int = 3) -> str:
        last = ""
        for _ in range(retries):
            out = ""
            if self._tty_ok is not False:
                try:
                    out = self.shell("uiautomator dump /dev/tty 2>/dev/null", timeout=25)
                except AdbError as e:
                    last = str(e)
                if "<hierarchy" in out:
                    self._tty_ok = True
                else:
                    self._tty_ok = False
            if "<hierarchy" not in out:
                try:
                    self.shell("uiautomator dump /sdcard/werss_dump.xml", timeout=25)
                    out = self.shell("cat /sdcard/werss_dump.xml", timeout=25)
                except AdbError as e:
                    last = str(e)
            idx = out.find("<hierarchy")
            if idx >= 0:
                return out[idx:]
            time.sleep(0.6)
        raise AdbError(f"获取 UI 树失败: {last}")

    def focus(self) -> str:
        out = self.shell("dumpsys window | grep -aE 'mCurrentFocus|mFocusedApp' || true")
        for line in out.splitlines():
            line = line.strip()
            if line.startswith("mCurrentFocus"):
                return line
        return out.strip().splitlines()[0].strip() if out.strip() else ""

    def current_activity(self) -> str:
        out = self.shell("dumpsys activity activities | grep -aE 'mResumedActivity|topResumedActivity' || true")
        m = re.search(r"([\w.]+/[\w.$]+)", out)
        return m.group(1) if m else out.strip()[:200]

    # ---------- 输入 ----------
    def tap(self, x: int, y: int) -> None:
        self.shell(f"input tap {int(x)} {int(y)}")

    def swipe(self, x1, y1, x2, y2, duration_ms: int = 300) -> None:
        self.shell(f"input swipe {int(x1)} {int(y1)} {int(x2)} {int(y2)} {int(duration_ms)}")

    def keyevent(self, code: int | str) -> None:
        self.shell(f"input keyevent {code}")

    def text(self, s: str) -> None:
        self.shell("input text " + shlex.quote(s.replace(" ", "%s")))

    # ---------- 应用 ----------
    def launch(self, package: str = "com.tencent.mm",
               activity: str = ".ui.LauncherUI") -> None:
        self.shell(f"am start -n {package}/{activity}")
