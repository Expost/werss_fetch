"""Optional remote OCR client.

Config fields in WERSS_HOME/config.json:
  remote_ocr_enabled: bool
  remote_ocr_url:     e.g. https://www.imatbk.com/ocr
  remote_ocr_token:   bearer token

The service accepts raw PNG/JPEG and returns:
  {"ok": true, "items": [{text,score,left,top,right,bottom}, ...]}

Any error returns None so LocalVision can fall back to local LiteOCR.
"""
from __future__ import annotations

import io
import json
import os
import urllib.error
import urllib.request
from pathlib import Path

from werss import ocr_lite


def _config() -> dict:
    home = Path(os.environ.get("WERSS_HOME", "/data/data/com.termux/files/home/werss_app"))
    try:
        return json.loads((home / "config.json").read_text(encoding="utf-8"))
    except Exception:
        return {}


def enabled() -> bool:
    cfg = _config()
    url = (cfg.get("remote_ocr_url") or "").strip()
    token = (cfg.get("remote_ocr_token") or "").strip()
    return bool(cfg.get("remote_ocr_enabled", False)) and bool(url) and bool(token)


def read(image) -> list[ocr_lite.Item] | None:
    cfg = _config()
    url = (cfg.get("remote_ocr_url") or "").strip()
    token = (cfg.get("remote_ocr_token") or "").strip()
    if not cfg.get("remote_ocr_enabled", False) or not url or not token:
        return None
    buf = io.BytesIO()
    image.save(buf, format="PNG", optimize=True)
    req = urllib.request.Request(
        url, data=buf.getvalue(), method="POST",
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "image/png",
            "User-Agent": "werss-ocr-client/1.0",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=25) as r:
            raw = r.read()
        obj = json.loads(raw)
        if not obj.get("ok"):
            raise RuntimeError(obj.get("error") or "not ok")
        out = []
        for it in obj.get("items") or []:
            text = str(it.get("text") or "").strip()
            if not text:
                continue
            out.append(ocr_lite.Item(
                text=text,
                score=float(it.get("score") or 0.0),
                left=int(it.get("left") or 0),
                top=int(it.get("top") or 0),
                right=int(it.get("right") or 0),
                bottom=int(it.get("bottom") or 0),
            ))
        return out
    except Exception as e:
        print(f"[remote-ocr] {type(e).__name__}: {e}", flush=True)
        return None
