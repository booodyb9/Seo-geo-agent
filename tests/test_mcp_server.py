import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import audit
import mcp_server


def sample_report():
    return {
        "start_url": "https://example.com/",
        "scanned_at": "2026-12-02T00:00:00+00:00",
        "score": 80,
        "pages": [{
            "url": "https://example.com/", "final_url": "https://example.com/", "status": 200,
            "elapsed_s": 0.2, "size_bytes": 100, "title": "عنوان", "description": "",
            "canonical": "", "robots_meta": "", "viewport": "width=device-width", "lang": "ar",
            "h1": ["عنوان رئيسي"], "h2": [], "images_total": 0, "images_missing_alt": [],
            "internal_links": [], "jsonld_count": 0, "has_faq_schema": False,
            "word_count": 100, "first_paragraph": "فقرة تعريفية كافية لوصف الخدمة المقدمة في هذه الصفحة للعملاء.", "error": "",
        }],
        "issues": [
            {"type": "missing_description", "title_ar": "صفحات بلا وصف", "severity": "high",
             "why_ar": "الوصف مهم.", "urls": ["https://example.com/"], "evidence": ["لا يوجد وصف"], "count": 1},
            {"type": "missing_structured_data", "title_ar": "بلا بيانات منظمة", "severity": "low",
             "why_ar": "تساعد جوجل.", "urls": ["https://example.com/"], "evidence": ["لا بيانات"], "count": 1},
        ],
        "fixes": [{
            "id": "F1", "issue_type": "missing_description", "url": "https://example.com/",
            "before": "لا يوجد وصف", "after": "وصف مقترح", "copy_text": "وصف مقترح",
            "reason_ar": "راجع قبل النشر.", "status": "proposed",
        }],
        "geo_prompts": [],
        "site_meta": {},
    }


class McpTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.report_path = Path(self.tmp.name) / "report.json"
        self.report_path.write_text(json.dumps(sample_report(), ensure_ascii=False), encoding="utf-8")
        self.server = mcp_server.SeoMcpServer(self.report_path)

    def tearDown(self):
        self.tmp.cleanup()

    def call(self, name, args=None, server=None):
        response = (server or self.server).handle({
            "jsonrpc": "2.0", "id": 1, "method": "tools/call",
            "params": {"name": name, "arguments": args or {}},
        })
        return response["result"]

    def test_initialize_and_tools_list(self):
        init = self.server.handle({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}})
        self.assertEqual(init["result"]["serverInfo"]["name"], "seo-geo-agent")
        listed = self.server.handle({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
        names = [tool["name"] for tool in listed["result"]["tools"]]
        self.assertEqual(names, ["get_site", "list_issues", "get_fix", "report_fix", "recheck_page"])
        for tool in listed["result"]["tools"]:
            self.assertTrue(tool["title"])
            for hint in ("readOnlyHint", "destructiveHint", "openWorldHint"):
                self.assertIsInstance(tool["annotations"][hint], bool)
        by_name = {tool["name"]: tool for tool in listed["result"]["tools"]}
        self.assertTrue(by_name["get_site"]["annotations"]["readOnlyHint"])
        self.assertFalse(by_name["report_fix"]["annotations"]["readOnlyHint"])
        self.assertTrue(by_name["recheck_page"]["annotations"]["openWorldHint"])

    def test_get_site(self):
        result = self.call("get_site")
        self.assertFalse(result["isError"])
        self.assertEqual(result["structuredContent"]["score"], 80)

    def test_list_issues_free_plan_first_only(self):
        free = mcp_server.SeoMcpServer(self.report_path, plan="free")
        result = self.call("list_issues", server=free)
        self.assertEqual(len(result["structuredContent"]["issues"]), 1)

    def test_get_fix_existing(self):
        result = self.call("get_fix", {"fix_id": "F1"})
        self.assertEqual(result["structuredContent"]["fix"]["id"], "F1")
        self.assertTrue(result["structuredContent"]["steps"])

    def test_get_fix_on_demand_generates_and_saves(self):
        result = self.call("get_fix", {"issue_type": "missing_structured_data"})
        self.assertFalse(result["isError"])
        saved = json.loads(self.report_path.read_text(encoding="utf-8"))
        self.assertEqual(len(saved["fixes"]), 2)

    def test_report_fix_updates_status(self):
        result = self.call("report_fix", {"fix_id": "F1", "summary": "أضفت الوصف", "changed_files": ["index.html"]})
        self.assertEqual(result["structuredContent"]["fix"]["status"], "applied")
        saved = json.loads(self.report_path.read_text(encoding="utf-8"))
        self.assertEqual(saved["fixes"][0]["agent_report"]["summary"], "أضفت الوصف")

    def test_recheck_verified_with_fixed_html(self):
        fixed_html = '<html><head><title>t</title><meta name="description" content="وصف"></head><body></body></html>'
        with patch.object(audit, "fetch", return_value=(200, "https://example.com/", fixed_html, 0.1, 100, "")):
            result = self.call("recheck_page", {"fix_id": "F1"})
        self.assertTrue(result["structuredContent"]["fixed"])
        saved = json.loads(self.report_path.read_text(encoding="utf-8"))
        self.assertEqual(saved["fixes"][0]["status"], "verified")

    def test_recheck_remaining_with_broken_html(self):
        broken_html = "<html><head><title>t</title></head><body></body></html>"
        with patch.object(audit, "fetch", return_value=(200, "https://example.com/", broken_html, 0.1, 100, "")):
            result = self.call("recheck_page", {"fix_id": "F1"})
        self.assertFalse(result["structuredContent"]["fixed"])

    def test_unknown_fix_is_error(self):
        result = self.call("get_fix", {"fix_id": "F99"})
        self.assertTrue(result["isError"])

    def test_unknown_method_is_jsonrpc_error(self):
        response = self.server.handle({"jsonrpc": "2.0", "id": 9, "method": "nope"})
        self.assertEqual(response["error"]["code"], -32601)


if __name__ == "__main__":
    unittest.main()
