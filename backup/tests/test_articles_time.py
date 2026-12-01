import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backup" / "phone"))
sys.path.insert(0, str(ROOT / "backup" / "server"))
from mobile.web import fmt_fetched


class FetchedTimeTests(unittest.TestCase):
    def test_utc_to_east_eight(self):
        self.assertEqual(fmt_fetched("2026-12-01T00:00:00+00:00"), "2026-12-01 08:00")

    def test_naive_and_bad(self):
        self.assertEqual(fmt_fetched("2026-12-01T01:02:03"), "2026-12-01 09:02")
        self.assertEqual(fmt_fetched("garbage"), "garbage")
        self.assertEqual(fmt_fetched(None), "")


if __name__ == "__main__":
    unittest.main()
