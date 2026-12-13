"""手机端抓取引擎：导航 -> 卡片 -> 点开 -> 取数 -> 阅读 -> 返回。"""
from __future__ import annotations

import json
import os
import random
import re
import threading
import time
import unicodedata
from difflib import SequenceMatcher
from datetime import datetime, timedelta, timezone
from pathlib import Path

from werss import discover, profiles
from werss.article import JS_EXTRACT, clean_url, parse_publish
from werss.textutil import clean_title

from . import cdp_local

TZ = timezone(timedelta(hours=8))   # 手机上没有 tzdata，固定东八区

_STOP = threading.Event()


class Stopped(RuntimeError):
    """用户在通知栏点击「停止抓取」后，从抓取循环中退出。"""


def clear_stop() -> None:
    _STOP.clear()


def request_stop() -> None:
    _STOP.set()


def stop_requested() -> bool:
    return _STOP.is_set()


def _check_stop() -> None:
    if _STOP.is_set():
        raise Stopped("用户手动停止")


def _config_bool(key: str, default: bool) -> bool:
    try:
        home = Path(os.environ.get("WERSS_HOME", "/data/data/com.termux/files/home/werss_app"))
        value = json.loads((home / "config.json").read_text(encoding="utf-8")).get(key, default)
        return bool(value)
    except Exception:
        return default


def _debug_capture() -> bool:
    return _config_bool("debug_capture", False)


def _debug_log() -> bool:
    # 详细日志默认开启；需要时可把 config.json 的 debug_log 设为 false。
    return _config_bool("debug_log", True)


def _tkey(s: str) -> str:
    """标题归一化：全半角、空格、标点、大小写都不算。"""
    s = unicodedata.normalize("NFKC", s or "")
    return "".join(ch for ch in s if ch.isalnum()).lower()


def _pos_tried(tried: list[tuple[bytes, int]], sig: bytes, y: int, tol: int = 80) -> bool:
    """同一屏、纵向位置相近的卡片视为同一张。

    OCR 标题会抖动（同一张卡这次认成「当傻子了。。」、下次认成完整标题），
    但它在画面上的纵向位置基本不变；不同卡片的间距通常 >150px。
    屏幕摘要变了（滚动过/列表重排）就不再用旧位置，避免把新卡片误判成旧卡。
    """
    if not sig:
        return False
    return any(s == sig and abs(y - ty) <= tol for s, ty in tried)


def _is_blocked_title(title: str, blocked: set[str]) -> bool:
    """标题是否已经处理过；容忍 OCR 截断/多出「全文」的变体。

    blocked 里放的是本轮实际取到的完整标题。OCR 常把长标题截成前缀，
    或末尾多认出一个「全文」；只做“候选是已知标题前缀”的保守匹配，
    避免同一篇被反复点开，又不做任意包含匹配。
    """
    t = _tkey(title)
    if t.endswith("全文"):
        t = t[:-2]
    if not t:
        return False
    if t in blocked:
        return True
    if len(t) < 5:
        return False
    for b in blocked:
        if t in b or b in t:
            return True
        # OCR 偶尔漏字（2077 -> 207），用相似度兜住；阈值保守，
        # 只屏蔽本轮已经打开过的标题，避免把不同文章误判成重复。
        if len(t) >= 6 and SequenceMatcher(None, t, b).ratio() >= 0.90:
            return True
    return False


def _same_title(a: str, b: str) -> bool:
    """判断两张卡/文章标题是否同一篇，容忍 OCR 截断和漏字。"""
    ta, tb = _tkey(a), _tkey(b)
    if not ta or not tb:
        return False
    if ta == tb or ta in tb or tb in ta:
        return True
    return len(ta) >= 6 and len(tb) >= 6 and SequenceMatcher(None, ta, tb).ratio() >= 0.88


def _recent_title(recent: list[tuple[int, str]], title: str) -> bool:
    """标题是不是最近打开文章的片段/包含关系。

    只用来给候选排序（疑似重复放到后面），不作为“跳过”依据：
    没有正常候选时仍会点它，所以不会漏掉另一篇相似标题的文章。
    """
    t = _tkey(title)
    if len(t) < 2:
        return False
    for _, full in recent:
        if not full:
            continue
        if t == full or t in full or full in t:
            return True
    return False


def _record_title_mismatch(slug: str, card, data: dict) -> None:
    """记录 OCR 卡片标题和 CDP 页面标题的差异，供后续噪声分析。

    不改抓取行为：等于/正常包含不记；短片段和完全不同的标题写入
    $WERSS_HOME/ocr_noise.jsonl，每行一个 JSON。
    """
    ocr = (getattr(card, "title", "") or "").strip()
    cdp = (data.get("title") or "").strip()
    a, b = _tkey(ocr), _tkey(cdp)
    if not a or not b or a == b:
        return
    if a in b:
        kind = "short_fragment" if len(a) <= 6 else None
    elif b in a:
        kind = "cdp_fragment"
    else:
        kind = "different"
    if kind is None:
        return
    home = Path(os.environ.get("WERSS_HOME", "/data/data/com.termux/files/home/werss_app"))
    rec = {
        "at": datetime.now(TZ).isoformat(timespec="seconds"),
        "slug": slug,
        "account": data.get("account") or "",
        "ocr_title": ocr,
        "cdp_title": cdp,
        "kind": kind,
        "mid": data.get("mid"),
        "idx": data.get("idx"),
        "x": getattr(card, "x", None),
        "y": getattr(card, "y", None),
    }
    try:
        with (home / "ocr_noise.jsonl").open("a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    except OSError:
        pass


def _is_more(text: str) -> bool:
    t = (text or "").strip()
    return bool(re.fullmatch(r"余下\d+篇", t)) or t in ("查看更多", "更多消息", "全部消息")


def page_urls(dev) -> set:
    """点击前已有的文章页 URL 集合。用来判断"这次是不是真的开了新文章"。"""
    try:
        return {p.get("url") for p in cdp_local.pages(dev) if p.get("url")}
    except Exception:
        return set()


def _inspector_ready(dev) -> bool:
    """检查是否有 XWeb（Chrome >= 120）的 devtools socket。"""
    try:
        for name in cdp_local.sockets(dev, max_age=0):
            try:
                v = cdp_local.http_json(name, "/json/version", timeout=1.5)
            except Exception:
                continue
            browser = str((v or {}).get("Browser") or "") if isinstance(v, dict) else ""
            m = re.search(r"Chrome/(\d+)", browser)
            if m and int(m.group(1)) >= 120:
                return True
    except Exception:
        pass
    return False


def open_inspector(dev, log=None) -> bool:
    """用微信自己的 WebViewUI 打开 debugxweb 开关页。

    关键点：页面白屏不代表失败，必须等 /proc/net/unix 里出现 devtools
    socket 才能关调试页。只等固定 3.5 秒会在慢机器上过早退出。
    """
    if _inspector_ready(dev):
        if log:
            log("  [debug] inspector 已经是 XWeb 状态")
        return True
    try:
        baseline = len(cdp_local.sockets(dev, max_age=0))
    except Exception:
        baseline = 0
    for attempt in range(1, 4):
        if log:
            log(f"  [debug] 自动打开微信 inspector 开关页 debugxweb.qq.com（第 {attempt} 次）")
        try:
            dev.sh('am start -n com.tencent.mm/.plugin.webview.ui.tools.WebViewUI '
                   '--es url "http://debugxweb.qq.com/?inspector=true"', timeout=20)
            # 不要固定 3.5 秒后就退出；先等 inspector socket 真正出现。
            got = False
            until = time.time() + 15.0
            while time.time() < until:
                try:
                    socks = cdp_local.sockets(dev, max_age=0)
                except Exception:
                    socks = []
                if _inspector_ready(dev) or len(socks) > baseline or (not baseline and socks):
                    got = True
                    if log:
                        log(f"  [debug] inspector sockets={len(socks)} "
                            f"(baseline={baseline})")
                    break
                time.sleep(0.8)
            # 调试页有时一层 BACK 退不掉；最多退 3 次，但不要盲退到桌面。
            for _ in range(3):
                if "WebViewUI" not in dev.current_activity():
                    break
                dev.keyevent(4)
                time.sleep(1.0)
            if got:
                return True
            if log:
                log(f"  [debug] inspector 第 {attempt} 次未出现 devtools socket，重试")
        except Exception as e:
            if log:
                log(f"  [debug] 自动打开 inspector 第 {attempt} 次失败: {e}")
            time.sleep(1.0)
    return False


def wait_article_page(dev, timeout: float = 20.0, before: set | None = None,
                      deadline: float | None = None):
    """等文章页。微信先加载 __tmpl__ 模板壳再跳 /s?...，超时后问一次页面自己。

    传了 before（点击前已有的 URL 集合）就只认换过地址的页面，避免拿到上一篇没关掉的 webview。
    """
    if deadline is not None:
        timeout = min(timeout, max(0.0, deadline - time.time()))
        if timeout <= 0:
            return None
    until = time.time() + timeout
    while time.time() < until:
        _check_stop()
        for p in cdp_local.pages(dev):
            url = p.get("url") or ""
            if "mp.weixin.qq.com/s?" in url and (before is None or url not in before):
                return p
        time.sleep(0.5)

    _check_stop()
    for p in cdp_local.pages(dev):
        if "mp.weixin.qq.com" in (p.get("url") or ""):
            try:
                href = cdp_local.evaluate(dev, p, "location.href", timeout=5)
            except Exception:
                continue
            if href and "mp.weixin.qq.com/s?" in href:
                return dict(p, url=href)
    return None


DATE_RE = re.compile(r"(\d{4}\s*年|\d{1,2}\s*月\s*\d{1,2}\s*日|\d{4}-\d{1,2}-\d{1,2}"
                     r"|今天|昨天|前天|星期|周[一二三四五六日])")


def extract(dev, page, slug: str, wait_title: float = 25.0, log=None) -> dict:
    # wait_article_page 只要 URL 变成 /s? 就返回；微信的正文是异步渲染的，
    # 第二个页面起经常先出现模板壳。这里必须等标题/正文和时间到位，不能只取一次。
    raw = {}
    until = time.time() + wait_title
    while time.time() < until:
        _check_stop()
        try:
            raw = cdp_local.evaluate(dev, page, JS_EXTRACT) or {}
        except Exception:
            raw = {}
        if (raw.get("title") or raw.get("content_text")) and (raw.get("publish_text") or raw.get("ct")):
            break
        time.sleep(0.7)
    ptext = (raw.get("publish_text") or "").strip()
    if ptext and not DATE_RE.search(ptext):
        ptext = ""          # 取到的是作者名之类，不是发布时间
    data = {
        "title": (raw.get("title") or "").strip(),
        "publish_text": ptext,
        "account": raw.get("account") or "",
        "author": raw.get("author") or "",
        "biz": raw.get("biz") or "",
        "mid": int(raw["mid"]) if raw.get("mid") else 0,
        "idx": int(raw["idx"]) if raw.get("idx") else 0,
        "url": clean_url(raw.get("href") or ""),
        "chars": int(raw.get("chars") or 0),
        "scroll_h": int(raw.get("scroll_h") or 0),
        "view_h": int(raw.get("view_h") or 0),
        "content_html": raw.get("content_html") or "",
        "content_text": raw.get("content_text") or "",
    }
    ct = str(raw.get("ct") or "").strip()
    data["publish_ts"] = int(ct) if ct.isdigit() and len(ct) >= 10 else parse_publish(data["publish_text"])
    data["title"] = clean_title(data["title"], data.get("content_text") or "",
                                data.get("account") or "", data.get("publish_ts"))
    data["guid"] = f"{slug}:{data['biz']}:{data['mid']}:{data['idx']}"
    if log:
        log(f"    extract mid={data['mid']}.{data['idx']} "
            f"title={(data['title'] or '')[:40]!r} account={data['account']!r} "
            f"publish={(data['publish_text'] or '')!r} chars={data['chars']} "
            f"content={len(data.get('content_text') or '')}")
    return data


def read_article(v, dev, page, mood: float = 1.0, deadline: float | None = None,
                 stats: dict | None = None, log=None) -> None:
    """拟人化阅读：滚动 + 停留，按字数控制总时长。

    deadline 是本次任务的绝对截止时间，快到了就不再磨蹭。
    stats 是 extract() 已经拿到的 chars/scroll_h/view_h；传进来就不用再开一次 CDP。
    """
    _check_stop()
    if not stats or not stats.get("chars"):
        try:
            stats = cdp_local.evaluate(dev, page, JS_STATS) or {}
        except Exception:
            stats = {}
    chars = int(stats.get("chars") or 0)
    view_css = int(stats.get("view_h") or 0) or 780
    scroll_css = int(stats.get("scroll_h") or 0) or view_css
    w, h = v.size()
    scale = max(h / max(view_css, 1), 1.0)
    total_phys = max(scroll_css - view_css, 0) * scale
    if log:
        log(f"    read start chars={chars} total_phys={total_phys:.0f} "
            f"view={view_css} scroll={scroll_css}")

    if total_phys < h * 0.35:
        nap = max(1.0, min(chars * 0.02, 6))
        if deadline is not None:
            nap = min(nap, max(0.0, deadline - time.time()))
        time.sleep(nap)
        _check_stop()
        return

    r = random.random()
    depth = 1.0 if r < 0.5 else (random.uniform(0.45, 0.85) if r < 0.8 else random.uniform(0.1, 0.32))
    target = total_phys * depth
    pace = 0.02 * mood
    moved = 0.0
    end = time.time() + min(60.0, max(8.0, chars * pace * 1.2))
    if deadline is not None:
        end = min(end, deadline)

    for _ in range(24):
        _check_stop()
        if moved >= target or time.time() >= end:
            break
        d = v.scroll_read()
        moved += d
        sleep = d / max(total_phys, 1) * chars * pace * random.uniform(0.7, 1.3)
        if log:
            log(f"    read scroll d={d} moved={moved:.0f}/{target:.0f} sleep={sleep:.1f}")
        time.sleep(max(0.2, min(sleep, 4.5)))
    _check_stop()
    time.sleep(random.uniform(0.3, 0.9))
    _check_stop()
    if log:
        log(f"    read done moved={moved:.0f}/{target:.0f}")


JS_STATS = "({chars: document.body.innerText.length, scroll_h: document.body.scrollHeight, view_h: window.innerHeight})"


def skim_article(v, data: dict, deadline: float | None = None) -> None:
    """已入库文章：不读全文，但像人一样翻一两下再退，避免点开就秒回。"""
    _check_stop()
    scroll_css = int(data.get("scroll_h") or 0)
    view_css = int(data.get("view_h") or 0) or 780
    _, h = v.size()
    total_phys = max(scroll_css - view_css, 0) * max(h / max(view_css, 1), 1.0)
    if total_phys < h * 0.30:
        nap = random.uniform(0.9, 1.8)
        if deadline is not None:
            nap = min(nap, max(0.0, deadline - time.time()))
        time.sleep(nap)
        _check_stop()
        return

    for _ in range(random.choice((1, 1, 2))):
        _check_stop()
        if deadline is not None and time.time() >= deadline:
            break
        v.scroll_read(distance=h * random.uniform(0.10, 0.22))
        time.sleep(random.uniform(0.45, 1.1))
    _check_stop()


def pub_date(ts) -> "datetime.date | None":
    """发布时间戳 -> 东八区日期。取不到返回 None。"""
    try:
        return datetime.fromtimestamp(int(ts), TZ).date() if ts else None
    except (OSError, ValueError, TypeError):
        return None


def invalid_reason(data, expected_name: str | None = None) -> str:
    """返回空串表示有效，否则返回可直接写进日志的原因。"""
    if not data:
        return "没有取到页面数据"
    try:
        if int(data.get("mid") or 0) <= 0 or int(data.get("idx") or 0) < 1:
            return f"mid/idx 无效 ({data.get('mid')}.{data.get('idx')})"
    except (TypeError, ValueError):
        return "mid/idx 不是数字"
    title = (data.get("title") or "").strip()
    if not title:
        return "标题为空"
    if title in ("微信公众平台", "微信"):
        return f"标题是页面壳 ({title})"
    # 时间必须拿到：页面骨架阶段 ct / #publish_time 都还没有，这时存进来的
    # 文章会永远缺时间（RSS 里也没有 pubDate），必须判失败重试。
    if not data.get("publish_ts") and not (data.get("publish_text") or "").strip():
        return "发布时间为空"
    if not (data.get("biz") or "").strip():
        return "biz 为空"
    if "mp.weixin.qq.com/s" not in (data.get("url") or ""):
        return f"URL 不是文章页 ({data.get('url') or ''})"
    account = (data.get("account") or "").strip()
    if expected_name and account and not discover.same_name(account, expected_name):
        return f"公众号不匹配 ({account!r} != {expected_name!r})"
    return ""


def valid(data, expected_name: str | None = None) -> bool:
    """文章页没加载完/拿到旧页时，宁可判失败，也不能把脏数据写进库。"""
    return not invalid_reason(data, expected_name)


def scroll_back(dev, w: int, h: int) -> None:
    """往上回一点（内容往下走），用来确认边界那组有没有漏展开的「余下 N 篇」。"""
    dev.swipe(w // 2, int(h * 0.34), int(w * random.uniform(0.45, 0.55)), int(h * 0.56), 520)
    time.sleep(random.uniform(0.6, 1.2))


def scroll_to_top(dev, v, w: int, h: int, tries: int = 8, log=None,
                  deadline: float | None = None) -> bool:
    """滚到主页顶部：连续两张截图指纹一致说明滚不动了（已经到顶）。"""
    prev = None
    for i in range(tries):
        _check_stop()
        if deadline is not None and time.time() >= deadline:
            log and log("  到单次时长上限，停止回顶")
            return False
        cur = v.screen_hash()
        if prev is not None and cur == prev:
            log and log(f"  已到列表顶部（{i} 次上滑）")
            return True
        prev = cur
        dev.swipe(int(w * random.uniform(0.45, 0.55)), int(h * 0.20),
                  int(w * random.uniform(0.45, 0.55)), int(h * 0.80),
                  random.randint(280, 450))
        time.sleep(random.uniform(0.5, 0.9))
    log and log(f"  连续 {tries} 次上滑仍未到顶")
    return False


def back_to_profile(dev, timeout: float = 8.0, tries: int = 3, log=None, deadline: float | None = None, v=None) -> bool:
    """从文章页退回公众号主页。偶尔 BACK 一次回不到（中间夹了视频/浮层），多退几次。

    activity 变成 ContactInfoUI 时返回动画还没结束，立刻截图会拍到「左列表、右文章」
    的转场帧；必须等两帧指纹一致再交给上层。传入 v 才启用等待。
    """
    for i in range(tries):
        _check_stop()
        if deadline is not None and time.time() >= deadline:
            return False
        dev.keyevent(4)
        until = time.time() + timeout
        if deadline is not None:
            until = min(until, deadline)
        while time.time() < until:
            if "ContactInfoUI" in dev.current_activity():
                if v is None:
                    return True
                t0 = time.time()
                last = None
                stable = 0
                while time.time() < until:
                    _check_stop()
                    sig = v.screen_hash()
                    if sig == last:
                        stable += 1
                        if stable >= 2 and time.time() - t0 >= 0.8:
                            return True
                    else:
                        stable = 0
                        last = sig
                    time.sleep(0.3)
                return True
            time.sleep(0.4)
        if log:
            act = dev.current_activity().split("/")[-1]
            log(f"  第 {i + 1} 次返回没到主页（{act}）")
    return False


def run_account(dev, v, store, name: str, slug: str, log=None,
                budget_sec: float = 720.0, full_text: bool = True) -> dict:
    """按发布时间从新到旧扫描，直到完整前缀/初始化 floor/列表底部。

    mid 只作为组身份，不用它判断新旧：定时/草稿发布的文章可能拿到更小的
    mid 却发布得更晚。一次运行不按文章篇数截断；超时、通道异常、身份未确认
    都会保持边界不变，下一轮从顶部重扫。
    """
    log = log or (lambda m: None)
    discover.set_logger(log)
    deadline = time.time() + budget_sec
    if not dev.wake():
        return {"error": "设备无法唤醒"}
    try:
        dev.keep_awake(int(min(max(budget_sec + 300, 600), 3600)))
    except Exception as e:
        log(f"  设置屏幕常亮失败：{e}")
    log(f"开始抓取「{name}」")
    if not discover.find_and_open(dev, v, name, deadline=deadline):
        return {"error": f"找不到公众号 {name}"}
    _check_stop()
    log(f"已进入主页（{dev.current_activity().split('/')[-1]}）")

    w, h = v.size()
    if not scroll_to_top(dev, v, w, h, log=log, deadline=deadline):
        return {"error": "公众号主页回不到顶部，放弃本次（不推进水位线）"}

    items = v.read()
    if not any(discover.same_name(it.text.strip(), name) and it.cy < h * 0.45 for it in items):
        top = [it.text.strip() for it in items if it.cy < h * 0.30 and it.text.strip()]
        seen = "、".join(top[:3]) or "读不到标题"
        log(f"  标题栏不是「{name}」，看到的是：{seen}（可能改名了）")
        return {"error": f"当前页面不是 {name}（标题栏：{seen}）"}

    prefix_mid, init_floor, prefix_ts, init_floor_ts = store.group_state(slug)
    initializing = init_floor == 0
    if initializing:
        log("初始化：只抓最近 3 次更新，再往前不抓")
    else:
        log(f"上次完整前缀 mid={prefix_mid} publish={prefix_ts}，"
            f"初始化 floor={init_floor} publish={init_floor_ts}")

    seen_key: set[tuple[int, int]] = set()
    tried_cards: list[tuple[bytes, int]] = []
    recent_open: list[tuple[int, str]] = []
    blocked_titles: set[str] = set()
    opened = new = 0
    page_fails = 0
    pages_ok = 0
    timed_out = False
    unresolved = False
    scan_max = None
    cur_mid = None
    cur_ts = 0
    cur_idxs: set[int] = set()
    cur_expected = 0
    cur_backtracks = 0
    cur_more_tapped = False
    cur_unresolved = False
    pre_unresolved = False
    first_mid_run = None
    first_ts = 0
    groups_done = 0
    completed = False
    bottom = False
    last_more = None
    blank = 0
    anchor = None
    debug = _debug_capture()
    debug_seq = 0
    debug_tag = None
    debug_log = _debug_log()
    inspector_tried = False

    def dbg(msg: str) -> None:
        if debug_log:
            log(f"  [debug] {msg}")

    dbg(f"budget={budget_sec:.0f}s full_text={bool(full_text)} "
        f"prefix_mid={prefix_mid} prefix_ts={prefix_ts} "
        f"floor_mid={init_floor} floor_ts={init_floor_ts}")
    _check_stop()

    def _process(data: dict) -> None:
        nonlocal new, scan_max
        data["slug"] = slug
        if not full_text:
            # 标题已经用 content_text 清洗过；关闭全文时不落正文
            data["content_html"] = ""
            data["content_text"] = ""
        inserted = store.save(data)
        key = (data["mid"], data["idx"])
        scan_max = key if scan_max is None else max(scan_max, key)
        dbg(f"save mid={data['mid']}.{data['idx']} inserted={inserted} "
            f"title={(data.get('title') or '')[:40]!r}")
        if inserted:
            new += 1
            t0 = time.time()
            read_article(v, dev, page, deadline=deadline, stats=data, log=dbg)
            log(f"  阅读 {time.time() - t0:.0f}s")
        else:
            log("  库里已有，翻一下再返回")
            changed = False
            enrich = getattr(store, "enrich", None)
            if enrich is not None and enrich(data):
                changed = True
            heal = getattr(store, "refresh_meta", None)
            if heal is not None and heal(data):
                changed = True
            if changed:
                log("  补全了正文/标题/发布时间")
            t0 = time.time()
            skim_article(v, data, deadline=deadline)
            log(f"  旧文翻看 {time.time() - t0:.1f}s")
        cur_idxs.add(data["idx"])

    def _save_boundary() -> None:
        """把本轮最新的完整组写成新边界；mid 只记录身份，顺序看 publish_ts。"""
        nonlocal prefix_mid, prefix_ts
        if first_mid_run is not None:
            prefix_mid = first_mid_run
        if first_ts:
            prefix_ts = max(prefix_ts, first_ts)
        store.set_group_state(slug, prefix_mid, init_floor,
                              prefix_ts, init_floor_ts)

    def _finish_group(complete: bool) -> bool:
        """结束当前组；返回 True 表示本轮扫描应停止。"""
        nonlocal init_floor, init_floor_ts, groups_done, completed
        nonlocal prefix_mid, prefix_ts
        if cur_mid is None:
            return True
        if not complete or (cur_expected and len(cur_idxs) < cur_expected):
            if not complete:
                log(f"  组 mid={cur_mid} 不完整（有文章未确认），prefix/floor 不变")
            else:
                log(f"  组 mid={cur_mid} 只看到 {len(cur_idxs)}/{cur_expected} 篇，"
                    "疑似「余下」未展开，prefix/floor 不变")
            completed = False
            return True
        if initializing:
            groups_done += 1
            log(f"  第 {groups_done} 组 mid={cur_mid} 完整（{len(cur_idxs)} 篇）")
            if groups_done >= 3:
                init_floor = cur_mid
                init_floor_ts = cur_ts
                prefix_mid = first_mid_run or cur_mid
                prefix_ts = first_ts or cur_ts
                store.set_group_state(slug, prefix_mid, init_floor,
                                      prefix_ts, init_floor_ts)
                log(f"  初始化完成：prefix={prefix_mid} publish={prefix_ts} "
                    f"floor={init_floor} publish={init_floor_ts}")
                completed = True
                return True
            return False
        if init_floor_ts and cur_ts and cur_ts < init_floor_ts:
            log(f"  组 mid={cur_mid} publish={cur_ts} 早于 init floor "
                f"publish={init_floor_ts}，停止")
            _save_boundary()
            completed = True
            return True
        if prefix_ts and cur_ts and cur_ts < prefix_ts:
            log(f"  组 mid={cur_mid} publish={cur_ts} 早于完整前缀 "
                f"publish={prefix_ts}，停止")
            _save_boundary()
            completed = True
            return True
        log(f"  组 mid={cur_mid} 完整，继续更旧")
        return False

    while not completed:
        _check_stop()
        if time.time() >= deadline:
            log(f"  到单次时长上限（{budget_sec / 60:.0f} 分钟），先收工")
            timed_out = True
            break
        items = v.read()
        dbg(f"read items={len(items)} act={dev.current_activity().split('/')[-1]} "
            f"cur_mid={cur_mid} idxs={sorted(cur_idxs)} expected={cur_expected} "
            f"unresolved={cur_unresolved} bottom={bottom}")

        more = next((it for it in items if _is_more(it.text)), None)
        if more is not None:
            # 只记录本组还有几篇，不急着点；当前屏上的卡片优先处理。
            mm = re.match(r"余下(\d+)篇", more.text.strip())
            # 只有当前组已经露出 3 篇时，这个「余下」才可信属于当前组；
            # 否则它很可能是下面某一组的，不能拿它给当前组凑数。
            if mm and cur_mid is not None and len(cur_idxs) >= 3:
                cur_expected = max(cur_expected, 3 + int(mm.group(1)))

        screen_sig = getattr(v, "last_hash", lambda: b"")()
        parsed_cards = profiles.parse(items, w, h)
        cards = [c for c in parsed_cards
                 if c.title.strip() and c.x < w * 0.80
                 and not (len(c.title.strip()) <= 2 and c.x < w * 0.5)
                 and not _pos_tried(tried_cards, screen_sig, c.y)
                 and not _is_blocked_title(c.title, blocked_titles)]

        # 锚点：当前组最后处理过的那张卡。展开「余下」后微信可能把列表
        # 停在下一组；先找回锚点，只点它下面的卡，避免直接跳到下一组。
        if anchor is not None:
            anchor_card = next((c for c in parsed_cards
                                if _same_title(c.title, anchor["ocr"])
                                or _same_title(c.title, anchor["title"])), None)
            if anchor_card is None:
                # 返回列表后微信通常已经回到正确位置，下一篇就在当前屏下方；
                # 锚点 OCR/标题抖动导致找不到时，不要向上回滚，否则会把
                # 下一篇滚出视口。直接回退全局候选，让正常下滑逻辑处理。
                log(f"  当前屏没找到锚点 mid={anchor['mid']}.{anchor['idx']}，回退全局候选")
                anchor = None
            else:
                cards = [c for c in cards if c.top > anchor_card.bottom + 2]

        normal_cards, suspect_cards = [], []
        for c in cards:
            (suspect_cards if _recent_title(recent_open, c.title) else normal_cards).append(c)
        cands = normal_cards or suspect_cards
        dbg(f"cards parsed={len(parsed_cards)} usable={len(cards)} "
            f"normal={len(normal_cards)} suspect={len(suspect_cards)} "
            f"more={getattr(more, 'text', None)!r} anchor={anchor is not None} "
            f"candidates={[(c.title[:18], c.x, c.y) for c in cands[:4]]}")

        # 当前组还有「余下 N 篇」时，先展开；不要先点下面/下一组的卡片。
        # 展开项在 more 下方，而下一组卡片也在 more 下方；如果 more 位于所有
        # 候选之上，说明它是当前组未展开的剩余文章。
        if (more is not None and cur_mid is not None and len(cur_idxs) >= 3
                and (more.text, more.cy) != last_more
                and (not cands or more.cy < min(c.y for c in cands))):
            cands = []

        if not cands:
            # 当前屏没有可处理卡片时，才处理“余下/查看更多”。
            if more is not None and (more.text, more.cy) != last_more:
                last_more = (more.text, more.cy)
                mt = more.text.strip()
                if cur_mid is not None and cur_more_tapped and cur_expected and len(cur_idxs) < cur_expected and cur_backtracks < 4:
                    # 当前组还没收齐；先往下找当前组剩余卡片，不展开下一组
                    log("  当前组未收齐，先往下找当前组卡片，不展开下一组")
                    v.scroll_list(h)
                    dbg(f"scroll down while group incomplete; backtracks={cur_backtracks}")
                    cur_backtracks += 1
                    last_more = None
                    tried_cards.clear()
                    time.sleep(random.uniform(0.5, 1.2))
                    continue
                log(f"展开「{mt}」")
                v.tap_item(more)
                time.sleep(1.4)
                if cur_mid is not None:
                    cur_more_tapped = True
                continue
            last_more = None
            blank += 1
            before_hash = screen_sig
            dbg(f"no candidates -> scroll down (blank={blank}) hash={before_hash.hex()[:16]}")
            v.scroll_list(h)
            time.sleep(0.5)
            after_hash = getattr(v, "screen_hash", lambda: b"")()
            dbg(f"scroll result hash={after_hash.hex()[:16]} unchanged={before_hash == after_hash}")
            if before_hash and after_hash and before_hash == after_hash:
                if cur_expected and len(cur_idxs) < cur_expected and cur_backtracks < 4:
                    log(f"  到列表底部但组只看到 {len(cur_idxs)}/{cur_expected} 篇，回滚找剩余")
                    scroll_back(dev, w, h)
                    dbg(f"scroll back after bottom; backtracks={cur_backtracks}")
                    cur_backtracks += 1
                    last_more = None
                    tried_cards.clear()
                    time.sleep(random.uniform(0.6, 1.2))
                    continue
                log("  列表已经到底")
                bottom = True
                break
            continue
        blank = 0

        log("  候选：" + "、".join(c.title[:10] for c in cands[:3]))
        card = cands[0]
        dbg(f"chosen title={card.title[:40]!r} x={card.x} y={card.y} "
            f"screen={screen_sig.hex()[:16]}")
        debug_tag = None
        if debug:
            debug_seq += 1
            debug_tag = f"{time.strftime('%H%M%S')}_{debug_seq:02d}"
            try:
                debug_dir = Path(os.environ.get("WERSS_HOME", "/data/data/com.termux/files/home/werss_app")) / "debug_hash"
                debug_dir.mkdir(parents=True, exist_ok=True)
                img = getattr(v, "_last_image", None)
                if img is not None:
                    img.save(debug_dir / f"{debug_tag}_before.png")
                log(f"[hash-debug] before {screen_sig.hex()[:16]} seq={debug_tag}")
            except Exception as e:
                log(f"[hash-debug] save before failed: {e}")
        if screen_sig:
            tried_cards.append((screen_sig, card.y))
        log(f"点开：{card.title[:26]}")
        before = page_urls(dev)
        dbg(f"tap; existing article URLs={len(before)}")
        v.tap_item(card)
        page = wait_article_page(dev, before=before, deadline=deadline)
        dbg(f"wait_article_page -> {(page or {}).get('url', 'None')[:120]}")
        _check_stop()
        if not page:
            unresolved = True
            page_fails += 1
            if cur_mid is not None:
                cur_unresolved = True
            else:
                pre_unresolved = True
            log("  文章页没加载出来，返回列表")
            if not back_to_profile(dev, log=log, deadline=deadline, v=v):
                log("回不到公众号主页，结束本次（本轮不推进水位线）")
                break
            if page_fails >= 3:
                msg = ("连续 3 次点开都拿不到文章页，WebView 调试通道不可用"
                       "（在微信打开 debugxweb.qq.com/?inspector=true）")
                if inspector_tried:
                    log(f"  {msg}；已尝试自动恢复仍失败，结束本次（不推进水位线）")
                    return {"error": msg, "new": new, "opened": opened,
                            "hit_limit": 1, "timeout": int(timed_out), "completed": 0,
                            "page_fails": page_fails, "pages_ok": pages_ok}
                inspector_tried = True
                log("  连续 3 次拿不到文章页，自动打开微信 inspector 开关页后重试")
                if not open_inspector(dev, log=dbg):
                    return {"error": msg, "new": new, "opened": opened,
                            "hit_limit": 1, "timeout": int(timed_out), "completed": 0,
                            "page_fails": page_fails, "pages_ok": pages_ok}
                if not discover.find_and_open(dev, v, name, deadline=deadline):
                    log("  inspector 恢复后回不到公众号主页，结束本次")
                    return {"error": msg, "new": new, "opened": opened,
                            "hit_limit": 1, "timeout": int(timed_out), "completed": 0,
                            "page_fails": page_fails, "pages_ok": pages_ok}
                if not scroll_to_top(dev, v, w, h, log=log, deadline=deadline):
                    log("  inspector 恢复后主页回不到顶部，结束本次")
                    return {"error": msg, "new": new, "opened": opened,
                            "hit_limit": 1, "timeout": int(timed_out), "completed": 0,
                            "page_fails": page_fails, "pages_ok": pages_ok}
                page_fails = 0
                tried_cards.clear()
                last_more = None
                anchor = None
                log("  inspector 恢复完成，重新尝试列表")
                continue
            continue
        pages_ok += 1
        page_fails = 0

        data = None
        wait_until = time.time() + 6.0
        while True:
            _check_stop()
            try:
                data = extract(dev, page, slug, log=dbg)
            except Stopped:
                raise
            except Exception as e:
                dbg(f"extract exception: {e}")
                data = None
            reason = invalid_reason(data, name)
            if not reason:
                break
            # 有些文章页只渲染标题/正文，发布时间没有出现；如果这篇已经在库里，
            # 用库里的元数据补齐，避免整组因为一篇旧文永远无法完成。
            meta_fn = getattr(store, "meta", None)
            known = meta_fn(data.get("guid") or "") if data and meta_fn else None
            if known and known.get("publish_ts"):
                data["publish_ts"] = known.get("publish_ts")
                data["publish_text"] = known.get("publish_text") or data.get("publish_text") or ""
                if not data.get("title"):
                    data["title"] = known.get("title") or ""
                reason = invalid_reason(data, name)
                dbg(f"页面缺少元数据，使用库内记录补齐: {reason or 'ok'}")
            if not reason:
                break
            dbg(f"extract invalid: {reason}")
            if time.time() >= wait_until:
                break
            time.sleep(random.uniform(0.7, 1.0))
        reason = invalid_reason(data, name)
        if reason:
            meta_fn = getattr(store, "meta", None)
            known = meta_fn(data.get("guid") or "") if data and meta_fn else None
            if known and known.get("publish_ts"):
                data["publish_ts"] = known.get("publish_ts")
                data["publish_text"] = known.get("publish_text") or data.get("publish_text") or ""
                if not data.get("title"):
                    data["title"] = known.get("title") or ""
                reason = invalid_reason(data, name)
                dbg(f"页面缺少元数据，使用库内记录补齐: {reason or 'ok'}")
        if reason:
            unresolved = True
            if cur_mid is not None:
                cur_unresolved = True
            else:
                pre_unresolved = True
            log(f"  取不到有效信息（{reason}），跳过这篇")
            if not back_to_profile(dev, log=log, deadline=deadline, v=v):
                log("回不到公众号主页，结束本次（本轮不推进水位线）")
                break
            continue

        dbg(f"valid mid={data['mid']}.{data['idx']} title={(data.get('title') or '')[:40]!r} "
            f"url={(data.get('url') or '')[:80]}")
        _record_title_mismatch(slug, card, data)
        opened += 1
        _rt = _tkey(data.get("title") or "")
        if _rt:
            recent_open.append((card.y, _rt))
            del recent_open[:-3]

        # 组切换：mid 变化说明上一组结束
        if cur_mid is None:
            cur_mid = data["mid"]
            cur_ts = int(data.get("publish_ts") or 0)
            anchor = None
            cur_idxs = set()
            cur_expected = 0
            cur_backtracks = 0
            cur_more_tapped = False
            cur_unresolved = pre_unresolved
            if first_mid_run is None:
                first_mid_run = cur_mid
            if not first_ts:
                first_ts = cur_ts
            log(f"  开始组 mid={cur_mid} publish={cur_ts}")
        elif data["mid"] != cur_mid:
            if cur_expected and len(cur_idxs) < cur_expected and cur_backtracks < 4:
                # 这张卡已经属于下一组，但当前组还没收齐。先记住它，避免
                # 回滚后又被当成“新候选”反复打开；只屏蔽库里已有的，
                # 真正的新文章不能因此漏掉。
                if store.has(data.get("guid") or ""):
                    blocked_titles.add(_tkey(data.get("title") or ""))
                log(f"  组 mid={cur_mid} 只看到 {len(cur_idxs)}/{cur_expected} 篇，回滚找剩余")
                if not back_to_profile(dev, log=log, deadline=deadline, v=v):
                    log("回不到公众号主页，结束本次（本轮不推进水位线）")
                    break
                # 刚才打开的是下一组，剩余卡片在当前组、通常在屏幕上方；
                # 只回滚一屏经常还停在下一组，回两屏再找。
                for _ in range(2):
                    scroll_back(dev, w, h)
                cur_backtracks += 1
                last_more = None
                tried_cards.clear()
                time.sleep(random.uniform(0.6, 1.2))
                continue
            if _finish_group(not cur_unresolved):
                if not back_to_profile(dev, log=log, deadline=deadline, v=v):
                    log("回不到公众号主页，结束本次（本轮不推进水位线）")
                break
            cur_mid = data["mid"]
            cur_ts = int(data.get("publish_ts") or 0)
            anchor = None
            cur_idxs = set()
            cur_expected = 0
            cur_backtracks = 0
            cur_more_tapped = False
            cur_unresolved = False
            log(f"  开始组 mid={cur_mid} publish={cur_ts}")

        # 按发布时间判断是否到达上次完整边界。mid 不保证随发布时间递增：
        # 定时/草稿发布的文章可能“发布时间更新、mid 更小”，不能提前跳过。
        if (not initializing and prefix_ts and cur_ts
                and cur_ts < prefix_ts and not cur_unresolved):
            _save_boundary()
            log(f"  组 mid={cur_mid} publish={cur_ts} 早于完整前缀 "
                f"publish={prefix_ts}，停止")
            completed = True
            if not back_to_profile(dev, log=log, deadline=deadline, v=v):
                log("回不到公众号主页，结束本次（本轮不推进水位线）")
                completed = False
            break

        key = (data["mid"], data["idx"])
        if key in seen_key:
            cur_idxs.add(data["idx"])
            if card.title.strip():
                blocked_titles.add(_tkey(card.title))
            log(f"  同一篇（mid={data['mid']}.{data['idx']}），跳过")
            if not back_to_profile(dev, log=log, deadline=deadline, v=v):
                log("回不到公众号主页，结束本次（本轮不推进水位线）")
                break
            continue
        seen_key.add(key)
        _check_stop()
        _process(data)
        anchor = {"mid": data["mid"], "idx": data["idx"],
                  "ocr": card.title, "title": data.get("title") or ""}
        if data.get("title"):
            blocked_titles.add(_tkey(data["title"]))

        ok = back_to_profile(dev, log=log, deadline=deadline, v=v)
        dbg(f"back_to_profile ok={ok} act={dev.current_activity().split('/')[-1]}")
        if not ok:
            log("回不到公众号主页，结束本次（本轮不推进水位线）")
            break
        if debug and debug_tag:
            try:
                after_sig = v.screen_hash()
                debug_dir = Path(os.environ.get("WERSS_HOME", "/data/data/com.termux/files/home/werss_app")) / "debug_hash"
                img = getattr(v, "_last_image", None)
                if img is not None:
                    img.save(debug_dir / f"{debug_tag}_after.png")
                log(f"[hash-debug] after {after_sig.hex()[:16]} equal={after_sig == screen_sig} seq={debug_tag}")
            except Exception as e:
                log(f"[hash-debug] save after failed: {e}")

    # 列表到底：最后一组也要结算
    if bottom and not completed:
        if cur_mid is not None and not cur_unresolved and (not cur_expected or len(cur_idxs) >= cur_expected):
            if initializing:
                init_floor = cur_mid
                init_floor_ts = cur_ts
                prefix_mid = first_mid_run or cur_mid
                prefix_ts = first_ts or cur_ts
                log(f"  列表到底：初始化 prefix={prefix_mid} publish={prefix_ts} "
                    f"floor={init_floor} publish={init_floor_ts}")
            else:
                _save_boundary()
                log(f"  列表到底：prefix={prefix_mid} publish={prefix_ts}")
            store.set_group_state(slug, prefix_mid, init_floor,
                                  prefix_ts, init_floor_ts)
            completed = True
        elif cur_mid is None and not pre_unresolved:
            log("  列表到底：没有解析到任何文章")
            completed = True
        else:
            log("  列表到底但最后一组（或首屏）不完整，prefix/floor 不变")
            completed = False

    if completed and scan_max is not None:
        store.set_watermark(slug, *scan_max)

    hit_limit = int(not completed)
    if completed:
        log(f"扫描完成：prefix={prefix_mid} publish={prefix_ts} "
            f"floor={init_floor} publish={init_floor_ts}")
    else:
        log("本轮未完成扫描，prefix/floor 保持不变，稍后重试")
    log(f"结束：打开 {opened} 篇，新增 {new} 篇" + ("（超时收工）" if timed_out else ""))
    return {"new": new, "opened": opened, "hit_limit": hit_limit,
            "timeout": int(timed_out), "completed": int(completed),
            "prefix_mid": prefix_mid, "init_floor_mid": init_floor,
            "prefix_ts": prefix_ts, "init_floor_ts": init_floor_ts,
            "page_fails": page_fails, "pages_ok": pages_ok}

def latest(dev, v, name: str, count: int = 3, log=None, budget_sec: float = 600.0) -> list[dict]:
    log = log or (lambda m: None)
    discover.set_logger(log)
    deadline = time.time() + budget_sec
    if not dev.wake():
        raise RuntimeError("设备无法唤醒")
    try:
        dev.keep_awake(int(min(max(budget_sec + 300, 600), 3600)))
    except Exception as e:
        log(f"  设置屏幕常亮失败：{e}")
    log(f"开始测试抓取「{name}」最近 {count} 篇")
    if not discover.find_and_open(dev, v, name, deadline=deadline):
        raise RuntimeError(f"进不去 {name} 的公众号主页（通讯录 → 公众号 → 列表定位失败）")
    log("已进入主页")
    w, h = v.size()
    if not scroll_to_top(dev, v, w, h, log=log, deadline=deadline):
        raise RuntimeError(f"{name} 的主页回不到顶部")
    items = v.read()
    on_profile = any(discover.same_name(it.text.strip(), name) and it.cy < h * 0.45 for it in items)
    print(f"[nav] profile={on_profile} activity={dev.current_activity()}")
    if not on_profile:
        raise RuntimeError(f"进去的不是 {name} 的主页（activity={dev.current_activity()}）")

    out: list[dict] = []
    used_cards: list[tuple[bytes, int]] = []
    seen_key: set[tuple[int, int]] = set()
    last_more = None
    blank = 0
    debug = _debug_capture()
    debug_seq = 0
    debug_tag = None
    debug_log = _debug_log()

    def dbg(msg: str) -> None:
        if debug_log:
            log(f"  [debug] {msg}")

    dbg(f"test budget={budget_sec:.0f}s count={count}")
    for _ in range(count * 5):
        _check_stop()
        if len(out) >= count:
            break
        if time.time() >= deadline:
            log(f"  到单次时长上限（{budget_sec / 60:.0f} 分钟），先收工")
            break
        items = v.read()
        dbg(f"read items={len(items)} act={dev.current_activity().split('/')[-1]}")
        more = next((it for it in items if _is_more(it.text)), None)
        if more is not None and (more.text, more.cy) != last_more:
            last_more = (more.text, more.cy)
            log(f"展开「{more.text.strip()}」")
            v.tap_item(more)
            time.sleep(1.4)
            continue
        screen_sig = getattr(v, "last_hash", lambda: b"")()
        cards = [c for c in profiles.parse(items, w, h)
                 if c.title.strip() and c.x < w * 0.80
                 and not (len(c.title.strip()) <= 2 and c.x < w * 0.5)
                 and not _pos_tried(used_cards, screen_sig, c.y)]
        print(f"[card] {len(cards)} -> {[c.title[:12] for c in cards[:2]]}")
        dbg(f"cards={[(c.title[:20], c.x, c.y) for c in cards[:4]]} "
            f"more={getattr(more, 'text', None)!r}")
        if not cards:
            last_more = None
            blank += 1
            if blank >= 2:
                dev.swipe(int(w * random.uniform(0.45, 0.55)), int(h * random.uniform(0.72, 0.82)),
                          int(w * random.uniform(0.45, 0.55)), int(h * random.uniform(0.16, 0.26)),
                          random.randint(500, 900))
                blank = 0
            else:
                v.scroll_list(h)
            continue
        blank = 0
        card = cards[0]
        debug_tag = None
        if debug:
            debug_seq += 1
            debug_tag = f"{time.strftime('%H%M%S')}_{debug_seq:02d}"
            try:
                debug_dir = Path(os.environ.get("WERSS_HOME", "/data/data/com.termux/files/home/werss_app")) / "debug_hash"
                debug_dir.mkdir(parents=True, exist_ok=True)
                img = getattr(v, "_last_image", None)
                if img is not None:
                    img.save(debug_dir / f"test_{debug_tag}_before.png")
                log(f"[hash-debug] before {screen_sig.hex()[:16]} seq=test_{debug_tag}")
            except Exception as e:
                log(f"[hash-debug] save before failed: {e}")
        if screen_sig:
            used_cards.append((screen_sig, card.y))
        log(f"点开：{card.title[:26]}")
        dbg(f"chosen title={card.title[:40]!r} x={card.x} y={card.y}")
        before = page_urls(dev)
        v.tap_item(card)
        page = wait_article_page(dev, before=before, deadline=deadline)
        _check_stop()
        print(f"[open] {bool(page)}")
        dbg(f"page={(page or {}).get('url', 'None')[:120]}")
        if not page:
            dev.keyevent(4)
            time.sleep(1.0)
            continue
        try:
            data = extract(dev, page, "tmp", log=dbg)
        except Stopped:
            raise
        except Exception as e:
            dbg(f"extract exception: {e}")
            back_to_profile(dev, deadline=deadline, v=v)
            continue
        reason = invalid_reason(data, name)
        if reason:
            log(f"  取不到有效信息（{reason}），跳过这篇")
            back_to_profile(dev, deadline=deadline, v=v)
            continue
        if (data["mid"], data["idx"]) in seen_key:
            back_to_profile(dev, deadline=deadline, v=v)
            continue
        seen_key.add((data["mid"], data["idx"]))
        out.append(data)
        dbg(f"valid mid={data['mid']}.{data['idx']} title={(data.get('title') or '')[:40]!r}")
        read_article(v, dev, page, mood=0.6, deadline=deadline, stats=data, log=dbg)
        ok = back_to_profile(dev, log=log, deadline=deadline, v=v)
        dbg(f"back_to_profile ok={ok} act={dev.current_activity().split('/')[-1]}")
        if debug and debug_tag:
            try:
                after_sig = v.screen_hash()
                debug_dir = Path(os.environ.get("WERSS_HOME", "/data/data/com.termux/files/home/werss_app")) / "debug_hash"
                img = getattr(v, "_last_image", None)
                if img is not None:
                    img.save(debug_dir / f"test_{debug_tag}_after.png")
                log(f"[hash-debug] after {after_sig.hex()[:16]} equal={after_sig == screen_sig} back={ok} seq=test_{debug_tag}")
            except Exception as e:
                log(f"[hash-debug] save after failed: {e}")
    out.sort(key=lambda x: x.get("publish_ts") or 0, reverse=True)
    log(f"取到 {len(out)} 篇")
    return out
