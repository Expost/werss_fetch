"""把手机本地的 feed XML 发布到 wxrss Git 仓库。

设计原则：
  - 发布失败不影响抓取结果：catch 所有异常，只写日志；
  - 先 pull --rebase，避免覆盖远端其他源的更新；
  - 只比较去掉 lastBuildDate 后的内容，避免每轮没有新文章也产生提交；
  - 提交/推送失败时保留本地提交，下一轮 pull --rebase 后会一起推上去。
"""
from __future__ import annotations

import os
import re
import subprocess
from pathlib import Path

PUBLISH_REPO = Path(os.environ.get("WERSS_PUBLISH_REPO", "/data/data/com.termux/files/home/wxrss"))
LAST_BUILD_RE = re.compile(rb"<lastBuildDate>.*?</lastBuildDate>\s*")


def _git(repo: Path, *args: str, timeout: float = 90) -> subprocess.CompletedProcess:
    env = os.environ.copy()
    env["GIT_TERMINAL_PROMPT"] = "0"
    return subprocess.run(
        ["git", *args], cwd=str(repo), env=env, timeout=timeout,
        capture_output=True, text=True, errors="replace",
    )


def _one_line(s: str) -> str:
    for line in reversed((s or "").strip().splitlines()):
        if line.strip():
            return line.strip()[:200]
    return "未知错误"


def _norm(data: bytes) -> bytes:
    return LAST_BUILD_RE.sub(b"", data)


def publish(account_name: str, feed_path: Path, log) -> None:
    repo = PUBLISH_REPO
    if not (repo / ".git").exists():
        log("发布跳过：没有 wxrss 仓库")
        return
    target = repo / f"{account_name}.xml"
    try:
        p = _git(repo, "pull", "--rebase", "--autostash", timeout=120)
        if p.returncode != 0:
            gd = repo / ".git"
            if (gd / "rebase-merge").exists() or (gd / "rebase-apply").exists():
                _git(repo, "rebase", "--abort")
            log(f"发布跳过：git pull 失败：{_one_line(p.stderr or p.stdout)}")
            return

        try:
            new = feed_path.read_bytes()
        except OSError as e:
            log(f"发布跳过：读不到 {feed_path}: {e}")
            return
        if target.exists() and _norm(target.read_bytes()) == _norm(new):
            log(f"发布：{target.name} 无变化")
            return

        tmp = target.with_name(target.name + ".tmp")
        tmp.write_bytes(new)
        os.replace(tmp, target)

        p = _git(repo, "add", "--", target.name)
        if p.returncode != 0:
            log(f"发布失败：git add：{_one_line(p.stderr or p.stdout)}")
            return
        p = _git(repo, "commit", "-m", f"update rss: {account_name}")
        if p.returncode != 0:
            log(f"发布跳过：git commit 无变化或失败：{_one_line(p.stdout or p.stderr)}")
            return
        p = _git(repo, "push", "origin", "main", timeout=120)
        if p.returncode != 0:
            log(f"发布失败：git push：{_one_line(p.stderr or p.stdout)}")
            return
        log(f"发布成功：{target.name}")
    except subprocess.TimeoutExpired:
        log("发布失败：git 超时")
    except Exception as e:
        log(f"发布异常：{e}")
