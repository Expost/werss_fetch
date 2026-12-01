"""解析公众号主页的 OCR 结果，切出时间线里的文章卡片。

页面结构（实测 微信 8.0.63 / 果壳）：
    作者精选            <- 合集区，跳过
    [卡片] [阅读10万+赞786]
    今天                <- 时间线从这里开始
    [卡片] ...
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from .ocr import Item

DATE_RE = re.compile(r"^(今天|昨天|前天|\d{1,2}月\d{1,2}日|(周|星期|礼拜)[一二三四五六日天])$")
META_RE = re.compile(r"^(阅读\s*[\d万+]+|赞\s*\d+|余下\d+篇|查看更多|更多消息|全部消息)")
SECTION_RE = re.compile(r"^(作者精选|置顶|精选)$")


@dataclass
class Card:
    title: str
    x: int
    y: int
    top: int
    bottom: int

    @property
    def height(self) -> int:
        return self.bottom - self.top

    @property
    def cx(self) -> int:
        return self.x

    @property
    def cy(self) -> int:
        return self.y

    def __repr__(self) -> str:
        return f"Card({self.title[:20]!r} @({self.x},{self.y}))"


def parse(items: list[Item], width: int, height: int) -> list[Card]:
    # 只去掉状态栏和底部导航；不能按 cy 卡太死，否则最后一行标题会被切掉
    items = [i for i in items if i.top > 80 and i.bottom < height * 0.985]
    items.sort(key=lambda i: (i.top, i.left))

    cards: list[Card] = []
    buf: list[Item] = []
    in_timeline = False

    def flush(confirmed: bool = False):
        """只有后面跟着「阅读N赞M」的才算真卡片。

        封面图里的文字（水印、图注）也会被 OCR 认出来，但它们后面没有阅读数，
        直接丢掉，否则会被当成文章去点。
        """
        nonlocal buf
        if buf and in_timeline and confirmed:
            title = "".join(i.text for i in buf).strip()
            if title:
                top = min(i.top for i in buf)
                bottom = max(i.bottom for i in buf)
                first = buf[0]
                cards.append(Card(title, first.cx, (top + bottom) // 2, top, bottom))
        buf = []

    prev: Item | None = None
    for it in items:
        if DATE_RE.match(it.text):
            flush(False); in_timeline = True; prev = it; continue
        if SECTION_RE.match(it.text):
            flush(False); in_timeline = False; prev = it; continue
        if META_RE.match(it.text):
            flush(True); prev = it; continue
        if not in_timeline:
            prev = it; continue

        # 右侧短文字通常是封面水印/栏目标签（AI+、INEWCAR、聊），不是卡片标题。
        # 不 flush 当前标题缓冲，避免把“聊一聊：… / 游戏。”这种折行标题切断。
        if it.cx > width * 0.80 and len(it.text.strip()) <= 12:
            prev = it
            continue

        # 同一张卡片标题折行：纵向紧邻且横向有重叠（标题可能居中，不能比左边界）
        if buf:
            gap = it.top - max(i.bottom for i in buf)
            overlap = min(it.right, max(i.right for i in buf)) - max(it.left, min(i.left for i in buf))
            if not (0 <= gap <= max(34, int(it.height * 1.1)) and overlap > 0):
                flush(False)
        buf.append(it)
        prev = it
        if len(buf) >= 4:      # 有些卡片标题四行（标题 + 栏目名 + 副标题）
            flush(False)
    flush(False)
    return cards
