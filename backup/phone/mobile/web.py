"""手机端 Web 服务：配置、测试、调度、RSS 一站。

跑法（Termux，root）：
    su -c "python -m mobile.web"

浏览器打开 http://127.0.0.1:8765
"""
from __future__ import annotations

import hashlib
import json
import os
import queue
import random
import re
import socket
import subprocess
import threading
import time
import traceback
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from werss import ocr_lite, rss, store

from . import engine
from .device import LocalDevice
from .publish import publish as publish_feed
from .vision_local import LocalVision

HOME = Path(os.environ.get("WERSS_HOME", "/data/data/com.termux/files/home/werss_app"))
CONFIG = HOME / "config.json"
DB = HOME / "werss.db"
RUNS = HOME / "runs.jsonl"
FAILS = HOME / "fails.json"
ALERT = HOME / "alert.json"
FEED = HOME / "feed"
LOGS = HOME / "logs"
UI = Path(__file__).parent / "ui.html"
TZ = timezone(timedelta(hours=8))   # 手机上没有 tzdata，用固定时区
PORT = int(os.environ.get("WERSS_PORT", "8765"))
STARTED = datetime.now(TZ).isoformat(timespec="seconds")

SLUG_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,31}$")
SCHED_RE = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")
LOG_LINES: list[str] = []
LOG_RETENTION_DAYS = 30
_last_cleanup_day = None
LOG_LOCK = threading.Lock()
RUNS_LOCK = threading.RLock()
CFG_LOCK = threading.RLock()

_LAN: str = ""


def lan_ip() -> str:
    """本机局域网 IP（UDP connect 不发包，只让内核选出口地址）。"""
    global _LAN
    if _LAN:
        return _LAN
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("223.5.5.5", 80))
        _LAN = s.getsockname()[0]
    except OSError:
        _LAN = "127.0.0.1"
    finally:
        s.close()
    return _LAN


def cleanup_old_logs(now: datetime | None = None) -> list[str]:
    """删除超过 30 天的按天系统日志，返回删除的文件名。

    保留今天及之前 29 天，共 30 个自然日。只处理 YYYY-MM-DD.log，
    不碰其他文件。
    """
    now = now or datetime.now(TZ)
    cutoff = now.date() - timedelta(days=LOG_RETENTION_DAYS - 1)
    removed = []
    try:
        paths = list(LOGS.glob("*.log"))
    except OSError:
        return removed
    for p in paths:
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", p.stem):
            continue
        try:
            day = datetime.strptime(p.stem, "%Y-%m-%d").date()
        except ValueError:
            continue
        if day < cutoff:
            try:
                p.unlink()
                removed.append(p.name)
            except OSError:
                pass
    return removed


def log(msg: str) -> None:
    global _last_cleanup_day
    now = datetime.now(TZ)
    line = f"[{now:%H:%M:%S}] {msg}"
    with LOG_LOCK:
        # 每天第一次写日志时清理，服务跨天长期运行也会生效。
        if _last_cleanup_day != now.date():
            _last_cleanup_day = now.date()
            cleanup_old_logs(now)
        LOG_LINES.append(line)
        del LOG_LINES[:-2000]
        # 系统日志按天落盘，供 App 选择日期查看。内存只保留最近 2000 行。
        try:
            LOGS.mkdir(parents=True, exist_ok=True)
            with (LOGS / f"{now:%Y-%m-%d}.log").open("a", encoding="utf-8") as f:
                f.write(line + "\n")
        except OSError:
            pass
    print(line, flush=True)


def log_days() -> list[str]:
    """有日志的日期，新的在前；不要把还没有日志文件的今天算进去。"""
    days = set()
    try:
        for p in LOGS.glob("*.log"):
            if re.fullmatch(r"\d{4}-\d{2}-\d{2}", p.stem):
                days.add(p.stem)
    except OSError:
        pass
    return sorted(days, reverse=True)


def read_log_day(day: str, limit: int = 5000) -> list[str]:
    """返回该日最近 limit 行，按时间从新到旧，方便 App 直接显示最新日志。"""
    path = LOGS / f"{day}.log"
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        lines = []
    return list(reversed(lines[-limit:]))


def _android_notify(title: str, text: str, nid: int = 2001) -> None:
    """通过广播交给 APK 的 NotificationReceiver 发系统通知。

    Python 进程本身在 APK 里，可以调用 /system/bin/am；这样不需要 Java
    前台服务常驻，也就没有那条无法划掉的“抓取服务运行中”通知。
    """
    try:
        subprocess.run([
            "/system/bin/am", "broadcast", "-n", "com.expost.werss/.NotificationReceiver",
            "-a", "com.expost.werss.NOTIFY",
            "--ei", "id", str(nid),
            "--es", "title", str(title)[:120],
            "--es", "text", str(text)[:1000],
        ], capture_output=True, timeout=5)
    except Exception:
        pass


def load_cfg() -> dict:
    if CONFIG.exists():
        return json.loads(CONFIG.read_text(encoding="utf-8"))
    return {"accounts": [], "jitter_min": 90, "retry_minutes": 30,
            "gap_min": 25, "gap_max": 90, "run_timeout_min": 20}


def save_cfg(cfg: dict) -> None:
    """临时文件 + os.replace：进程被杀也不会留下半个 JSON。"""
    body = json.dumps(cfg, ensure_ascii=False, indent=2)
    with CFG_LOCK:
        tmp = CONFIG.with_name(CONFIG.name + ".tmp")
        tmp.write_text(body, encoding="utf-8")
        os.replace(tmp, CONFIG)


# ---------------- 任务队列 ----------------
class Job:
    def __init__(self, kind: str, title: str, params: dict | None = None):
        self.id = f"{int(time.time()*1000)}"
        self.kind = kind
        self.title = title
        self.params = params or {}
        self.state = "排队中"
        self.logs: list[str] = []
        self.summary = ""
        self.result = None
        self.started = None
        self.finished = None

    def add(self, s: str):
        line = f"{datetime.now(TZ):%H:%M:%S} {s}"
        self.logs.append(line)
        del self.logs[:-1200]
        # 让「系统日志」也能看到抓取任务的 debug 步骤，而不只是最终摘要。
        log(s)

    def as_dict(self):
        return {"id": self.id, "kind": self.kind, "title": self.title,
                "state": self.state, "logs": self.logs[-600:], "result": self.result}


JOBS: dict[str, Job] = {}
QUEUE: "queue.Queue[Job]" = queue.Queue()
BUSY = threading.Lock()
CUR: Job | None = None            # 当前正在跑的任务，给 /api/state 报进度
LAST_END: float = 0.0             # 上一个任务结束时间，用于账号间 gap
LAST: dict = {}                   # 上一次抓取的摘要，重启后从 runs.jsonl 恢复


# ---------------- 抓取记录 ----------------
def _tail_runs(n: int) -> list[dict]:
    if not RUNS.exists():
        return []
    out = []
    for ln in RUNS.read_text(encoding="utf-8").splitlines()[-n:]:
        try:
            out.append(json.loads(ln))
        except ValueError:
            continue
    return out


def read_runs(limit: int = 40) -> list[dict]:
    """最近 limit 次抓取，新的在前。"""
    with RUNS_LOCK:
        out = _tail_runs(limit)
    out.reverse()
    return out


def _append_run(job: Job) -> None:
    global LAST
    rec = {"id": job.id, "kind": job.kind, "title": job.title, "state": job.state,
           "started": job.started, "finished": job.finished,
           "summary": job.summary, "logs": job.logs}
    with RUNS_LOCK:
        with RUNS.open("a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
        if RUNS.stat().st_size > 600_000:   # 太大就只留最近 200 条，同样原子替换
            keep = _tail_runs(200)
            body = "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in keep)
            tmp = RUNS.with_name(RUNS.name + ".tmp")
            tmp.write_text(body, encoding="utf-8")
            os.replace(tmp, RUNS)
    LAST = {k: rec[k] for k in ("id", "kind", "title", "state", "started", "finished", "summary")}


def _cue(ok: bool) -> None:
    """抓完在手机上给个物理提示：成功振两下、失败长振一下。"""
    try:
        dev = LocalDevice()
        if ok:
            for _ in range(2):
                dev.sh("echo 200 > /sys/class/timed_output/vibrator/enable")
                time.sleep(0.15)
        else:
            dev.sh("echo 700 > /sys/class/timed_output/vibrator/enable")
    except Exception:
        pass


# ---------------- 抓取通道异常提醒 ----------------
# 这台 ROM 的 `cmd notification post` 会报 NPE，发不出系统通知；改用
# 网页顶部红色横幅（持久化到 alert.json）+ 振动/白灯闪烁。
def _load_alert():
    try:
        a = json.loads(ALERT.read_text(encoding="utf-8"))
        return a if a.get("active") else None
    except (OSError, ValueError):
        return None


def _save_alert(a: dict) -> None:
    try:
        tmp = ALERT.with_name(ALERT.name + ".tmp")
        tmp.write_text(json.dumps(a, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, ALERT)
    except OSError:
        pass


def _alert_cue() -> None:
    """通道失效的物理提醒：三组短振 + 白灯闪一阵。"""
    try:
        dev = LocalDevice()
        for _ in range(3):
            dev.sh("echo 700 > /sys/class/timed_output/vibrator/enable")
            time.sleep(0.35)
            dev.sh("echo 0 > /sys/class/timed_output/vibrator/enable")
            time.sleep(0.25)
        for _ in range(8):
            dev.sh("echo 255 > /sys/class/leds/white/brightness")
            time.sleep(0.3)
            dev.sh("echo 0 > /sys/class/leds/white/brightness")
            time.sleep(0.3)
    except Exception:
        pass


def _bark_notify(title: str, body: str, cfg: dict) -> None:
    """发送 Bark 通知；server 留空时使用官方默认 https://api.day.app。"""
    if not cfg.get("bark_enabled", False):
        return
    token = str(cfg.get("bark_token") or "").strip()
    if not token:
        log("Bark 通知跳过：未配置 bark_token")
        return
    server = str(cfg.get("bark_server") or "").strip().rstrip("/") or "https://api.day.app"
    if not (server.startswith("https://") or server.startswith("http://")):
        log(f"Bark 通知跳过：bark_server 不是 http(s) URL（{server}）")
        return
    url = server + "/" + urllib.parse.quote(token, safe="")
    payload = json.dumps({
        "title": title,
        "body": body,
        "group": "werss",
        "level": "timeSensitive",
    }, ensure_ascii=False).encode()
    try:
        req = urllib.request.Request(
            url, data=payload, method="POST",
            headers={"Content-Type": "application/json; charset=utf-8",
                     "User-Agent": "werss/1.0"},
        )
        with urllib.request.urlopen(req, timeout=12) as r:
            status = r.status
            text = r.read(300).decode("utf-8", "replace")
        log(f"Bark 通知成功：{status} {text[:120]}")
    except urllib.error.HTTPError as e:
        body = e.read(300).decode("utf-8", "replace")
        log(f"Bark 通知失败：HTTP {e.code} {body[:160]}")
    except Exception as e:
        log(f"Bark 通知异常：{e}")


def _set_alert(acc: dict, res: dict) -> None:
    prev = _load_alert()
    now = datetime.now(TZ)
    epoch = float(prev.get("epoch") or 0) if prev else 0.0
    # 首次出现立刻提醒；持续失效时每 3 小时再提醒一次，否则每个号失败都振一遍太吵
    cue = (not prev) or (time.time() - epoch > 3 * 3600)
    if cue:
        epoch = time.time()
    msg = (f"本轮点开 {int(res.get('page_fails') or 0)} 篇文章都拿不到页面，"
           "微信调试通道未开启或已失效")
    _save_alert({
        "active": True,
        "since": prev.get("since") if prev else now.isoformat(timespec="seconds"),
        "last": now.isoformat(timespec="seconds"),
        "epoch": epoch,
        "slug": acc.get("name") or acc.get("slug"),
        "message": msg,
    })
    if cue:
        log(f"⚠ 抓取通道异常：{msg}（在微信里打开 debugxweb.qq.com/?inspector=true）")
        _android_notify("微信调试未开启", msg + "。在微信打开 debugxweb.qq.com/?inspector=true 后重试。", 2001)
        cfg = load_cfg()
        _bark_notify("werss 抓取通道异常",
                     f"{acc.get('name') or acc.get('slug')}：{msg}。"
                     "请在微信打开 debugxweb.qq.com/?inspector=true 后重试。",
                     cfg)
        threading.Thread(target=_alert_cue, daemon=True).start()


def _clear_alert() -> None:
    if _load_alert() is None:
        return
    try:
        ALERT.unlink()
    except OSError:
        pass
    log("WebView 调试通道恢复正常，已清除异常提醒")


def _track_channel(acc: dict, res: dict) -> None:
    """用本轮实际打开的页面数判断调试通道健康度。"""
    if int(res.get("pages_ok") or 0) > 0:
        _clear_alert()
    elif int(res.get("page_fails") or 0) > 0:
        _set_alert(acc, res)


_MODELS_READY = False
_BOOT_LOCK = threading.Lock()
_ACT_CACHE = {"at": 0.0, "value": ""}


def _activity_cached() -> str:
    now = time.time()
    if now - _ACT_CACHE["at"] < 10:
        return _ACT_CACHE["value"]
    try:
        value = LocalDevice().current_activity()
    except Exception:
        value = ""
    _ACT_CACHE.update({"at": now, "value": value})
    return value


def _boot():
    global _MODELS_READY
    if not _MODELS_READY:
        with _BOOT_LOCK:
            if not _MODELS_READY:
                det = HOME / "models" / "det.onnx"
                rec = HOME / "models" / "rec.onnx"
                ocr_lite.set_models(str(det), str(rec))
                _MODELS_READY = True
    dev = LocalDevice()
    return dev, LocalVision(dev)


def worker_loop():
    global CUR, LAST_END
    while True:
        job = QUEUE.get()
        CUR = job
        try:
            c = load_cfg()
            if LAST_END:
                lo = float(c.get("gap_min", 25))
                hi = float(c.get("gap_max", 90))
                if hi < lo:
                    lo, hi = hi, lo
                wait = LAST_END + random.uniform(lo, hi) - time.time()
                if wait > 0:
                    time.sleep(wait)
        except Exception:
            pass
        job.state = "运行中"
        job.started = datetime.now(TZ).isoformat(timespec="seconds")
        slug = None
        cfg = None
        engine.clear_stop()
        try:
            dev, v = _boot()
            cfg = load_cfg()
            st = store.Store(str(DB))

            if job.kind == "test":
                name, count = job.title, int(job.params.get("count", 3))
                rows = engine.latest(dev, v, name, count, log=job.add,
                                     budget_sec=float(cfg.get("run_timeout_min", 20)) * 60)
                job.result = [{"title": r["title"], "time": r["publish_text"], "url": r["url"]} for r in rows]
                job.summary = f"取到 {len(rows)} 篇"
                _clear_alert()      # 测试抓取能打开文章页，说明通道正常
                job.state = "完成"
            else:
                name = job.title
                acc = next((a for a in cfg["accounts"] if a["name"] == name), None)
                if not acc:
                    raise RuntimeError("账号不在配置里")
                slug = acc["slug"]
                st.ensure_account(acc["slug"], acc["name"])
                res = engine.run_account(dev, v, st, acc["name"], acc["slug"],
                                         log=job.add,
                                         budget_sec=float(cfg.get("run_timeout_min", 20)) * 60,
                                         full_text=bool(cfg.get("fetch_full_text", True)))
                job.result = res
                _track_channel(acc, res)
                if res.get("error"):
                    raise RuntimeError(res["error"])
                arts = st.articles(acc["slug"], limit=50)
                out = FEED / acc["slug"] / "rss.xml"
                out.parent.mkdir(parents=True, exist_ok=True)
                rss.write_feed(out, acc["name"], arts, max_items=50, include_content=bool(cfg.get("fetch_full_text", True)))
                if cfg.get("publish_enabled", True):
                    publish_feed(acc["name"], out, job.add, slug=acc["slug"], config=cfg)
                job.summary = f"新增 {res.get('new', 0)} 篇 · 库内 {st.count(acc['slug'])} 篇"
                if res.get("timeout"):
                    job.summary += " · 超时收工"
                if res.get("completed", 1):
                    job.summary += " · 扫描完成"
                    _reset_fail(acc["slug"])
                    _plan_next(acc["slug"], cfg, res)
                    job.state = "完成"
                elif res.get("new", 0) > 0:
                    # 有进展只是没扫完：按补跑逻辑 20~50 分钟后再来一轮
                    job.summary += " · 未扫描完，稍后补跑"
                    _reset_fail(acc["slug"])
                    _plan_next(acc["slug"], cfg, res)
                    job.state = "完成"
                else:
                    # 本轮 0 新增又没扫完：不管是通道打不开，还是某张卡片一直
                    # 确认不了，都不能每 20~50 分钟无限重跑。先按 retry_minutes
                    # 退避；连续 3 次仍无进展就顺延到明天，等人工检查。
                    job.summary += _stall_backoff(acc, cfg)
                    job.state = ("失败" if int(res.get("page_fails") or 0) > 0
                                 and int(res.get("pages_ok") or 0) == 0 else "完成")
                job.add(job.summary)
                log(f"{acc['name']} {job.state}：{job.summary}")
                st.set_last_result(acc["slug"], job.summary)
        except engine.Stopped:
            job.state = "已停止"
            job.summary = "用户手动停止"
            job.add("收到停止指令，已终止当前抓取")
            log(f"{job.title} 已停止：用户手动停止")
            if slug:
                try:
                    cfg = cfg or load_cfg()
                    retry = float(cfg.get("retry_minutes", 30))
                    store.Store(str(DB)).set_next_due(
                        slug, (datetime.now(TZ) + timedelta(minutes=retry)).isoformat())
                except Exception:
                    pass
        except Exception as e:
            job.state = "失败"
            job.summary = str(e)
            job.add(f"错误: {e}")
            job.add(traceback.format_exc()[-500:])
            log(f"任务失败 {job.title}: {e}")
            if slug:
                try:
                    n = _bump_fail(slug)
                    store.Store(str(DB)).set_last_result(slug, f"连续失败 {n} 次：{e}"[:200])
                    cfg = cfg or load_cfg()
                    retry = float((cfg or {}).get("retry_minutes", 30))
                    if n >= 3:
                        # 连着三次都进不去，直接顺延到明天的人工检查
                        _schedule_next_day(slug, cfg)
                        log(f"{job.title} 连续失败 {n} 次，顺延到明天")
                    else:
                        store.Store(str(DB)).set_next_due(
                            slug, (datetime.now(TZ) + timedelta(minutes=retry)).isoformat())
                except Exception:
                    pass
        finally:
            job.finished = datetime.now(TZ).isoformat(timespec="seconds")
            try:
                _append_run(job)
                if job.state != "已停止":
                    _cue(job.state == "完成")
                if job.state == "失败" and not _load_alert():
                    _android_notify("抓取失败 · " + job.title,
                                    job.summary or "抓取任务失败", 2002)
            except Exception:
                pass
            CUR = None
            LAST_END = time.time()
            QUEUE.task_done()


def submit(kind: str, title: str, **params) -> Job:
    job = Job(kind, title, params)
    JOBS[job.id] = job
    while len(JOBS) > 50:
        JOBS.pop(next(iter(JOBS)))
    QUEUE.put(job)
    return job


# ---------------- 调度 ----------------
def _schedule_times(acc: dict) -> list[str]:
    """账号计划时间；新格式 schedules 列表，兼容旧的单个 schedule 字符串。"""
    raw = acc.get("schedules")
    if not isinstance(raw, list) or not raw:
        raw = str(acc.get("schedule") or "09:30")
    vals = raw if isinstance(raw, list) else re.split(r"[,，/\s]+", str(raw))
    out = []
    for v in vals:
        v = str(v).strip()
        if SCHED_RE.fullmatch(v) and v not in out:
            out.append(v)
    return sorted(out) or ["09:30"]


def _plan_slots(acc: dict, day, cfg: dict) -> list[tuple[datetime, bool]]:
    """一天内每个计划时间一个 (时间, 是否跳过)。

    不再做按天随机跳过；每个时段在计划时间附近抖动，默认 ±90 分钟。
    """
    slots = []
    for t in _schedule_times(acc):
        hh, mm = t.split(":")
        base = datetime.combine(day, datetime.min.time(), tzinfo=TZ).replace(
            hour=int(hh), minute=int(mm))
        seed = hashlib.md5(f"{acc['slug']}|{day.isoformat()}|{t}".encode()).hexdigest()
        jrng = random.Random(int(seed[:12], 16))
        slots.append((base + timedelta(minutes=jrng.uniform(
            -cfg.get("jitter_min", 90), cfg.get("jitter_min", 90))), False))
    return slots


def _plan_for(acc: dict, day, cfg: dict) -> tuple[datetime, bool]:
    return _plan_slots(acc, day, cfg)[0]


def _schedule_next_day(slug: str, cfg: dict, days: int = 1) -> None:
    """按同样的抖动规则排到 N 天后的那个计划时间点。"""
    st = store.Store(str(DB))
    now = datetime.now(TZ)
    acc = next((a for a in cfg["accounts"] if a["slug"] == slug), None)
    if not acc:
        st.set_next_due(slug, (now + timedelta(days=days)).isoformat())
        return
    day = now.date() + timedelta(days=days)
    st.set_next_due(slug, _plan_slots(acc, day, cfg)[0][0].isoformat())


def _schedule_next_future(slug: str, cfg: dict) -> None:
    """从今天开始找第一个未来的计划时间（今天已过就明天）。"""
    acc = next((a for a in cfg["accounts"] if a["slug"] == slug), None)
    if not acc:
        return
    st = store.Store(str(DB))
    st.ensure_account(slug, acc["name"])
    now = datetime.now(TZ)
    day = now.date()
    for _ in range(14):
        for when, _ in _plan_slots(acc, day, cfg):
            if when > now:
                st.set_next_due(slug, when.isoformat())
                return
        day += timedelta(days=1)
    st.set_next_due(slug, (now + timedelta(days=1)).isoformat())


def _plan_next(slug: str, cfg: dict, res: dict | None = None):
    if res and res.get("hit_limit"):
        # 还有没抓完的新文章：20~50 分钟后补一轮
        nxt = datetime.now(TZ) + timedelta(minutes=random.randint(20, 50))
        store.Store(str(DB)).set_next_due(slug, nxt.isoformat())
        return
    # 完成一轮后不要直接跳到明天：如果是手动/提前跑，今天后续时段还没到，
    # 仍应保留今天的计划。
    _schedule_next_future(slug, cfg)


def _stall_backoff(acc: dict, cfg: dict) -> str:
    """未扫描完且 0 新增：按失败退避，避免每 30 分钟无限补跑。

    真正有积压时会先新增几篇（new>0），走正常的 20~50 分钟补跑；
    这里只处理"跑完一轮什么都没拿到"——通道坏了、或每轮都卡在同一篇。
    """
    slug = acc["slug"]
    n = _bump_fail(slug)
    if n >= 3:
        _schedule_next_day(slug, cfg)
        log(f"{acc['name']} 连续 {n} 次无新增且未扫描完，顺延到明天（需人工检查）")
        return f" · 无新增且未扫描完（连续 {n} 次），已顺延到明天，请人工检查"
    retry = float(cfg.get("retry_minutes", 30))
    nxt = datetime.now(TZ) + timedelta(minutes=retry)
    store.Store(str(DB)).set_next_due(slug, nxt.isoformat())
    log(f"{acc['name']} 无新增且未扫描完（连续 {n} 次），{retry:g} 分钟后再试")
    return f" · 无新增且未扫描完（连续 {n} 次），{retry:g} 分钟后再试"


# ---------------- 连续失败计数 ----------------
def _load_fails() -> dict:
    try:
        return json.loads(FAILS.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _save_fails(d: dict) -> None:
    try:
        tmp = FAILS.with_name(FAILS.name + ".tmp")
        tmp.write_text(json.dumps(d, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, FAILS)
    except OSError:
        pass


def _bump_fail(slug: str) -> int:
    d = _load_fails()
    d[slug] = int(d.get(slug, 0)) + 1
    _save_fails(d)
    return d[slug]


def _reset_fail(slug: str) -> None:
    d = _load_fails()
    if d.pop(slug, None) is not None:
        _save_fails(d)


def scheduler_loop():
    time.sleep(5)
    while True:
        try:
            cfg = load_cfg()
            st = store.Store(str(DB))
            now = datetime.now(TZ)
            for acc in cfg["accounts"]:
                st.ensure_account(acc["slug"], acc["name"])
                nd = st.next_due(acc["slug"])
                if not nd:
                    day = now.date()
                    found = False
                    for _ in range(14):
                        for when, _ in _plan_slots(acc, day, cfg):
                            # 错过太久就不补，顺延到明天，避免启动瞬间连跑好几个号
                            if when > now - timedelta(hours=6):
                                st.set_next_due(acc["slug"], when.isoformat())
                                found = True
                                break
                        if found:
                            break
                        day += timedelta(days=1)
                    continue
                if datetime.fromisoformat(nd) <= now and CUR is None and QUEUE.empty():
                    log(f"到期，排队: {acc['name']}")
                    submit("run", acc["name"])
                    # 先推后，避免重复入队
                    st.set_next_due(acc["slug"], (now + timedelta(minutes=30)).isoformat())
                    break
        except Exception as e:
            log(f"调度异常: {e}")
        time.sleep(60)


def fmt_fetched(created_at: str | None) -> str:
    """把入库时间（UTC ISO）转成手机本地东八区展示文本。"""
    if not created_at:
        return ""
    try:
        dt = datetime.fromisoformat(created_at)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(TZ).strftime("%Y-%m-%d %H:%M")
    except (TypeError, ValueError):
        return created_at[:16].replace("T", " ")


# ---------------- HTTP ----------------
class Handler(BaseHTTPRequestHandler):
    server_version = "werss/1.0"

    def log_message(self, *a):
        pass

    def _send(self, code: int, body: bytes, ctype="application/json; charset=utf-8"):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _json(self, obj, code=200):
        self._send(code, json.dumps(obj, ensure_ascii=False).encode())

    def _lan_only_feed(self) -> bool:
        """局域网只开放 /feed/，配置和抓取接口仅限本机访问。"""
        ip = self.client_address[0]
        if ip in ("127.0.0.1", "::1"):
            return True
        return self.path.startswith("/feed/")

    def _admin_ok(self) -> bool:
        """本机管理接口：再做 Host/Origin 校验，挡住本机网页的 CSRF/DNS rebinding。"""
        ip = self.client_address[0]
        if ip not in ("127.0.0.1", "::1"):
            return False
        host = (self.headers.get("Host") or "").split(":")[0].strip().lower()
        if host and host not in ("127.0.0.1", "localhost"):
            return False
        origin = (self.headers.get("Origin") or "").strip()
        if origin and origin not in (f"http://127.0.0.1:{PORT}", f"http://localhost:{PORT}"):
            return False
        return True

    def do_GET(self):
        u = urlparse(self.path)
        if not self._lan_only_feed():
            self._json({"error": "forbidden"}, 403)
            return
        if u.path == "/":
            self._send(200, UI.read_bytes(), "text/html; charset=utf-8")
            return
        if u.path.startswith("/api/") and not self._admin_ok():
            self._json({"error": "forbidden"}, 403)
            return
        if u.path == "/api/health":
            self._json({"ok": True, "pid": os.getpid(), "started": STARTED,
                        "now": datetime.now(TZ).isoformat(timespec="seconds")})
            return
        if u.path == "/api/state":
            self._json(self.state())
            return
        if u.path == "/api/publish":
            cfg = load_cfg()
            self._json({
                "mode": "git",
                "repo": cfg.get("git_repo", ""),
                "branch": cfg.get("git_branch", "main"),
                "path": cfg.get("git_path", "{name}.xml"),
                "enabled": bool(cfg.get("publish_enabled", False)),
                "has_git_token": bool(cfg.get("git_token")),
            })
            return
        if u.path == "/api/settings":
            cfg = load_cfg()
            self._json({
                "fetch_full_text": bool(cfg.get("fetch_full_text", True)),
                "jitter_min": cfg.get("jitter_min", 90),
                "retry_minutes": cfg.get("retry_minutes", 30),
                "gap_min": cfg.get("gap_min", 25),
                "gap_max": cfg.get("gap_max", 90),
                "remote_ocr_enabled": bool(cfg.get("remote_ocr_enabled", False)),
                "remote_ocr_url": cfg.get("remote_ocr_url", ""),
                "has_remote_ocr_token": bool(cfg.get("remote_ocr_token")),
                "bark_enabled": bool(cfg.get("bark_enabled", False)),
                "bark_server": cfg.get("bark_server", ""),
                "has_bark_token": bool(cfg.get("bark_token")),
            })
            return
        if u.path == "/api/job":
            jid = parse_qs(u.query).get("id", [""])[0]
            job = JOBS.get(jid)
            self._json(job.as_dict() if job else {"error": "not found"}, 200 if job else 404)
            return
        if u.path == "/api/runs":
            q = parse_qs(u.query)
            rid = (q.get("id", [""])[0] or "").strip()
            if rid:
                hit = next((r for r in read_runs(200) if r.get("id") == rid), None)
                self._json(hit or {"error": "not found"}, 200 if hit else 404)
                return
            try:
                limit = max(1, min(int(q.get("limit", ["40"])[0]), 200))
            except ValueError:
                limit = 40
            runs = read_runs(limit)
            for r in runs:                       # 列表只给日志条数，点开再取全文
                r["n_logs"] = len(r.get("logs") or [])
                r.pop("logs", None)
            self._json({"runs": runs})
            return
        if u.path == "/api/articles":
            q = parse_qs(u.query)
            slug = (q.get("slug", [""])[0] or "").strip()
            if not re.fullmatch(r"[A-Za-z0-9_-]+", slug):
                self._json({"error": "bad slug"}, 400)
                return
            try:
                limit = max(1, min(int(q.get("limit", ["50"])[0]), 200))
            except ValueError:
                limit = 50
            self._json(self.articles(slug, limit))
            return
        if u.path == "/api/log/days":
            self._json({"days": log_days()})
            return
        if u.path == "/api/log":
            q = parse_qs(u.query)
            day = (q.get("date", [""])[0] or "").strip()
            if day and not re.fullmatch(r"\d{4}-\d{2}-\d{2}", day):
                self._json({"error": "日期格式应为 YYYY-MM-DD"}, 400)
                return
            if not day:
                day = datetime.now(TZ).strftime("%Y-%m-%d")
            lines = read_log_day(day)
            if not lines and day == datetime.now(TZ).strftime("%Y-%m-%d"):
                with LOG_LOCK:
                    lines = list(reversed(LOG_LINES[-500:]))
            self._json({"date": day, "lines": lines})
            return
        if u.path.startswith("/feed/"):
            name = u.path[len("/feed/"):]
            if name.endswith(".xml"):
                name = name[:-4]
            if not re.fullmatch(r"[A-Za-z0-9_-]+", name):
                self._json({"error": "bad"}, 400)
                return
            f = FEED / name / "rss.xml"
            if f.exists():
                self._send(200, f.read_bytes(), "application/rss+xml; charset=utf-8")
            else:
                self._json({"error": "not found"}, 404)
            return
        self._json({"error": "not found"}, 404)

    def do_POST(self):
        if not self._admin_ok():
            self._json({"error": "forbidden"}, 403)
            return
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            self._json({"error": "bad content-length"}, 400)
            return
        if length > 64 * 1024:
            self._json({"error": "body too large"}, 413)
            return
        try:
            data = json.loads(self.rfile.read(length) or b"{}")
        except ValueError:
            self._json({"error": "bad json"}, 400)
            return
        u = urlparse(self.path)
        try:
            if u.path == "/api/accounts":
                self._json(self.accounts_action(data))
            elif u.path == "/api/publish":
                repo = (data.get("repo") or "").strip()
                if not repo:
                    self._json({"error": "仓库必填（只支持 GitHub 发布）"}, 400)
                    return
                cfg = load_cfg()
                cfg["git_repo"] = repo
                cfg["git_branch"] = (data.get("branch") or "main").strip() or "main"
                cfg["git_path"] = (data.get("path") or "{name}.xml").strip() or "{name}.xml"
                git_token = (data.get("git_token") or "").strip()
                if git_token:
                    cfg["git_token"] = git_token
                cfg["publish_enabled"] = bool(data.get("enabled", True))
                cfg.pop("publish_url", None)
                cfg.pop("publish_token", None)
                save_cfg(cfg)
                self._json({"ok": True, "mode": "git", "has_git_token": bool(cfg.get("git_token"))})
            elif u.path == "/api/settings":
                cfg = load_cfg()
                if "fetch_full_text" in data:
                    cfg["fetch_full_text"] = bool(data.get("fetch_full_text"))
                if "remote_ocr_enabled" in data:
                    cfg["remote_ocr_enabled"] = bool(data.get("remote_ocr_enabled"))
                if "remote_ocr_url" in data:
                    url = (data.get("remote_ocr_url") or "").strip().rstrip("/")
                    if url and not (url.startswith("https://") or url.startswith("http://")):
                        self._json({"error": "remote_ocr_url 必须是 http(s) URL"}, 400)
                        return
                    cfg["remote_ocr_url"] = url
                if data.get("remote_ocr_token"):
                    cfg["remote_ocr_token"] = str(data.get("remote_ocr_token")).strip()
                for key, lo, hi in (("jitter_min", 0, 360),
                                    ("retry_minutes", 1, 1440),
                                    ("gap_min", 0, 600),
                                    ("gap_max", 0, 600)):
                    if key not in data:
                        continue
                    try:
                        v = float(data.get(key))
                    except (TypeError, ValueError):
                        self._json({"error": f"{key} 必须是数字"}, 400)
                        return
                    if not (lo <= v <= hi):
                        self._json({"error": f"{key} 超出范围 {lo}~{hi}"}, 400)
                        return
                    cfg[key] = int(v) if key != "jitter_min" else v
                if float(cfg.get("gap_min", 0)) > float(cfg.get("gap_max", 0)):
                    self._json({"error": "gap_min 不能大于 gap_max"}, 400)
                    return
                if "bark_enabled" in data:
                    cfg["bark_enabled"] = bool(data.get("bark_enabled"))
                if "bark_server" in data:
                    server = str(data.get("bark_server") or "").strip().rstrip("/")
                    if server and not (server.startswith("https://") or server.startswith("http://")):
                        self._json({"error": "bark_server 必须是 http(s) URL"}, 400)
                        return
                    cfg["bark_server"] = server
                if data.get("bark_token"):
                    cfg["bark_token"] = str(data.get("bark_token")).strip()
                save_cfg(cfg)
                self._json({"ok": True,
                            "fetch_full_text": bool(cfg.get("fetch_full_text", True)),
                            "bark_enabled": bool(cfg.get("bark_enabled", False)),
                            "bark_server": cfg.get("bark_server", ""),
                            "has_bark_token": bool(cfg.get("bark_token")),
                            **{k: cfg.get(k) for k in
                               ("jitter_min", "retry_minutes", "gap_min", "gap_max")}})
            elif u.path == "/api/stop":
                target = CUR
                if target is None or not target.started:
                    self._json({"ok": False, "error": "当前没有运行中的任务"})
                    return
                engine.request_stop()
                target.add("收到停止请求，正在终止")
                self._json({"ok": True, "title": target.title})
            elif u.path == "/api/test":
                name = (data.get("name") or "").strip()
                if not name:
                    self._json({"error": "缺少公众号名"}, 400)
                    return
                try:
                    count = max(1, min(int(data.get("count") or 3), 20))
                except (TypeError, ValueError):
                    self._json({"error": "count 必须是 1~20 的整数"}, 400)
                    return
                job = submit("test", name, count=count)
                self._json({"job": job.id})
            elif u.path == "/api/run":
                name = (data.get("name") or "").strip()
                if not name:
                    self._json({"error": "缺少公众号名"}, 400)
                    return
                job = submit("run", name)
                self._json({"job": job.id})
            else:
                self._json({"error": "not found"}, 404)
        except Exception as e:
            self._json({"error": str(e)}, 500)

    # ---- 业务 ----
    def state(self):
        cfg = load_cfg()
        st = store.Store(str(DB))
        fails = _load_fails()
        rows = []
        for a in cfg["accounts"]:
            st.ensure_account(a["slug"], a["name"])
            nd = st.next_due(a["slug"])
            schedules = _schedule_times(a)
            rows.append({
                **a,
                "schedule": " / ".join(schedules),
                "schedules": schedules,
                "next_due": nd,
                "count": st.count(a["slug"]),
                "watermark": list(st.watermark(a["slug"])),
                "feed": f"/feed/{a['slug']}.xml",
                "fails": fails.get(a["slug"], 0),
            })
        running = None
        if CUR is not None and CUR.started:
            try:
                started = datetime.fromisoformat(CUR.started)
                elapsed = int((datetime.now(TZ) - started).total_seconds())
            except (TypeError, ValueError):
                elapsed = 0
            running = {"title": CUR.title, "kind": CUR.kind, "started": CUR.started,
                       "elapsed": elapsed}
        return {
            "accounts": rows,
            "lan": lan_ip(),
            "port": PORT,
            "running": running,
            "last": LAST,
            "alert": _load_alert(),
            "queue": QUEUE.qsize(),
            "device": _activity_cached(),
            "now": datetime.now(TZ).isoformat(timespec="seconds"),
        }

    def articles(self, slug: str, limit: int = 50):
        st = store.Store(str(DB))
        rows = st.articles(slug, limit=limit)
        out = []
        for r in rows:
            ts = r.get("publish_ts")
            try:
                when = datetime.fromtimestamp(int(ts), TZ).strftime("%Y-%m-%d %H:%M") if ts else ""
            except (TypeError, ValueError, OSError):
                when = ""
            out.append({
                "fetched_at": fmt_fetched(r.get("created_at")),
                "title": r.get("title") or "",
                "url": r.get("url") or "",
                "time": when or (r.get("publish_text") or ""),
                "mid": r.get("mid"),
                "idx": r.get("idx"),
            })
        return {"slug": slug, "count": len(out), "articles": out}

    def _schedules_from_data(self, data, default):
        raw = data.get("schedules")
        if raw is None:
            raw = data.get("schedule", default)
        if isinstance(raw, list):
            vals = raw
        else:
            vals = re.split(r"[,，/\s]+", str(raw or ""))
        out = []
        for v in vals:
            v = str(v).strip()
            if not v:
                continue
            if not SCHED_RE.fullmatch(v):
                return None, "时间格式应为 HH:MM（00:00~23:59）"
            if v not in out:
                out.append(v)
        if not out:
            return None, "至少设置一个抓取时间"
        return sorted(out), None

    def accounts_action(self, data):
        cfg = load_cfg()
        act = data.get("action")
        accs = cfg["accounts"]
        if act == "add":
            name = (data.get("name") or "").strip()
            slug = (data.get("slug") or "").strip()
            schedules, err = self._schedules_from_data(data, ["09:30"])
            if not name or not slug:
                return {"error": "名称和 slug 必填"}
            if err:
                return {"error": err}
            if not SLUG_RE.fullmatch(slug):
                return {"error": "slug 只能包含字母数字下划线短横线，且不超过 32 字符"}
            if any(a["slug"] == slug for a in accs):
                return {"error": "slug 重复"}
            if any(a["name"] == name for a in accs):
                return {"error": "名称重复"}
            accs.append({"name": name, "slug": slug,
                         "schedule": schedules[0], "schedules": schedules})
            # 新加的号先排到下一个计划时间，不要立刻触发
            _schedule_next_future(slug, cfg)
        elif act == "del":
            slug = (data.get("slug") or "").strip()
            cfg["accounts"] = [a for a in accs if a["slug"] != slug]
        elif act == "update":
            slug = (data.get("slug") or "").strip()
            app = next((a for a in accs if a["slug"] == slug), None)
            if not app:
                return {"error": "账号不存在"}
            new_name = (data.get("name", app["name"]) or "").strip()
            schedules, err = self._schedules_from_data(data, _schedule_times(app))
            if not new_name or len(new_name) > 64:
                return {"error": "名称为空或过长"}
            if err:
                return {"error": err}
            if any(a["name"] == new_name and a is not app for a in accs):
                return {"error": "名称重复"}
            changed_schedule = schedules != _schedule_times(app)
            app["schedule"] = schedules[0]
            app["schedules"] = schedules
            app["name"] = new_name
            if changed_schedule:
                _schedule_next_future(slug, cfg)
        save_cfg(cfg)
        return {"ok": True, "accounts": cfg["accounts"]}


def main():
    global LAST
    if not UI.exists():
        raise SystemExit(f"缺少 {UI}")
    prev = read_runs(1)
    if prev:
        LAST = {k: prev[0].get(k) for k in
                ("id", "kind", "title", "state", "started", "finished", "summary")}
    threading.Thread(target=worker_loop, daemon=True).start()
    threading.Thread(target=scheduler_loop, daemon=True).start()
    log(f"启动 http://127.0.0.1:{PORT}")
    ThreadingHTTPServer(("0.0.0.0", PORT), Handler).serve_forever()


if __name__ == "__main__":
    main()
