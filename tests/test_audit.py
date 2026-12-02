import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import audit


BROKEN_HTML = """
<html><head><title>خدمة زجاج</title></head><body>
<h1>تركيب زجاج سيكوريت في الرياض</h1>
<p>نركب زجاج سيكوريت للواجهات والشاورات والقواطع بقياسات دقيقة وتشطيب نظيف يناسب البيوت والمحلات والمكاتب في الرياض.</p>
<img src="/img/shower.jpg">
</body></html>
"""

FIXED_HTML = """
<html lang="ar"><head><title>تركيب زجاج سيكوريت في الرياض</title>
<meta name="description" content="تركيب زجاج سيكوريت للواجهات والشاورات والقواطع في الرياض بقياسات دقيقة وتشطيب نظيف.">
<meta name="viewport" content="width=device-width, initial-scale=1">
<link rel="canonical" href="https://example.com/service">
<script type="application/ld+json">{"@context":"https://schema.org","@type":"FAQPage"}</script>
</head><body>
<h1>تركيب زجاج سيكوريت في الرياض</h1>
<h2>ما سماكات الزجاج المتاحة؟</h2><p>تتوفر سماكات متعددة حسب الاستخدام ومكان التركيب.</p>
<h2>كيف يتم التركيب؟</h2><p>نقيس المكان أولا ثم نصنع الزجاج بالمقاس ونركبه بعناية.</p>
<img src="/img/shower.jpg" alt="شاور زجاج سيكوريت">
</body></html>
"""


def site_with(pages, robots_text="User-agent: *\nAllow: /\nSitemap: https://example.com/sitemap.xml\n"):
    return {
        "start_url": "https://example.com/",
        "origin": "https://example.com",
        "pages": pages,
        "robots_status": 200,
        "robots_text": robots_text,
        "robots_error": "",
        "sitemap_status": 200,
        "sitemap_text": "",
        "llms_status": 200,
    }


class AuditTests(unittest.TestCase):
    def test_missing_description_and_alt_detected_with_fix(self):
        page = audit.parse_html_string("https://example.com/service", BROKEN_HTML)
        issues = audit.audit(site_with([page]))
        types = {issue.type for issue in issues}
        self.assertIn("missing_description", types)
        self.assertIn("images_missing_alt", types)
        fixes = audit.generate_fixes([page], issues)
        self.assertTrue(fixes)
        self.assertEqual(fixes[0].status, "proposed")
        self.assertIn("سيكوريت", fixes[0].after)

    def test_recheck_passes_after_fix(self):
        broken = audit.parse_html_string("https://example.com/service", BROKEN_HTML)
        fixed = audit.parse_html_string("https://example.com/service", FIXED_HTML)
        self.assertFalse(audit.check_issue_on_page(broken, "missing_description"))
        self.assertTrue(audit.check_issue_on_page(fixed, "missing_description"))
        self.assertTrue(audit.check_issue_on_page(fixed, "images_missing_alt"))
        self.assertTrue(audit.check_issue_on_page(fixed, "low_citability"))

    def test_duplicate_title_detected(self):
        first = audit.parse_html_string("https://example.com/a", FIXED_HTML)
        second = audit.parse_html_string("https://example.com/b", FIXED_HTML)
        issues = audit.audit(site_with([first, second]))
        self.assertIn("duplicate_title", {issue.type for issue in issues})

    def test_robots_blocks_ai_detected(self):
        page = audit.parse_html_string("https://example.com/service", FIXED_HTML)
        robots = "User-agent: GPTBot\nDisallow: /\n"
        issues = audit.audit(site_with([page], robots_text=robots))
        self.assertIn("robots_blocks_ai", {issue.type for issue in issues})

    def test_geo_prompts_generated(self):
        page = audit.parse_html_string("https://example.com/service", FIXED_HTML)
        prompts = audit.geo_prompts([page])
        self.assertTrue(prompts)
        self.assertIn("سيكوريت", prompts[0]["prompt"])


if __name__ == "__main__":
    unittest.main()
