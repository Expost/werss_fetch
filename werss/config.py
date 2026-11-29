"""配置加载。"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent


@dataclass
class Account:
    name: str
    slug: str
    schedule: str = "09:30"


@dataclass
class Humanize:
    dwell_per_char: float = 0.025
    dwell_min: float = 5.0
    dwell_max: float = 60.0
    scroll_max: int = 4
    settle: tuple[float, float] = (2.0, 5.0)
    read_full_prob: float = 0.5      # 读到文末的概率


@dataclass
class Config:
    host: str = "192.168.2.189"
    port: int = 5555
    output_dir: str = "feed"
    base_url: str = ""
    max_items: int = 50
    max_per_run: int = 15
    stop_after_known: int = 3
    accounts: list[Account] = field(default_factory=list)
    humanize: Humanize = field(default_factory=Humanize)
    db_path: str = "werss.db"
    ocr_backend: str = "rapid"       # rapid | lite
    # 调度
    jitter_min: float = 12.0          # 计划时间前后随机偏移（分钟）
    skip_day_prob: float = 0.14       # 每天有 14% 概率不跑（约每周一天）
    retry_minutes: float = 30.0       # 失败后多久重试
    max_delay_hours: float = 6.0      # 错过计划超过这个时长就顺延到明天
    catchup_minutes: tuple[int, int] = (20, 50)   # 触发上限后多久补跑
    gap_min: float = 25.0             # 两个号之间最少间隔（秒）
    gap_max: float = 90.0

    @classmethod
    def load(cls, path: str | Path = "config.yaml") -> "Config":
        p = Path(path)
        if not p.is_absolute():
            p = ROOT / p
        data = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
        dev = data.get("device", {})
        out = data.get("output", {})
        cfg = cls(
            host=dev.get("host", cls.host),
            port=dev.get("port", cls.port),
            output_dir=out.get("dir", "feed"),
            base_url=out.get("base_url", ""),
            max_items=out.get("max_items", 50),
            max_per_run=data.get("max_per_run", 15),
            stop_after_known=data.get("stop_after_known", 3),
            db_path=data.get("db_path", "werss.db"),
            ocr_backend=(data.get("ocr") or {}).get("backend", "rapid"),
            jitter_min=data.get("jitter_min", 12.0),
            skip_day_prob=data.get("skip_day_prob", 0.14),
            retry_minutes=data.get("retry_minutes", 30.0),
            max_delay_hours=data.get("max_delay_hours", 6.0),
            gap_min=data.get("gap_min", 25.0),
            gap_max=data.get("gap_max", 90.0),
            accounts=[Account(**a) for a in data.get("accounts", [])],
        )
        h = data.get("humanize", {})
        cfg.humanize = Humanize(
            dwell_per_char=h.get("dwell_per_char", 0.025),
            dwell_min=h.get("dwell_min", 5.0),
            dwell_max=h.get("dwell_max", 60.0),
            scroll_max=h.get("scroll_max", 4),
            read_full_prob=h.get("read_full_prob", 0.5),
        )
        return cfg
