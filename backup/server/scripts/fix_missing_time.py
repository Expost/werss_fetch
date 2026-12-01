"""清理历史遗留：删除缺少发布时间的文章，让它下一轮被重新抓取。

背景：早期版本在文章页还没渲染完时就取数，导致个别文章只存到了标题和链接、
没有 publish_ts（RSS 里也就没有 pubDate）。修好取数逻辑后，这些旧行不会自动
更新（入库是 INSERT OR IGNORE），需要删掉重抓。

只会删「(mid, idx) 比该号水位线更新」的行 —— 这些下一轮必然会重新扫到；
比水位线更旧的行删了也抓不回来，只报告不动。

用法（手机上以 root 跑）：
    python /data/local/tmp/fix_missing_time.py          # 只报告
    python /data/local/tmp/fix_missing_time.py --delete # 真的删
"""
import sqlite3
import sys

DB = "/data/data/com.termux/files/home/werss_app/werss.db"


def main() -> None:
    do_delete = "--delete" in sys.argv
    conn = sqlite3.connect(DB)
    conn.row_factory = sqlite3.Row

    wm = {r["slug"]: (int(r["max_mid"] or 0), int(r["max_idx"] or 0))
          for r in conn.execute("SELECT slug, max_mid, max_idx FROM accounts")}

    rows = conn.execute(
        "SELECT guid, slug, mid, idx, COALESCE(publish_text, '') AS pt,"
        "       substr(title, 1, 34) AS title"
        " FROM articles WHERE publish_ts IS NULL OR publish_ts = 0"
        " ORDER BY slug, mid DESC, idx DESC").fetchall()

    if not rows:
        print("没有缺少发布时间的文章")
        return

    print(f"缺少发布时间：{len(rows)} 篇")
    deletable, keep = [], []
    for r in rows:
        key = (int(r["mid"] or 0), int(r["idx"] or 0))
        base = wm.get(r["slug"], (0, 0))
        flag = "可重抓" if key > base else "低于水位线"
        print(f"  [{flag}] {r['slug']} mid={key[0]}.{key[1]}  {r['title']}")
        (deletable if key > base else keep).append(r["guid"])

    print(f"\n可删除重抓 {len(deletable)} 篇，低于水位线（删了也抓不回）{len(keep)} 篇")
    if do_delete and deletable:
        conn.executemany("DELETE FROM articles WHERE guid = ?", [(g,) for g in deletable])
        conn.commit()
        print(f"已删除 {len(deletable)} 篇，下一轮抓取会自动补回")
    elif deletable:
        print("加 --delete 才会真的删除")


if __name__ == "__main__":
    main()
