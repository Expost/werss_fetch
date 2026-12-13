import sys
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backup" / "phone"))
sys.path.insert(0, str(ROOT / "backup" / "server"))

from mobile import web


class LogRetentionTests(unittest.TestCase):
    def test_keeps_30_days_and_removes_older(self):
        now = datetime(2026, 12, 14, 12, 0, tzinfo=web.TZ)
        with tempfile.TemporaryDirectory() as d:
            logs = Path(d)
            old_logs = web.LOGS
            web.LOGS = logs
            try:
                for days_ago in (0, 1, 28, 29, 30, 31):
                    day = now.date() - timedelta(days=days_ago)
                    (logs / f"{day:%Y-%m-%d}.log").write_text("x\n", encoding="utf-8")
                (logs / "web.log").write_text("raw\n", encoding="utf-8")
                removed = web.cleanup_old_logs(now=now)
            finally:
                web.LOGS = old_logs
            names = {p.name for p in logs.iterdir()}
            self.assertEqual(sorted(removed), [
                "2026-11-13.log", "2026-11-14.log",
            ])
            self.assertIn("2026-11-15.log", names)
            self.assertIn("2026-12-14.log", names)
            self.assertIn("web.log", names)

    def test_cleanup_runs_on_daily_log_write(self):
        now = datetime(2026, 12, 14, 12, 0, tzinfo=web.TZ)
        with tempfile.TemporaryDirectory() as d:
            logs = Path(d)
            stale = logs / "2026-01-01.log"
            stale.write_text("x\n", encoding="utf-8")
            old_logs, old_day = web.LOGS, web._last_cleanup_day
            web.LOGS, web._last_cleanup_day = logs, None
            try:
                web.log("test")
            finally:
                web.LOGS, web._last_cleanup_day = old_logs, old_day
            self.assertFalse(stale.exists())
            self.assertTrue((logs / f"{now:%Y-%m-%d}.log").exists())


if __name__ == "__main__":
    unittest.main()
