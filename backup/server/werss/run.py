"""命令行入口。

    python -m werss.run whoami
    python -m werss.run cards
    python -m werss.run account 果壳 --slug guoke --max 3
"""
from __future__ import annotations

import argparse
import json
import random
import re
import sys
import time
from datetime import datetime
from pathlib import Path

from . import article, cdp, discover, ocr, profiles, rss
from .adb import Adb, AdbError
from .config import Config
from .store import Store
from .vision import Vision

PORT = 9300


def _connect(cfg: Config) -> Adb:
    adb = Adb()
    adb.connect(cfg.host, cfg.port)
    if not adb.wake():
        raise SystemExit("设备无法唤醒，检查是否关机/断网")
    adb.keep_awake()
    return adb


def _activity(adb: Adb) -> str:
    try:
        return adb.current_activity()
    except AdbError:
        return ""


def _ensure_profile(adb: Adb, tries: int = 3) -> bool:
    """从任意界面回到公众号主页；卡在文章页时先按返回。"""
    for i in range(tries):
        act = _activity(adb)
        if "ContactInfoUI" in act and not article.article_page():
            return True
        adb.keyevent(4)
        time.sleep(1.2)
    return False


def _cdp_ready(adb: Adb) -> None:
    """把所有 xweb 进程的 devtools socket 都 forward 出来。

    微信同时有 privileged / sandboxed 两个 webview 进程，文章页可能落在任意一个上，
    只 forward 第一个会在玄学时刻找不到页面。
    """
    socks = cdp.devtools_sockets(adb)
    if not socks:
        raise SystemExit("找不到 devtools socket：微信没开 inspector，先在微信里打开 debugxweb 页面")
    for i, sock in enumerate(socks[:4]):
        cdp.forward(adb, sock, PORT + i)
    article.page_list()


def cmd_whoami(args, cfg):
    adb = _connect(cfg)
    print("activity:", _activity(adb))
    socks = cdp.devtools_sockets(adb)
    print("sockets :", socks)
    for i, sock in enumerate(socks[:4]):
        cdp.forward(adb, sock, PORT + i)
    for p in article.page_list():
        print("  [page]", ((p.get("url") or "")[:120]))
    return 0


def cmd_cards(args, cfg):
    adb = _connect(cfg)
    v = Vision(adb)
    w, h = v.size()
    items = v.read()
    cards = profiles.parse(items, w, h)
    print(f"OCR {len(items)} 项，切出 {len(cards)} 张卡片：")
    for c in cards:
        print("  ", c)
    return 0


def _back_to_profile(adb: Adb, timeout: float = 15.0) -> bool:
    """只看 Activity。不再检查 CDP 页面——那个 target 可能比界面晚消失好几秒。"""
    adb.keyevent(4)
    deadline = time.time() + timeout
    while time.time() < deadline:
        if "ContactInfoUI" in _activity(adb):
            return True
        time.sleep(0.5)
    return False


def cmd_account(args, cfg):
    adb = _connect(cfg)
    v = Vision(adb)
    store = Store(cfg.db_path)
    _cdp_ready(adb)

    if args.open or not _ensure_profile(adb):
        print(f"导航到公众号主页：{args.name}")
        if not discover.find_and_open(adb, v, args.name):
            print(f"没能在公众号列表里找到「{args.name}」")
            return 2

    # 微信会记住主页的滚动位置：上次停在中途，本次就会从那里开始，漏掉上面的新文章。
    # 起点必须在可滚动区域（下面的列表），不能落在顶部那块固定的大卡片上。
    w0, h0 = v.size()
    for _ in range(6):
        adb.swipe(w0 // 2, int(h0 * 0.60), w0 // 2, int(h0 * 0.92), 320)
        time.sleep(0.3)
    time.sleep(2.0)   # 列表是异步渲染的，滑到顶后要等一拍再截图

    if not args.slug:
        import hashlib
        slug = "acc" + hashlib.md5(args.name.encode("utf-8")).hexdigest()[:6]
    else:
        slug = args.slug
    store.ensure_account(slug, args.name)
    watermark = store.watermark(slug)
    print(f"账号 {args.name}({slug})  水位线 mid={watermark[0]} idx={watermark[1]}  已有 {store.count(slug)} 篇")

    w, h = v.size()
    seen: set[str] = set()
    opened = 0
    dup = 0
    opened_mids: set[int] = set()
    known_streak = 0
    new_count = 0
    biz = ""
    screens = 0
    empty = 0
    reloads = 0
    done = False
    hit_limit = False

    while screens < args.screens and not done:
        items = v.read()
        base_hash = v.last_hash()
        if screens == 0 and not any(
            it.text.strip() == args.name and it.cy < h * 0.45 for it in items
        ):
            # 导航失败时最容易出现的错误：读到的是上一个号的文章，而且完全不报错
            v.dump("wrong_account")
            print(f"当前页面不是「{args.name}」，放弃（截图已存）")
            return 4
        cards = [c for c in profiles.parse(items, w, h) if c.title not in seen]

        # 只有"整屏只剩一张卡片、还贴在底部"时才上滑，否则会把顶部的新文章顶出屏幕
        if screens == 0 and len(cards) <= 1 and cards and cards[0].y > h * 0.75:
            print("时间线位置偏低，先上滑")
            v.scroll(int(cards[0].y - h * 0.35), duration=random.randint(280, 460))
            time.sleep(random.uniform(1.2, 2.2))
            items = v.read()
            cards = [c for c in profiles.parse(items, w, h) if c.title not in seen]

        if not cards:
            # 主页顶部偶尔是空白的（列表异步渲染），空滑不计入 screens，最多试 3 次
            if empty >= 3:
                print("连续空屏，放弃")
                break
            empty += 1
            print("本屏没有卡片，下滑重试")
            v.scroll_list(h)
            time.sleep(random.uniform(1.6, 2.6))
            continue

        stale = False
        for idx, card in enumerate(cards):
            # 从文章返回后微信会把列表恢复到略有偏差的位置，按旧坐标点会点错卡片
            if opened and v.screen_hash() != base_hash:
                stale = True
                break
            if opened >= args.max:
                print(f"达到上限 {args.max}，停止")
                hit_limit = True
                done = True
                break
            if known_streak >= cfg.stop_after_known:
                print(f"连续 {known_streak} 篇已收录，停止")
                done = True
                break

            seen.add(card.title)
            v.tap_item(card)
            page = article.wait_article_page(timeout=12)
            if not page:
                # 微信会为新页面起新的 xweb 进程，旧的 forward 就失效了；重扫一次
                _cdp_ready(adb)
                page = article.wait_article_page(timeout=10)
            if not page:
                print(f"  [{idx}] 卡片没打开：{card.title[:20]}")
                adb.keyevent(4)
                time.sleep(1.2)
                continue

            data = None
            for attempt in range(2):
                try:
                    data = article.extract(page["webSocketDebuggerUrl"], slug=slug)
                    break
                except Exception as e:
                    # devtools 连接偶尔会被微信自己掐掉，换个 target 再试一次
                    print(f"  [{idx}] 取数失败({e})，重试")
                    time.sleep(1.2)
                    page = article.wait_article_page(timeout=8) or page
            if data is None:
                _back_to_profile(adb)
                continue
            if not data["title"]:
                data["title"] = card.title      # 页面模板变了时的兜底

            if data["mid"] in opened_mids:
                dup += 1
                print(f"  [{idx}] 重复 mid={data['mid']}，跳过")
                _back_to_profile(adb)
                # 大图卡片整块都是热区，点不同位置会打开同一篇；连续两次就换屏
                if dup >= 2:
                    print("  同一篇被反复打开，跳到下一屏")
                    break
                continue
            dup = 0
            opened_mids.add(data["mid"])

            opened += 1
            biz = data["biz"] or biz
            is_new = (data["mid"], data["idx"]) > watermark
            tag = "NEW" if is_new else "old"
            print(f"  [{idx}] {tag} mid={data['mid']}.{data['idx']} {data['publish_text']} {data['title'][:24]}")

            if is_new:
                data["slug"] = slug
                store.save(data)
                watermark = max(watermark, (data["mid"], data["idx"]))
                store.set_watermark(slug, *watermark)
                new_count += 1
                known_streak = 0
            else:
                known_streak += 1

            article.humanized_read(v, page["webSocketDebuggerUrl"], cfg, new=is_new)
            if not _back_to_profile(adb):
                v.dump("backfail")
                print("  返回主页失败，停止")
                done = True
                break
            time.sleep(random.uniform(0.8, 2.0))

        if done:
            break
        if stale:
            reloads += 1
            if reloads > 3:
                print("列表反复位移，停止")
                break
            print("  列表位置变了，重新识别本屏")
            continue
        v.scroll_list(h)
        time.sleep(random.uniform(1.5, 2.8))
        screens += 1

    arts = store.articles(slug, limit=cfg.max_items)
    link = (f"https://mp.weixin.qq.com/mp/profile_ext?action=home&__biz={biz}&scene=124#wechat_redirect"
            if biz else "https://mp.weixin.qq.com/")
    out = Path(cfg.output_dir) / slug / "rss.xml"
    rss.write_feed(out, args.name, arts, link=link, base_url=cfg.base_url, max_items=cfg.max_items)
    print(f"新增 {new_count} 篇，库内 {store.count(slug)} 篇 -> {out}")
    print(f"RESULT new={new_count} hit_limit={int(hit_limit)} opened={opened}")
    return 0


def _norm_title(t: str) -> str:
    """去掉标点和空白再比较。同一篇的标题在两次 OCR 里常差一个问号。"""
    return re.sub(r"[\s\W_]+", "", t or "")


def _plausible(card, width: int) -> bool:
    """过滤掉悬浮按钮、广告位、图标这类被 OCR 误当成卡片的文本。"""
    t = card.title.strip()
    if len(t) < 6:
        return False
    if card.x > width * 0.85:
        return False
    if re.fullmatch(r"[A-Za-z0-9 ._\-]+", t):
        return False
    return True


def cmd_latest(args, cfg):
    """取指定公众号最近 N 篇，不受水位线影响，只打印不落库。"""
    adb = _connect(cfg)
    v = Vision(adb)
    _cdp_ready(adb)

    if args.open or not _ensure_profile(adb):
        print(f"导航到：{args.name}")
        if not discover.find_and_open(adb, v, args.name):
            print(f"没找到「{args.name}」")
            return 2

    w, h = v.size()
    for _ in range(6):
        adb.swipe(w // 2, int(h * 0.60), w // 2, int(h * 0.92), 320)
        time.sleep(0.3)
    time.sleep(2.0)

    items = v.read()
    if not any(it.text.strip() == args.name and it.cy < h * 0.45 for it in items):
        v.dump("wrong_account")
        print(f"当前页面不是「{args.name}」，放弃")
        return 4

    results: list[dict] = []
    seen_mid: set[int] = set()
    used_titles: set[str] = set()
    empty = 0
    fails = 0
    screens = 0
    reloads = 0
    base_hash = v.last_hash()

    attempts = 0
    while len(results) < args.count and attempts < args.count * 5:
        attempts += 1
        # 每篇都重新识别一次再点：返回后列表位置会变，缓存坐标必然点错
        items = v.read()
        cards = [c for c in profiles.parse(items, w, h)
                 if _plausible(c, w) and _norm_title(c.title) not in used_titles]
        if not cards:
            print("  本屏没有可用卡片，下滑")
            v.scroll_list(h)
            continue

        card = cards[0]
        used_titles.add(_norm_title(card.title))
        print(f"  点开：{card.title[:24]} @({card.cx},{card.cy})")
        v.tap_item(card)
        page = article.wait_article_page(timeout=12)
        if not page:
            _cdp_ready(adb)
            page = article.wait_article_page(timeout=10)
        if not page:
            print("    没打开")
            fails += 1
            adb.keyevent(4)
            time.sleep(1.0)
            if fails >= 3:
                print("连续打不开，中止")
                break
            continue
        fails = 0

        data = None
        for attempt in range(2):
            try:
                data = article.extract(page["webSocketDebuggerUrl"], slug=args.slug or "tmp")
                break
            except Exception as e:
                print(f"    取数失败({e})，重试")
                time.sleep(1.2)
                page = article.wait_article_page(timeout=8) or page
        if data is None:
            _back_to_profile(adb)
            continue
        if not data["title"]:
            data["title"] = card.title
        if data["mid"] in seen_mid:
            print("    重复，跳过")
            _back_to_profile(adb)
            continue
        seen_mid.add(data["mid"])
        results.append(data)

        if args.fast:
            time.sleep(random.uniform(1.5, 3.2))
        else:
            article.humanized_read(v, page["webSocketDebuggerUrl"], cfg, new=True)
        _back_to_profile(adb)

    results.sort(key=lambda x: x.get("publish_ts") or 0, reverse=True)

    if args.json:
        print(json.dumps(results, ensure_ascii=False, indent=2))
        return 0

    print(f"\n{args.name} 最近 {len(results)} 篇：\n")
    for i, a in enumerate(results, 1):
        print(f"{i}. {a['publish_text'] or '-'}  {a['title']}")
        print(f"   {a['url']}")
    return 0


def cmd_all(args, cfg):
    if not cfg.accounts:
        print("config.yaml 里没有 accounts")
        return 2
    todo = list(cfg.accounts)
    if args.shuffle:
        random.shuffle(todo)

    adb = _connect(cfg)
    v = Vision(adb)
    _cdp_ready(adb)

    ok = 0
    for i, acc in enumerate(todo, 1):
        print(f"\n===== [{i}/{len(todo)}] {acc.name} =====")
        sub = argparse.Namespace(name=acc.name, slug=acc.slug, max=args.max,
                                 screens=args.screens, open=True)
        try:
            if cmd_account(sub, cfg) == 0:
                ok += 1
        except Exception as e:
            print("  失败:", e)
        if i < len(todo):
            pause = random.uniform(args.gap_min, args.gap_max)
            print(f"  休息 {pause:.0f}s")
            time.sleep(pause)
    print(f"\n完成 {ok}/{len(todo)}")
    return 0 if ok else 1


def main(argv=None):
    ap = argparse.ArgumentParser(prog="werss.run")
    ap.add_argument("-c", "--config", default="config.yaml")
    sub = ap.add_subparsers(dest="cmd", required=True)

    sub.add_parser("whoami").set_defaults(func=cmd_whoami)
    sub.add_parser("cards").set_defaults(func=cmd_cards)

    p = sub.add_parser("account")
    p.add_argument("name")
    p.add_argument("--slug", default="")
    p.add_argument("--max", type=int, default=6)
    p.add_argument("--screens", type=int, default=3)
    p.add_argument("--open", action="store_true", help="先从通讯录导航到该公众号")
    p.set_defaults(func=cmd_account)

    p = sub.add_parser("latest", help="取某号最近 N 篇")
    p.add_argument("name")
    p.add_argument("--count", type=int, default=5)
    p.add_argument("--slug", default="")
    p.add_argument("--screens", type=int, default=4)
    p.add_argument("--open", action="store_true", help="先从通讯录导航过去")
    p.add_argument("--json", action="store_true")
    p.add_argument("--fast", action="store_true", help="不进正文阅读，只取数")
    p.set_defaults(func=cmd_latest)

    p = sub.add_parser("all", help="按配置跑所有公众号")
    p.add_argument("--max", type=int, default=4)
    p.add_argument("--screens", type=int, default=3)
    p.add_argument("--shuffle", action="store_true", default=True)
    p.add_argument("--no-shuffle", dest="shuffle", action="store_false")
    p.add_argument("--gap-min", type=float, default=25)
    p.add_argument("--gap-max", type=float, default=90)
    p.set_defaults(func=cmd_all)

    args = ap.parse_args(argv)
    cfg = Config.load(args.config)
    ocr.set_backend(cfg.ocr_backend)
    if args.cmd in ("account", "latest", "all"):
        print(f"[ocr={cfg.ocr_backend}]", flush=True)
    try:
        return args.func(args, cfg) or 0
    except AdbError as e:
        print("ADB 错误:", e, file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
