"""标题清洗：微信图文消息没有正式标题时，从正文首句生成短标题。"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

CST = timezone(timedelta(hours=8))
TITLE_MAX = 60
PREFIX = "[图文] "


def _unquote_newlines(s: str) -> str:
    # 有的模板把换行写成字面量 "\\n"（反斜杠+n），不是真的换行
    return (s or "").replace("\\r", "\r").replace("\\n", "\n")


def _first_short(text: str) -> str:
    s = _unquote_newlines(text).replace("\r", "\n")
    lines = [ln.strip() for ln in s.split("\n") if ln.strip()]
    first = lines[0] if lines else ""
    if not first:
        return ""
    # 去掉常见的引用/列表前缀
    first = first.lstrip("#>-*•· \t\u3000")
    if len(first) > TITLE_MAX:
        cut = first[:TITLE_MAX]
        # 优先在句末/分句标点处截断
        pos = max(cut.rfind(ch) for ch in "。！？!?；;")
        if pos >= 12:
            cut = cut[:pos]
        else:
            cut = cut[:TITLE_MAX - 1].rstrip() + "…"
        first = cut
    return first.strip()


def clean_title(title: str, content_text: str = "", account: str = "",
                publish_ts: int | None = None) -> str:
    """返回适合 RSS 的短标题。

    - 有正式标题（短、单行）原样保留；
    - 无正式标题/标题其实是整段正文（含换行、字面量 \\n、超长）时，
      取正文首行/首句，加 [图文] 前缀；
    - 连正文也没有时，退化为「[图文] 公众号 MM-DD」。
    """
    raw = _unquote_newlines((title or "").strip())
    if raw and len(raw) <= 100 and "\n" not in raw:
        return raw

    short = _first_short(content_text) or _first_short(title)
    if short:
        return (PREFIX + short).strip()

    when = ""
    if publish_ts:
        try:
            when = datetime.fromtimestamp(int(publish_ts), CST).strftime("%m-%d")
        except (TypeError, ValueError, OSError):
            when = ""
    name = (account or "公众号").strip()
    return f"{PREFIX}{name}" + (f" {when}" if when else "") + " 图文消息"
