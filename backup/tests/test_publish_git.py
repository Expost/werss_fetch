import json
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backup" / "phone"))
from mobile import publish_git


class Handler(BaseHTTPRequestHandler):
    state = {"exists": False}
    seen = []

    def log_message(self, *a):
        pass

    def _send(self, code, obj):
        body = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        Handler.seen.append(("GET", self.path))
        if Handler.state["exists"]:
            self._send(200, {"sha": Handler.state["sha"]})
        else:
            self._send(404, {"message": "Not Found"})

    def do_PUT(self):
        n = int(self.headers.get("Content-Length") or 0)
        payload = json.loads(self.rfile.read(n))
        Handler.seen.append(("PUT", self.path, self.headers.get("Authorization"), payload))
        self._send(201, {"commit": {"sha": "abc123456789"}})


class PublishGitTests(unittest.TestCase):
    def setUp(self):
        Handler.state = {"exists": False}
        Handler.seen = []
        self.srv = HTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def tearDown(self):
        self.srv.shutdown()
        self.srv.server_close()

    def _cfg(self):
        return {"publish_enabled": True, "git_repo": "owner/repo", "git_token": "tok",
                "git_branch": "main", "git_path": "{name}.xml",
                "git_api_base": f"http://127.0.0.1:{self.srv.server_port}"}

    def test_creates_new_file_without_sha(self):
        feed = Path(tempfile.mkdtemp()) / "rss.xml"
        feed.write_text("<rss><channel><title>x</title></channel></rss>")
        logs = []
        publish_git.publish("测试", feed, logs.append, slug="test", config=self._cfg())
        self.assertTrue(any("GitHub 发布成功" in x for x in logs))
        method, path, auth, payload = Handler.seen[-1]
        self.assertEqual(method, "PUT")
        self.assertTrue(path.endswith("/%E6%B5%8B%E8%AF%95.xml"))
        self.assertEqual(auth, "Bearer tok")
        self.assertNotIn("sha", payload)
        self.assertEqual(payload["branch"], "main")

    def test_skips_when_remote_blob_matches(self):
        feed = Path(tempfile.mkdtemp()) / "rss.xml"
        feed.write_bytes(b"<rss/>")
        Handler.state = {"exists": True, "sha": publish_git.blob_sha(b"<rss/>")}
        logs = []
        publish_git.publish("测试", feed, logs.append, slug="test", config=self._cfg())
        self.assertTrue(any("GitHub 无变化" in x for x in logs))
        self.assertEqual([m[0] for m in Handler.seen], ["GET"])


if __name__ == "__main__":
    unittest.main()
