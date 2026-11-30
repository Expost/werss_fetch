"""手机端抓取引擎：导航 -> 卡片 -> 点开 -> 取数 -> 阅读 -> 返回。"""
from __future__ import annotations

import random
import re
import time
import unicodedata
from datetime import datetime, timedelta, timezone

from werss import discover, profiles
from werss.article import JS_EXTRACT, clean_url, parse_publish

from . import cdp_local

TZ = timezone(timedelta(hours=8))   # 手机上没有 tzdata，固定东八区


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


def load_known_titles(store, slug: str, limit: int = 400) -> dict[str, tuple[int, int, bool]]:
    """库里该号已入库文章：归一化标题 -> (mid, idx)。

    标题用来在列表页直接跳过旧文；跳过时不点开、拿不到 mid，
    所以 mid/idx 必须从库里反查，否则水位线推不动。
    """
    try:
        rows = store.articles(slug, limit=limit)
    except Exception:
        return {}
    out: dict[str, tuple[int, int, bool]] = {}
    for r in rows:
        k = _tkey(r.get("title") or "")
        if len(k) >= 6:
            try:
                # 第三个值表示"库里这条有没有发布时间"：没有的不能跳过，
                # 得点开一次把时间补回来（早期版本存过缺时间的行）
                out[k] = (int(r.get("mid") or 0), int(r.get("idx") or 0),
                          bool(r.get("publish_ts")))
            except (TypeError, ValueError):
                continue
    return out


def match_known(card_title: str, known: dict[str, tuple[int, int, bool]]):
    """列表页标题命中库里文章时返回它的 (mid, idx)，否则 None。

    列表里的标题常被折行截断，所以除了完全相等，还允许「库里的标题以它开头」；
    但要求至少 14 个字，避免『今日最佳：』这种系列名把新文章误判成旧文。
    认不出的一律返回 None（照旧点开）——漏一篇的代价远大于多点一次。
    """
    t = _tkey(card_title)
    if len(t) < 6 or not known:
        return None
    hit = known.get(t)
    if hit is None and len(t) >= 14:
        for k, v in known.items():
            if k.startswith(t):
                hit = v
                break
    if hit is None:
        return None
    if not hit[2]:      # 库里这条缺发布时间：点开补一次
        return None
    return (hit[0], hit[1])


def page_urls(dev) -> set:
    """点击前已有的文章页 URL 集合。用来判断"这次是不是真的开了新文章"。"""
    try:
        return {p.get("url") for p in cdp_local.pages(dev) if p.get("url")}
    except Exception:
        return set()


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
        for p in cdp_local.pages(dev):
            url = p.get("url") or ""
            if "mp.weixin.qq.com/s?" in url and (before is None or url not in before):
                return p
        time.sleep(0.5)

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


def extract(dev, page, slug: str) -> dict:
    raw = cdp_local.evaluate(dev, page, JS_EXTRACT) or {}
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
    }
    ct = str(raw.get("ct") or "").strip()
    data["publish_ts"] = int(ct) if ct.isdigit() and len(ct) >= 10 else parse_publish(data["publish_text"])
    data["guid"] = f"{slug}:{data['biz']}:{data['mid']}:{data['idx']}"
    return data


def read_article(v, dev, page, mood: float = 1.0, deadline: float | None = None,
                 stats: dict | None = None) -> None:
    """拟人化阅读：滚动 + 停留，按字数控制总时长。

    deadline 是本次任务的绝对截止时间，快到了就不再磨蹭。
    stats 是 extract() 已经拿到的 chars/scroll_h/view_h；传进来就不用再开一次 CDP。
    """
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

    if total_phys < h * 0.35:
        nap = max(1.0, min(chars * 0.02, 6))
        if deadline is not None:
            nap = min(nap, max(0.0, deadline - time.time()))
        time.sleep(nap)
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
        if moved >= target or time.time() >= end:
            break
        d = v.scroll_read()
        moved += d
        sleep = d / max(total_phys, 1) * chars * pace * random.uniform(0.7, 1.3)
        time.sleep(max(0.2, min(sleep, 4.5)))
    time.sleep(random.uniform(0.3, 0.9))


JS_STATS = "({chars: document.body.innerText.length, scroll_h: document.body.scrollHeight, view_h: window.innerHeight})"


def pub_date(ts) -> "datetime.date | None":
    """发布时间戳 -> 东八区日期。取不到返回 None。"""
    try:
        return datetime.fromtimestamp(int(ts), TZ).date() if ts else None
    except (OSError, ValueError, TypeError):
        return None


def valid(data, expected_name: str | None = None) -> bool:
    """文章页没加载完/拿到旧页时，宁可判失败，也不能把脏数据写进库。"""
    if not data:
        return False
    try:
        if int(data.get("mid") or 0) <= 0 or int(data.get("idx") or 0) < 1:
            return False
    except (TypeError, ValueError):
        return False
    title = (data.get("title") or "").strip()
    if not title or title in ("微信公众平台", "微信"):
        return False
    # 时间必须拿到：页面骨架阶段 ct / #publish_time 都还没有，这时存进来的
    # 文章会永远缺时间（RSS 里也没有 pubDate），必须判失败重试。
    if not data.get("publish_ts") and not (data.get("publish_text") or "").strip():
        return False
    if not (data.get("biz") or "").strip():
        return False
    if "mp.weixin.qq.com/s" not in (data.get("url") or ""):
        return False
    account = (data.get("account") or "").strip()
    if expected_name and account and not discover.same_name(account, expected_name):
        return False
    return True


def scroll_back(dev, w: int, h: int) -> None:
    """往上回一点（内容往下走），用来确认边界那组有没有漏展开的「余下 N 篇」。"""
    dev.swipe(w // 2, int(h * 0.34), int(w * random.uniform(0.45, 0.55)), int(h * 0.56), 520)
    time.sleep(random.uniform(0.6, 1.2))


def scroll_to_top(dev, v, w: int, h: int, tries: int = 8, log=None,
                  deadline: float | None = None) -> bool:
    """滚到主页顶部：连续两张截图指纹一致说明滚不动了（已经到顶）。"""
    prev = None
    for i in range(tries):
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


def back_to_profile(dev, timeout: float = 8.0, tries: int = 3, log=None, deadline: float | None = None) -> bool:
    """从文章页退回公众号主页。偶尔 BACK 一次回不到（中间夹了视频/浮层），多退几次。"""
    for i in range(tries):
        if deadline is not None and time.time() >= deadline:
            return False
        dev.keyevent(4)
        until = time.time() + timeout
        if deadline is not None:
            until = min(until, deadline)
        while time.time() < until:
            if "ContactInfoUI" in dev.current_activity():
                return True
            time.sleep(0.4)
        if log:
            act = dev.current_activity().split("/")[-1]
            log(f"  第 {i + 1} 次返回没到主页（{act}）")
    return False


def run_account(dev, v, store, name: str, slug: str, max_n: int = 3, log=None,
                budget_sec: float = 720.0, skip_known: bool = False) -> dict:
    """抓一个号，返回统计。调用前需保证微信已登录。

    log 是逐条进度回调（给 Web 端记录抓取日志用），默认丢弃。
    skip_known=False 是严格模式：不按标题跳过卡片，所有候选都点开确认 mid/idx，
    宁可多开几篇旧文，也不让“标题相似/被截断”的新文章漏掉。
    """
    log = log or (lambda m: None)
    discover.set_logger(log)
    deadline = time.time() + budget_sec      # 单号总时长上限，防止卡死在某一篇上
    if not dev.wake():
        return {"error": "设备无法唤醒"}
    log(f"开始抓取「{name}」")
    if not discover.find_and_open(dev, v, name, deadline=deadline):
        return {"error": f"找不到公众号 {name}"}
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

    # 水位线是"本轮扫描的起点"，不是"已保存的最大值"：
    # 本轮内不推进它，只有真正走到边界（或首抓走完当天）才落库。
    base_mid, base_idx = store.watermark(slug)
    first_run = (base_mid, base_idx) == (0, 0)
    today = datetime.now(TZ).date()
    if first_run:
        max_n = max(max_n, 6)   # 首抓一天可能好几波发布，一次多收几篇
        log(f"首次抓取：只收 {today} 发布的文章，不回溯历史（本次最多 {max_n} 篇）")
    known: dict[str, tuple[int, int, bool]] = {}
    if skip_known:
        known = load_known_titles(store, slug)   # 库里已有文章：标题 -> (mid, idx)
        if known:
            log(f"库里已有 {len(known)} 篇可用来在列表页比对")
    else:
        log("严格模式：不按标题跳过卡片，候选都会点开确认（速度换稳定性）")
    seen_key: set[tuple[int, int]] = set()   # (mid, idx)：同一轮内避免重复点同一篇
    # 已经点过的卡片：(屏幕摘要, 纵向位置)。
    # OCR 标题会抖，但同一张卡在同一屏上的位置稳定；屏幕变了就不再用旧位置，
    # 这样既不会反复点同一篇，也不会因为标题相似误跳过另一篇。
    tried_cards: list[tuple[bytes, int]] = []
    recent_open: list[tuple[int, str]] = []   # (纵向位置, 刚打开文章的归一化标题)，最多 3 条
    blocked_titles: set[str] = set()          # 确认重复的卡片标题：当前屏不再点，滚动后解除
    opened = new = 0
    page_fails = 0          # 连续点开却拿不到文章页的次数
    pages_ok = 0            # 本轮成功拿到过文章页的次数：用来区分"通道坏了"和"个别页慢"
    timed_out = False
    scan_max = None         # 本轮遇到的最大 key（含库里已有的重复文章）
    completed = False       # 是否真的走到了边界/当天末尾
    unresolved = False      # 有候选文章未能确认身份时，整轮不得推进水位线
    miss = 0                # 连续几篇早于 base 水位线
    old_skips = 0           # 连续几篇标题命中库内、没用点开的旧文
    last_more = None

    # 每抓一篇平均要两轮：一轮点开、一轮因为卡片都点过了而下滑，所以预算放宽；
    # 积压时还要额外打开边界处的旧文确认，所以给到 4 倍左右
    blank = 0               # 连续几轮没识别到卡片（多半是整屏大图封面）
    for _ in range(max_n * 4 + 8):
        if new >= max_n or completed:
            break
        if time.time() >= deadline:
            log(f"  到单次时长上限（{budget_sec / 60:.0f} 分钟），先收工")
            timed_out = True
            break
        items = v.read()

        # 一次群发超过 3 篇时，列表只显示前 3 篇 + 「余下 N 篇」，必须点开才看得到其余
        more = next((it for it in items
                     if it.text.strip().startswith("余下") and len(it.text.strip()) <= 8), None)
        if more is not None and (more.text, more.cy) != last_more:
            last_more = (more.text, more.cy)
            log(f"展开「{more.text.strip()}」")
            blocked_titles.clear()          # 展开后是新内容，解除当前屏的重复屏蔽
            v.tap_item(more)
            time.sleep(1.4)
            continue

        # 同一篇文章的标题折行后，OCR 会多出一段"碎片"卡片，用包含关系排掉
        # 展开后的"余下 N 篇"是紧凑行，标题可能只 OCR 出一两个字，所以长度只做下限 1；
        # 但左侧的大头像（公众号名字的第一个字）也会被认成卡片，用 x 位置排掉
        screen_sig = getattr(v, "last_hash", lambda: b"")()
        cards = [c for c in profiles.parse(items, w, h)
                 if c.title.strip() and c.x < w * 0.98
                 and not (len(c.title.strip()) <= 2 and c.x < w * 0.5)
                 and not _pos_tried(tried_cards, screen_sig, c.y)
                 and _tkey(c.title) not in blocked_titles]
        # 标题能对上库里已有文章的直接跳过：反复点开旧文再立刻退出，既不像人也很慢
        skipped, fresh_cards = [], []
        for c in cards:
            hit = match_known(c.title, known) if skip_known else None
            if hit is None:
                fresh_cards.append(c)
            else:
                skipped.append(c)
                # 跳过也能拿到 mid/idx（从库里反查），本轮 scan_max 才不会漏
                scan_max = hit if scan_max is None else max(scan_max, hit)
        if skipped:
            old_skips += len(skipped)
            log(f"  「{skipped[0].title[:16]}」等 {len(skipped)} 篇已入库，不点开")
            if old_skips >= 6:
                log(f"  连续 {old_skips} 篇都是已经收录的，视为扫描完成")
                completed = True
                break
        # 疑似重复（最近打开文章的标题片段）放后面；只有没有正常候选时才点它。
        # 这样不会因为 OCR 标题抖动反复卡在同一张卡，也不会直接跳过相似标题的新文。
        normal_cards, suspect_cards = [], []
        for c in fresh_cards:
            (suspect_cards if _recent_title(recent_open, c.title) else normal_cards).append(c)
        cands = normal_cards or suspect_cards

        if not cands:
            last_more = None
            if skipped:
                # 本屏有卡片、只是都已入库：正常下滑即可。不能按“空屏”翻大半屏，
                # 否则 OCR 只认出部分卡片时可能一把跳过还没收录的新文章。
                blank = 0
                before_hash = screen_sig
                blocked_titles.clear()      # 向下滚动后是新内容，解除当前屏的重复屏蔽
                v.scroll_list(h)
                after_hash = getattr(v, "screen_hash", lambda: b"")()
                if before_hash and after_hash and before_hash == after_hash:
                    log("  列表已经到底，按本轮扫描完成处理")
                    completed = True
                    break
                continue
            blank += 1
            before_hash = screen_sig
            # 严格模式：认不出卡片也只用小步翻（10~28%），多给 OCR 几次机会。
            # 不做 70~80% 大跳，否则整屏封面后面的一篇新文可能被一次跳过。
            blocked_titles.clear()
            v.scroll_list(h)
            time.sleep(0.5)
            after_hash = getattr(v, "screen_hash", lambda: b"")()
            if before_hash and after_hash and before_hash == after_hash:
                log("  列表已经到底，按本轮扫描完成处理")
                completed = True
                break
            continue
        blank = 0

        log("  候选：" + "、".join(c.title[:10] for c in cands[:3]))
        card = cands[0]
        if screen_sig:
            tried_cards.append((screen_sig, card.y))
        log(f"点开：{card.title[:26]}")
        before = page_urls(dev)
        v.tap_item(card)
        page = wait_article_page(dev, before=before, deadline=deadline)
        if not page:
            unresolved = True
            page_fails += 1
            log("  文章页没加载出来，返回列表")
            if not back_to_profile(dev, log=log, deadline=deadline):
                log("回不到公众号主页，结束本次（本轮不推进水位线）")
                break
            if page_fails >= 3 and pages_ok == 0:
                # 一张都打不开：不是个别文章慢，是 WebView 调试通道本身不可用。
                # 继续点下去只是每分钟重复一次超时，直接报错走失败退避。
                msg = ("连续 3 次点开都拿不到文章页，WebView 调试通道不可用"
                       "（先在微信打开 debugxweb.qq.com/?inspector=true）")
                log(f"  {msg}，结束本次（不推进水位线）")
                return {"error": msg, "new": new, "opened": opened,
                        "hit_limit": 1, "timeout": int(timed_out), "completed": 0,
                        "page_fails": page_fails, "pages_ok": pages_ok}
            continue
        pages_ok += 1
        page_fails = 0

        # 页面没加载完时 CDP 只会回半截数据（标题先出、时间和正文后出），
        # 所以要一直轮询到「标题 + 时间 + mid」都齐；最多等 6 秒。
        data = None
        wait_until = time.time() + 6.0
        while True:
            try:
                data = extract(dev, page, slug)
            except Exception:
                data = None
            if valid(data, name):
                break
            if time.time() >= wait_until:
                break
            time.sleep(random.uniform(0.7, 1.0))
        if not valid(data, name):
            unresolved = True
            missing = []
            if not data:
                missing.append("整页无数据")
            else:
                if not data.get("publish_ts") and not (data.get("publish_text") or "").strip():
                    missing.append("时间")
                if not (data.get("title") or "").strip():
                    missing.append("标题")
                if not data.get("biz") or not data.get("mid"):
                    missing.append("biz/mid")
            log(f"  取不到有效信息（缺：{'、'.join(missing) or '账号不符'}），跳过这篇")
            if not back_to_profile(dev, log=log, deadline=deadline):
                log("回不到公众号主页，结束本次（本轮不推进水位线）")
                break
            continue

        _rt = _tkey(data.get("title") or "")
        if _rt:
            recent_open.append((card.y, _rt))
            del recent_open[:-3]

        key = (data["mid"], data["idx"])
        if key in seen_key:
            # 同一篇被重复点开：当前屏先屏蔽这张卡的标题，下一轮看别的候选；
            # 向下滚动/展开时会解除屏蔽，所以不会把下一屏的同名新文一起屏蔽。
            log(f"  同一篇（mid={data['mid']}.{data['idx']}），跳过")
            blocked_titles.add(_tkey(card.title))
            if not back_to_profile(dev, log=log, deadline=deadline):
                log("回不到公众号主页，结束本次（本轮不推进水位线）")
                break
            continue
        seen_key.add(key)

        if first_run:
            # 首抓只认今天；日期取不到时不能当今天，跳过并等下一轮
            d = pub_date(data.get("publish_ts"))
            if d is None:
                unresolved = True
                log("  首抓 · 日期未知，跳过这篇（本轮不落水位线）")
                if not back_to_profile(dev, log=log, deadline=deadline):
                    break
                continue
            if d != today:
                if not back_to_profile(dev, log=log, deadline=deadline):
                    break
                miss += 1
                if new > 0 and miss >= 2:
                    log(f"  首抓 · 连续 {miss} 篇都不是今天（{data['publish_text'] or '-'}），停止")
                    completed = True
                    break
                if new == 0 and miss >= 6:
                    # 顶部可能有多篇置顶旧文；本轮还没收到今天的文章，不能 2 篇就停
                    log(f"  首抓 · 连续 {miss} 篇都不是今天且没有新增，按扫描完成处理")
                    completed = True
                    break
                log(f"  首抓 · {data['publish_text'] or '-'} 不是今天，继续确认是否为置顶旧文")
                continue
            opened += 1
            miss = 0
            fresh = True
        else:
            opened += 1
        if not first_run and data["mid"] < base_mid:
            # 边界：先别急着停。可能是置顶旧文/误判，也可能上一组还有没展开的兄弟篇
            if not back_to_profile(dev, log=log, deadline=deadline):
                log("回不到公众号主页，结束本次（本轮不推进水位线）")
                break
            miss += 1
            if new > 0 and miss >= 2:
                log(f"  已过水位线，连续 {miss} 篇都更早（{data['publish_text'] or '-'}），停止")
                completed = True
                break
            if new == 0 and miss >= 6:
                # 本轮一篇新的都没看到：可能顶部有多个置顶旧文，不能只凭 2 篇就收工。
                # 放到 6 篇仍未遇到新文，才按边界完成（再翻大概率全是旧文）。
                log(f"  连续 {miss} 篇都更早且本轮没有新增（{data['publish_text'] or '-'}），按扫描完成处理")
                completed = True
                break
            log(f"  早于水位线（{data['publish_text'] or '-'}），继续确认（本轮新增 {new} 篇）")
            scroll_back(dev, w, h)
            continue
        elif not first_run:
            miss = 0
            fresh = data["mid"] > base_mid or (data["mid"] == base_mid and data["idx"] > base_idx)

        tag = "新增" if fresh else "已收录"
        log(f"  {tag} · {data['publish_text'] or '-'} · mid={data['mid']}.{data['idx']}")

        if fresh:
            data["slug"] = slug
            inserted = store.save(data)
            # 本轮先记下最大位置，等真正扫描完成再落库；重复文章也要记
            scan_max = key if scan_max is None else max(scan_max, key)
            if inserted:
                old_skips = 0       # 真的抓到新内容，跳过计数归零
                new += 1
                t0 = time.time()
                read_article(v, dev, page, deadline=deadline, stats=data)
                log(f"  阅读 {time.time() - t0:.0f}s")
            else:
                # 库里已经有这篇：它明确不是新文章，算作"已看过"的证据。
                # 水位线落后于库里内容时，如果这里重置计数，就会永远扫不到边界。
                old_skips += 1
                log("  库里已有，跳过阅读")
                # 早期版本可能存过没有发布时间的行：这次取到完整数据就顺手补上
                heal = getattr(store, "refresh_meta", None)
                if heal is not None and heal(data):
                    log("  补全了这篇缺失的发布时间")
        else:
            # 旧的就不读了，正常人翻到旧文看一眼就退出
            old_skips += 1
            log("  跳过阅读")
            heal = getattr(store, "refresh_meta", None)
            if heal is not None and heal(data):
                log("  补全了这篇缺失的发布时间")

        if old_skips >= 6:
            log(f"  连续 {old_skips} 篇都是已经收录的，视为扫描完成")
            completed = True
            break

        if not back_to_profile(dev, log=log, deadline=deadline):
            log("回不到公众号主页，结束本次（本轮不推进水位线）")
            break

    if not completed and not timed_out and new < max_n:
        log("  遍历预算用尽，本轮未扫描完")
        if new == 0 and opened >= 6 and not unresolved:
            # 一路扫下来一篇新的都没有：列表按时间倒序，说明确实没有更新的了。
            # 再按"未扫完"排补跑就会陷入每半小时重跑一轮的死循环。
            log(f"  已扫过 {opened} 篇都没有新文章，按扫描完成处理")
            completed = True
    if completed and unresolved:
        log("  本轮有文章未能确认身份，取消完成状态，水位线保持不变")
        completed = False
    # 只有真正走到边界/当天末尾才算完成；中断、超时、返回失败都不动水位线
    hit_limit = int(not completed)
    if completed:
        if scan_max is not None:
            final_wm = max((base_mid, base_idx), scan_max)
            store.set_watermark(slug, *final_wm)
            log(f"扫描完成，水位线设为 mid={final_wm[0]}.{final_wm[1]}")
        elif first_run:
            log("首抓完成：今天没有新文章，水位线保持为空，下次继续只看当天")
    else:
        log("本轮未完成扫描，水位线保持不变，稍后补跑")
    log(f"结束：打开 {opened} 篇，新增 {new} 篇" + ("（超时收工）" if timed_out else ""))
    return {"new": new, "opened": opened, "hit_limit": hit_limit,
            "timeout": int(timed_out), "completed": int(completed),
            "page_fails": page_fails, "pages_ok": pages_ok}


def latest(dev, v, name: str, count: int = 3, log=None, budget_sec: float = 600.0) -> list[dict]:
    log = log or (lambda m: None)
    discover.set_logger(log)
    deadline = time.time() + budget_sec
    if not dev.wake():
        raise RuntimeError("设备无法唤醒")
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
    for _ in range(count * 5):
        if len(out) >= count:
            break
        if time.time() >= deadline:
            log(f"  到单次时长上限（{budget_sec / 60:.0f} 分钟），先收工")
            break
        items = v.read()
        more = next((it for it in items
                     if it.text.strip().startswith("余下") and len(it.text.strip()) <= 8), None)
        if more is not None and (more.text, more.cy) != last_more:
            last_more = (more.text, more.cy)
            log(f"展开「{more.text.strip()}」")
            v.tap_item(more)
            time.sleep(1.4)
            continue
        screen_sig = getattr(v, "last_hash", lambda: b"")()
        cards = [c for c in profiles.parse(items, w, h)
                 if c.title.strip() and c.x < w * 0.98
                 and not (len(c.title.strip()) <= 2 and c.x < w * 0.5)
                 and not _pos_tried(used_cards, screen_sig, c.y)]
        print(f"[card] {len(cards)} -> {[c.title[:12] for c in cards[:2]]}")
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
        if screen_sig:
            used_cards.append((screen_sig, card.y))
        log(f"点开：{card.title[:26]}")
        before = page_urls(dev)
        v.tap_item(card)
        page = wait_article_page(dev, before=before, deadline=deadline)
        print(f"[open] {bool(page)}")
        if not page:
            dev.keyevent(4)
            time.sleep(1.0)
            continue
        try:
            data = extract(dev, page, "tmp")
        except Exception:
            back_to_profile(dev, deadline=deadline)
            continue
        if not valid(data, name):
            log("  取不到有效信息，跳过这篇")
            back_to_profile(dev, deadline=deadline)
            continue
        if (data["mid"], data["idx"]) in seen_key:
            back_to_profile(dev, deadline=deadline)
            continue
        seen_key.add((data["mid"], data["idx"]))
        out.append(data)
        read_article(v, dev, page, mood=0.6, deadline=deadline, stats=data)
        back_to_profile(dev, log=log, deadline=deadline)
    out.sort(key=lambda x: x.get("publish_ts") or 0, reverse=True)
    log(f"取到 {len(out)} 篇")
    return out
