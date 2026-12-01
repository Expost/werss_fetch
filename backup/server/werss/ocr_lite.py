"""只用 numpy + onnxruntime + PIL 的 OCR，给手机端（Termux 没有 cv2）用。

和 RapidOCR 的差别：
  - 文本框用连通域 + 轴对齐外接框，不做 minAreaRect（界面文字都是水平的）
  - 不做方向分类（0/180 度），UI 截图里没有倒置文字
  - CTC 贪心解码，字表从 onnx 模型的 metadata 里读
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import onnxruntime as ort
from PIL import Image

try:                      # APK 里不带 scipy；Termux 里保留原路径
    from scipy import ndimage
except Exception:         # pragma: no cover - 取决于运行环境
    ndimage = None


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


def _norm(img: np.ndarray) -> np.ndarray:
    x = img.astype(np.float32) / 255.0
    x = (x - 0.5) / 0.5
    return np.transpose(x, (2, 0, 1))[None, ...]


_default: "LiteOCR | None" = None


def set_models(det_path: str, rec_path: str, **kw) -> None:
    global _default
    _default = LiteOCR(det_path, rec_path, **kw)


def read(img):
    if _default is None:
        raise RuntimeError("lite OCR 未初始化，先调 set_models()")
    return _default(img)


def _label_boxes(prob: np.ndarray, text_thresh: float,
                 box_thresh: float, unclip: float,
                 sx: float, sy: float, w: int, h: int
                 ) -> list[tuple[int, int, int, int]]:
    """不依赖 scipy 的 8 连通域检测框。

    按行取连续 True 段，段与上一行重叠/相邻的段做 union-find。
    最后对每个连通域取外接框、面积均值和 unclip，结果与 ndimage.label + find_objects 对齐。
    """
    bitmap = prob > text_thresh
    bh, bw = bitmap.shape
    parent: list[int] = []
    bbox: list[list[int]] = []       # minx, miny, maxx, maxy (inclusive)

    def find(a: int) -> int:
        while parent[a] != a:
            parent[a] = parent[parent[a]]
            a = parent[a]
        return a

    def union(a: int, b: int) -> None:
        ra, rb = find(a), find(b)
        if ra == rb:
            return
        parent[rb] = ra
        x0, y0, x1, y1 = bbox[ra]
        u0, v0, u1, v1 = bbox[rb]
        bbox[ra] = [min(x0, u0), min(y0, v0), max(x1, u1), max(y1, v1)]

    prev: list[tuple[int, int, int]] = []
    for y in range(bh):
        row = bitmap[y].astype(np.int8)
        if not row.any():
            prev = []
            continue
        d = np.diff(np.concatenate((np.array([0], np.int8), row, np.array([0], np.int8))))
        starts = np.flatnonzero(d == 1)
        ends = np.flatnonzero(d == -1) - 1
        cur: list[tuple[int, int, int]] = []
        for s, e in zip(starts.tolist(), ends.tolist()):
            node = len(parent)
            parent.append(node)
            bbox.append([s, y, e, y])
            for ps, pe, pn in prev:
                if ps > e + 1:
                    break
                if pe >= s - 1:
                    union(node, pn)
            cur.append((s, e, node))
        prev = cur

    boxes = []
    for i in range(len(parent)):
        if find(i) != i:
            continue
        x0, y0, x1, y1 = bbox[i]
        cw, ch = x1 - x0 + 1, y1 - y0 + 1
        if ch < 4 or cw < 4:
            continue
        patch = prob[y0:y1 + 1, x0:x1 + 1]
        if float(patch.mean()) < box_thresh:
            continue
        d = cw * ch * unclip / max(2 * (cw + ch), 1)
        bx0 = int((x0 - d) * sx); bx1 = int((x1 + 1 + d) * sx)
        by0 = int((y0 - d) * sy); by1 = int((y1 + 1 + d) * sy)
        boxes.append((max(0, bx0), max(0, by0), min(w, bx1), min(h, by1)))
    return boxes


class LiteOCR:
    def __init__(self, det_path: str, rec_path: str, threads: int = 4,
                 det_side: int = 736, text_thresh: float = 0.3,
                 box_thresh: float = 0.5, unclip: float = 1.6):
        so = ort.SessionOptions()
        so.intra_op_num_threads = threads
        so.inter_op_num_threads = 1
        self.det = ort.InferenceSession(det_path, sess_options=so,
                                        providers=["CPUExecutionProvider"])
        self.rec = ort.InferenceSession(rec_path, sess_options=so,
                                        providers=["CPUExecutionProvider"])
        meta = self.rec.get_modelmeta().custom_metadata_map
        # metadata 里没有 blank，class k 对应 raw[k-1]，前面补一个空串对齐
        self.chars = [""] + meta["character"].split("\n") + [" "]   # 末尾补空格类
        self.det_side = det_side
        self.text_thresh = text_thresh
        self.box_thresh = box_thresh
        self.unclip = unclip

    # ---------- 检测 ----------
    def _detect(self, img: Image.Image) -> list[tuple[int, int, int, int]]:
        w, h = img.size
        scale = self.det_side / min(w, h)
        nw = max(32, int(round(w * scale / 32)) * 32)
        nh = max(32, int(round(h * scale / 32)) * 32)
        canvas = np.zeros((nh, nw, 3), dtype=np.uint8)
        small = np.array(img.resize((nw, nh), Image.BILINEAR))
        canvas[:, :, :] = small

        prob = self.det.run(None, {"x": _norm(canvas)})[0][0, 0]
        sx, sy = w / nw, h / nh
        if ndimage is None:
            boxes = _label_boxes(prob, self.text_thresh, self.box_thresh,
                                 self.unclip, sx, sy, w, h)
            return self._merge(boxes)

        bitmap = prob > self.text_thresh
        labels, n = ndimage.label(bitmap, structure=np.ones((3, 3), dtype=int))
        if n == 0:
            return []

        boxes = []
        for sl in ndimage.find_objects(labels):
            if sl is None:
                continue
            ys, xs = sl
            bh, bw = ys.stop - ys.start, xs.stop - xs.start
            if bh < 4 or bw < 4:
                continue
            patch = prob[ys, xs]
            if float(patch.mean()) < self.box_thresh:
                continue
            # unclip：按面积/周长估算外扩距离
            d = bw * bh * self.unclip / max(2 * (bw + bh), 1)
            x0 = int((xs.start - d) * sx); x1 = int((xs.stop + d) * sx)
            y0 = int((ys.start - d) * sy); y1 = int((ys.stop + d) * sy)
            boxes.append((max(0, x0), max(0, y0), min(w, x1), min(h, y1)))
        return self._merge(boxes)

    @staticmethod
    def _merge(boxes: list[tuple[int, int, int, int]]) -> list[tuple[int, int, int, int]]:
        """同一行的碎片合并（连通域被切割时会出现）。"""
        boxes = sorted(boxes, key=lambda b: (b[1], b[0]))
        out: list[tuple[int, int, int, int]] = []
        for b in boxes:
            if out:
                p = out[-1]
                overlap = min(p[3], b[3]) - max(p[1], b[1])
                minh = min(p[3] - p[1], b[3] - b[1])
                gap = b[0] - p[2]
                if minh > 0 and overlap > 0.6 * minh and -5 < gap < 0.9 * minh:
                    out[-1] = (p[0], min(p[1], b[1]), max(p[2], b[2]), max(p[3], b[3]))
                    continue
            out.append(b)
        return out

    # ---------- 识别 ----------
    def _recognize(self, crop: np.ndarray) -> tuple[str, float]:
        h, w = crop.shape[:2]
        if h < 2 or w < 2:
            return "", 0.0
        nw = max(1, int(round(w * 48 / h)))
        nw = min(nw, 320)
        im = Image.fromarray(crop).resize((nw, 48), Image.BILINEAR)
        arr = np.zeros((48, 320, 3), dtype=np.uint8)
        arr[:, :nw, :] = np.array(im)
        pred = self.rec.run(None, {"x": _norm(arr)})[0][0]

        idx = pred.argmax(axis=1)
        prob = pred.max(axis=1)
        chars, confs = [], []
        prev = -1
        for i, k in enumerate(idx):
            if k != prev and k > 0 and k < len(self.chars):
                chars.append(self.chars[k])
                confs.append(float(prob[i]))
            prev = k
        return "".join(chars), (sum(confs) / len(confs) if confs else 0.0)

    def __call__(self, img: Image.Image) -> list[Item]:
        arr = np.array(img.convert("RGB"))
        items: list[Item] = []
        for (x0, y0, x1, y1) in self._detect(img):
            if x1 - x0 < 6 or y1 - y0 < 6:
                continue
            text, score = self._recognize(arr[y0:y1, x0:x1])
            if text:
                items.append(Item(text, score, x0, y0, x1, y1))
        return items
