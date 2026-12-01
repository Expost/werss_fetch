import sys
import unittest

ROOT = "/home/ghost/werss_fetch"
sys.path.insert(0, ROOT)
try:
    from mobile import web
except Exception as e:  # pragma: no cover - depends on local OCR deps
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


if __name__ == "__main__":
    unittest.main()
