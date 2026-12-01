"""视觉层：截图、OCR、点击。没有 UI 树可用，一切基于像素。"""
from __future__ import annotations

import io
import math
import random
import time
from pathlib import Path

from PIL import Image

from . import ocr as ocr_mod
from .adb import Adb

import math


def _clip(v: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, v))


def _pause(mode: str = "list") -> float:
    """停下来的时长。大部分 1~4 秒，偶尔走神十几秒，偶尔连着划。"""
    r = random.random()
    if r < 0.10:
        return random.uniform(0.05, 0.30)          # 连着划，没停
    if r < 0.22:
        return random.uniform(3.0, 8.0)            # 停下来看，或者走神
    base = 1.6 if mode == "list" else 0.9
    return _clip(random.lognormvariate(math.log(base), 0.55), 0.4, 4.5)

SAMPLES = Path("samples")


class Vision:
    def __init__(self, adb: Adb, debug_dir: Path | str = SAMPLES):
        self.adb = adb
        self.debug_dir = Path(debug_dir)
        self._last_image: Image.Image | None = None

    # ---------- 截图 ----------
    def shot(self, save: str | None = None) -> Image.Image:
        raw = self.adb.raw(["exec-out", "screencap -p"], timeout=20)
        if not raw.startswith(b"\x89PNG"):
            raise RuntimeError("screencap 返回的不是 PNG")
        img = Image.open(io.BytesIO(raw)).convert("RGB")
        self._last_image = img
        if save:
            self.debug_dir.mkdir(parents=True, exist_ok=True)
            img.save(self.debug_dir / f"{save}.png")
        return img

    @staticmethod
    def _hash_image(img) -> bytes:
        """整屏指纹。去掉状态栏和底部导航，避免时钟和手势条造成误判。"""
        w, h = img.size
        core = img.crop((0, int(h * 0.06), w, int(h * 0.97))).convert("L").resize((24, 32))
        px = list(core.getdata())
        avg = sum(px) / len(px)
        return bytes(1 if p > avg else 0 for p in px)

    def last_hash(self) -> bytes:
        """最近一次 read()/shot() 那张图的指纹。"""
        return self._hash_image(self._last_image) if self._last_image else b""

    def screen_hash(self) -> bytes:
        """现拍一张再算指纹。"""
        return self._hash_image(self.shot())

    def dump(self, name: str) -> None:
        """出问题时留证据。"""
        ts = time.strftime("%H%M%S")
        self.shot(save=f"{name}_{ts}")

    # ---------- OCR ----------
    def read(self, crop: tuple[int, int, int, int] | None = None) -> list[ocr_mod.Item]:
        """crop = (left, top, right, bottom)，坐标相对整屏。"""
        img = self.shot()
        ox, oy = 0, 0
        if crop:
            ox, oy = crop[0], crop[1]
            img = img.crop(crop)
        items = ocr_mod.read(img)
        if ox or oy:
            for it in items:
                it.left += ox; it.right += ox
                it.top += oy; it.bottom += oy
        return items

    @staticmethod
    def find(items, text: str, exact: bool = False):
        for it in items:
            if (it.text == text) if exact else (text in it.text):
                return it
        return None

    # ---------- 点击 ----------
    def tap(self, x: int, y: int, jitter: int = 5) -> None:
        dx = int(max(-2 * jitter, min(2 * jitter, random.gauss(0, jitter))))
        dy = int(max(-2 * jitter, min(2 * jitter, random.gauss(0, jitter))))
        self.adb.tap(x + dx, y + dy)

    def tap_item(self, item: ocr_mod.Item, jitter: int = 5) -> None:
        # 点在文字框内部偏上一点的位置，避免压到下方卡片
        y = item.top + int(item.height * random.uniform(0.35, 0.6))
        self.tap(item.cx, y, jitter=jitter)

    def tap_text(self, items, text: str, exact: bool = False) -> bool:
        it = self.find(items, text, exact=exact)
        if not it:
            return False
        self.tap_item(it)
        return True

    # ---------- 滚动 ----------
    def _gesture(self, view_h: int, mode: str) -> tuple[int, int]:
        """采样一次滚动的(距离, 时长)。

        人手的特征是重尾：大量小幅、偶尔一大把，速度也不固定。
        所以距离用混合分布，时长由"距离 / 瞬时速度"推出来，速度本身再取对数正态。
        """
        if mode == "list":
            r = random.random()
            if r < 0.60:
                frac = random.uniform(0.10, 0.28)
            elif r < 0.88:
                frac = random.uniform(0.28, 0.50)
            else:
                frac = random.uniform(0.50, 0.78)
            dist = int(view_h * frac)
            px_s = _clip(random.lognormvariate(math.log(950), 0.40), 420, 2600)
            if random.random() < 0.06:                 # 偶尔不耐烦，甩一下
                px_s *= random.uniform(1.8, 3.2)
        else:
            r = random.random()
            if r < 0.55:
                frac = random.uniform(0.35, 0.65)
            elif r < 0.90:
                frac = random.uniform(0.65, 0.95)
            else:
                frac = random.uniform(0.95, 1.20)
            dist = int(view_h * frac)
            px_s = _clip(random.lognormvariate(math.log(1500), 0.45), 500, 7000)
            if random.random() < 0.12:
                px_s *= random.uniform(1.6, 2.6)
        dur = max(80, min(1800, int(dist / px_s * 1000)))
        return max(dist, 40), dur

    def scroll_list(self, view_h: int) -> int:
        """翻列表：小幅、慢拖、看完停一下。距离和时长每次都不一样。"""
        dist, dur = self._gesture(view_h, "list")
        w, h = self.size()
        x = int(w * random.uniform(0.38, 0.62))
        start_y = int(h * random.uniform(0.58, 0.78))
        self.adb.swipe(x, start_y, x + random.randint(-6, 6), start_y - dist, dur)
        time.sleep(_pause("list"))
        return dist

    def scroll_read(self, distance: float | None = None) -> int:
        """翻正文：可以快一点，带惯性。不指定距离时自己采样。"""
        w, h = self.size()
        if distance is None:
            dist, dur = self._gesture(h, "article")
        else:
            dist = int(distance)
            px_s = _clip(random.lognormvariate(math.log(1500), 0.45), 500, 7000)
            dur = max(80, min(1600, int(abs(dist) / px_s * 1000)))
        x = int(w * random.uniform(0.36, 0.64))
        start_y = int(h * random.uniform(0.62, 0.84))
        self.adb.swipe(x, start_y, x + random.randint(-6, 6), start_y - dist, dur)
        return dist

    def size(self) -> tuple[int, int]:
        w, h = self.adb.screen_size()
        return w, h

    # ---------- 等待 ----------
    @staticmethod
    def pause(low: float = 0.8, high: float = 2.6) -> None:
        time.sleep(random.uniform(low, high))
