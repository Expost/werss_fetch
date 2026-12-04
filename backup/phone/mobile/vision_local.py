"""手机本地视觉层：截图 + OCR + 点击。接口和 werss.vision.Vision 对齐。"""
from __future__ import annotations

import hashlib
import io
import os
import random
import time
from pathlib import Path

from werss import ocr_lite

from .device import LocalDevice
from . import remote_ocr


class LocalVision:
    def __init__(self, dev: LocalDevice):
        self.dev = dev
        self._last_image = None
        self._size = None
        self._ocr_cache = None      # (整屏指纹, items)：同一屏不重复 OCR

    def size(self) -> tuple[int, int]:
        if self._size is None:
            self._size = self.dev.screen_size()
        return self._size

    def shot(self, save: str | None = None):
        img = self.dev.screencap()
        self._last_image = img
        if save:
            img.save(str(Path(os.environ.get("WERSS_HOME", "/data/data/com.termux/files/home/werss_app")) / f"{save}.png"))
        return img

    @staticmethod
    def _hash_image(img):
        """去掉状态栏（时间/网速）和底部导航后的整帧摘要（逐像素）。

        不用 24x32 二值指纹：那种指纹可能把“滚到中间”和“到顶/到底”判成同一屏，
        一旦误判就会少扫上面的新文章。逐像素摘要只会在画面完全没变时相等，
        用于 OCR 复用、到顶/到底判断都不会误判；代价是 ~10ms。
        """
        w, h = img.size
        core = img.crop((0, int(h * 0.09), w, int(h * 0.97)))
        return hashlib.blake2b(core.tobytes(), digest_size=16).digest()

    def last_hash(self):
        return self._hash_image(self._last_image) if self._last_image else b""

    def screen_hash(self):
        return self._hash_image(self.shot())

    def read(self, crop=None):
        img = self.shot()
        ox = oy = 0
        if crop:
            ox, oy = crop[0], crop[1]
            img = img.crop(crop)
        sig = None
        if crop is None:
            # 打开文章再返回、或点开失败返回时，列表通常和上一屏完全一样。
            # 指纹相同就直接复用上一次的 OCR 结果（实测每屏省 4.2 秒）。
            sig = self._hash_image(img)
            if self._ocr_cache is not None and self._ocr_cache[0] == sig:
                return self._ocr_cache[1]
        if remote_ocr.enabled():
            remote_items = remote_ocr.read(img)
            if remote_items is not None:
                items = remote_items
                if ox or oy:
                    for it in items:
                        it.left += ox; it.right += ox
                        it.top += oy; it.bottom += oy
                if sig is not None:
                    self._ocr_cache = (sig, items)
                return items
            # 远程失败时静默回退本地 LiteOCR，抓取不能因此中断。
        items = ocr_lite.read(img)
        if ox or oy:
            for it in items:
                it.left += ox; it.right += ox
                it.top += oy; it.bottom += oy
        if sig is not None:
            self._ocr_cache = (sig, items)
        return items

    @staticmethod
    def find(items, text: str, exact: bool = False):
        for it in items:
            if (it.text == text) if exact else (text in it.text):
                return it
        return None

    def tap(self, x: int, y: int, jitter: int = 5) -> None:
        dx = int(max(-2 * jitter, min(2 * jitter, random.gauss(0, jitter))))
        dy = int(max(-2 * jitter, min(2 * jitter, random.gauss(0, jitter))))
        self.dev.tap(x + dx, y + dy)

    def tap_item(self, item, jitter: int = 5) -> None:
        y = item.top + int(item.height * random.uniform(0.35, 0.6))
        self.tap(item.cx, y, jitter=jitter)

    def scroll_list(self, view_h: int) -> int:
        w, h = self.size()
        dist = int(h * random.uniform(0.10, 0.28))
        x = int(w * random.uniform(0.38, 0.62))
        start = int(h * random.uniform(0.58, 0.78))
        self.dev.swipe(x, start, x + random.randint(-6, 6), start - dist,
                       random.randint(700, 1200))
        time.sleep(random.uniform(0.4, 2.2))
        return dist

    def scroll_read(self, distance: float | None = None) -> int:
        w, h = self.size()
        dist = int(distance if distance is not None else h * random.uniform(0.35, 0.65))
        x = int(w * random.uniform(0.36, 0.64))
        start = int(h * random.uniform(0.62, 0.84))
        self.dev.swipe(x, start, x + random.randint(-6, 6), start - dist,
                       random.randint(280, 520))
        return dist

    def tap_text(self, items, text: str, exact: bool = False) -> bool:
        it = self.find(items, text, exact=exact)
        if not it:
            return False
        self.tap_item(it)
        return True
