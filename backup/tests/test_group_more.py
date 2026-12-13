import sys
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backup" / "phone"))
sys.path.insert(0, str(ROOT / "backup" / "server"))

from mobile import engine
from werss.ocr import Item


def it(text, left=430, top=0, right=800, bottom=None):
    if bottom is None:
        bottom = top + 55
    return Item(text, 0.95, left, top, right, bottom)


def screen(expanded=False, incomplete=False, first_title="今天新文章"):
    items = [it("测试", left=400, top=80, right=600, bottom=130)]
    items += [it("今天", top=180), it(first_title, top=260), it("阅读100赞1", left=90, top=320, right=500)]
    items += [it("昨天", top=450)]
    for i, title in enumerate(("文章一", "文章二", "文章三"), start=1):
        top = 520 + (i - 1) * 200
        items += [it(title, top=top), it("阅读10赞1", left=90, top=top + 55, right=500)]
    if expanded:
        for i, title in enumerate(("隐藏四", "隐藏五", "隐藏六"), start=4):
            top = 1120 + (i - 4) * 180
            items += [it(title, top=top), it("阅读10赞1", left=90, top=top + 55, right=500)]
    items += [it("余下3篇", left=120, top=1700, right=300)]
    if incomplete:
        items += [it("下一组", top=1850), it("阅读10赞1", left=90, top=1905, right=500)]
    return items


class FakeDev:
    def __init__(self):
        self.cur = ""
    def wake(self):
        return True
    def current_activity(self):
        return "com.tencent.mm/.plugin.profile.ui.ContactInfoUI"
    def swipe(self, *a):
        pass
    def keyevent(self, *a):
        pass


class FakeVision:
    def __init__(self, dev, expanded=False, incomplete=False, first_title="今天新文章"):
        self.dev = dev
        self.items = screen(expanded=expanded, incomplete=incomplete, first_title=first_title)
        self.expanded = expanded
        self.incomplete = incomplete
        self.sig = b"screen-initial"
    def size(self):
        return (1080, 2160)
    def read(self, crop=None):
        return self.items
    def last_hash(self):
        return self.sig
    def screen_hash(self):
        return self.sig
    def tap_item(self, item):
        text = getattr(item, "title", None) or getattr(item, "text", "")
        if "余下" in text or "查看更多" in text:
            if self.expanded or self.incomplete:
                return
            self.items = screen(expanded=True, incomplete=False)
            self.sig = b"screen-expanded"
            return
        self.dev.cur = text
    def scroll_list(self, h):
        return 100


class FakeStore:
    def __init__(self, prefix=10, floor=5, prefix_ts=2, floor_ts=1):
        self.prefix = prefix
        self.floor = floor
        self.prefix_ts = prefix_ts
        self.floor_ts = floor_ts
        self.saved = {}
        self.state = (prefix, floor, prefix_ts, floor_ts)
    def group_state(self, slug):
        return (self.prefix, self.floor, self.prefix_ts, self.floor_ts)
    def set_group_state(self, slug, prefix, floor, prefix_ts=0, floor_ts=0):
        self.prefix, self.floor = prefix, floor
        self.prefix_ts, self.floor_ts = prefix_ts, floor_ts
        self.state = (prefix, floor, prefix_ts, floor_ts)
    def save(self, data):
        if data["guid"] in self.saved:
            return False
        self.saved[data["guid"]] = data
        return True
    def has(self, guid):
        return guid in self.saved

    def enrich(self, data):
        return False
    def refresh_meta(self, data):
        return False
    def articles(self, slug, limit=50):
        return list(self.saved.values())
    def set_watermark(self, slug, mid, idx):
        self.watermark = (mid, idx)


def payload(title):
    # ts 是相对顺序：20 组 > 10 组 > 5 组。mid 大小故意不再当作排序依据。
    table = {
        "今天新文章": (20, 1, 3), "低mid新文": (9, 1, 3), "文章一": (10, 1, 2), "文章二": (10, 2, 2),
        "文章三": (10, 3, 2), "隐藏四": (10, 4, 2), "隐藏五": (10, 5, 2),
        "隐藏六": (10, 6, 2), "下一组": (5, 1, 1),
    }
    mid, idx, ts = table[title]
    return {"title": title, "mid": mid, "idx": idx, "biz": "biz", "account": "测试",
            "publish_text": "2026年12月1日 00:00", "publish_ts": ts,
            "url": f"https://mp.weixin.qq.com/s?__biz=biz&mid={mid}&idx={idx}",
            "guid": f"s:biz:{mid}:{idx}",
            "content_html": "<p>body</p>", "content_text": "body"}


def run(store, expanded=False, incomplete=False, first_title="今天新文章"):
    dev = FakeDev()
    v = FakeVision(dev, expanded=expanded, incomplete=incomplete, first_title=first_title)
    with patch.object(engine.discover, "find_and_open", return_value=True), \
         patch.object(engine, "scroll_to_top", return_value=True), \
         patch.object(engine, "page_urls", return_value=set()), \
         patch.object(engine, "wait_article_page", return_value={"url": "x"}), \
         patch.object(engine, "extract", side_effect=lambda d, p, slug, log=None: payload(d.cur)), \
         patch.object(engine, "read_article"), \
         patch.object(engine, "back_to_profile", return_value=True):
        return engine.run_account(dev, v, store, "测试", "s", full_text=False)


class GroupMoreTests(unittest.TestCase):
    def test_hidden_cards_are_fetched_before_next_group(self):
        st = FakeStore(prefix=10, floor=5)
        r = run(st, expanded=True)
        self.assertEqual(r["completed"], 1)
        self.assertEqual(r["new"], 7)       # 今天新文章 + 10 组 6 篇
        ids = sorted((d["mid"], d["idx"]) for d in st.saved.values())
        self.assertIn((10, 6), ids)
        self.assertEqual(st.prefix, 20)
        self.assertTrue(all(not d.get("content_html") for d in st.saved.values()))

    def test_incomplete_group_does_not_advance_prefix(self):
        st = FakeStore(prefix=10, floor=5)
        r = run(st, expanded=False, incomplete=True)
        self.assertEqual(r["completed"], 0)
        self.assertEqual(st.prefix, 10)
        self.assertNotIn("s:biz:10:6", st.saved)

    def test_lower_mid_but_newer_publish_is_saved(self):
        st = FakeStore(prefix=10, floor=5)
        r = run(st, first_title="低mid新文")
        self.assertEqual(r["completed"], 1)
        self.assertIn("s:biz:9:1", st.saved)
        self.assertEqual(st.prefix_ts, 3)

    def test_more_keywords(self):
        self.assertTrue(engine._is_more("余下3篇"))
        self.assertTrue(engine._is_more("查看更多"))
        self.assertFalse(engine._is_more("余下很多篇"))


if __name__ == "__main__":
    unittest.main()
