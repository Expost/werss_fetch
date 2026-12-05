#!/usr/bin/env python3
"""Small OCR HTTP service backed by RapidOCR.

POST /ocr with raw PNG/JPEG body and Authorization: Bearer <token>
returns {"ok": true, "items": [{text,score,left,top,right,bottom}], "elapsed_ms": n}
GET /health returns {"ok": true}
"""
from __future__ import annotations

import io
import json
import os
import time
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import numpy as np
from PIL import Image
from rapidocr_onnxruntime import RapidOCR

TOKEN = os.environ.get("WERSS_OCR_TOKEN", "")
PORT = int(os.environ.get("WERSS_OCR_PORT", "3390"))
BIND = os.environ.get("WERSS_OCR_BIND", "127.0.0.1")
MAX_BODY = 12 * 1024 * 1024
ENGINE = RapidOCR()
LOCK = threading.Lock()


class Handler(BaseHTTPRequestHandler):
    server_version = "werss-ocr/1.0"

    def log_message(self, fmt, *args):
        print(f"{self.address_string()} {fmt % args}", flush=True)

    def _json(self, code, obj):
        body = json.dumps(obj, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def do_GET(self):
        if self.path.rstrip("/") == "/health":
            self._json(200, {"ok": True})
        else:
            self._json(404, {"error": "not found"})

    def do_POST(self):
        if self.path.rstrip("/") not in ("/ocr", "/"):
            self._json(404, {"error": "not found"})
            return
        got = self.headers.get("Authorization") or ""
        expected = "Bearer " + TOKEN
        if not TOKEN or len(got) != len(expected):
            self._json(401, {"error": "unauthorized"})
            return
        diff = 0
        for a, b in zip(got.encode(), expected.encode()):
            diff |= a ^ b
        if diff:
            self._json(401, {"error": "unauthorized"})
            return
        try:
            n = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            self._json(400, {"error": "bad length"})
            return
        if n <= 0 or n > MAX_BODY:
            self._json(413 if n > MAX_BODY else 400, {"error": "bad length"})
            return
        raw = self.rfile.read(n)
        try:
            img = Image.open(io.BytesIO(raw)).convert("RGB")
        except Exception as e:
            self._json(400, {"error": f"bad image: {e}"})
            return
        t0 = time.perf_counter()
        with LOCK:
            res, _ = ENGINE(np.array(img))
        elapsed = int((time.perf_counter() - t0) * 1000)
        items = []
        for box, text, score in (res or []):
            try:
                xs = [float(p[0]) for p in box]
                ys = [float(p[1]) for p in box]
            except Exception:
                continue
            items.append({
                "text": str(text).strip(),
                "score": float(score),
                "left": int(min(xs)), "top": int(min(ys)),
                "right": int(max(xs)), "bottom": int(max(ys)),
            })
        self._json(200, {"ok": True, "items": items, "elapsed_ms": elapsed})


def main():
    if not TOKEN:
        raise SystemExit("WERSS_OCR_TOKEN is required")
    print(f"werss-ocr listening on {BIND}:{PORT}", flush=True)
    ThreadingHTTPServer((BIND, PORT), Handler).serve_forever()


if __name__ == "__main__":
    main()
