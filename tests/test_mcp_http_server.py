import json
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import mcp_http_server
from test_mcp_server import sample_report


class HttpTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.report_path = Path(self.tmp.name) / "report.json"
        self.report_path.write_text(json.dumps(sample_report(), ensure_ascii=False), encoding="utf-8")
        self.httpd = mcp_http_server.make_server("127.0.0.1", 0, str(self.report_path), token="test-token")
        self.port = self.httpd.server_address[1]
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.httpd.shutdown()
        self.httpd.server_close()
        self.tmp.cleanup()

    def request(self, path, payload=None, token=None):
        data = json.dumps(payload).encode() if payload is not None else None
        req = urllib.request.Request(f"http://127.0.0.1:{self.port}{path}", data=data, method="POST" if data else "GET")
        if data:
            req.add_header("Content-Type", "application/json")
        if token:
            req.add_header("Authorization", f"Bearer {token}")
        try:
            with urllib.request.urlopen(req, timeout=5) as resp:
                return resp.status, json.loads(resp.read().decode())
        except urllib.error.HTTPError as exc:
            return exc.code, json.loads(exc.read().decode())

    def test_health(self):
        status, payload = self.request("/health")
        self.assertEqual(status, 200)
        self.assertTrue(payload["ok"])

    def test_unauthorized_without_token(self):
        status, _ = self.request("/mcp", {"jsonrpc": "2.0", "id": 1, "method": "initialize"})
        self.assertEqual(status, 401)

    def test_authorized_get_site(self):
        status, payload = self.request(
            "/mcp",
            {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "get_site", "arguments": {}}},
            token="test-token",
        )
        self.assertEqual(status, 200)
        self.assertEqual(payload["result"]["structuredContent"]["score"], 80)

    def test_unknown_path_404(self):
        status, _ = self.request("/nope")
        self.assertEqual(status, 404)

    def test_get_mcp_405(self):
        status, payload = self.request("/mcp")
        self.assertEqual(status, 405)
        self.assertEqual(payload["error"]["code"], -32000)


if __name__ == "__main__":
    unittest.main()
