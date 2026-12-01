import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backup" / "phone"))
sys.path.insert(0, str(ROOT / "backup" / "server"))

import mobile.web as web


class AlertTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.old_alert = web.ALERT
        self.old_cue = web._alert_cue
        self.old_log = web.log
        web.ALERT = Path(self.tmp.name) / "alert.json"
        web._alert_cue = lambda: None
        web.log = lambda m: None
        self.acc = {"slug": "s", "name": "测试"}

    def tearDown(self):
        web.ALERT = self.old_alert
        web._alert_cue = self.old_cue
        web.log = self.old_log
        self.tmp.cleanup()

    def test_failure_sets_alert_and_success_clears_it(self):
        web._track_channel(self.acc, {"page_fails": 3, "pages_ok": 0})
        a = web._load_alert()
        self.assertIsNotNone(a)
        self.assertTrue(a["active"])
        self.assertIn("调试通道", a["message"])
        self.assertEqual(a["slug"], "测试")

        web._track_channel(self.acc, {"page_fails": 0, "pages_ok": 1})
        self.assertIsNone(web._load_alert())

    def test_untouched_channel_neither_alerts_nor_clears(self):
        web._track_channel(self.acc, {"page_fails": 0, "pages_ok": 0})
        self.assertIsNone(web._load_alert())

        web._track_channel(self.acc, {"page_fails": 2, "pages_ok": 0})
        self.assertIsNotNone(web._load_alert())

        # 下一轮全靠标题跳过、没碰过页面：健康状态未知，不能清除提醒
        web._track_channel(self.acc, {"page_fails": 0, "pages_ok": 0})
        self.assertIsNotNone(web._load_alert())

    def test_alert_keeps_first_seen_time(self):
        web._track_channel(self.acc, {"page_fails": 2, "pages_ok": 0})
        a1 = web._load_alert()
        web._track_channel(self.acc, {"page_fails": 6, "pages_ok": 0})
        a2 = web._load_alert()
        self.assertEqual(a1["since"], a2["since"])
        self.assertIn("6 篇", a2["message"])


if __name__ == "__main__":
    unittest.main()
