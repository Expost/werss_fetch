import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backup" / "phone"))
sys.path.insert(0, str(ROOT / "backup" / "server"))

from werss.ocr import Item
from werss import profiles


def it(text, left=60, top=0, right=800, bottom=None, h=60):
    if bottom is None:
        bottom = top + h
    return Item(text, 0.9, left, top, right, bottom)


class ProfileParseTests(unittest.TestCase):
    def test_hidden_cards_and_right_side_tags(self):
        items = [
            it("今天", top=100),
            it("我们可能都低估了，现在的音频模型", top=200),
            it("有多离谱。", top=260),
            it("阅读2.2万赞174", top=330),
            it("昨天", top=450),
            it("试完豆包工作的新插件，我发现以前", top=550),
            it("一直在给AI打杂。。", top=610),
            it("阅读10万+赞1094", top=680),
            it("100%纯血印度手机品牌，结果是源", top=800),
            it("自深圳的。。。", top=860),
            it("阅读2.8万赞170", top=930),
            it("理想以后2年才改款，我举双手赞成。", top=1050),
            it("INEWCAR", left=900, right=1030, top=1100),
            it("阅读1.5万赞68", top=1160),
            it("余下3篇", top=1250),
            it("今日最佳：惊心动魄的救援。", left=300, right=850, top=1350),
            it("阅读2.2万赞142", top=1420),
            it("聊一聊：说一个陪过你但已经死了的", top=1550),
            it("聊", left=880, right=980, top=1600),
            it("游戏。", top=1610),
            it("阅读1.4万赞30", top=1680),
            it("品胜客服回应下架全部充电宝，愤怒", top=1800),
            it("的小鸟将重返大陆，AI再破全实域..", top=1860),
            it("阅读1.9万赞97", top=1930),
        ]
        cards = profiles.parse(items, 1080, 2160)
        titles = [c.title for c in cards]
        self.assertIn("今日最佳：惊心动魄的救援。", titles)
        self.assertIn("聊一聊：说一个陪过你但已经死了的游戏。", titles)
        self.assertIn("品胜客服回应下架全部充电宝，愤怒的小鸟将重返大陆，AI再破全实域..", titles)
        self.assertNotIn("INEWCAR", titles)
        self.assertNotIn("AI+", titles)
        self.assertFalse(any(t == "游戏。" for t in titles))

    def test_compact_row_title_on_right(self):
        items = [
            it("今天", top=100),
            it("紧凑行标题", left=600, right=1000, top=200),
            it("阅读100赞1", left=90, top=260, right=500),
        ]
        cards = profiles.parse(items, 1080, 2160)
        self.assertEqual([c.title for c in cards], ["紧凑行标题"])


if __name__ == "__main__":
    unittest.main()
