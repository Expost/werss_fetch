"""手机端命令行入口。

用法（在 Termux 里，以 root 运行）：
    su -c "python -m mobile.cli doctor"
    su -c "python -m mobile.cli test 果壳 --count 3"
    su -c "python -m mobile.cli run 果壳 --slug guoke"
"""
from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path
import json

HOME = Path(os.environ.get("WERSS_HOME", "/data/data/com.termux/files/home/werss_app"))
sys.path.insert(0, str(HOME))

from werss import ocr_lite, rss, store          # noqa: E402

from mobile import engine, cdp_local            # noqa: E402
from mobile.device import LocalDevice           # noqa: E402
from mobile.publish import publish as publish_feed  # noqa: E402
from mobile.vision_local import LocalVision     # noqa: E402


def boot():
    det = HOME / "models" / "det.onnx"
    rec = HOME / "models" / "rec.onnx"
    if not det.exists():
        raise SystemExit(f"缺少模型 {det}")
    ocr_lite.set_models(str(det), str(rec))
    dev = LocalDevice()
    return dev, LocalVision(dev)


def cmd_doctor(args):
    dev, v = boot()
    print("activity:", dev.current_activity())
    print("size    :", v.size())
    print("wake    :", dev.wake())
    socks = cdp_local.sockets(dev)
    print("sockets :", socks)
    pages = cdp_local.pages(dev)
    print("pages   :", [(p.get("url") or "")[:60] for p in pages])
    items = v.read()
    print(f"ocr     : {len(items)} items, sample={[i.text for i in items[:5]]}")
    return 0


def cmd_test(args):
    dev, v = boot()
    rows = engine.latest(dev, v, args.name, args.count)
    print(f"\n{args.name} 最近 {len(rows)} 篇：\n")
    for i, r in enumerate(rows, 1):
        print(f"{i}. {r['publish_text'] or '-'}  {r['title']}")
        print(f"   {r['url']}")
    return 0


def cmd_run(args):
    dev, v = boot()
    st = store.Store(str(HOME / "werss.db"))
    st.ensure_account(args.slug, args.name)
    cfg_path = HOME / "config.json"
    cfg = json.loads(cfg_path.read_text(encoding="utf-8")) if cfg_path.exists() else {}
    full = bool(cfg.get("fetch_full_text", True))
    res = engine.run_account(dev, v, st, args.name, args.slug, full_text=full)
    print("result:", res)
    arts = st.articles(args.slug, limit=50)
    out = HOME / "feed" / args.slug / "rss.xml"
    out.parent.mkdir(parents=True, exist_ok=True)
    rss.write_feed(out, args.name, arts, max_items=50, include_content=full)
    publish_feed(args.name, out, print, slug=args.slug)
    print("feed:", out, len(arts), "items")
    return 0 if "error" not in res else 2


def main(argv=None):
    ap = argparse.ArgumentParser(prog="mobile.cli")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("doctor").set_defaults(func=cmd_doctor)
    p = sub.add_parser("test")
    p.add_argument("name")
    p.add_argument("--count", type=int, default=3)
    p.set_defaults(func=cmd_test)
    p = sub.add_parser("run")
    p.add_argument("name")
    p.add_argument("--slug", required=True)
    p.set_defaults(func=cmd_run)
    args = ap.parse_args(argv)
    return args.func(args) or 0


if __name__ == "__main__":
    raise SystemExit(main())
