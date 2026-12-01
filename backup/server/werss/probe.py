"""P0 探针：人带路，脚本取证。

用法（在项目根目录）：
    python3 -m werss.probe connect 192.168.2.50
    python3 -m werss.probe info
    python3 -m werss.probe cdp                 # 看 WebView 是否可调试
    python3 -m werss.probe snap home           # 给当前页面拍照存证
    python3 -m werss.probe watch               # 交互式：你操作手机，回车一次存一张

输出落在 samples/<时间戳>_<标签>/ 下：
    screen.png      截图
    hierarchy.xml   uiautomator 的 UI 树
    meta.json       当前 Activity / 焦点窗口 / 屏幕尺寸 / CDP 页面列表
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from datetime import datetime
from pathlib import Path

from . import cdp
from .adb import Adb, AdbError

SAMPLES = Path("samples")
DEFAULT_HOST_ENV = "WERSS_HOST"


def _adb(args) -> Adb:
    adb = Adb(serial=args.serial)
    if args.host:
        adb.connect(args.host)
    elif not adb.serial:
        devs = [d for d, s in adb.devices() if s == "device"]
        if devs:
            adb.serial = devs[0]
    return adb


def _collect(adb: Adb) -> dict:
    meta: dict = {}
    for key, fn in (
        ("focus", adb.focus),
        ("activity", adb.current_activity),
    ):
        try:
            meta[key] = fn()
        except Exception as e:
            meta[key] = f"ERR {e}"
    try:
        w, h = adb.screen_size()
        meta["size"] = [w, h]
    except Exception as e:
        meta["size"] = f"ERR {e}"
    try:
        meta["screen_on"] = adb.is_screen_on()
    except Exception:
        pass
    try:
        items = cdp.pages(adb)
        meta["cdp_pages"] = [
            {k: it.get(k) for k in ("url", "title", "type", "webSocketDebuggerUrl", "_socket", "_port")}
            for it in items
        ]
    except Exception as e:
        meta["cdp_pages"] = f"ERR {e}"
    return meta


def capture(adb: Adb, label: str, note: str = "") -> Path:
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    out = SAMPLES / f"{stamp}_{label}"
    out.mkdir(parents=True, exist_ok=True)

    try:
        adb.screencap(out / "screen.png")
    except Exception as e:
        (out / "screen.err").write_text(str(e))

    try:
        xml = adb.dump_xml()
        (out / "hierarchy.xml").write_text(xml, encoding="utf-8")
        meta_nodes = xml.count("<node")
    except Exception as e:
        meta_nodes = -1
        (out / "hierarchy.err").write_text(str(e))

    meta = _collect(adb)
    meta["label"] = label
    meta["note"] = note
    meta["node_count"] = meta_nodes
    meta["ts"] = stamp
    (out / "meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    return out


def cmd_connect(args):
    adb = Adb(serial=args.serial)
    target = adb.connect(args.host)
    print(f"已连接 {target}")
    d = adb.info()
    print(f"  {d.model}  Android {d.android}  微信 {d.wechat_version or '?'}  {d.width}x{d.height} @{d.density}dpi")


def cmd_info(args):
    adb = _adb(args)
    d = adb.info()
    print(json.dumps(d.__dict__, ensure_ascii=False, indent=2))
    print("focus:", adb.focus())
    print("activity:", adb.current_activity())


def cmd_cdp(args):
    adb = _adb(args)
    socks = cdp.devtools_sockets(adb)
    if not socks:
        print("未发现 devtools socket。")
        print("请在手机微信里打开 http://debugxweb.qq.com/?inspector=true ，等待页面加载完成后再试。")
        return 1
    print("devtools sockets:")
    for s in socks:
        print("  -", s)
    snaps = cdp.snapshot(adb, port=args.port)
    live = [s for s in snaps if s["package"] or s["pages"]]
    for s in snaps:
        state = "OK" if s["pages"] else ("通道正常，无打开页面" if s["package"] else (s["error"] or "无响应"))
        print(f"  {s['socket']:<38} {s['package']:<32} {state}")
    if not any(s["package"] for s in snaps):
        print("\n所有 socket 都没有 WebView 响应。")
        return 1
    items = [dict(p, _package=s["package"]) for s in snaps for p in s["pages"]]
    if not items:
        print("\n调试通道可用（/json/version 已响应），但当前没有打开的 H5 页面。")
        print("在微信里打开任意公众号文章或历史消息页后，再执行一次本命令。")
        return 0
    print(f"\n可调试页面 {len(items)} 个:")
    for i, it in enumerate(items):
        print(f"  [{i}] {it.get('type')}  {it.get('title','')[:40]}")
        print(f"      url: {it.get('url','')[:160]}")
        print(f"      ws : {it.get('webSocketDebuggerUrl','')}")
    page = cdp.pick_page(items)
    if page:
        try:
            info = cdp.evaluate(page["webSocketDebuggerUrl"], """
                (() => ({
                  href: location.href,
                  title: document.title,
                  scene: (new URLSearchParams(location.search)).get('scene'),
                  biz: (new URLSearchParams(location.search)).get('__biz'),
                  links: document.querySelectorAll('a[href*="/s?"]').length
                }))()
            """)
            print("\n页面 JS 执行结果:", json.dumps(info, ensure_ascii=False, indent=2))
        except Exception as e:
            print("\nRuntime.evaluate 失败:", e)
    return 0


def cmd_eval(args):
    adb = _adb(args)
    items = cdp.pages(adb, port=args.port)
    page = cdp.pick_page(items)
    if not page:
        print("没有可用的调试页面")
        return 1
    print(json.dumps(cdp.evaluate(page["webSocketDebuggerUrl"], args.expr),
                     ensure_ascii=False, indent=2))
    return 0


def cmd_snap(args):
    adb = _adb(args)
    out = capture(adb, args.label, args.note)
    print(f"已保存 {out}")
    meta = json.loads((out / "meta.json").read_text())
    print("  activity :", meta.get("activity"))
    print("  nodes    :", meta.get("node_count"))
    print("  cdp      :", "无" if not meta.get("cdp_pages") else len(meta["cdp_pages"]))
    return 0


GUIDE = [
    "微信首页（底部四个 tab）",
    "搜索页：搜到某个公众号，停在下拉结果",
    "公众号资料页 / 会话页",
    "历史消息列表页（能滚动的那种）",
    "任意一篇文章的正文页",
]


def cmd_watch(args):
    adb = _adb(args)
    SAMPLES.mkdir(exist_ok=True)
    n = 0
    print("交互采集：操作手机到目标页面，回到终端按 Enter 存一张；输入 q 退出。")
    print("建议依次采集：" + " → ".join(GUIDE))
    while True:
        tip = GUIDE[n] if n < len(GUIDE) else "自由页面"
        try:
            line = input(f"\n[{n:02d}] 当前建议：{tip}  回车存图 / 输入标签 / q 退出: ").strip()
        except (EOFError, KeyboardInterrupt):
            break
        if line.lower() == "q":
            break
        label = line or f"step{n:02d}"
        out = capture(adb, label, tip)
        n += 1
        meta = json.loads((out / "meta.json").read_text())
        cdp_info = meta.get("cdp_pages")
        cdp_n = len(cdp_info) if isinstance(cdp_info, list) else 0
        print(f"  -> {out.name}  nodes={meta.get('node_count')}  cdp_pages={cdp_n}")
    print(f"\n共 {n} 张，目录: {SAMPLES.resolve()}")
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(prog="werss.probe", description="P0 探针")
    ap.add_argument("--serial", help="adb 序列号（多设备时）")
    ap.add_argument("--host", help="设备 IP，如 192.168.2.50")
    ap.add_argument("--port", type=int, default=9300, help="CDP 本地转发端口，默认 9300")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("connect", help="连接无线调试")
    p.add_argument("host")
    p.add_argument("--serial")
    p.set_defaults(func=cmd_connect)

    sub.add_parser("info", help="设备信息").set_defaults(func=cmd_info)
    sub.add_parser("cdp", help="检测 WebView 调试通道").set_defaults(func=cmd_cdp)

    p = sub.add_parser("snap", help="保存当前页面")
    p.add_argument("label")
    p.add_argument("--note", default="")
    p.set_defaults(func=cmd_snap)

    sub.add_parser("watch", help="交互式采集").set_defaults(func=cmd_watch)

    p = sub.add_parser("eval", help="在页面里执行 JS")
    p.add_argument("expr")
    p.set_defaults(func=cmd_eval)

    args = ap.parse_args(argv)
    try:
        return args.func(args) or 0
    except AdbError as e:
        print(f"ADB 错误: {e}", file=sys.stderr)
        return 2
    except cdp.CdpError as e:
        print(f"CDP 错误: {e}", file=sys.stderr)
        return 3


if __name__ == "__main__":
    raise SystemExit(main())
