"""把手机本地的 feed XML 发布到 GitHub。

只使用 GitHub Contents API，不 clone 仓库。
发布失败不影响抓取结果，只写日志；下一轮重试。
"""
from __future__ import annotations

import json
import os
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
    if not (cfg.get("git_repo") or "").strip():
        log("发布跳过：未配置 git_repo")
        return
    from .publish_git import publish as publish_git
    publish_git(account_name, feed_path, log, slug=slug, config=cfg)
