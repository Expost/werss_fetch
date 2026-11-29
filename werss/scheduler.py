"""调度：每个公众号一个计划时间，带每日抖动 + 随机跳过。

用法（由 systemd timer 每 10 分钟调一次）：
    python -m werss.scheduler tick
    python -m werss.scheduler status
    python -m werss.scheduler reset 果壳

为什么不用常驻进程：tick 模式是无状态的，重启/崩溃都不用管，定时器自己会再来。
并发用文件锁挡住，避免上一次还在跑手机就被第二次 tick 抢走。
"""
from __future__ import annotations

import argparse
import fcntl
import hashlib
import random
import re
import subprocess
import sys
import time
from datetime import date, datetime, time as dtime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from .config import ROOT, Account, Config
from .store import Store

TZ = ZoneInfo("Asia/Shanghai")
LOCK = ROOT / "werss.lock"
LOG = ROOT / "runs.log"


def _rng(*parts: str) -> random.Random:
    """同一天同一账号的抖动量必须稳定，否则每次 tick 都算出不同的时间。"""
    seed = hashlib.md5("|".join(parts).encode()).hexdigest()
    return random.Random(int(seed[:12], 16))


def _parse_schedule(s: str) -> dtime:
    hh, mm = s.strip().split(":")
    return dtime(int(hh), int(mm))


def plan_for(acc: Account, day: date, cfg: Config) -> tuple[datetime, bool]:
    """返回 (执行时间, 当天是否跳过)。"""
    rng = _rng(acc.slug, day.isoformat())
    skip = rng.random() < cfg.skip_day_prob
    base = datetime.combine(day, _parse_schedule(acc.schedule), tzinfo=TZ)
    jitter = rng.uniform(-cfg.jitter_min, cfg.jitter_min)
    return base + timedelta(minutes=jitter), skip


def next_plan(acc: Account, after: datetime, cfg: Config) -> datetime:
    """after 之后最近的一个非跳过日。"""
    day = (after + timedelta(days=1)).date() if after else datetime.now(TZ).date()
    for _ in range(14):
        when, skip = plan_for(acc, day, cfg)
        if not skip:
            return when
        day += timedelta(days=1)
    return datetime.now(TZ) + timedelta(days=1)


def log(msg: str) -> None:
    line = f"[{datetime.now(TZ):%Y-%m-%d %H:%M:%S}] {msg}"
    print(line, flush=True)
    with LOG.open("a", encoding="utf-8") as f:
        f.write(line + "\n")


def run_account(cfg: Config, acc: Account, config_path: str) -> tuple[bool, str]:
    cmd = [sys.executable, "-m", "werss.run", "-c", config_path,
           "account", acc.name, "--slug", acc.slug,
           "--open", "--max", str(cfg.max_per_run), "--screens", "3"]
    log(f"启动 {acc.name}: {' '.join(cmd[3:])}")
    p = subprocess.run(cmd, cwd=str(ROOT), capture_output=True, text=True, timeout=3600)
    out = (p.stdout or "") + (p.stderr or "")
    for line in out.strip().splitlines():
        log("  | " + line)
    m = re.search(r"RESULT new=(\d+) hit_limit=(\d+)", out)
    hit_limit = bool(int(m.group(2))) if m else False
    return p.returncode == 0, hit_limit


def cmd_tick(args, cfg: Config, config_path: str) -> int:
    lock_f = LOCK.open("w")
    try:
        fcntl.flock(lock_f, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        print("已有任务在跑，跳过本次 tick")
        return 0

    store = Store(cfg.db_path)
    now = datetime.now(TZ)
    due: list[Account] = []

    for acc in cfg.accounts:
        store.ensure_account(acc.slug, acc.name)
        nd = store.next_due(acc.slug)
        if not nd:
            when, skip = plan_for(acc, now.date(), cfg)
            # 错过太久就不补了，免得半夜集中刷一轮；顺延到明天
            stale = when < now - timedelta(hours=cfg.max_delay_hours)
            if skip or stale:
                when = next_plan(acc, now, cfg)
            store.set_next_due(acc.slug, when.isoformat())
            nd = when.isoformat()
        when = datetime.fromisoformat(nd)
        if when <= now:
            due.append(acc)
        else:
            print(f"{acc.name:<12} 下次 {when:%m-%d %H:%M}")

    if not due:
        return 0

    random.shuffle(due)
    log(f"本次到期 {len(due)} 个：{[a.name for a in due]}")
    if args.dry_run:
        return 0

    for i, acc in enumerate(due):
        ok, hit_limit = run_account(cfg, acc, config_path)
        if not ok:
            store.set_last_result(acc.slug, "failed")
            store.set_next_due(acc.slug, (datetime.now(TZ) + timedelta(minutes=cfg.retry_minutes)).isoformat())
            log(f"{acc.name} 失败，{cfg.retry_minutes} 分钟后重试")
        elif hit_limit:
            # 还有没抓完的（一次推送多篇/积压），过一会儿再来一轮
            gap = random.randint(*cfg.catchup_minutes)
            store.set_last_result(acc.slug, "hit_limit")
            store.set_next_due(acc.slug, (datetime.now(TZ) + timedelta(minutes=gap)).isoformat())
            log(f"{acc.name} 触达上限，{gap} 分钟后补跑")
        else:
            nxt = next_plan(acc, datetime.now(TZ), cfg)
            store.set_last_result(acc.slug, "ok")
            store.set_next_due(acc.slug, nxt.isoformat())
            log(f"{acc.name} 完成，下次 {nxt:%m-%d %H:%M}")
        if i < len(due) - 1:
            gap = random.uniform(cfg.gap_min, cfg.gap_max)
            log(f"休息 {gap:.0f}s")
            time.sleep(gap)
    return 0


def cmd_status(args, cfg: Config, config_path: str) -> int:
    store = Store(cfg.db_path)
    now = datetime.now(TZ)
    print(f"当前 {now:%Y-%m-%d %H:%M} ({TZ})")
    for acc in cfg.accounts:
        store.ensure_account(acc.slug, acc.name)
        nd = store.next_due(acc.slug)
        wm = store.watermark(acc.slug)
        when = datetime.fromisoformat(nd) if nd else None
        flag = ""
        if when:
            delta = (when - now).total_seconds() / 60
            flag = f"{delta:+.0f}min" if abs(delta) < 1440 else f"{delta/60:+.1f}h"
        print(f"  {acc.name:<12} 计划 {acc.schedule}  下次 {when:%m-%d %H:%M}" if when
              else f"  {acc.name:<12} 计划 {acc.schedule}  下次 未排", end="")
        print(f"  {flag:<8} 水位 {wm[0]}.{wm[1]}  已存 {store.count(acc.slug)} 篇")
    return 0


def cmd_reset(args, cfg: Config, config_path: str) -> int:
    store = Store(cfg.db_path)
    for acc in cfg.accounts:
        if args.name and acc.name != args.name:
            continue
        store.set_next_due(acc.slug, datetime.now(TZ).isoformat())
        print(f"{acc.name} 已置为立即到期")
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(prog="werss.schedule")
    ap.add_argument("-c", "--config", default="config.yaml")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("tick")
    p.add_argument("--dry-run", action="store_true")
    p.set_defaults(func=cmd_tick)
    sub.add_parser("status").set_defaults(func=cmd_status)
    p = sub.add_parser("reset")
    p.add_argument("name", nargs="?", default="")
    p.set_defaults(func=cmd_reset)

    args = ap.parse_args(argv)
    cfg_path = args.config
    cfg = Config.load(cfg_path)
    return args.func(args, cfg, cfg_path) or 0


if __name__ == "__main__":
    raise SystemExit(main())
