import sys
import unittest
from pathlib import Path
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backup" / "phone"))
sys.path.insert(0, str(ROOT / "backup" / "server"))

from mobile import engine
from werss.profiles import Card

TZ = timezone(timedelta(hours=8))
BASE_TS = int(datetime.now(TZ).timestamp())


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

    def wake(self):
        return True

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

    # 真实设备靠截图指纹判断"滚不动了=到底"
    def last_hash(self):
        return b"same"

    def screen_hash(self):
        return b"same"


class FakeStore:
    def __init__(self, prefix=0, floor=0, seed=(), prefix_ts=0, floor_ts=0):
        self.prefix = prefix
        self.floor = floor
        self.prefix_ts = prefix_ts
        self.floor_ts = floor_ts
        self.saved = {}
        self.wm = (0, 0)
        for d in seed:
            self.saved[d["guid"]] = d

    def group_state(self, slug):
        return (self.prefix, self.floor, self.prefix_ts, self.floor_ts)

    def set_group_state(self, slug, prefix, floor, prefix_ts=0, floor_ts=0):
        self.prefix = prefix
        self.floor = floor
        self.prefix_ts = prefix_ts
        self.floor_ts = floor_ts

    def save(self, data):
        if data["guid"] in self.saved:
            return False
        self.saved[data["guid"]] = data
        return True

    def set_watermark(self, slug, mid, idx):
        self.wm = (mid, idx)

    def refresh_meta(self, art):
        return False


def make_data(arts):
    now = datetime.now(TZ)
    out = {}
    for title, mid, idx in arts:
        out[title] = {
            "title": title, "mid": mid, "idx": idx,
            "publish_text": "2026年10月26日", "publish_ts": BASE_TS + mid,
            "biz": "biz", "author": "", "account": "测试",
            "url": "https://mp.weixin.qq.com/s?__biz=biz&mid=%d&idx=%d" % (mid, idx),
            "guid": "s:biz:%d:%d" % (mid, idx),
        }
    return out


def run_once(store, arts, bad_titles=(), page_ok=True, back=None):
    cards = [Card(t, 400, 300 + 100 * i, 300 + 100 * i, 340 + 100 * i)
             for i, (t, _, _) in enumerate(arts)]
    data = make_data(arts)
    dev = FakeDev()
    v = FakeVision(dev)
    back = back or (lambda *a, **k: True)

    def extract(d, p, slug, log=None):
        if d.cur.title in bad_titles:
            return {}
        return dict(data[d.cur.title])

    with patch.object(engine.discover, "find_and_open", return_value=True), \
         patch.object(engine, "scroll_to_top", return_value=True), \
         patch.object(engine, "page_urls", return_value=set()), \
         patch.object(engine, "wait_article_page", return_value={"url": "x"} if page_ok else None), \
         patch.object(engine, "extract", side_effect=extract), \
         patch.object(engine, "read_article"), \
         patch.object(engine, "back_to_profile", side_effect=back), \
         patch.object(engine.profiles, "parse", side_effect=lambda items, w, h: list(cards)):
        return engine.run_account(dev, v, store, "测试", "s")


class GroupScanTests(unittest.TestCase):
    def test_init_stops_after_three_updates(self):
        # 首次：从最新一次更新往下，只抓 3 次更新（10/9/8），更旧的 7 不点开保存
        arts = [("初始化新文一", 10, 1), ("初始化新文二", 10, 2),
                ("第二组", 9, 1), ("第三组", 8, 1), ("第四组", 7, 1)]
        st = FakeStore()
        r = run_once(st, arts)
        self.assertEqual(r["completed"], 1)
        self.assertEqual(r["new"], 4)
        self.assertEqual(st.prefix, 10)
        self.assertEqual(st.floor, 8)
        self.assertNotIn("s:biz:7:1", st.saved)
        self.assertIn("s:biz:8:1", st.saved)

    def test_init_fewer_than_three_stops_at_bottom(self):
        arts = [("第一组", 10, 1), ("第二组", 9, 1)]
        st = FakeStore()
        r = run_once(st, arts)
        self.assertEqual(r["completed"], 1)
        self.assertEqual(r["new"], 2)
        self.assertEqual(st.prefix, 10)
        self.assertEqual(st.floor, 9)

    def test_regular_scan_new_groups_then_stop_at_prefix(self):
        # 已有 prefix=8；列表 10/9/8/7。抓 10、9，走到 8 后下一组 7 只作为边界，
        # 8 及以上都完整，因此 prefix 推进到 10，7 不保存。
        arts = [("新文章甲", 10, 1), ("新文章乙", 9, 1), ("旧前缀", 8, 1), ("更旧文章", 7, 1)]
        seed = [make_data([("旧前缀", 8, 1)])["旧前缀"]]
        st = FakeStore(prefix=8, floor=6, seed=seed, prefix_ts=BASE_TS + 8, floor_ts=BASE_TS + 6)
        r = run_once(st, arts)
        self.assertEqual(r["completed"], 1)
        self.assertEqual(r["new"], 2)
        self.assertEqual(st.prefix, 10)
        self.assertEqual(st.floor, 6)
        self.assertNotIn("s:biz:7:1", st.saved)

    def test_regular_scan_bottom_updates_prefix(self):
        arts = [("新文章甲", 10, 1), ("新文章乙", 9, 1), ("旧前缀", 8, 1)]
        seed = [make_data([("旧前缀", 8, 1)])["旧前缀"]]
        st = FakeStore(prefix=8, floor=6, seed=seed, prefix_ts=BASE_TS + 8, floor_ts=BASE_TS + 6)
        r = run_once(st, arts)
        self.assertEqual(r["completed"], 1)
        self.assertEqual(st.prefix, 10)

    def test_incomplete_group_does_not_advance_prefix(self):
        # 组 10 的第二篇取不到信息；组不完整，看到下一组 9 时必须停，prefix/floor 不变
        arts = [("十组之一", 10, 1), ("十组之二坏", 10, 2), ("九组文章", 9, 1)]
        st = FakeStore(prefix=8, floor=6)
        r = run_once(st, arts, bad_titles={"十组之二坏"})
        self.assertEqual(r["completed"], 0)
        self.assertEqual(st.prefix, 8)
        self.assertEqual(st.floor, 6)
        self.assertEqual(r["new"], 1)
        self.assertNotIn("s:biz:9:1", st.saved)

    def test_first_card_invalid_does_not_complete_empty(self):
        # 第一张卡就取不到信息：不能当成"列表为空/扫描完成"去推进状态
        arts = [("坏首卡", 10, 1), ("九组文章", 9, 1), ("八组文章", 8, 1)]
        st = FakeStore()
        r = run_once(st, arts, bad_titles={"坏首卡"})
        self.assertEqual(r["completed"], 0)
        self.assertEqual(st.prefix, 0)
        self.assertEqual(st.floor, 0)
        self.assertEqual(r["new"], 1)

    def test_dead_channel_stops_after_three_and_keeps_state(self):
        arts = [("测试文章标题第%d篇正文" % i, m, 1) for i, m in enumerate((10, 9, 8))]
        st = FakeStore(prefix=8, floor=6)
        r = run_once(st, arts, page_ok=False)
        self.assertIn("error", r)
        self.assertIn("WebView 调试通道", r["error"])
        self.assertEqual(st.prefix, 8)
        self.assertEqual(st.floor, 6)
        self.assertEqual(st.saved, {})

    def test_known_group_still_opens_cards(self):
        # 严格模式：不靠标题跳过，已知文章也点开确认 mid，组完整后 prefix 前进
        arts = [("测试文章标题第%d篇正文" % i, m, 1) for i, m in enumerate((10, 9, 8))]
        seed = list(make_data(arts).values())
        st = FakeStore(prefix=8, floor=6, seed=seed, prefix_ts=BASE_TS + 8, floor_ts=BASE_TS + 6)
        r = run_once(st, arts)
        self.assertEqual(r["new"], 0)
        self.assertEqual(r["completed"], 1)
        self.assertGreaterEqual(r["opened"], 1)
        self.assertEqual(st.prefix, 10)


class PosTriedTests(unittest.TestCase):
    def test_pos_tried_dedups_same_screen_position_only(self):
        tried = [(b"sig", 100)]
        self.assertTrue(engine._pos_tried(tried, b"sig", 120, tol=80))
        self.assertFalse(engine._pos_tried(tried, b"sig", 220, tol=80))
        self.assertFalse(engine._pos_tried(tried, b"other", 100, tol=80))


if __name__ == "__main__":
    unittest.main()
