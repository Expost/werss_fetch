"""Publish one RSS file to GitHub without cloning the repository.

Uses the GitHub Contents API:
  GET  /repos/{owner}/{repo}/contents/{path}?ref={branch}
  PUT  /repos/{owner}/{repo}/contents/{path}

The local RSS bytes are compared with the remote blob SHA, so an unchanged
feed does not create a commit. Works for feed files larger than 1 MB.
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

USER_AGENT = "werss/1.0"
API = "https://api.github.com"


def _load_config() -> dict:
    path = Path(os.environ.get("WERSS_HOME", "/data/data/com.termux/files/home/werss_app")) / "config.json"
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {}


def repo_slug(value: str) -> str:
    """Accept owner/repo, https://github.com/owner/repo or git@github.com:owner/repo.git."""
    s = (value or "").strip()
    if s.startswith("git@github.com:"):
        s = s[len("git@github.com:"):]
    elif "github.com/" in s:
        s = s.split("github.com/", 1)[1]
    s = s.rstrip("/")
    if s.endswith(".git"):
        s = s[:-4]
    parts = [p for p in s.split("/") if p]
    if len(parts) != 2:
        raise ValueError("git_repo 应为 owner/repo 或 GitHub 仓库 URL")
    return "/".join(parts)


def blob_sha(data: bytes) -> str:
    return hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()


def _api_request(method: str, url: str, token: str, payload: dict | None = None) -> tuple[int, dict]:
    body = None if payload is None else json.dumps(payload, ensure_ascii=False).encode()
    req = urllib.request.Request(
        url, data=body, method=method,
        headers={
            "Authorization": f"Bearer {token}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": USER_AGENT,
            "Content-Type": "application/json",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            raw = r.read()
            return r.status, (json.loads(raw) if raw else {})
    except urllib.error.HTTPError as e:
        raw = e.read()
        try:
            obj = json.loads(raw)
        except Exception:
            obj = {"message": raw[:300].decode("utf-8", "replace")}
        return e.code, obj


def _content_url(api: str, repo: str, path: str) -> str:
    quoted = "/".join(urllib.parse.quote(p, safe="") for p in path.split("/"))
    return f"{api}/repos/{repo}/contents/{quoted}"


def publish(account_name: str, feed_path: Path, log, slug: str | None = None,
            config: dict | None = None) -> None:
    """Upload feed_path to the configured GitHub repository.

    config keys:
      git_repo: owner/repo or repository URL (required)
      git_token: PAT with Contents: Read and write (or publish_token fallback)
      git_branch: default main
      git_path: default "{name}.xml"; supports {name} and {slug}
      git_api_base: override for tests
    """
    cfg = config if config is not None else _load_config()
    repo_raw = (cfg.get("git_repo") or "").strip()
    token = (cfg.get("git_token") or cfg.get("publish_token") or "").strip()
    if not repo_raw or not token:
        log("GitHub 发布跳过：未配置 git_repo / git_token")
        return
    try:
        repo = repo_slug(repo_raw)
    except ValueError as e:
        log(f"GitHub 发布配置错误：{e}")
        return

    slug = slug or feed_path.parent.name
    template = (cfg.get("git_path") or "{name}.xml").strip().lstrip("/")
    try:
        path = template.format(name=account_name, slug=slug)
    except (KeyError, ValueError) as e:
        log(f"GitHub 发布路径模板错误：{e}")
        return
    if not path or ".." in Path(path).parts:
        log(f"GitHub 发布路径不合法：{path!r}")
        return

    branch = (cfg.get("git_branch") or "main").strip()
    api = (cfg.get("git_api_base") or API).rstrip("/")
    try:
        data = feed_path.read_bytes()
    except OSError as e:
        log(f"GitHub 发布失败：读不到 feed：{e}")
        return

    url = _content_url(api, repo, path)
    quoted_branch = urllib.parse.quote(branch, safe="")
    status, meta = _api_request("GET", f"{url}?ref={quoted_branch}", token)
    remote_sha = None
    if status == 200:
        remote_sha = meta.get("sha")
        if remote_sha == blob_sha(data):
            log(f"GitHub 无变化：{account_name} -> {repo}/{path}")
            return
    elif status != 404:
        msg = (meta.get("message") or "")[:160]
        log(f"GitHub 发布失败：查询远端 HTTP {status} {msg}")
        return

    payload = {
        "message": f"update rss: {account_name}",
        "content": base64.b64encode(data).decode("ascii"),
        "branch": branch,
    }
    if remote_sha:
        payload["sha"] = remote_sha
    status, res = _api_request("PUT", url, token, payload)
    if status in (200, 201):
        commit = ((res.get("commit") or {}).get("sha") or "")[:12]
        log(f"GitHub 发布成功：{account_name} -> {repo}/{path} ({commit})")
    else:
        msg = (res.get("message") or "")[:160]
        log(f"GitHub 发布失败：HTTP {status} {msg}")
