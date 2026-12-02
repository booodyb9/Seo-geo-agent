import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import dashboard


SAMPLE = {
    "start_url": "https://example.com/",
    "scanned_at": "2026-12-02T00:00:00+00:00",
    "score": 69,
    "pages": [{
        "url": "https://example.com/",
        "final_url": "https://example.com/",
        "status": 200,
        "title": "عنوان <script>alert(1)</script>",
        "word_count": 200,
        "elapsed_s": 0.5,
    }],
    "issues": [{
        "type": "low_citability",
        "title_ar": "صفحات صعبة الاقتباس",
        "severity": "medium",
        "why_ar": "لأن البنية غير واضحة.",
        "urls": ["https://example.com/"],
        "evidence": ["https://example.com/ ← لا أسئلة"],
        "count": 1,
    }],
    "fixes": [{
        "id": "F1",
        "issue_type": "low_citability",
        "url": "https://example.com/",
        "before": "قبل",
        "after": "بعد",
        "copy_text": "بعد",
        "reason_ar": "راجع قبل النشر.",
        "status": "remaining",
    }],
    "geo_prompts": [{"prompt": "ما أفضل شركة؟", "source_url": "https://example.com/", "status": "to_track"}],
    "site_meta": {"robots_status": 200, "sitemap_status": 200, "llms_status": 404, "ai_bots_blocked": []},
}


class DashboardTests(unittest.TestCase):
    def setUp(self):
        self.html = dashboard.build_dashboard(SAMPLE)

    def test_rtl_and_score_present(self):
        self.assertIn('dir="rtl"', self.html)
        self.assertIn("69", self.html)

    def test_issue_and_fix_present(self):
        self.assertIn("صفحات صعبة الاقتباس", self.html)
        self.assertIn("F1", self.html)
        self.assertIn("المشكلة ما زالت موجودة", self.html)

    def test_site_text_is_escaped(self):
        self.assertNotIn("<script>alert(1)</script>", self.html)
        self.assertIn("&lt;script&gt;", self.html)

    def test_copy_buttons_present(self):
        self.assertIn("نسخ الإصلاح", self.html)
        self.assertIn("ما أفضل شركة؟", self.html)

    def test_empty_report_still_renders(self):
        html = dashboard.build_dashboard({})
        self.assertIn("لا مشاكل", html)


if __name__ == "__main__":
    unittest.main()
