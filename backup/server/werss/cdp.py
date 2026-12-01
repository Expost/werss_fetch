"""微信内置浏览器(X5)远程调试通道。

微信内打开 http://debugxweb.qq.com/?inspector=true 之后，/proc/net/unix 里会出现
webview_devtools_remote_<pid>，adb forward 到本地即可用 CDP。

用途：
  - GET /json            直接拿到当前 WebView 的 url（拿文章链接 / 历史消息页地址）
  - Runtime.evaluate     在页面里执行 JS，一次读出整屏文章的标题/时间/href
"""
from __future__ import annotations

import base64
import json
import os
import socket
import struct
import time
import urllib.request
from urllib.parse import urlsplit


class CdpError(RuntimeError):
    pass


def devtools_sockets(adb) -> list[str]:
    """返回设备上可用的 devtools unix socket 名（不含前导 @）。"""
    try:
        out = adb.shell("cat /proc/net/unix")
    except Exception as e:
        raise CdpError(f"读取 /proc/net/unix 失败: {e}") from None
    names = set()
    for line in out.splitlines():
        if "devtools_remote" not in line:
            continue
        name = line.split()[-1].lstrip("@")
        names.add(name)
    return sorted(names)


def forward(adb, sock: str, port: int) -> None:
    adb.raw(["forward", f"tcp:{port}", f"localabstract:{sock}"])


def remove_forward(adb, port: int) -> None:
    try:
        adb.raw(["forward", "--remove", f"tcp:{port}"])
    except Exception:
        pass


def json_list(port: int, timeout: float = 5.0) -> list[dict]:
    deadline = time.time() + timeout
    last = None
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/json", timeout=2) as r:
                return json.loads(r.read().decode("utf-8", "replace"))
        except Exception as e:  # 端口刚 forward 时可能还没起来
            last = e
            time.sleep(0.3)
    raise CdpError(f"访问 /json 失败: {last}")


def version(port: int, timeout: float = 3.0) -> dict:
    with urllib.request.urlopen(f"http://127.0.0.1:{port}/json/version", timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8", "replace"))


def snapshot(adb, port: int = 9300) -> list[dict]:
    """逐个探测 devtools socket，返回包名/内核版本/页面列表。

    通道是活的但页面列表为空，说明当前没有打开任何 H5 页面，不是故障。
    """
    out: list[dict] = []
    for i, sock in enumerate(devtools_sockets(adb)[:4]):
        p = port + i
        item = {"socket": sock, "port": p, "package": "", "browser": "",
                "pages": [], "error": None}
        try:
            forward(adb, sock, p)
            ver = version(p)
            item["package"] = ver.get("Android-Package", "")
            item["browser"] = ver.get("Browser", "")
            item["pages"] = json_list(p, timeout=2.5)
        except Exception as e:
            item["error"] = str(e)
        out.append(item)
    return out


def pages(adb, port: int = 9300) -> list[dict]:
    """枚举当前所有可调试页面。"""
    result: list[dict] = []
    for snap in snapshot(adb, port):
        for item in snap["pages"]:
            item["_socket"] = snap["socket"]
            item["_package"] = snap["package"]
            item["_port"] = snap["port"]
            result.append(item)
    return result


class WS:
    """极简 WebSocket 客户端，只够发 CDP 文本帧用，避免引第三方依赖。"""

    def __init__(self, url: str, timeout: float = 10.0):
        u = urlsplit(url)
        if u.scheme != "ws":
            raise CdpError(f"只支持 ws://，收到 {url}")
        self.sock = socket.create_connection((u.hostname, u.port or 80), timeout=timeout)
        key = base64.b64encode(os.urandom(16)).decode()
        path = u.path + (("?" + u.query) if u.query else "")
        req = (
            f"GET {path} HTTP/1.1\r\n"
            f"Host: {u.hostname}:{u.port}\r\n"
            "Upgrade: websocket\r\n"
            "Connection: Upgrade\r\n"
            f"Sec-WebSocket-Key: {key}\r\n"
            "Sec-WebSocket-Version: 13\r\n\r\n"
        )
        self.sock.sendall(req.encode())
        buf = b""
        while b"\r\n\r\n" not in buf:
            chunk = self.sock.recv(4096)
            if not chunk:
                raise CdpError("WebSocket 握手时连接被关闭")
            buf += chunk
        head, _, rest = buf.partition(b"\r\n\r\n")
        status = head.split(b"\r\n")[0]
        if b"101" not in status:
            raise CdpError(f"WebSocket 握手失败: {status.decode('utf-8', 'replace')}")
        self.buf = rest
        self._id = 0

    def _recv_exact(self, n: int) -> bytes:
        while len(self.buf) < n:
            chunk = self.sock.recv(max(4096, n - len(self.buf)))
            if not chunk:
                raise CdpError("WebSocket 连接已关闭")
            self.buf += chunk
        out, self.buf = self.buf[:n], self.buf[n:]
        return out

    def send_text(self, text: str) -> None:
        data = text.encode()
        header = bytearray([0x81])
        n = len(data)
        if n < 126:
            header.append(0x80 | n)
        elif n < 65536:
            header.append(0x80 | 126)
            header += struct.pack(">H", n)
        else:
            header.append(0x80 | 127)
            header += struct.pack(">Q", n)
        mask = os.urandom(4)
        header += mask
        self.sock.sendall(bytes(header) + bytes(b ^ mask[i % 4] for i, b in enumerate(data)))

    def recv_text(self) -> str:
        chunks = []
        while True:
            b1, b2 = self._recv_exact(2)
            fin = b1 & 0x80
            opcode = b1 & 0x0F
            length = b2 & 0x7F
            if length == 126:
                length = struct.unpack(">H", self._recv_exact(2))[0]
            elif length == 127:
                length = struct.unpack(">Q", self._recv_exact(8))[0]
            payload = self._recv_exact(length)
            if opcode == 0x8:
                raise CdpError("WebSocket 被远端关闭")
            if opcode == 0x9:  # ping -> pong
                self.sock.sendall(b"\x8a\x80" + os.urandom(4))
                continue
            if opcode in (0x1, 0x0):
                chunks.append(payload)
                if fin:
                    return b"".join(chunks).decode("utf-8", "replace")

    def call(self, method: str, params: dict | None = None, timeout: float = 15.0) -> dict:
        self._id += 1
        mid = self._id
        self.send_text(json.dumps({"id": mid, "method": method, "params": params or {}}))
        self.sock.settimeout(timeout)
        while True:
            msg = json.loads(self.recv_text())
            if msg.get("id") == mid:
                if "error" in msg:
                    raise CdpError(str(msg["error"]))
                return msg.get("result", {})

    def close(self) -> None:
        try:
            self.sock.close()
        except Exception:
            pass


def evaluate(ws_url: str, expression: str, timeout: float = 15.0):
    ws = WS(ws_url, timeout=timeout)
    try:
        res = ws.call("Runtime.evaluate", {
            "expression": expression,
            "returnByValue": True,
            "awaitPromise": True,
        }, timeout=timeout)
    finally:
        ws.close()
    if res.get("exceptionDetails"):
        raise CdpError(json.dumps(res["exceptionDetails"], ensure_ascii=False)[:500])
    return res.get("result", {}).get("value")


def pick_page(items: list[dict]) -> dict | None:
    for it in items:
        if it.get("type") == "page" and "mp.weixin.qq.com" in (it.get("url") or ""):
            return it
    for it in items:
        if it.get("type") == "page" and it.get("webSocketDebuggerUrl"):
            return it
    return None
