import sys
import unittest
from pathlib import Path
from datetime import datetime

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backup" / "phone"))
sys.path.insert(0, str(ROOT / "backup" / "server"))
try:
    from mobile import web
except Exception as e:  # pragma: no cover
    raise unittest.SkipTest(f"mobile.web import unavailable: {e}")


class SchedulerTests(unittest.TestCase):
    def test_completed_run_schedules_next_future_plan(self):
        called = []
        old_future, old_day = web._schedule_next_future, web._schedule_next_day
        try:
            web._schedule_next_future = lambda slug, cfg: called.append(("future", slug))
            web._schedule_next_day = lambda slug, cfg: called.append(("day", slug))
            web._plan_next("chaping", {}, {"completed": 1, "hit_limit": 0})
        finally:
            web._schedule_next_future, web._schedule_next_day = old_future, old_day
        self.assertEqual(called, [("future", "chaping")])

    def test_hit_limit_keeps_retry_path(self):
        called = []

        class Store:
            def __init__(self, path):
                pass
            def set_next_due(self, slug, when):
                called.append((slug, when))

        old_future, old_day, old_store = web._schedule_next_future, web._schedule_next_day, web.store.Store
        try:
            web._schedule_next_future = lambda *a: called.append("future")
            web._schedule_next_day = lambda *a: called.append("day")
            web.store.Store = Store
            web._plan_next("chaping", {}, {"completed": 0, "hit_limit": 1})
        finally:
            web._schedule_next_future, web._schedule_next_day, web.store.Store = old_future, old_day, old_store
        self.assertEqual(len(called), 1)
        self.assertEqual(called[0][0], "chaping")

    def test_early_completed_run_keeps_today_schedule(self):
        class FakeDT(datetime):
            @classmethod
            def now(cls, tz=None):
                return cls(2026, 12, 1, 0, 30, tzinfo=tz)

        due = {}
        class Store:
            def __init__(self, path):
                pass
            def set_next_due(self, slug, when):
                due["when"] = when

        cfg = {"accounts": [{"name": "差评", "slug": "chaping", "schedule": "13:10"}],
               "jitter_min": 0, "skip_day_prob": 0}
        old_dt, old_store = web.datetime, web.store.Store
        try:
            web.datetime = FakeDT
            web.store.Store = Store
            web._schedule_next_future("chaping", cfg)
        finally:
            web.datetime, web.store.Store = old_dt, old_store
        self.assertTrue(due["when"].startswith("2026-12-01T13:10"))

    def test_multiple_times_pick_next_slot(self):
        class FakeDT(datetime):
            @classmethod
            def now(cls, tz=None):
                return cls(2026, 12, 1, 10, 0, tzinfo=tz)

        due = {}
        class Store:
            def __init__(self, path):
                pass
            def set_next_due(self, slug, when):
                due["when"] = when

        cfg = {"accounts": [{"name": "果壳", "slug": "guoke",
                             "schedules": ["09:00", "13:10"]}],
               "jitter_min": 0, "skip_day_prob": 0}
        old_dt, old_store = web.datetime, web.store.Store
        try:
            web.datetime = FakeDT
            web.store.Store = Store
            web._schedule_next_future("guoke", cfg)
        finally:
            web.datetime, web.store.Store = old_dt, old_store
        self.assertTrue(due["when"].startswith("2026-12-01T13:10"))

    def test_schedule_times_parses_comma_string(self):
        self.assertEqual(web._schedule_times({"schedule": "09:30, 15:20"}),
                         ["09:30", "15:20"])

    def test_no_skip_even_with_legacy_probability(self):
        cfg = {"accounts": [{"name": "果壳", "slug": "guoke", "schedule": "09:30"}],
               "jitter_min": 0, "skip_day_prob": 1.0}
        from datetime import date
        slots = web._plan_slots(cfg["accounts"][0], date(2026, 12, 1), cfg)
        self.assertEqual(len(slots), 1)
        self.assertFalse(slots[0][1])


if __name__ == "__main__":
    unittest.main()
