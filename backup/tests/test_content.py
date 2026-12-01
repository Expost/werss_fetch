import sqlite3
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backup" / "phone"))
sys.path.insert(0, str(ROOT / "backup" / "server"))

from werss import rss
from werss.store import Store
from werss.textutil import clean_title


LONG_TITLE = ("如果你平时跟 AI 聊得比较多，可以试试给它这么一个提示词：\\n\\n"
              "请基于你对我的了解，分享一个你认为我可能会喜欢的爱好给我。\\n\\n"
              "AI 给我的建议是：给自己设定若干个主题，每次挑出一个。")
CONTENT = "<section><p>如果你平时跟 AI 聊得比较多，可以试试给它这么一个提示词：</p><p>正文第二段</p></section>"


class TitleTests(unittest.TestCase):
    def test_normal_title_is_unchanged(self):
        self.assertEqual(clean_title("神经科学教给我的9个好用小技巧", "正文", "L先生说"), "神经科学教给我的9个好用小技巧")

    def test_image_text_title_uses_first_sentence(self):
        t = clean_title(LONG_TITLE, "如果你平时跟 AI 聊得比较多，可以试试给它这么一个提示词：\n\n正文",
                        "L先生说", 1794490200)
        self.assertTrue(t.startswith("[图文] "))
        self.assertIn("如果你平时跟 AI 聊得比较多", t)
        self.assertNotIn("\\n", t)
        self.assertLessEqual(len(t), 70)

    def test_empty_title_falls_back_to_account_date(self):
        t = clean_title("", "", "L先生说", 1794490200)
        self.assertEqual(t, "[图文] L先生说 11-12 图文消息")


class StoreContentTests(unittest.TestCase):
    def test_migration_adds_content_column_and_enrich(self):
        path = Path(tempfile.mktemp(suffix=".db"))
        c = sqlite3.connect(path)
        c.execute("""CREATE TABLE articles (
            guid TEXT PRIMARY KEY, slug TEXT NOT NULL, title TEXT NOT NULL, url TEXT NOT NULL,
            publish_ts INTEGER, publish_text TEXT, author TEXT, mid INTEGER, idx INTEGER,
            biz TEXT, created_at TEXT NOT NULL)""")
        c.commit()
        c.close()
        st = Store(path)
        with st._conn() as conn:
            cols = {r["name"] for r in conn.execute("PRAGMA table_info(articles)")}
        self.assertIn("content_html", cols)

        art = dict(guid="s:biz:1:1", slug="s", title=LONG_TITLE, url="https://mp.weixin.qq.com/s?x",
                   publish_ts=1794490200, publish_text="", author="", mid=1, idx=1, biz="biz",
                   content_html=CONTENT, account="L先生说")
        self.assertTrue(st.save(art))
        row = st.articles("s", 1)[0]
        self.assertEqual(row["content_html"], CONTENT)
        self.assertEqual(row["title"], clean_title(LONG_TITLE, "", "", 1794490200))

        art2 = dict(art, title="[图文] 新标题", content_html="")
        self.assertTrue(st.enrich(art2))
        row = st.articles("s", 1)[0]
        self.assertEqual(row["title"], "[图文] 新标题")
        self.assertEqual(row["content_html"], CONTENT)  # 不覆盖已有正文
        self.assertFalse(st.enrich(art2))
        path.unlink(missing_ok=True)


class RssContentTests(unittest.TestCase):
    def _item(self, **kw):
        base = dict(guid="s:biz:1:1", url="https://mp.weixin.qq.com/s?x", title="正常标题",
                    publish_ts=1794490200, publish_text="2026年11月12日", author="",
                    content_html=CONTENT)
        base.update(kw)
        return base

    def test_rss_has_content_encoded(self):
        xml = rss.render("L先生说", [self._item()], max_items=5)
        self.assertIn('xmlns:content="http://purl.org/rss/1.0/modules/content/"', xml)
        self.assertIn("<content:encoded><![CDATA[" + CONTENT + "]]></content:encoded>", xml)
        root = ET.fromstring(xml)
        self.assertEqual(root.tag, "rss")

    def test_old_long_title_moves_to_content_and_gets_short_title(self):
        xml = rss.render("L先生说", [self._item(title=LONG_TITLE, content_html="")], max_items=5)
        root = ET.fromstring(xml)
        item = root.find("./channel/item")
        title = item.find("title").text
        self.assertTrue(title.startswith("[图文] "))
        encoded = item.find("{http://purl.org/rss/1.0/modules/content/}encoded")
        self.assertIsNotNone(encoded)
        self.assertIn("如果你平时跟 AI 聊得比较多", encoded.text)

    def test_content_can_be_disabled(self):
        xml = rss.render("L先生说", [self._item()], max_items=5, include_content=False)
        self.assertNotIn("content:encoded", xml)
        root = ET.fromstring(xml)
        item = root.find("./channel/item")
        self.assertIsNone(item.find("{http://purl.org/rss/1.0/modules/content/}encoded"))

    def test_cdata_end_marker_is_safe(self):
        xml = rss.render("测试", [self._item(content_html="<p>a]]>b</p>")], max_items=5)
        root = ET.fromstring(xml)
        item = root.find("./channel/item")
        encoded = item.find("{http://purl.org/rss/1.0/modules/content/}encoded")
        self.assertEqual(encoded.text, "<p>a]]>b</p>")


if __name__ == "__main__":
    unittest.main()
