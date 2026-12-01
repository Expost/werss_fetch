"""把手机本地的 feed XML 发布到 Cloudflare Worker 源站。

只保留 HTTP 上传：不再有 git 仓库、pull/commit/push。
发布失败不影响抓取结果，只写日志；下一轮重试。
"""
from __future__ import annotations

import json
import os
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path


def _load_config() -> dict:
    path = Path(os.environ.get("WERSS_HOME", "/data/data/com.termux/files/home/werss_app")) / "config.json"
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {}


def publish(account_name: str, feed_path: Path, log, slug: str | None = None,
            config: dict | None = None) -> None:
    cfg = config if config is not None else _load_config()
    if not cfg.get("publish_enabled", False):
        log("发布跳过：publish_enabled=false")
        return
    base = (cfg.get("publish_url") or "").rstrip("/")
    token = cfg.get("publish_token") or ""
    if not base or not token:
        log("发布跳过：未配置 publish_url / publish_token")
        return

    slug = slug or feed_path.parent.name
    url = f"{base}/{urllib.parse.quote(slug)}?name={urllib.parse.quote(account_name)}"
    try:
        data = feed_path.read_bytes()
        req = urllib.request.Request(
            url, data=data, method="POST",
            headers={
                "Authorization": f"Bearer {token}",
                "Content-Type": "application/rss+xml; charset=utf-8",
                "User-Agent": "werss/1.0",
            },
        )
        with urllib.request.urlopen(req, timeout=30) as r:
            body = r.read(300).decode("utf-8", "replace")
            log(f"发布成功：{account_name} ({r.status}) {body[:120]}")
    except urllib.error.HTTPError as e:
        body = e.read(300).decode("utf-8", "replace")
        log(f"发布失败：HTTP {e.code} {body[:160]}")
    except Exception as e:
        log(f"发布异常：{e}")
