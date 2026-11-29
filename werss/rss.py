"""RSS 2.0 生成。每次全量重建 + 原子替换，不做增量拼接。"""
from __future__ import annotations

import os
from datetime import datetime, timedelta, timezone
from pathlib import Path
from xml.sax.saxutils import escape

CST = timezone(timedelta(hours=8))


def _rfc822(ts: int | None) -> str:
    if not ts:
        return ""
    try:
        n = int(ts)
        # 合法范围 2000-01-01 ~ 2100-01-01；13 位毫秒/坏数据直接放弃
        if not 946684800 <= n <= 4102444800:
            return ""
        dt = datetime.fromtimestamp(n, CST)
    except (TypeError, ValueError, OSError):
        return ""
    return dt.strftime("%a, %d %b %Y %H:%M:%S +0800")


def render(account_name: str, articles: list[dict], link: str = "https://mp.weixin.qq.com/",
           base_url: str = "", max_items: int = 50) -> str:
    now = datetime.now(CST).strftime("%a, %d %b %Y %H:%M:%S +0800")
    out = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        '<rss version="2.0">',
        "<channel>",
        f"<title>{escape(account_name)}</title>",
        f"<link>{escape(link)}</link>",
        f"<description>{escape(account_name)} 微信公众号文章</description>",
        "<language>zh-cn</language>",
        f"<lastBuildDate>{now}</lastBuildDate>",
        "<generator>werss_fetch</generator>",
    ]
    for a in articles[:max_items]:
        guid = a.get("guid", "")
        url = a.get("url", "")
        if base_url and guid:
            # 便于在阅读器里跳回本机留档，可留空
            pass
        out += [
            "<item>",
            f"<title>{escape(a.get('title') or '')}</title>",
            f"<link>{escape(url)}</link>",
            f'<guid isPermaLink="false">{escape(guid)}</guid>',
            f"<pubDate>{_rfc822(a.get('publish_ts'))}</pubDate>",
        ]
        if a.get("author"):
            out.append(f"<author>{escape(a['author'])}</author>")
        out += [
            f"<description>{escape(a.get('publish_text') or '')}</description>",
            "</item>",
        ]
    out += ["</channel>", "</rss>", ""]
    return "\n".join(out)


def write_feed(path: Path, account_name: str, articles: list[dict], **kw) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".xml.tmp")
    tmp.write_text(render(account_name, articles, **kw), encoding="utf-8")
    os.replace(tmp, path)
