"""SQLite 存储。库是唯一的真源，rss.xml 每次由库重建。"""
from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

from .textutil import clean_title

SCHEMA = """
CREATE TABLE IF NOT EXISTS accounts (
    slug       TEXT PRIMARY KEY,
    name       TEXT NOT NULL,
    max_mid    INTEGER NOT NULL DEFAULT 0,
    max_idx    INTEGER NOT NULL DEFAULT 0,
    last_run   TEXT,
    next_due   TEXT,
    last_result TEXT,
    prefix_mid INTEGER NOT NULL DEFAULT 0,
    init_floor_mid INTEGER NOT NULL DEFAULT 0,
    prefix_ts INTEGER NOT NULL DEFAULT 0,
    init_floor_ts INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS articles (
    guid        TEXT PRIMARY KEY,
    slug        TEXT NOT NULL,
    title       TEXT NOT NULL,
    url         TEXT NOT NULL,
    publish_ts  INTEGER,
    publish_text TEXT,
    author      TEXT,
    mid         INTEGER,
    idx         INTEGER,
    biz         TEXT,
    content_html TEXT,
    created_at  TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_articles_slug_ts ON articles(slug, publish_ts DESC);
"""


class Store:
    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._conn() as c:
            c.executescript(SCHEMA)
            cols = {r["name"] for r in c.execute("PRAGMA table_info(accounts)")}
            for col, ddl in (
                ("max_idx", "INTEGER NOT NULL DEFAULT 0"),
                ("next_due", "TEXT"),
                ("last_result", "TEXT"),
                ("prefix_mid", "INTEGER NOT NULL DEFAULT 0"),
                ("init_floor_mid", "INTEGER NOT NULL DEFAULT 0"),
                ("prefix_ts", "INTEGER NOT NULL DEFAULT 0"),
                ("init_floor_ts", "INTEGER NOT NULL DEFAULT 0"),
            ):
                if col not in cols:
                    c.execute(f"ALTER TABLE accounts ADD COLUMN {col} {ddl}")
            acols = {r["name"] for r in c.execute("PRAGMA table_info(articles)")}
            if "content_html" not in acols:
                c.execute("ALTER TABLE articles ADD COLUMN content_html TEXT")
            # 旧库只有 mid 边界。mid 不是发布时间顺序，迁移时按库内发布时间
            # 还原边界；后面新的运行只使用 *_ts 判定新旧。
            c.execute(
                """UPDATE accounts SET prefix_ts = COALESCE(
                       (SELECT MAX(a.publish_ts) FROM articles a
                        WHERE a.slug = accounts.slug), 0)
                   WHERE prefix_ts = 0 AND prefix_mid > 0"""
            )
            c.execute(
                """UPDATE accounts SET init_floor_ts = COALESCE(
                       (SELECT MAX(a.publish_ts) FROM articles a
                        WHERE a.slug = accounts.slug
                          AND a.mid = accounts.init_floor_mid), 0)
                   WHERE init_floor_ts = 0 AND init_floor_mid > 0"""
            )

    @contextmanager
    def _conn(self):
        c = sqlite3.connect(self.path)
        c.row_factory = sqlite3.Row
        try:
            yield c
            c.commit()
        finally:
            c.close()

    # ---------- 账号 ----------
    def ensure_account(self, slug: str, name: str) -> None:
        with self._conn() as c:
            c.execute("INSERT OR IGNORE INTO accounts(slug, name) VALUES (?,?)", (slug, name))

    def watermark(self, slug: str) -> tuple[int, int]:
        """水位线是 (mid, idx)：一次群发可能有多篇图文，mid 相同 idx 不同。"""
        with self._conn() as c:
            row = c.execute("SELECT max_mid, max_idx FROM accounts WHERE slug=?", (slug,)).fetchone()
            return (int(row["max_mid"]), int(row["max_idx"])) if row else (0, 0)

    def set_watermark(self, slug: str, mid: int, idx: int) -> None:
        with self._conn() as c:
            c.execute("UPDATE accounts SET max_mid=?, max_idx=?, last_run=? WHERE slug=?",
                      (mid, idx, datetime.now(timezone.utc).isoformat(timespec="seconds"), slug))

    # ---------- 分组状态 ----------
    def group_state(self, slug: str) -> tuple[int, int, int, int]:
        """(prefix_mid, init_floor_mid, prefix_ts, init_floor_ts)。

        mid 只作为组身份；新旧边界使用 publish_ts，因为微信的 mid 不保证
        随发布时间递增（定时/草稿发布的文章会拿到更小的 mid）。
        """
        with self._conn() as c:
            row = c.execute(
                "SELECT prefix_mid, init_floor_mid, prefix_ts, init_floor_ts "
                "FROM accounts WHERE slug=?", (slug,)
            ).fetchone()
            return (
                (int(row["prefix_mid"]), int(row["init_floor_mid"]),
                 int(row["prefix_ts"]), int(row["init_floor_ts"]))
                if row else (0, 0, 0, 0)
            )

    def set_group_state(self, slug: str, prefix_mid: int, init_floor_mid: int,
                        prefix_ts: int = 0, init_floor_ts: int = 0) -> None:
        with self._conn() as c:
            c.execute(
                "UPDATE accounts SET prefix_mid=?, init_floor_mid=?, "
                "prefix_ts=?, init_floor_ts=? WHERE slug=?",
                (int(prefix_mid), int(init_floor_mid), int(prefix_ts),
                 int(init_floor_ts), slug),
            )

    # ---------- 文章 ----------
    def has(self, guid: str) -> bool:
        with self._conn() as c:
            return c.execute("SELECT 1 FROM articles WHERE guid=?", (guid,)).fetchone() is not None

    def meta(self, guid: str) -> dict | None:
        """已入库文章的元数据，用于页面暂时取不到发布时间时回填。"""
        with self._conn() as c:
            row = c.execute(
                "SELECT title, url, publish_ts, publish_text, author, mid, idx, biz "
                "FROM articles WHERE guid=?", (guid,)
            ).fetchone()
        return dict(row) if row else None

    def save(self, art: dict) -> bool:
        """返回 True 表示新插入。"""
        title = clean_title(art.get("title") or "", art.get("content_text") or "",
                            art.get("account") or "", art.get("publish_ts"))
        with self._conn() as c:
            cur = c.execute(
                """INSERT OR IGNORE INTO articles
                   (guid, slug, title, url, publish_ts, publish_text, author, mid, idx, biz,
                    content_html, created_at)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
                (art["guid"], art["slug"], title, art["url"], art.get("publish_ts"),
                 art.get("publish_text"), art.get("author"), art.get("mid"), art.get("idx"),
                 art.get("biz"), art.get("content_html") or "",
                 datetime.now(timezone.utc).isoformat(timespec="seconds")),
            )
            return cur.rowcount > 0

    def enrich(self, art: dict) -> bool:
        """已存在文章补全正文/修正旧标题；返回 True 表示有更新。"""
        guid = art.get("guid")
        if not guid:
            return False
        with self._conn() as c:
            row = c.execute("SELECT title, content_html FROM articles WHERE guid=?",
                            (guid,)).fetchone()
            if not row:
                return False
            new_title = (art.get("title") or "").strip() or (row["title"] or "")
            old_content = row["content_html"] or ""
            content = art.get("content_html") or ""
            # 早期文字消息只存到 share_notice 预览；重新打开后拿到完整正文时覆盖。
            preview_only = old_content.startswith("<div class=\"share_notice") or "share_notice" in old_content[:300]
            set_content = bool(content) and (
                not old_content or (preview_only and len(content) > len(old_content))
            )
            set_title = bool(new_title) and new_title != (row["title"] or "")
            if not (set_content or set_title):
                return False
            cur = c.execute(
                """UPDATE articles
                   SET title=?, content_html=?
                   WHERE guid=?""",
                (new_title, content if set_content else old_content, guid),
            )
            return cur.rowcount > 0

    def refresh_meta(self, art: dict) -> bool:
        """补全已存在文章的元数据（早期版本抓到过没有发布时间的行）。返回 True 表示有更新。"""
        if not art.get("publish_ts"):
            return False
        with self._conn() as c:
            cur = c.execute(
                """UPDATE articles
                   SET publish_ts = ?,
                       publish_text = COALESCE(NULLIF(?, ''), publish_text),
                       title = ?, url = ?
                   WHERE guid = ? AND (publish_ts IS NULL OR publish_ts = 0)""",
                (art.get("publish_ts"), art.get("publish_text") or "",
                 art.get("title") or "", art.get("url") or "", art["guid"]),
            )
            return cur.rowcount > 0

    def articles(self, slug: str, limit: int = 50) -> list[dict]:
        with self._conn() as c:
            rows = c.execute(
                "SELECT * FROM articles WHERE slug=? ORDER BY publish_ts DESC, mid DESC LIMIT ?",
                (slug, limit)).fetchall()
            return [dict(r) for r in rows]

    # ---------- 调度 ----------
    def next_due(self, slug: str) -> str | None:
        with self._conn() as c:
            row = c.execute("SELECT next_due FROM accounts WHERE slug=?", (slug,)).fetchone()
            return row["next_due"] if row else None

    def set_next_due(self, slug: str, when: str) -> None:
        with self._conn() as c:
            c.execute("UPDATE accounts SET next_due=? WHERE slug=?", (when, slug))

    def set_last_result(self, slug: str, text: str) -> None:
        with self._conn() as c:
            c.execute("UPDATE accounts SET last_result=? WHERE slug=?", (text, slug))

    def count(self, slug: str) -> int:
        with self._conn() as c:
            return c.execute("SELECT COUNT(*) n FROM articles WHERE slug=?", (slug,)).fetchone()["n"]
