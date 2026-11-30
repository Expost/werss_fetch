import sys
import time
import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

ROOT = "/home/ghost/werss_fetch"
sys.path.insert(0, ROOT)

from mobile import engine
from werss.profiles import Card

TZ = timezone(timedelta(hours=8))


class FakeItem:
    def __init__(self, text="测试"):
        self.text = text
        self.cy = 100
        self.cx = 500
        self.top = 90
        self.bottom = 120
        self.left = 100
        self.right = 900


class FakeDev:
    def __init__(self):
        self.cur = None
        self.wake = lambda: True

    def current_activity(self):
        return "com.tencent.mm/.plugin.profile.ui.ContactInfoUI"

    def swipe(self, *a):
        pass

    def keyevent(self, *a):
        pass


class FakeVision:
    def __init__(self, dev):
        self.dev = dev

    def size(self):
        return (1080, 2160)

    def read(self, crop=None):
        return [FakeItem()]

    def scroll_list(self, h):
        return 100

    def tap_item(self, item):
        self.dev.cur = item

    # 真实设备靠截图指纹判断"滚不动了=到底"，这里模拟一个固定不动的屏幕
    def last_hash(self):
        return b"same"

    def screen_hash(self):
        return b"same"


class FakeStore:
    def __init__(self, wm=(0, 0)):
        self.wm = wm
        self.saved = {}

    def articles(self, slug, limit=50):
        return sorted(self.saved.values(), key=lambda d: d["mid"], reverse=True)[:limit]

    def watermark(self, slug):
        return self.wm

    def save(self, data):
        if data["guid"] in self.saved:
            return False
        self.saved[data["guid"]] = data
        return True

    def set_watermark(self, slug, mid, idx):
        self.wm = (mid, idx)


def make_data(arts, when=None):
    now = datetime.now(TZ)
    out = {}
    for title, mid, idx in arts:
        base = when or now
        ts = int(base.timestamp())
        if title.startswith("昨天"):
            ts = int((now - timedelta(days=1)).timestamp())
        out[title] = {
            "title": title, "mid": mid, "idx": idx,
            "publish_text": "2026年10月26日", "publish_ts": ts,
            "biz": "biz", "author": "", "account": "测试",
            "url": "https://mp.weixin.qq.com/s?__biz=biz&mid=%d&idx=%d" % (mid, idx),
            "guid": "s:biz:%d:%d" % (mid, idx),
        }
    return out


def run_once(store, arts, max_n=3, back=None, page_ok=True, skip_known=False):
    cards = [Card(t, 400, 300 + 100 * i, 300 + 100 * i, 340 + 100 * i)
             for i, (t, _, _) in enumerate(arts)]
    data = make_data(arts)
    dev = FakeDev()
    v = FakeVision(dev)
    back = back or (lambda *a, **k: True)

    with patch.object(engine.discover, "find_and_open", return_value=True), \
         patch.object(engine, "scroll_to_top", return_value=True), \
         patch.object(engine, "page_urls", return_value=set()), \
         patch.object(engine, "wait_article_page", return_value={"url": "x"} if page_ok else None), \
         patch.object(engine, "extract", side_effect=lambda d, p, slug: dict(data[d.cur.title])), \
         patch.object(engine, "read_article"), \
         patch.object(engine, "back_to_profile", side_effect=back), \
         patch.object(engine, "scroll_back"), \
         patch.object(engine.profiles, "parse", side_effect=lambda items, w, h: list(cards)):
        return engine.run_account(dev, v, store, "测试", "s", max_n=max_n,
                                  skip_known=skip_known)


class WatermarkTests(unittest.TestCase):
    def test_multi_group_backlog_is_not_lost(self):
        # 同一天多次群发：10/9/8/7 为新，5 是旧水位线，3/4 更早用于触发边界
        arts = [("文章10", 10, 1), ("文章9", 9, 1), ("文章8", 8, 1),
                ("文章7", 7, 1), ("文章5", 5, 1), ("文章4", 4, 1), ("文章3", 3, 1)]
        st = FakeStore((5, 1))
        r1 = run_once(st, arts, max_n=3)
        self.assertEqual(r1["new"], 3)
        self.assertEqual(st.wm, (5, 1))          # 未完成扫描不落水位线
        r2 = run_once(st, arts, max_n=3)
        self.assertEqual(r2["new"], 1)           # 只新增 7
        self.assertEqual(st.wm, (10, 1))         # 完成后落到最新
        self.assertEqual(sorted(st.saved), ["s:biz:10:1", "s:biz:7:1", "s:biz:8:1", "s:biz:9:1"])

    def test_first_run_without_today_does_nothing(self):
        yesterday = datetime.now(TZ) - timedelta(days=1)
        st = FakeStore((0, 0))
        arts = [("昨天的文章", 10, 1)]
        cards_data = make_data(arts, yesterday)
        # reuse run_once but override timestamps by temporarily patching helper
        with patch.object(engine, "pub_date", return_value=yesterday.date()):
            r = run_once(st, arts, max_n=6)
        self.assertEqual(r["new"], 0)
        self.assertEqual(st.wm, (0, 0))
        self.assertEqual(st.saved, {})

    def test_first_run_interrupted_then_continues(self):
        today = datetime.now(TZ)
        arts = [("今天1", 10, 1), ("今天2", 9, 1), ("今天3", 8, 1), ("今天4", 7, 1),
                ("昨天文章", 6, 1)]
        st = FakeStore((0, 0))
        calls = {"n": 0}

        def back_first(*a, **k):
            calls["n"] += 1
            return calls["n"] != 1      # 第一篇保存后返回失败


        r1 = run_once(st, arts, max_n=6, back=back_first)
        self.assertEqual(r1["new"], 1)
        self.assertEqual(st.wm, (0, 0))
        r2 = run_once(st, arts, max_n=6)
        self.assertGreaterEqual(r2["new"], 3)
        self.assertEqual(st.wm, (10, 1))
        self.assertIn("s:biz:7:1", st.saved)

    def test_invalid_article_does_not_advance_watermark(self):
        st = FakeStore((5, 1))
        dev = FakeDev()
        v = FakeVision(dev)
        bad = {"title": "坏数据", "mid": 0, "idx": 1, "biz": "biz",
               "url": "https://mp.weixin.qq.com/s?x", "account": "测试"}
        with patch.object(engine.discover, "find_and_open", return_value=True), \
             patch.object(engine, "scroll_to_top", return_value=True), \
             patch.object(engine, "page_urls", return_value=set()), \
             patch.object(engine, "wait_article_page", return_value={"url": "x"}), \
             patch.object(engine, "extract", return_value=bad), \
             patch.object(engine, "back_to_profile", return_value=True):
            r = engine.run_account(dev, v, st, "测试", "s", max_n=3)
        self.assertEqual(r["new"], 0)
        self.assertEqual(st.wm, (5, 1))

    def test_known_titles_are_skipped_without_opening(self):
        # 库里已有 6 篇、列表里也全是这 6 篇：应该一篇都不点开，直接判定扫描完成
        # 标题要够长（>=6 字）才会进入归一化索引，真实公众号标题基本都是十几字
        arts = [("测试文章标题第%d篇正文" % i, m, 1) for i, m in enumerate((10, 9, 8, 7, 6, 5))]
        st = FakeStore((10, 1))
        for d in make_data(arts).values():
            st.saved[d["guid"]] = d
        r = run_once(st, arts, max_n=3, skip_known=True)
        self.assertEqual(r["new"], 0)
        self.assertEqual(r["opened"], 0)          # 没有点开任何旧文
        self.assertEqual(r["completed"], 1)
        self.assertEqual(st.wm, (10, 1))

    def test_dead_channel_stops_after_three_and_keeps_watermark(self):
        # WebView 调试通道挂了：每张卡点开都等不到页面。不能一直点下去，
        # 连续 3 次拿不到页面就返回 error（交给 web 层失败退避），水位线不动。
        arts = [("测试文章标题第%d篇正文" % i, m, 1) for i, m in enumerate((10, 9, 8))]
        st = FakeStore((5, 1))
        r = run_once(st, arts, max_n=3, page_ok=False)
        self.assertIn("error", r)
        self.assertIn("WebView 调试通道", r["error"])
        self.assertEqual(r["opened"], 0)
        self.assertEqual(st.wm, (5, 1))
        self.assertEqual(st.saved, {})

    def test_valid_article_does_not_trip_channel_breaker(self):
        # 只要能拿到页面，个别篇取数失败不应被当成"通道不可用"提前结束
        arts = [("文章10", 10, 1), ("文章9", 9, 1), ("文章8", 8, 1)]
        st = FakeStore((5, 1))
        r = run_once(st, arts, max_n=2)
        self.assertNotIn("error", r)
        self.assertGreaterEqual(r["opened"], 1)

    def test_skip_by_title_still_advances_watermark(self):
        # 上一轮存了 10/9/8 但被打断（水位线还停在 5）：本轮全靠标题跳过，也要把水位线推到 10
        arts = [("测试文章标题第%d篇正文" % i, m, 1) for i, m in enumerate((10, 9, 8))]
        st = FakeStore((5, 1))
        for d in make_data(arts).values():
            st.saved[d["guid"]] = d
        r = run_once(st, arts, max_n=3, skip_known=True)
        self.assertEqual(r["opened"], 0)
        self.assertEqual(r["completed"], 1)
        self.assertEqual(st.wm, (10, 1))

    def test_strict_mode_opens_known_cards(self):
        # 默认严格模式：即使标题都命中库里，也要点开确认 mid（速度换稳定性）
        arts = [("测试文章标题第%d篇正文" % i, m, 1) for i, m in enumerate((10, 9, 8, 7, 6, 5))]
        st = FakeStore((10, 1))
        for d in make_data(arts).values():
            st.saved[d["guid"]] = d
        r = run_once(st, arts, max_n=3)
        self.assertEqual(r["new"], 0)
        self.assertGreaterEqual(r["opened"], 1)
        self.assertEqual(r["completed"], 1)

    def test_pinned_old_cards_do_not_stop_before_new_article(self):
        # 顶部连着两篇置顶旧文（mid < 水位线），下面才是新文章：
        # 本轮还没新增时不能只凭 2 篇更早就收工，否则新文章永远抓不到。
        arts = [("置顶旧文甲", 4, 1), ("置顶旧文乙", 3, 1), ("新文章", 10, 1)]
        st = FakeStore((5, 1))
        r = run_once(st, arts, max_n=3)
        self.assertEqual(r["new"], 1)
        self.assertIn("s:biz:10:1", st.saved)

    def test_first_run_pinned_old_cards_before_today_article(self):
        # 首抓同样：两篇置顶旧文在前面，今天的新文在后面，必须能走到新文
        arts = [("昨天置顶甲", 4, 1), ("昨天置顶乙", 3, 1), ("今天新文", 10, 1)]
        st = FakeStore((0, 0))
        r = run_once(st, arts, max_n=6)
        self.assertEqual(r["new"], 1)
        self.assertIn("s:biz:10:1", st.saved)

    def test_pos_tried_dedups_same_screen_position_only(self):
        # 同一屏、位置相近 → 同一张卡（OCR 标题抖动也不重复点）；
        # 位置差得远 / 换了屏幕 → 可能是新卡，必须允许点开
        sig = b"screen-a"
        tried = [(sig, 300)]
        self.assertTrue(engine._pos_tried(tried, sig, 350))
        self.assertFalse(engine._pos_tried(tried, sig, 500))
        self.assertFalse(engine._pos_tried(tried, b"screen-b", 300))

    def test_recent_title_only_ranks_fragments(self):
        full = engine._tkey("买了宝妈同款的创业主机后，我被人当傻子了。。。")
        recent = [(400, full)]
        self.assertTrue(engine._recent_title(recent, "当傻子了。。"))
        self.assertFalse(engine._recent_title(recent, "另一篇完全不同的文章"))

    def test_blank_screen_uses_small_scroll_not_big_jump(self):
        # 严格模式：认不出卡片时也只能小步翻，不能 70~80% 大跳，否则封面后的新文可能被跳过
        from unittest.mock import patch as _patch
        st = FakeStore((5, 1))
        dev = FakeDev()
        v = FakeVision(dev)
        calls = {"scroll": 0, "swipe": 0}
        real_scroll = v.scroll_list
        v.scroll_list = lambda h: (calls.__setitem__("scroll", calls["scroll"] + 1),
                                   real_scroll(h))[1]
        dev.swipe = lambda *a: calls.__setitem__("swipe", calls["swipe"] + 1)
        with _patch.object(engine.discover, "find_and_open", return_value=True), \
             _patch.object(engine, "scroll_to_top", return_value=True), \
             _patch.object(engine.profiles, "parse", return_value=[]), \
             _patch.object(engine, "back_to_profile", return_value=True), \
             _patch.object(engine, "scroll_back"):
            r = engine.run_account(dev, v, st, "测试", "s", max_n=3)
        self.assertGreaterEqual(calls["scroll"], 1)
        self.assertEqual(calls["swipe"], 0)
        self.assertEqual(r["completed"], 1)

    def test_watermark_lagging_behind_db_breaks_the_loop(self):
        # 水位线停在 (2,1)，但库里已经存了 8 篇更新的：标题对不上（碎片），只能点开确认。
        # 每点开一篇都是"库里已有"，这些必须算作已收录的证据，否则永远扫不到边界。
        # 标题 4 个字：既躲开「左侧头像」过滤，又短到不足以按标题判定（<6 字），只能点开
        arts = [("碎甲甲乙", 10, 1), ("碎乙乙丙", 9, 1), ("碎丙丙丁", 8, 1), ("碎丁丁戊", 7, 1),
                ("碎戊戊己", 6, 1), ("碎己己庚", 5, 1), ("碎庚庚辛", 4, 1), ("碎辛辛甲", 3, 1)]
        st = FakeStore((2, 1))
        for d in make_data(arts).values():
            st.saved[d["guid"]] = d
        r = run_once(st, arts, max_n=3)
        self.assertEqual(r["new"], 0)
        self.assertEqual(r["completed"], 1)     # 不能陷入"未扫描完→补跑"的死循环
        self.assertEqual(st.wm, (10, 1))        # 水位线补到库里最新

    def test_partial_title_match_still_opens(self):
        # 只认出标题前缀但要够长才跳过；太短的前缀不能当成旧文
        known = {"今日最佳猫师傅按摩店": (10, 1, True)}
        self.assertEqual(engine.match_known("今日最佳：猫师傅按摩店。", known), (10, 1))
        self.assertIsNone(engine.match_known("今日最佳：我的语言", known))
        self.assertIsNone(engine.match_known("短标题", {"短标题": (9, 1, True)}))
        # 库里那条缺发布时间：不能跳过，要点开补
        self.assertIsNone(engine.match_known("今日最佳：猫师傅按摩店。",
                                             {"今日最佳猫师傅按摩店": (10, 1, False)}))

    def test_valid_requires_full_identity(self):
        good = {"title": "标题", "mid": 10, "idx": 1, "biz": "biz",
                "url": "https://mp.weixin.qq.com/s?__biz=biz&mid=10&idx=1",
                "account": "测试", "publish_ts": 1793260980, "publish_text": "2026年10月29日 16:03"}
        self.assertTrue(engine.valid(good, "测试"))
        for key, value in (("mid", 0), ("idx", 0), ("biz", ""),
                           ("url", ""), ("title", ""), ("title", "微信公众平台")):
            bad = dict(good)
            bad[key] = value
            self.assertFalse(engine.valid(bad, "测试"), key)
        self.assertFalse(engine.valid(good, "别的号"))

    def test_valid_requires_publish_time(self):
        # 页面骨架阶段：标题/URL 都有，但 ct 和 #publish_time 还没渲染出来
        base = {"title": "怎么做正经工作也会屁股痛", "mid": 2652380924, "idx": 1,
                "biz": "MTg1MjI3MzY2MQ==",
                "url": "https://mp.weixin.qq.com/s?__biz=x&mid=2652380924&idx=1",
                "account": "果壳"}
        self.assertFalse(engine.valid(dict(base), "果壳"))                      # 完全没时间
        self.assertFalse(engine.valid(dict(base, publish_ts=None, publish_text=""), "果壳"))
        self.assertTrue(engine.valid(dict(base, publish_ts=1793260980), "果壳"))  # ct 拿到
        self.assertTrue(engine.valid(dict(base, publish_text="2026年10月29日 16:03"), "果壳"))


if __name__ == "__main__":
    unittest.main()
