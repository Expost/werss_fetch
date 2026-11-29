"""手机上的 CDP 客户端：直连抽象 unix socket，不需要 adb forward。"""
from __future__ import annotations

import base64
import json
import os
import socket
import struct
import time


class CdpError(RuntimeError):
    pass


_SOCK_CACHE = {"at": 0.0, "names": []}


def sockets(dev, max_age: float = 1.5) -> list[str]:
    """扫描 devtools socket。短缓存：wait_article_page 每 0.5s 轮询一次，
    每次都 cat /proc/net/unix 要起一个 su 进程，没必要；新 socket 最多晚 1.5s 出现。"""
    now = time.time()
    if max_age and now - _SOCK_CACHE["at"] < max_age:
        return list(_SOCK_CACHE["names"])
    out = dev.sh("cat /proc/net/unix")
    names = set()
    for line in out.splitlines():
        if "devtools_remote" in line:
            names.add(line.split()[-1].lstrip("@"))
    names = sorted(names)
    _SOCK_CACHE.update({"at": now, "names": names})
    return list(names)


def _connect(name: str, timeout: float = 10.0) -> socket.socket:
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.settimeout(timeout)
    s.connect("\0" + name)
    return s


def http_json(name: str, path: str = "/json", timeout: float = 1.2) -> list | dict:
    s = _connect(name, timeout)
    try:
        s.sendall(f"GET {path} HTTP/1.1\r\nHost: localhost\r\nConnection: close\r\n\r\n".encode())
        data = b""
        while True:
            try:
                chunk = s.recv(8192)
            except socket.timeout:
                break
            if not chunk:
                break
            data += chunk
    finally:
        s.close()
    head, _, body = data.partition(b"\r\n\r\n")
    if b"200" not in head.split(b"\r\n")[0]:
        raise CdpError(head[:80].decode(errors="replace"))
    return json.loads(body.decode("utf-8", "replace") or "[]")


class WS:
    """最小 WebSocket 客户端，跑在已连接的 unix socket 上。"""

    def __init__(self, sock: socket.socket, path: str, timeout: float = 10.0):
        self.sock = sock
        key = base64.b64encode(os.urandom(16)).decode()
        req = (f"GET {path} HTTP/1.1\r\nHost: localhost\r\nUpgrade: websocket\r\n"
               f"Connection: Upgrade\r\nSec-WebSocket-Key: {key}\r\n"
               "Sec-WebSocket-Version: 13\r\n\r\n")
        sock.sendall(req.encode())
        buf = b""
        while b"\r\n\r\n" not in buf:
            chunk = sock.recv(4096)
            if not chunk:
                raise CdpError("WebSocket 握手被关闭")
            buf += chunk
        head, _, rest = buf.partition(b"\r\n\r\n")
        if b"101" not in head.split(b"\r\n")[0]:
            raise CdpError(f"WebSocket 握手失败: {head[:60]!r}")
        self.buf = rest
        self._id = 0

    def _read(self, n: int) -> bytes:
        while len(self.buf) < n:
            chunk = self.sock.recv(max(4096, n - len(self.buf)))
            if not chunk:
                raise CdpError("连接已关闭")
            self.buf += chunk
        out, self.buf = self.buf[:n], self.buf[n:]
        return out

    def send(self, text: str) -> None:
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

    def recv(self) -> str:
        chunks = []
        while True:
            b1, b2 = self._read(2)
            fin, opcode = b1 & 0x80, b1 & 0x0F
            length = b2 & 0x7F
            if length == 126:
                length = struct.unpack(">H", self._read(2))[0]
            elif length == 127:
                length = struct.unpack(">Q", self._read(8))[0]
            payload = self._read(length)
            if opcode == 0x8:
                raise CdpError("远端关闭")
            if opcode == 0x9:
                self.sock.sendall(b"\x8a\x80" + os.urandom(4))
                continue
            if opcode in (0x1, 0x0):
                chunks.append(payload)
                if fin:
                    return b"".join(chunks).decode("utf-8", "replace")

    def call(self, method: str, params=None, timeout: float = 15.0) -> dict:
        self._id += 1
        mid = self._id
        self.send(json.dumps({"id": mid, "method": method, "params": params or {}}))
        self.sock.settimeout(timeout)
        while True:
            msg = json.loads(self.recv())
            if msg.get("id") == mid:
                if "error" in msg:
                    raise CdpError(str(msg["error"]))
                return msg.get("result", {})


def pages(dev) -> list[dict]:
    out = []
    for name in sockets(dev):
        try:
            items = http_json(name, timeout=1.2)
        except Exception:
            continue
        for it in items if isinstance(items, list) else []:
            it["_sock"] = name
            out.append(it)
    return out


def evaluate(dev, page: dict, expression: str, timeout: float = 20.0):
    ws_url = page.get("webSocketDebuggerUrl") or ""
    path = "/" + ws_url.split("/", 3)[-1] if ws_url.startswith("ws://") else ws_url
    sock = _connect(page["_sock"], timeout)
    try:
        ws = WS(sock, path, timeout)
        res = ws.call("Runtime.evaluate",
                      {"expression": expression, "returnByValue": True, "awaitPromise": True},
                      timeout)
    finally:
        sock.close()
    if res.get("exceptionDetails"):
        raise CdpError(str(res["exceptionDetails"])[:200])
    return res.get("result", {}).get("value")
