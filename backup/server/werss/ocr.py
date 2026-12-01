"""RapidOCR 封装。

模型加载约 4~5 秒，进程内只加载一次。单帧 1080x2160 在 Celeron N2940 上约 16~20 秒，
所以：能裁就裁，能少调用就少调用，绝不放进逐帧循环。
"""
from __future__ import annotations

import warnings
from dataclasses import dataclass

import numpy as np
from PIL import Image

warnings.filterwarnings("ignore")

_engine = None
_backend = "rapid"
_lite = None
_lite_paths: tuple[str, str] | None = None


def set_backend(name: str, det: str | None = None, rec: str | None = None) -> None:
    """切换 OCR 后端：rapid（cv2 全家桶 / 准）或 lite（纯 numpy / 快）。"""
    global _backend, _lite_paths
    _backend = name
    if name == "lite" and not _lite_paths:
        from pathlib import Path
        import rapidocr_onnxruntime as pkg
        models = Path(pkg.__file__).parent / "models"
        _lite_paths = (str(models / "ch_PP-OCRv4_det_infer.onnx"),
                       str(models / "ch_PP-OCRv4_rec_infer.onnx"))
    if det and rec:
        _lite_paths = (det, rec)


@dataclass
class Item:
    text: str
    score: float
    left: int
    top: int
    right: int
    bottom: int

    @property
    def cx(self) -> int:
        return (self.left + self.right) // 2

    @property
    def cy(self) -> int:
        return (self.top + self.bottom) // 2

    @property
    def height(self) -> int:
        return self.bottom - self.top

    def __repr__(self) -> str:
        return f"Item({self.text!r}, ({self.cx},{self.cy}), {self.score:.2f})"


def engine():
    global _engine
    if _engine is None:
        from rapidocr_onnxruntime import RapidOCR
        _engine = RapidOCR()
    return _engine


def read(image) -> list[Item]:
    """image: PIL.Image 或 numpy 数组。"""
    if _backend == "lite":
        global _lite
        if _lite is None:
            from .ocr_lite import LiteOCR
            assert _lite_paths
            _lite = LiteOCR(*_lite_paths)
        pil = image if hasattr(image, "convert") else Image.fromarray(image)
        return _lite(pil.convert("RGB"))

    if hasattr(image, "convert"):
        arr = np.array(image.convert("RGB"))
    else:
        arr = image
    res, _ = engine()(arr)
    items: list[Item] = []
    for box, text, score in (res or []):
        xs = [float(p[0]) for p in box]
        ys = [float(p[1]) for p in box]
        items.append(Item(
            text=str(text).strip(),
            score=float(score),
            left=int(min(xs)), top=int(min(ys)),
            right=int(max(xs)), bottom=int(max(ys)),
        ))
    return items
