"""文章页：点开 -> CDP 取数 -> 拟人化阅读 -> 返回。"""
from __future__ import annotations

import json
import math
import random
import re
import time
import urllib.request
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qs, urlencode, urlsplit, urlunsplit

from . import cdp
from .textutil import clean_title
from .adb import Adb
from .vision import Vision, _clip

CST = timezone(timedelta(hours=8))

JS_EXTRACT = r"""(() => {
  const q = s => document.querySelector(s);
  const txt = s => { const e = q(s); return e ? (e.innerText || e.textContent || '').trim() : '' };
  const meta = p => { const m = document.querySelector('meta[property="' + p + '"]'); return m ? (m.content || '').trim() : '' };
  const p = new URLSearchParams(location.search);
  const aEl = q('#activity-name'), hEl = q('h1.rich_media_title'), rEl = q('.rich_media_title');
  const titleEl = aEl || hEl || rEl;
  const titleSource = aEl ? 'activity' : hEl ? 'h1' : rEl ? 'rmt' : 'meta';
  let title = titleEl ? (titleEl.innerText || titleEl.textContent || '').trim()
              : (meta('og:title') || meta('twitter:title')
                 || (document.title && document.title.indexOf('http') !== 0 ? document.title : ''));

  const contentEl = q('#js_content') || q('.rich_media_content');
  let contentText = '';
  let contentHtml = '';
  if (contentEl) {
    contentText = (contentEl.innerText || contentEl.textContent || '').trim();
    const clone = contentEl.cloneNode(true);
    clone.querySelectorAll('script,style,iframe,noscript').forEach(e => e.remove());
    clone.querySelectorAll('img').forEach(im => {
      let u = im.getAttribute('data-src') || im.getAttribute('data-original') || im.getAttribute('src') || '';
      if (u) { try { u = new URL(u, location.href).href; } catch (e) {} im.setAttribute('src', u); }
    });
    clone.querySelectorAll('a[href]').forEach(el => {
      try { el.setAttribute('href', new URL(el.getAttribute('href'), location.href).href); } catch (e) {}
    });
    contentHtml = clone.innerHTML.trim();
  }

  // 文字消息（type 9）的正文不在 DOM 的 #js_content 里：DOM 只有分享预览，
  // 完整文本由 window.cgiDataNew.text_page_info.content 提供。预览末尾通常带
  // 「…」或内容明显更短，这时用完整文本覆盖。
  let textPage = '';
  try {
    const tp = window.cgiDataNew && window.cgiDataNew.text_page_info;
    if (tp && tp.content) textPage = String(tp.content);
  } catch (e) {}
  const previewOnly = contentEl && (
    contentEl.querySelector('.share_notice') || contentEl.querySelector('#js_text_desc') ||
    (contentText && contentText.endsWith('…') && textPage.length > contentText.length)
  );
  if (textPage && (!contentEl || previewOnly || textPage.length > contentText.length * 1.5)) {
    const ta = document.createElement('textarea');
    ta.innerHTML = textPage;
    const decoded = (ta.value || textPage).replace(/\r\n?/g, '\n');
    const tmp = document.createElement('div');
    tmp.innerHTML = decoded.split('\n').join('<br>');
    tmp.querySelectorAll('script,style,iframe,noscript').forEach(e => e.remove());
    tmp.querySelectorAll('img').forEach(im => {
      let u = im.getAttribute('data-src') || im.getAttribute('data-original') || im.getAttribute('src') || '';
      if (u) { try { u = new URL(u, location.href).href; } catch (e) {} im.setAttribute('src', u); }
    });
    tmp.querySelectorAll('a[href]').forEach(el => {
      try { el.setAttribute('href', new URL(el.getAttribute('href'), location.href).href); } catch (e) {}
    });
    contentHtml = tmp.innerHTML.trim();
    contentText = (tmp.innerText || tmp.textContent || '').trim();
  }

  // 图文消息没有正式标题：og:title 往往就是整段正文（还带字面量 \n）。
  // 此时标题留空，交给 Python 从 contentText 生成短标题；正文不要被当成标题塞进 RSS。
  const titleLooksLikeContent = !titleEl && (
    title.length > 100 || /[\r\n]/.test(title) ||
    (contentText && title && contentText.slice(0, 60) === title.slice(0, 60))
  );
  if (titleLooksLikeContent) title = '';

  // .rich_media_meta_text 同时容纳作者和时间，先按日期样式挑，别把作者名当成时间
  const dateish = t => /(\d{4}\s*年|\d{1,2}\s*月\s*\d{1,2}\s*日|\d{4}-\d{1,2}-\d{1,2}|今天|昨天|前天|星期|周[一二三四五六日])/.test(t || '');
  const metaTexts = Array.from(document.querySelectorAll('.rich_media_meta_text, #publish_time'))
                        .map(e => (e.innerText || e.textContent || '').trim()).filter(Boolean);
  const ptime = txt('#publish_time') || meta('article:published_time')
                || metaTexts.find(dateish) || '';
  const authorText = txt('#js_author_name') || (metaTexts.find(t => t && !dateish(t)) || '');
  return {
    title, title_source: titleSource, publish_text: ptime,
    account: txt('#js_name') || txt('.profile_nickname'),
    author: authorText,
    biz: p.get('__biz'), mid: p.get('mid'), idx: p.get('idx'),
    href: location.href,
    ct: (typeof ct !== 'undefined' ? String(ct) : ''),
    content_html: contentHtml, content_text: contentText,
    chars: (document.body ? document.body.innerText.length : 0),
    scroll_h: (document.body ? document.body.scrollHeight : 0),
    view_h: window.innerHeight
  };
})()
"""

JS_STATS = "({chars: document.body.innerText.length, scroll_h: document.body.scrollHeight, view_h: window.innerHeight})"


PORTS = (9300, 9301, 9302, 9303)


def page_list(port: int | None = None) -> list[dict]:
    """不指定 port 时扫一遍所有已 forward 的端口。

    微信有 privileged / sandboxed 两个 xweb 进程，页面可能出现在任意一个上。
    """
    ports = [port] if port else list(PORTS)
    out: list[dict] = []
    for p in ports:
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{p}/json", timeout=2) as r:
                out += json.loads(r.read().decode("utf-8", "replace"))
        except Exception:
            continue
    return out


def article_page(port: int | None = None) -> dict | None:
    for p in page_list(port):
        if "mp.weixin.qq.com/s?" in (p.get("url") or ""):
            return p
    return None


def wait_article_page(port: int | None = None, timeout: float = 25.0) -> dict | None:
    """等文章页出现。

    微信先加载一个 __tmpl__ 模板壳，再跳到真正的 /s?... ，冷启动时可能十几秒。
    超时后再兜底问一次页面自己的 location.href。
    """
    deadline = time.time() + timeout
    while time.time() < deadline:
        p = article_page(port)
        if p:
            return p
        time.sleep(0.4)
    for p in page_list(port):
        if "mp.weixin.qq.com" in (p.get("url") or ""):
            try:
                href = cdp.evaluate(p["webSocketDebuggerUrl"], "location.href", timeout=5)
            except Exception:
                continue
            if href and "mp.weixin.qq.com/s?" in href:
                return dict(p, url=href)
    return None


def wait_article_gone(port: int | None = None, timeout: float = 10.0) -> None:
    deadline = time.time() + timeout
    while time.time() < deadline and article_page(port):
        time.sleep(0.3)


def clean_url(href: str) -> str:
    """去掉 sessionid/pass_ticket/exportkey 这类会话参数，只留稳定标识。"""
    u = urlsplit(href)
    q = parse_qs(u.query)
    keep = {k: q[k][0] for k in ("__biz", "mid", "idx", "sn", "chksm") if k in q}
    return urlunsplit((u.scheme, u.netloc, u.path, urlencode(keep, safe="="), ""))


def parse_publish(text: str | None) -> int | None:
    """兼容：2026年10月22日 12:00 / 2026年10月22日 / 10月22日 / 3小时前 / 昨天。"""
    if not text:
        return None
    now0 = datetime.now(CST)
    m = re.match(r"\s*(\d+)\s*分钟前", text)
    if m:
        return int((now0 - timedelta(minutes=int(m.group(1)))).timestamp())
    m = re.match(r"\s*(\d+)\s*小时前", text)
    if m:
        return int((now0 - timedelta(hours=int(m.group(1)))).timestamp())
    if "刚刚" in text:
        return int(now0.timestamp())
    if "昨天" in text:
        return int((now0 - timedelta(days=1)).replace(hour=0, minute=0, second=0).timestamp())
    if "前天" in text:
        return int((now0 - timedelta(days=2)).replace(hour=0, minute=0, second=0).timestamp())
    m = re.search(r"(?:(\d{4})年)?(\d{1,2})月(\d{1,2})日(?:\s*(\d{1,2}):(\d{2}))?", text)
    if not m:
        return None
    y, mo, d, hh, mm = m.groups()
    now = datetime.now(CST)
    year = int(y) if y else now.year
    hour = int(hh) if hh else 0
    minute = int(mm) if mm else 0
    try:
        dt = datetime(year, int(mo), int(d), hour, minute, tzinfo=CST)
    except ValueError:
        return None
    if not y and dt > now + timedelta(days=1):
        dt = dt.replace(year=year - 1)   # 跨年：没有年份的旧日期
    return int(dt.timestamp())


def extract(ws_url: str, slug: str = "", wait_title: float = 8.0) -> dict:
    """取数。正文是异步渲染的，标题为空说明还没渲染完，等一下再取。"""
    raw = {}
    deadline = time.time() + wait_title
    while time.time() < deadline:
        raw = cdp.evaluate(ws_url, JS_EXTRACT) or {}
        # 标题（或图文消息的正文）和发布时间都到齐才算加载完
        if (raw.get("title") or raw.get("content_text")) and (raw.get("publish_text") or raw.get("ct")):
            break
        time.sleep(0.7)
    data = {
        "title": raw.get("title") or "",
        "publish_text": raw.get("publish_text") or "",
        "account": raw.get("account") or "",
        "author": raw.get("author") or "",
        "biz": raw.get("biz") or "",
        "mid": int(raw["mid"]) if raw.get("mid") else 0,
        "idx": int(raw["idx"]) if raw.get("idx") else 0,
        "url": clean_url(raw.get("href") or ""),
        "chars": int(raw.get("chars") or 0),
        "content_html": raw.get("content_html") or "",
        "content_text": raw.get("content_text") or "",
    }
    ct = str(raw.get("ct") or "").strip()
    data["publish_ts"] = int(ct) if ct.isdigit() and len(ct) >= 10 else parse_publish(data["publish_text"])
    data["title"] = clean_title(data["title"], data.get("content_text") or "",
                                data.get("account") or "", data.get("publish_ts"))
    # guid 必须带 slug：换号失败时同一个 biz 下会撞车，静默丢数据
    data["guid"] = f"{slug}:{data['biz']}:{data['mid']}:{data['idx']}"
    return data


def humanized_read(vision: Vision, ws_url: str, cfg, new: bool = True,
                   full_prob: float | None = None) -> None:
    """读文章。

    阅读深度：50% 读到底 / 30% 读一半 / 20% 只扫开头（旧文一律快速掠过）。
    每一步滚多远、滚多久都是现场采样的；停顿时长由"这一屏有多少字 / 我的阅读速度"推出，
    再叠加偶发的走神和回看，所以不会出现固定的节奏。
    """
    try:
        stats = cdp.evaluate(ws_url, JS_STATS) or {}
    except Exception:
        stats = {}
    chars = int(stats.get("chars") or 0)
    view_css = int(stats.get("view_h") or 0) or 780
    scroll_css = int(stats.get("scroll_h") or 0) or view_css
    screen_h = vision.size()[1]
    scale = max(screen_h / max(view_css, 1), 1.0)

    total_phys = max(scroll_css - view_css, 0) * scale
    h = cfg.humanize
    full_prob = h.read_full_prob if full_prob is None else full_prob

    if total_phys < screen_h * 0.35:
        time.sleep(max(1.2, min(chars * h.dwell_per_char, 8)))
        return

    if not new:
        depth = random.uniform(0.08, 0.28)
    else:
        r = random.random()
        if r < full_prob:
            depth = 1.0
        elif r < full_prob + 0.30:
            depth = random.uniform(0.45, 0.85)
        else:
            depth = random.uniform(0.10, 0.32)

    # 阅读速度：以 dwell_per_char（默认 0.04 秒/字 ≈ 25 字/秒）为基准，每篇略有快慢
    sec_per_char = h.dwell_per_char * random.uniform(0.80, 1.25)
    chars_per_px = chars / max(total_phys, 1.0)
    target = total_phys * depth

    budget = min(h.dwell_max, max(8.0, chars * sec_per_char * 1.15))
    deadline = time.time() + budget

    moved = 0.0
    for _ in range(24):
        if moved >= target or time.time() >= deadline:
            break
        d = vision.scroll_read()                      # 距离和时长现场采样
        moved += d
        read_s = d * chars_per_px * sec_per_char * random.uniform(0.7, 1.3)
        if random.random() < 0.05:                    # 走神
            read_s += random.uniform(1.0, 4.0)
        left = max(0.0, deadline - time.time())
        if left <= 0:
            break
        time.sleep(max(0.2, min(read_s, left, 4.5)))

        if random.random() < 0.08:                    # 没看清，往回划一点
            back = screen_h * random.uniform(0.12, 0.28)
            vision.scroll_read(-back)
            moved = max(0.0, moved - back)
            time.sleep(random.uniform(0.4, 1.3))

    if depth >= 1.0:
        for _ in range(3):
            pos = cdp.evaluate(ws_url, "({y: window.scrollY, max: document.body.scrollHeight - innerHeight})") or {}
            left_css = float(pos.get("max") or 0) - float(pos.get("y") or 0)
            if left_css <= view_css * 0.4:
                break
            vision.scroll_read(min(left_css * scale, screen_h * 0.9))
            time.sleep(random.uniform(0.2, 0.5))
        # 到尾部就尽快退出：扫一眼总结/在看，别杵在那儿
        time.sleep(random.uniform(0.6, 1.4))

    time.sleep(random.uniform(0.3, 0.9))
