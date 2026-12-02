#!/usr/bin/env python3
"""Small RSS origin for stock.213312.xyz.

GET /                     -> HTML index
GET /feeds.json           -> manifest
GET /feed/<slug>.xml      -> RSS
GET /health               -> health JSON
POST /api/feeds/<slug>?name=微信公众号
    Authorization: Bearer <WERSS_TOKEN>
    body: RSS XML

Runs behind Caddy on 127.0.0.1:3388. No external dependencies.
"""
from __future__ import annotations

import html
import json
import os
import re
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse

DATA = Path(os.environ.get("WERSS_FEEDS_DIR", "/home/lighthouse/werss-feed/data"))
TOKEN = os.environ.get("WERSS_TOKEN", "")
PORT = int(os.environ.get("WERSS_PORT", "3388"))
MAX_BODY = 5 * 1024 * 1024
SLUG = re.compile(r"^[a-z0-9][a-z0-9_-]{0,31}$")
LOCK = threading.Lock()


def load_manifest() -> list[dict]:
    try:
        raw = json.loads((DATA / "manifest.json").read_text(encoding="utf-8"))
        return raw if isinstance(raw, list) else []
    except (OSError, ValueError):
        return []


def save_manifest(items: list[dict]) -> None:
    DATA.mkdir(parents=True, exist_ok=True)
    tmp = DATA / "manifest.json.tmp"
    tmp.write_text(json.dumps(items, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, DATA / "manifest.json")


def feed_title(xml: str, fallback: str) -> str:
    m = re.search(r"<channel[\s>][\s\S]*?<title[^>]*>([\s\S]*?)</title>", xml, re.I)
    if not m:
        return fallback[:80]
    text = re.sub(r"<[^>]+>", "", m.group(1))
    text = html.unescape(text).strip()
    return text[:80] or fallback[:80]


def esc(s: str) -> str:
    return html.escape(str(s or ""), quote=True)


def fmt(iso: str) -> str:
    try:
        t = time.strptime(iso[:19], "%Y-%m-%dT%H:%M:%S")
        return time.strftime("%Y-%m-%d %H:%M UTC", t)
    except (TypeError, ValueError):
        return iso or ""


class Handler(BaseHTTPRequestHandler):
    server_version = "werss-feed/1.0"

    def log_message(self, fmt_: str, *args) -> None:
        print(f"{self.address_string()} {fmt_ % args}", flush=True)

    def _send(self, code: int, body: bytes, ctype: str, cache: str = "no-store") -> None:
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", cache)
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def _json(self, obj: dict, code: int = 200) -> None:
        self._send(code, json.dumps(obj, ensure_ascii=False).encode(), "application/json; charset=utf-8")

    def do_GET(self) -> None:
        path = unquote(urlparse(self.path).path)
        if path == "/health":
            self._json({"ok": True})
            return
        if path == "/feeds.json":
            self._send(200, json.dumps(load_manifest(), ensure_ascii=False).encode(),
                       "application/json; charset=utf-8")
            return
        if path == "/":
            items = load_manifest()
            rows = "".join(
                f'<li><a href="/feed/{esc(f.get("slug"))}.xml">{esc(f.get("name"))}</a>'
                f'<span>{esc(fmt(f.get("updated")))} · {round((f.get("bytes") or 0) / 1024)} KB</span></li>'
                for f in sorted(items, key=lambda x: x.get("name") or "")
            )
            body = f"""<!doctype html><html lang="zh"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>公众号 RSS</title>
<style>body{{font:16px/1.6 system-ui,sans-serif;max-width:760px;margin:40px auto;padding:0 16px;background:#111;color:#eee}}
a{{color:#8ec5ff}}li{{margin:10px 0;display:flex;justify-content:space-between;gap:12px;border-bottom:1px solid #333;padding-bottom:8px}}
span{{color:#888;font-size:13px;white-space:nowrap}}</style>
<h1>公众号 RSS</h1><ul>{rows or "<li>还没有源</li>"}</ul></html>""".encode()
            self._send(200, body, "text/html; charset=utf-8", "public, max-age=60")
            return
        if path.startswith("/feed/") and path.endswith(".xml"):
            slug = path[len("/feed/"):-4]
            if not SLUG.fullmatch(slug):
                self._json({"error": "bad slug"}, 400)
                return
            try:
                body = (DATA / f"{slug}.xml").read_bytes()
            except OSError:
                self._json({"error": "not found"}, 404)
                return
            self._send(200, body, "application/rss+xml; charset=utf-8", "public, max-age=60")
            return
        self._json({"error": "not found"}, 404)

    def do_POST(self) -> None:
        parsed = urlparse(self.path)
        if not parsed.path.startswith("/api/feeds/"):
            self._json({"error": "not found"}, 404)
            return
        expected = "Bearer " + TOKEN
        got = self.headers.get("Authorization") or ""
        if not TOKEN or not hmac_compare(got, expected):
            self._json({"error": "unauthorized"}, 401)
            return
        slug = unquote(parsed.path[len("/api/feeds/"):]).removesuffix(".xml")
        if not SLUG.fullmatch(slug):
            self._json({"error": "bad slug"}, 400)
            return
        length = int(self.headers.get("Content-Length") or 0)
        if length <= 0 or length > MAX_BODY:
            self._json({"error": "bad length"}, 413 if length > MAX_BODY else 400)
            return
        body = self.rfile.read(length)
        if len(body) > MAX_BODY:
            self._json({"error": "too large"}, 413)
            return
        try:
            text = body.decode("utf-8")
        except UnicodeDecodeError:
            self._json({"error": "not utf-8"}, 400)
            return
        head = text.lstrip()[:200].lower()
        if not (head.startswith("<?xml") or head.startswith("<rss")):
            self._json({"error": "not xml"}, 400)
            return
        if re.search(r"<!doctype|<!entity", text, re.I):
            self._json({"error": "doctype forbidden"}, 400)
            return
        if not re.search(r"<rss[\s>]", text, re.I) or not re.search(r"<channel[\s>]", text, re.I):
            self._json({"error": "not rss"}, 400)
            return

        query = parse_qs(parsed.query)
        fallback = slug
        name = (query.get("name") or [fallback])[0][:80] or fallback
        DATA.mkdir(parents=True, exist_ok=True)
        with LOCK:
            prev = b""
            try:
                prev = (DATA / f"{slug}.xml").read_bytes()
            except OSError:
                pass
            if prev == body:
                self._json({"ok": True, "unchanged": True})
                return
            tmp = DATA / f".{slug}.xml.tmp"
            tmp.write_bytes(body)
            os.replace(tmp, DATA / f"{slug}.xml")
            items = [x for x in load_manifest() if x.get("slug") != slug]
            items.append({
                "slug": slug,
                "name": name or feed_title(text, slug),
                "updated": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                "bytes": len(body),
            })
            items.sort(key=lambda x: x.get("name") or "")
            save_manifest(items)
        self._json({"ok": True, "bytes": len(body)})


def hmac_compare(a: str, b: str) -> bool:
    # Constant-time compare without importing hmac (simple, same length).
    if len(a) != len(b):
        return False
    out = 0
    for x, y in zip(a.encode(), b.encode()):
        out |= x ^ y
    return out == 0


def main() -> None:
    if not TOKEN:
        raise SystemExit("WERSS_TOKEN is required")
    DATA.mkdir(parents=True, exist_ok=True)
    server = ThreadingHTTPServer(("127.0.0.1", PORT), Handler)
    print(f"werss-feed listening on 127.0.0.1:{PORT}, data={DATA}", flush=True)
    server.serve_forever()


if __name__ == "__main__":
    main()
