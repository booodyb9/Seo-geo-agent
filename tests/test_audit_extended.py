import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import audit


def page(url, html):
    return audit.parse_html_string(url, html)


def site_with(pages, robots_text="User-agent: *\nAllow: /\n", sitemap_status=200, llms_status=200):
    return {
        "start_url": "https://example.com/",
        "origin": "https://example.com",
        "pages": pages,
        "robots_status": 200,
        "robots_text": robots_text,
        "robots_error": "",
        "sitemap_status": sitemap_status,
        "sitemap_text": "",
        "llms_status": llms_status,
    }


GOOD = """
<html lang="ar"><head><title>تركيب زجاج في الرياض</title>
<meta name="description" content="تركيب زجاج سيكوريت وواجهات وشاورات في الرياض بقياسات دقيقة.">
<meta name="viewport" content="width=device-width, initial-scale=1">
<link rel="canonical" href="https://example.com/service">
<script type="application/ld+json">{"@type":"FAQPage"}</script></head>
<body><h1>تركيب زجاج في الرياض</h1>
<h2>ما السماكات؟</h2><p>سماكات متعددة حسب الاستخدام ومكان التركيب ونوع الزجاج المطلوب.</p>
<h2>كيف يتم التركيب؟</h2><p>نقيس ثم نصنع ثم نركب بعناية مع تشطيب نظيف ومراجعة نهائية.</p>
<img src="/a.jpg" alt="واجهة زجاج"></body></html>
"""

BARE = "<html><head></head><body><p>نص قصير.</p></body></html>"


class ExtendedTests(unittest.TestCase):
    def types(self, pages, **kwargs):
        return {issue.type for issue in audit.audit(site_with(pages, **kwargs))}

    def test_good_page_has_no_high_issues(self):
        issues = audit.audit(site_with([page("https://example.com/service", GOOD)]))
        self.assertFalse([i for i in issues if i.severity == "high"])

    def test_missing_title_detected(self):
        self.assertIn("missing_title", self.types([page("https://example.com/x", BARE)]))

    def test_missing_h1_detected(self):
        self.assertIn("missing_h1", self.types([page("https://example.com/x", BARE)]))

    def test_missing_viewport_detected(self):
        self.assertIn("missing_viewport", self.types([page("https://example.com/x", BARE)]))

    def test_missing_canonical_detected(self):
        self.assertIn("missing_canonical", self.types([page("https://example.com/x", BARE)]))

    def test_missing_structured_data_detected(self):
        self.assertIn("missing_structured_data", self.types([page("https://example.com/x", BARE)]))

    def test_thin_content_detected(self):
        self.assertIn("thin_content", self.types([page("https://example.com/x", BARE)]))

    def test_low_citability_detected_on_bare(self):
        self.assertIn("low_citability", self.types([page("https://example.com/x", BARE)]))

    def test_title_too_long_detected(self):
        html = GOOD.replace("تركيب زجاج في الرياض", "تركيب زجاج سيكوريت وواجهات وأبواب وقواطع وشاورات ومرايا ودرابزين في الرياض بسرعة")
        self.assertIn("title_too_long", self.types([page("https://example.com/x", html)]))

    def test_description_too_long_detected(self):
        html = GOOD.replace(
            "تركيب زجاج سيكوريت وواجهات وشاورات في الرياض بقياسات دقيقة.",
            "تركيب زجاج سيكوريت وواجهات وشاورات وقواطع وأبواب ومرايا ودرابزين في الرياض بقياسات دقيقة وتشطيب نظيف وخدمة سريعة للبيوت والمحلات والمكاتب والفلل والشركات في جميع الأحياء مع متابعة كاملة.",
        )
        self.assertIn("description_too_long", self.types([page("https://example.com/x", html)]))

    def test_duplicate_description_detected(self):
        first = page("https://example.com/a", GOOD)
        second = page("https://example.com/b", GOOD.replace("تركيب زجاج في الرياض</title>", "خدمة أخرى في الرياض</title>"))
        self.assertIn("duplicate_description", self.types([first, second]))

    def test_multiple_h1_detected(self):
        html = GOOD.replace("</body>", "<h1>عنوان ثان</h1></body>")
        self.assertIn("multiple_h1", self.types([page("https://example.com/x", html)]))

    def test_slow_response_detected(self):
        slow = page("https://example.com/x", GOOD)
        slow.elapsed_s = 4.0
        self.assertIn("slow_response", self.types([slow]))

    def test_http_error_detected(self):
        broken = page("https://example.com/x", GOOD)
        broken.status = 404
        broken.error = "HTTP 404"
        self.assertIn("http_error", self.types([broken]))

    def test_missing_sitemap_detected(self):
        self.assertIn("missing_sitemap", self.types([page("https://example.com/x", GOOD)], sitemap_status=404))

    def test_missing_llms_detected(self):
        self.assertIn("missing_llms_txt", self.types([page("https://example.com/x", GOOD)], llms_status=404))

    def test_robots_allow_ai_not_blocked(self):
        self.assertEqual(audit.robots_blocks_ai("User-agent: GPTBot\nAllow: /\n"), [])

    def test_robots_blocks_multiple_ai(self):
        blocked = audit.robots_blocks_ai("User-agent: GPTBot\nDisallow: /\nUser-agent: ClaudeBot\nDisallow: /\n")
        self.assertEqual(blocked, ["ClaudeBot", "GPTBot"])

    def test_evidence_not_duplicated_for_same_url(self):
        issues = {}
        audit.add_issue(issues, "x", "مشكلة", "high", "سبب", "https://example.com/a", "دليل")
        audit.add_issue(issues, "x", "مشكلة", "high", "سبب", "https://example.com/a", "دليل")
        self.assertEqual(issues["x"].count, 1)
        self.assertEqual(len(issues["x"].evidence), 1)

    def test_score_bounds(self):
        self.assertEqual(audit.score([], 1), 100)
        many = [audit.Issue(type=f"t{i}", title_ar="t", severity="high", why_ar="w", urls=["u"] * 5) for i in range(20)]
        self.assertEqual(audit.score(many, 5), 0)

    def test_fix_for_missing_title(self):
        p = page("https://example.com/x", BARE.replace("<p>نص قصير.</p>", "<h1>خدمة زجاج</h1><p>نص.</p>"))
        issues = audit.audit(site_with([p]))
        fixes = audit.generate_fixes([p], issues)
        self.assertTrue(any(f.issue_type == "missing_title" for f in fixes))

    def test_fix_for_structured_data_is_valid_json(self):
        p = page("https://example.com/x", GOOD.replace('<script type="application/ld+json">{"@type":"FAQPage"}</script>', ""))
        issues = audit.audit(site_with([p]))
        fixes = audit.generate_fixes([p], issues)
        structured = [f for f in fixes if f.issue_type == "missing_structured_data"]
        self.assertTrue(structured)
        json.loads(structured[0].after)

    def test_fix_limit_is_three(self):
        p = page("https://example.com/x", BARE)
        issues = audit.audit(site_with([p]))
        self.assertLessEqual(len(audit.generate_fixes([p], issues)), 3)

    def test_recheck_canonical_and_viewport(self):
        good = page("https://example.com/x", GOOD)
        bare = page("https://example.com/x", BARE)
        self.assertTrue(audit.check_issue_on_page(good, "missing_canonical"))
        self.assertFalse(audit.check_issue_on_page(bare, "missing_canonical"))
        self.assertTrue(audit.check_issue_on_page(good, "missing_viewport"))

    def test_geo_prompts_skip_cost_for_about_pages(self):
        about = page("https://example.com/about", GOOD.replace("تركيب زجاج في الرياض</h1>", "عن زجاج الرياض</h1>"))
        prompts = audit.geo_prompts([about])
        self.assertTrue(prompts)
        self.assertFalse(any("كم تكلفة عن" in item["prompt"] for item in prompts))

    def test_normalize_url_strips_fragment(self):
        self.assertEqual(audit.normalize_url("https://example.com/a#x"), "https://example.com/a")

    def test_truncate_respects_limit(self):
        self.assertLessEqual(len(audit.truncate("كلمة " * 50, 40)), 41)

    def test_markdown_report_sections(self):
        p = page("https://example.com/x", BARE)
        site = site_with([p])
        issues = audit.audit(site)
        fixes = audit.generate_fixes([p], issues)
        text = audit.render_markdown(site, issues, fixes, audit.geo_prompts([p]))
        self.assertIn("المشاكل مرتبة", text)
        self.assertIn("حدود هذا الفحص", text)


if __name__ == "__main__":
    unittest.main()
