import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backup" / "phone"))
sys.path.insert(0, str(ROOT / "backup" / "server"))

from mobile import engine


class Card:
    def __init__(self, title):
        self.title = title
        self.x = 400
        self.y = 500


class OcrNoiseTests(unittest.TestCase):
    def test_records_short_fragment_and_different(self):
        home = Path(tempfile.mkdtemp())
        with patch.dict(os.environ, {"WERSS_HOME": str(home)}):
            engine._record_title_mismatch("dingxiang", Card("换掉電"), {
                "title": "换掉電热毯后，我后悔了", "account": "丁香医生", "mid": 1, "idx": 2})
            engine._record_title_mismatch("dingxiang", Card("完全不同"), {
                "title": "正常文章标题", "account": "丁香医生", "mid": 1, "idx": 3})
            engine._record_title_mismatch("dingxiang", Card("正常文章标题"), {
                "title": "正常文章标题", "account": "丁香医生", "mid": 1, "idx": 4})
        rows = [json.loads(x) for x in (home / "ocr_noise.jsonl").read_text(encoding="utf-8").splitlines()]
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0]["kind"], "short_fragment")
        self.assertEqual(rows[1]["kind"], "different")
        self.assertEqual(rows[0]["slug"], "dingxiang")

    def test_ignores_long_contained_title(self):
        home = Path(tempfile.mkdtemp())
        with patch.dict(os.environ, {"WERSS_HOME": str(home)}):
            engine._record_title_mismatch("x", Card("这是一个正常的长标题"), {
                "title": "这是一个正常的长标题，后面还有内容", "account": "x", "mid": 1, "idx": 1})
        self.assertFalse((home / "ocr_noise.jsonl").exists())


if __name__ == "__main__":
    unittest.main()
