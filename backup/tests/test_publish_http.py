import json
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backup" / "phone"))
sys.path.insert(0, str(ROOT / "backup" / "server"))
from mobile.publish import publish


class Handler(BaseHTTPRequestHandler):
    seen = {}
    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        Handler.seen = {
            "path": self.path,
            "auth": self.headers.get("Authorization"),
            "body": self.rfile.read(n),
        }
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b'{"ok":true}')
    def log_message(self, *a):
        pass


class PublishTests(unittest.TestCase):
    def test_http_publish_headers_and_body(self):
        srv = HTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        feed = Path(tempfile.mkdtemp()) / "feed" / "guoke" / "rss.xml"
        feed.parent.mkdir(parents=True)
        feed.write_text('<?xml version="1.0"?><rss><channel><title>果壳</title></channel></rss>')
        cfg = {"publish_enabled": True,
               "publish_url": f"http://127.0.0.1:{srv.server_port}/api/feeds",
               "publish_token": "secret"}
        logs = []
        try:
            publish("果壳", feed, logs.append, slug="guoke", config=cfg)
        finally:
            srv.shutdown()
            srv.server_close()
        self.assertEqual(Handler.seen["auth"], "Bearer secret")
        self.assertTrue(Handler.seen["path"].startswith("/api/feeds/guoke?name="))
        self.assertIn(b"<rss>", Handler.seen["body"])
        self.assertTrue(any("发布成功" in x for x in logs))

    def test_disabled_skips_without_request(self):
        feed = Path(tempfile.mkdtemp()) / "rss.xml"
        feed.write_text("<rss/>")
        logs = []
        publish("x", feed, logs.append, slug="x", config={"publish_enabled": False})
        self.assertTrue(any("publish_enabled=false" in x for x in logs))


if __name__ == "__main__":
    unittest.main()
