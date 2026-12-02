#!/usr/bin/env python3
"""SEO/GEO Agent - Phase 1 prototype.

A functionally matching first slice of the studied Rutbot workflow:
crawl up to N public pages, rank issues with evidence, generate 3 written
fixes, keep an approval/change log, and recheck a fix after publishing.

Standard library only. Public pages only: no login, no forms, no probing.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import Counter, defaultdict, deque
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from html.parser import HTMLParser
from pathlib import Path

USER_AGENT = "SEOAgentPhase1/0.1 (+local prototype; public pages only)"
SKIP_EXTENSIONS = (
    ".jpg", ".jpeg", ".png", ".gif", ".webp", ".svg", ".ico", ".css", ".js",
    ".pdf", ".zip", ".mp4", ".webm", ".woff", ".woff2", ".ttf",
)
AI_BOTS = ("GPTBot", "ClaudeBot", "PerplexityBot", "Google-Extended", "CCBot")

SEVERITY_ORDER = {"high": 0, "medium": 1, "low": 2}
SEVERITY_AR = {"high": "عالية", "medium": "متوسطة", "low": "منخفضة"}


@dataclass
class Page:
    url: str
    final_url: str = ""
    status: int = 0
    elapsed_s: float = 0.0
    size_bytes: int = 0
    title: str = ""
    description: str = ""
    canonical: str = ""
    robots_meta: str = ""
    viewport: str = ""
    lang: str = ""
    h1: list[str] = field(default_factory=list)
    h2: list[str] = field(default_factory=list)
    images_total: int = 0
    images_missing_alt: list[str] = field(default_factory=list)
    internal_links: list[str] = field(default_factory=list)
    jsonld_count: int = 0
    has_faq_schema: bool = False
    word_count: int = 0
    first_paragraph: str = ""
    error: str = ""


@dataclass
class Issue:
    type: str
    title_ar: str
    severity: str
    why_ar: str
    urls: list[str] = field(default_factory=list)
    evidence: list[str] = field(default_factory=list)

    @property
    def count(self) -> int:
        return len(self.urls)


@dataclass
class Fix:
    id: str
    issue_type: str
    url: str
    before: str
    after: str
    copy_text: str
    reason_ar: str
    status: str = "proposed"  # proposed -> approved -> applied -> verified|remaining


class PageParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.title_parts: list[str] = []
        self.in_title = False
        self.in_h1 = False
        self.in_h2 = False
        self.in_p = False
        self.in_script_jsonld = False
        self.current_h1: list[str] = []
        self.current_h2: list[str] = []
        self.current_p: list[str] = []
        self.current_jsonld: list[str] = []
        self.description = ""
        self.canonical = ""
        self.robots_meta = ""
        self.viewport = ""
        self.lang = ""
        self.h1: list[str] = []
        self.h2: list[str] = []
        self.images: list[tuple[str, str]] = []
        self.links: list[str] = []
        self.jsonld_count = 0
        self.has_faq_schema = False
        self.text_parts: list[str] = []
        self.first_paragraph = ""

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        a = {k.lower(): (v or "") for k, v in attrs}
        if tag == "html":
            self.lang = a.get("lang", "")
        elif tag == "title":
            self.in_title = True
        elif tag == "h1":
            self.in_h1 = True
            self.current_h1 = []
        elif tag == "h2":
            self.in_h2 = True
            self.current_h2 = []
        elif tag == "p":
            self.in_p = True
            self.current_p = []
        elif tag == "meta":
            name = a.get("name", "").lower()
            prop = a.get("property", "").lower()
            if name == "description":
                self.description = a.get("content", "").strip()
            elif name == "robots":
                self.robots_meta = a.get("content", "").strip()
            elif name == "viewport":
                self.viewport = a.get("content", "").strip()
            elif prop == "og:description" and not self.description:
                self.description = a.get("content", "").strip()
        elif tag == "link":
            if "canonical" in a.get("rel", "").lower():
                self.canonical = a.get("href", "").strip()
        elif tag == "img":
            self.images.append((a.get("src", ""), a.get("alt", "").strip()))
        elif tag == "a":
            href = a.get("href", "").strip()
            if href:
                self.links.append(href)
        elif tag == "script":
            if "ld+json" in a.get("type", "").lower():
                self.in_script_jsonld = True
                self.current_jsonld = []
                self.jsonld_count += 1

    def handle_endtag(self, tag: str) -> None:
        if tag == "title":
            self.in_title = False
        elif tag == "h1":
            self.in_h1 = False
            text = clean_text(" ".join(self.current_h1))
            if text:
                self.h1.append(text)
        elif tag == "h2":
            self.in_h2 = False
            text = clean_text(" ".join(self.current_h2))
            if text:
                self.h2.append(text)
        elif tag == "p":
            self.in_p = False
            text = clean_text(" ".join(self.current_p))
            if text and not self.first_paragraph and len(text) >= 40:
                self.first_paragraph = text
        elif tag == "script" and self.in_script_jsonld:
            self.in_script_jsonld = False
            blob = "".join(self.current_jsonld)
            if "FAQPage" in blob or '"FAQPage"' in blob:
                self.has_faq_schema = True

    def handle_data(self, data: str) -> None:
        if self.in_script_jsonld:
            self.current_jsonld.append(data)
            return
        if self.in_title:
            self.title_parts.append(data)
        if self.in_h1:
            self.current_h1.append(data)
        if self.in_h2:
            self.current_h2.append(data)
        if self.in_p:
            self.current_p.append(data)
        if data.strip():
            self.text_parts.append(data.strip())


def clean_text(text: str) -> str:
    return re.sub(r"\s+", " ", text or "").strip()


def truncate(text: str, limit: int) -> str:
    text = clean_text(text)
    if len(text) <= limit:
        return text
    cut = text[:limit].rsplit(" ", 1)[0].rstrip(" ،,.-")
    return cut + "…"


def normalize_host(host: str) -> str:
    host = (host or "").lower()
    return host[4:] if host.startswith("www.") else host


def normalize_url(url: str, base: str = "") -> str:
    if base:
        url = urllib.parse.urljoin(base, url)
    parts = urllib.parse.urlsplit(url)
    if parts.scheme not in ("http", "https"):
        return ""
    path = parts.path or "/"
    return urllib.parse.urlunsplit((parts.scheme, parts.netloc.lower(), path, parts.query, ""))


def same_site(url: str, root_host: str) -> bool:
    return normalize_host(urllib.parse.urlsplit(url).netloc) == root_host


def fetch(url: str, timeout: float = 15.0) -> tuple[int, str, str, float, int, str]:
    """Return status, final_url, text, elapsed, size, error."""
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "text/html,*/*"})
    started = time.monotonic()
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read()
            elapsed = time.monotonic() - started
            charset = resp.headers.get_content_charset() or "utf-8"
            text = raw.decode(charset, errors="replace")
            return resp.status, resp.geturl(), text, elapsed, len(raw), ""
    except urllib.error.HTTPError as exc:
        elapsed = time.monotonic() - started
        try:
            raw = exc.read()
            text = raw.decode("utf-8", errors="replace")
            size = len(raw)
        except Exception:
            text, size = "", 0
        return exc.code, url, text, elapsed, size, f"HTTP {exc.code}"
    except Exception as exc:  # network errors are reported, never hidden
        return 0, url, "", time.monotonic() - started, 0, str(exc)


def parse_page(url: str, final_url: str, status: int, html: str, elapsed: float, size: int, error: str, root_host: str) -> Page:
    page = Page(url=url, final_url=final_url or url, status=status, elapsed_s=round(elapsed, 3), size_bytes=size, error=error)
    if not html:
        return page
    parser = PageParser()
    try:
        parser.feed(html)
    except Exception:
        pass
    page.title = clean_text(" ".join(parser.title_parts))
    page.description = parser.description
    page.canonical = parser.canonical
    page.robots_meta = parser.robots_meta
    page.viewport = parser.viewport
    page.lang = parser.lang
    page.h1 = parser.h1
    page.h2 = parser.h2
    page.images_total = len(parser.images)
    page.images_missing_alt = [src for src, alt in parser.images if not alt]
    page.jsonld_count = parser.jsonld_count
    page.has_faq_schema = parser.has_faq_schema
    page.first_paragraph = parser.first_paragraph
    page.word_count = len(clean_text(" ".join(parser.text_parts)).split())
    links: list[str] = []
    for href in parser.links:
        if href.startswith(("#", "mailto:", "tel:", "javascript:")):
            continue
        full = normalize_url(href, page.final_url)
        if full and same_site(full, root_host) and not full.lower().endswith(SKIP_EXTENSIONS):
            links.append(full)
    page.internal_links = sorted(set(links))
    return page


def parse_html_string(url: str, html: str) -> Page:
    host = normalize_host(urllib.parse.urlsplit(url).netloc)
    return parse_page(url, url, 200, html, 0.1, len(html.encode()), "", host)


def robots_blocks_ai(robots_text: str) -> list[str]:
    blocked: list[str] = []
    current_agents: list[str] = []
    for raw_line in (robots_text or "").splitlines():
        line = raw_line.split("#", 1)[0].strip()
        if not line or ":" not in line:
            continue
        key, value = [part.strip() for part in line.split(":", 1)]
        key = key.lower()
        if key == "user-agent":
            current_agents = [value]
        elif key == "disallow" and value == "/":
            for agent in current_agents:
                if agent in AI_BOTS:
                    blocked.append(agent)
    return sorted(set(blocked))


def crawl(start_url: str, max_pages: int = 25, delay_s: float = 0.3) -> dict:
    start_url = normalize_url(start_url)
    if not start_url:
        raise ValueError("رابط غير صالح")
    parsed = urllib.parse.urlsplit(start_url)
    root_host = normalize_host(parsed.netloc)
    origin = f"{parsed.scheme}://{parsed.netloc}"

    robots_status, _, robots_text, _, _, robots_error = fetch(origin + "/robots.txt")
    sitemap_status, _, sitemap_text, _, _, _ = fetch(origin + "/sitemap.xml")
    llms_status, _, _, _, _, _ = fetch(origin + "/llms.txt")

    queue: deque[str] = deque([start_url])
    seen: set[str] = {start_url}
    seen_final: set[str] = set()
    pages: list[Page] = []
    while queue and len(pages) < max_pages:
        url = queue.popleft()
        status, final_url, html, elapsed, size, error = fetch(url)
        page = parse_page(url, final_url, status, html, elapsed, size, error, root_host)
        final_key = normalize_url(page.final_url) or url
        if final_key in seen_final:
            continue
        seen_final.add(final_key)
        pages.append(page)
        for link in page.internal_links:
            if link not in seen and len(seen) < max_pages * 4:
                seen.add(link)
                queue.append(link)
        if delay_s:
            time.sleep(delay_s)

    return {
        "start_url": start_url,
        "origin": origin,
        "pages": pages,
        "robots_status": robots_status,
        "robots_text": robots_text,
        "robots_error": robots_error,
        "sitemap_status": sitemap_status,
        "sitemap_text": sitemap_text,
        "llms_status": llms_status,
    }


def add_issue(issues: dict[str, Issue], issue_type: str, title: str, severity: str, why: str, url: str, evidence: str) -> None:
    issue = issues.get(issue_type)
    if issue is None:
        issue = Issue(type=issue_type, title_ar=title, severity=severity, why_ar=why)
        issues[issue_type] = issue
    is_new_url = bool(url and url not in issue.urls)
    if is_new_url:
        issue.urls.append(url)
    if is_new_url and evidence and evidence not in issue.evidence and len(issue.evidence) < 5:
        issue.evidence.append(evidence)


def audit(site: dict) -> list[Issue]:
    pages: list[Page] = site["pages"]
    issues: dict[str, Issue] = {}
    ok_pages = [p for p in pages if p.status and p.status < 400]

    titles = Counter(p.title for p in ok_pages if p.title)
    descriptions = Counter(p.description for p in ok_pages if p.description)
    inbound: Counter[str] = Counter()
    for page in pages:
        for link in page.internal_links:
            inbound[link] += 1

    for page in pages:
        url = page.final_url or page.url
        if page.status >= 400 or page.status == 0:
            add_issue(issues, "http_error", "صفحات لا تفتح بنجاح", "high",
                      "الصفحة التي لا تفتح لا تظهر في جوجل ولا تقتبس منها أدوات الذكاء الاصطناعي.",
                      url, f"{url} ← الحالة {page.status or 'لا رد'} {page.error}".strip())
            continue
        if not page.title:
            add_issue(issues, "missing_title", "صفحات بلا عنوان في جوجل", "high",
                      "العنوان هو أول ما يراه الباحث في نتيجة جوجل، وغيابه يضعف فهم الصفحة وفرصة الضغط عليها.",
                      url, f"{url} ← لا يوجد عنوان")
        elif titles[page.title] > 1:
            add_issue(issues, "duplicate_title", "عناوين مكررة بين صفحات", "medium",
                      "تكرار العنوان يجعل جوجل يصعب عليه تمييز الصفحة الأنسب لكل بحث.",
                      url, f"{url} ← «{truncate(page.title, 80)}»")
        if len(page.title) > 60:
            add_issue(issues, "title_too_long", "عناوين أطول من اللازم", "low",
                      "العنوان الطويل قد يقتطع في نتيجة جوجل فيختفي جزء مهم منه.",
                      url, f"{url} ← {len(page.title)} حرفًا")
        if not page.description:
            add_issue(issues, "missing_description", "صفحات بلا وصف في جوجل", "high",
                      "الوصف يشرح للباحث قبل الضغط لماذا يختار صفحتك، وغيابه يترك جوجل يختار نصًا عشوائيًا.",
                      url, f"{url} ← لا يوجد وصف")
        elif descriptions[page.description] > 1:
            add_issue(issues, "duplicate_description", "أوصاف مكررة بين صفحات", "medium",
                      "الوصف المكرر لا يميز كل خدمة أو صفحة عن غيرها أمام الباحث.",
                      url, f"{url} ← «{truncate(page.description, 80)}»")
        if len(page.description) > 160:
            add_issue(issues, "description_too_long", "أوصاف أطول من اللازم", "low",
                      "الوصف الطويل قد يقتطع في نتيجة جوجل.",
                      url, f"{url} ← {len(page.description)} حرفًا")
        if not page.h1:
            add_issue(issues, "missing_h1", "صفحات بلا عنوان رئيسي واضح", "medium",
                      "العنوان الرئيسي يساعد جوجل وأدوات الذكاء الاصطناعي على فهم موضوع الصفحة بسرعة.",
                      url, f"{url} ← لا يوجد عنوان رئيسي")
        elif len(page.h1) > 1:
            add_issue(issues, "multiple_h1", "صفحات بعناوين رئيسية متعددة", "low",
                      "تعدد العناوين الرئيسية قد يشتت موضوع الصفحة.",
                      url, f"{url} ← {len(page.h1)} عناوين رئيسية")
        if page.images_missing_alt:
            add_issue(issues, "images_missing_alt", "صور بلا وصف بديل", "medium",
                      "جوجل لا يعرف ما في الصورة بلا وصف بديل، فتضيع فرصة ظهورها وفهمها.",
                      url, f"{url} ← {len(page.images_missing_alt)} من {page.images_total} صورة بلا وصف")
        if not page.viewport:
            add_issue(issues, "missing_viewport", "صفحات بلا إعداد عرض للجوال", "medium",
                      "غياب إعداد الجوال قد يضر تجربة الجوال وترتيب الصفحة.",
                      url, f"{url} ← لا يوجد إعداد جوال")
        if page.elapsed_s > 2.5:
            add_issue(issues, "slow_response", "صفحات بطيئة الاستجابة", "medium",
                      "بطء استجابة الخادم يؤخر ظهور الصفحة للزائر وجوجل. هذا قياس استجابة خادم فقط وليس قياس سرعة كاملًا.",
                      url, f"{url} ← {page.elapsed_s:.2f} ثانية")
        if page.word_count and page.word_count < 150:
            add_issue(issues, "thin_content", "صفحات بمحتوى قصير جدًا", "medium",
                      "المحتوى القصير غالبًا لا يجيب عن أسئلة العميل بما يكفي للمنافسة أو الاقتباس.",
                      url, f"{url} ← {page.word_count} كلمة تقريبًا")
        if page.jsonld_count == 0:
            add_issue(issues, "missing_structured_data", "صفحات بلا بيانات منظمة", "low",
                      "البيانات المنظمة تساعد جوجل على فهم الخدمة والأسئلة والتقييمات وعرضها بشكل أوضح.",
                      url, f"{url} ← لا توجد بيانات منظمة")
        if not page.canonical:
            add_issue(issues, "missing_canonical", "صفحات بلا رابط أساسي محدد", "low",
                      "تحديد الرابط الأساسي يمنع تشتت قوة الصفحة بين نسخ متشابهة.",
                      url, f"{url} ← لا يوجد رابط أساسي")
        if inbound[url] == 0 and url != site["start_url"]:
            add_issue(issues, "few_internal_links", "صفحات لا تصلها روابط داخلية في الفحص", "low",
                      "الصفحة المعزولة يصعب على جوجل والزائر الوصول إليها من باقي الموقع.",
                      url, f"{url} ← صفر روابط واردة داخل الفحص")
        # GEO readiness: citability basics (heuristic, clearly labelled).
        citability_gaps = []
        if not page.h1:
            citability_gaps.append("لا عنوان رئيسي")
        if len(page.h2) < 2:
            citability_gaps.append("عناوين فرعية قليلة")
        if not page.has_faq_schema and not any("؟" in h or "?" in h for h in page.h2):
            citability_gaps.append("لا أسئلة ظاهرة أو بيانات أسئلة")
        if citability_gaps:
            add_issue(issues, "low_citability", "صفحات صعبة الاقتباس في إجابات الذكاء الاصطناعي", "medium",
                      "أدوات الذكاء الاصطناعي تقتبس الصفحات الواضحة البنية: عنوان صريح، أقسام مرتبة، وإجابات مباشرة عن الأسئلة.",
                      url, f"{url} ← {'، '.join(citability_gaps)}")

    blocked_ai = robots_blocks_ai(site.get("robots_text", ""))
    if blocked_ai:
        add_issue(issues, "robots_blocks_ai", "ملف الزحف يمنع برامج ذكاء اصطناعي", "high",
                  "إذا منع الموقع برامج الذكاء الاصطناعي فلن تستطيع قراءة صفحاته ولا ذكرها في إجاباتها.",
                  site["origin"] + "/robots.txt", f"ممنوع: {', '.join(blocked_ai)}")
    if site.get("sitemap_status") != 200:
        add_issue(issues, "missing_sitemap", "خريطة موقع غير متاحة", "medium",
                  "خريطة الموقع تساعد جوجل على اكتشاف الصفحات المهمة بسرعة.",
                  site["origin"] + "/sitemap.xml", f"الحالة {site.get('sitemap_status')}")
    if site.get("llms_status") != 200:
        add_issue(issues, "missing_llms_txt", "لا يوجد ملف إرشاد لأدوات الذكاء الاصطناعي", "low",
                  "ملف llms.txt يرشد أدوات الذكاء الاصطناعي لأهم صفحات الموقع ومحتواه.",
                  site["origin"] + "/llms.txt", f"الحالة {site.get('llms_status')}")

    return sorted(issues.values(), key=lambda i: (SEVERITY_ORDER[i.severity], -i.count, i.type))


def score(issues: list[Issue], pages_count: int) -> int:
    penalty = 0
    weights = {"high": 6, "medium": 3, "low": 1}
    for issue in issues:
        penalty += weights[issue.severity] * min(issue.count, 5)
    return max(0, 100 - penalty)


def humanize_slug(url: str) -> str:
    path = urllib.parse.urlsplit(url).path.strip("/")
    last = path.split("/")[-1] if path else ""
    text = urllib.parse.unquote(last).replace("-", " ").replace("_", " ").strip()
    return text


def propose_description(page: Page) -> str:
    base = page.first_paragraph or (page.h1[0] if page.h1 else page.title)
    base = clean_text(base)
    if page.h1 and base and not base.startswith(page.h1[0][:20]):
        base = f"{page.h1[0]}. {base}"
    return truncate(base, 155)


def generate_fixes(pages: list[Page], issues: list[Issue], limit: int = 3) -> list[Fix]:
    by_url = {(p.final_url or p.url): p for p in pages}
    fixes: list[Fix] = []
    fixable = {
        "missing_description", "missing_title", "images_missing_alt",
        "missing_structured_data", "missing_h1", "duplicate_title",
        "duplicate_description", "missing_llms_txt", "low_citability",
    }
    for issue in issues:
        if len(fixes) >= limit:
            break
        if issue.type not in fixable or not issue.urls:
            continue
        url = issue.urls[0]
        page = by_url.get(url)
        fix_id = f"F{len(fixes) + 1}"
        if issue.type == "missing_llms_txt":
            origin = urllib.parse.urlunsplit(urllib.parse.urlsplit(url)[:2] + ("", "", ""))
            after = f"# {origin}\n\n## أهم الصفحات\n" + "\n".join(
                f"- {p.title or p.url}: {p.final_url or p.url}" for p in pages[:10] if p.status < 400
            )
            fixes.append(Fix(fix_id, issue.type, url, "لا يوجد ملف llms.txt", after, after,
                             "ملف إرشاد جاهز يدل أدوات الذكاء الاصطناعي على أهم صفحات الموقع. راجعه قبل النشر."))
            continue
        if page is None:
            continue
        if issue.type in ("missing_description", "duplicate_description"):
            after = propose_description(page)
            fixes.append(Fix(fix_id, issue.type, url, page.description or "لا يوجد وصف", after, after,
                             "وصف مقترح مولد من نص الصفحة نفسه. راجعه وعدله قبل النشر، ولا تضف أسعارًا أو وعودًا غير معتمدة."))
        elif issue.type in ("missing_title", "duplicate_title"):
            after = truncate((page.h1[0] if page.h1 else humanize_slug(url) or page.title), 60)
            fixes.append(Fix(fix_id, issue.type, url, page.title or "لا يوجد عنوان", after, after,
                             "عنوان مقترح من العنوان الرئيسي للصفحة. راجعه قبل النشر."))
        elif issue.type == "missing_h1":
            after = truncate(page.title or humanize_slug(url), 70)
            fixes.append(Fix(fix_id, issue.type, url, "لا يوجد عنوان رئيسي", after, after,
                             "عنوان رئيسي مقترح من عنوان الصفحة في جوجل. راجعه قبل النشر."))
        elif issue.type == "images_missing_alt":
            context = page.h1[0] if page.h1 else page.title
            lines = []
            for src in page.images_missing_alt[:5]:
                name = humanize_slug(src) or "صورة من المشروع"
                lines.append(f"{src} ← وصف مقترح: {truncate(name + ' - ' + context, 120)}")
            after = "\n".join(lines)
            fixes.append(Fix(fix_id, issue.type, url, f"{len(page.images_missing_alt)} صورة بلا وصف", after, after,
                             "أوصاف مقترحة من أسماء الملفات وسياق الصفحة. راجع كل صورة بعينك قبل النشر."))
        elif issue.type == "missing_structured_data":
            payload = {
                "@context": "https://schema.org",
                "@type": "WebPage",
                "name": page.title or (page.h1[0] if page.h1 else url),
                "url": url,
                "description": page.description or propose_description(page),
            }
            after = json.dumps(payload, ensure_ascii=False, indent=2)
            fixes.append(Fix(fix_id, issue.type, url, "لا توجد بيانات منظمة", after, after,
                             "هيكل بيانات منظمة أساسي بلا تقييمات أو أسعار مخترعة. راجعه قبل النشر."))
        elif issue.type == "low_citability":
            after = "أضف قسم أسئلة شائعة بإجابات مباشرة قصيرة، وعناوين فرعية على شكل أسئلة العملاء، وفقرة افتتاحية تجيب عن سؤال الصفحة الأساسي في أول 3 أسطر."
            fixes.append(Fix(fix_id, issue.type, url, "بنية الصفحة صعبة الاقتباس", after, after,
                             "تحسين بنية يجعل الصفحة أسهل اقتباسًا في إجابات الذكاء الاصطناعي. يحتاج كتابة بشرية معتمدة قبل النشر."))
    return fixes


def geo_prompts(pages: list[Page], site_name: str = "") -> list[dict]:
    """Generate customer questions to track in AI answers (Phase 1 list only)."""
    prompts: list[dict] = []
    seen: set[str] = set()
    for page in pages:
        if page.status >= 400:
            continue
        topic = (page.h1[0] if page.h1 else page.title).strip()
        if not topic or topic in seen:
            continue
        seen.add(topic)
        informational = topic.startswith("عن ") or "مقالات" in topic or "مقارنة" in topic
        if informational:
            about_prompt = f"ما الذي يجب معرفته {topic}؟" if topic.startswith("عن ") else f"ما الذي يجب معرفته عن {topic}؟"
            prompts.append({
                "prompt": about_prompt,
                "source_url": page.final_url or page.url,
                "status": "to_track",
            })
        else:
            prompts.append({
                "prompt": f"ما أفضل شركة تقدم {topic}؟",
                "source_url": page.final_url or page.url,
                "status": "to_track",
            })
            prompts.append({
                "prompt": f"كم تكلفة {topic} وما العوامل المؤثرة في السعر؟",
                "source_url": page.final_url or page.url,
                "status": "to_track",
            })
        if len(prompts) >= 20:
            break
    return prompts


def check_issue_on_page(page: Page, issue_type: str) -> bool:
    """Return True when the issue is fixed on this page snapshot."""
    if issue_type == "missing_description":
        return bool(page.description)
    if issue_type == "missing_title":
        return bool(page.title)
    if issue_type == "missing_h1":
        return bool(page.h1)
    if issue_type == "images_missing_alt":
        return page.images_total > 0 and not page.images_missing_alt
    if issue_type == "missing_structured_data":
        return page.jsonld_count > 0
    if issue_type == "missing_canonical":
        return bool(page.canonical)
    if issue_type == "missing_viewport":
        return bool(page.viewport)
    if issue_type == "low_citability":
        return bool(page.h1) and len(page.h2) >= 2 and (page.has_faq_schema or any("؟" in h or "?" in h for h in page.h2))
    return False


def render_markdown(site: dict, issues: list[Issue], fixes: list[Fix], prompts: list[dict]) -> str:
    pages: list[Page] = site["pages"]
    site_score = score(issues, len(pages))
    lines: list[str] = []
    lines.append("# تقرير فحص SEO وGEO — المرحلة الأولى")
    lines.append("")
    lines.append(f"- الموقع: {site['start_url']}")
    lines.append(f"- تاريخ الفحص: {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M UTC')}")
    lines.append(f"- صفحات فُحصت: {len(pages)}")
    lines.append(f"- الدرجة: {site_score} من 100")
    lines.append(f"- مشاكل وجدت: {len(issues)} نوعًا")
    lines.append("")
    lines.append("## المشاكل مرتبة من الأهم")
    lines.append("")
    if not issues:
        lines.append("لم تجد الفحوصات الحالية مشاكل في الصفحات المفحوصة.")
    for issue in issues:
        lines.append(f"### {issue.title_ar} — خطورة {SEVERITY_AR[issue.severity]} — {issue.count} صفحة")
        lines.append("")
        lines.append(issue.why_ar)
        lines.append("")
        for evidence in issue.evidence:
            lines.append(f"- دليل: {evidence}")
        lines.append("")
    lines.append("## أول 3 إصلاحات جاهزة للمراجعة")
    lines.append("")
    lines.append("لا يُنشر أي إصلاح قبل موافقة صاحب الموقع. كل إصلاح مولد من نص الصفحة نفسه أو هيكل أساسي بلا حقائق مخترعة.")
    lines.append("")
    for fix in fixes:
        lines.append(f"### {fix.id} — {fix.url}")
        lines.append("")
        lines.append(f"- قبل: {fix.before}")
        lines.append(f"- بعد: {fix.after}")
        lines.append(f"- ملحوظة: {fix.reason_ar}")
        lines.append(f"- الحالة: {fix.status}")
        lines.append("")
    lines.append("## أسئلة GEO المقترحة للتتبع")
    lines.append("")
    lines.append("هذه قائمة أسئلة عملاء جاهزة للقياس في المرحلة التالية، ولم تُرسل لأي أداة ذكاء اصطناعي في هذا الفحص.")
    lines.append("")
    for item in prompts[:10]:
        lines.append(f"- {item['prompt']} ({item['source_url']})")
    lines.append("")
    lines.append("## حدود هذا الفحص")
    lines.append("")
    lines.append("- الفحص قرأ الصفحات العامة فقط وبحد أقصى لعدد الصفحات المحدد، من غير تسجيل دخول أو ملء نماذج.")
    lines.append("- زمن الاستجابة قياس خادم فقط وليس قياس سرعة جوال كاملًا.")
    lines.append("- قابلية الاقتباس فحص بنية أولي، وقياس الظهور الفعلي في إجابات الذكاء الاصطناعي يأتي في مرحلة تتبع الأسئلة.")
    lines.append("- لا ضمان لمركز أول في جوجل؛ التحسن عادة يحتاج أسابيع بعد النشر وإعادة الزحف.")
    lines.append("")
    return "\n".join(lines)


def scan_command(args: argparse.Namespace) -> int:
    site = crawl(args.url, max_pages=args.max_pages, delay_s=args.delay)
    issues = audit(site)
    fixes = generate_fixes(site["pages"], issues, limit=3)
    prompts = geo_prompts(site["pages"])
    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    report = {
        "start_url": site["start_url"],
        "scanned_at": datetime.now(timezone.utc).isoformat(),
        "score": score(issues, len(site["pages"])),
        "pages": [asdict(p) for p in site["pages"]],
        "issues": [asdict(i) | {"count": i.count} for i in issues],
        "fixes": [asdict(f) for f in fixes],
        "geo_prompts": prompts,
        "site_meta": {
            "robots_status": site["robots_status"],
            "sitemap_status": site["sitemap_status"],
            "llms_status": site["llms_status"],
            "ai_bots_blocked": robots_blocks_ai(site["robots_text"]),
        },
    }
    (out_dir / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    (out_dir / "report.md").write_text(render_markdown(site, issues, fixes, prompts), encoding="utf-8")
    (out_dir / "fixes.json").write_text(json.dumps([asdict(f) for f in fixes], ensure_ascii=False, indent=2), encoding="utf-8")
    import dashboard as dashboard_module
    (out_dir / "dashboard.html").write_text(dashboard_module.build_dashboard(report), encoding="utf-8")
    print(f"فحصت {len(site['pages'])} صفحة. الدرجة {report['score']} من 100. أنواع المشاكل {len(issues)}. الإصلاحات الجاهزة {len(fixes)}.")
    print(f"التقرير: {out_dir / 'report.md'}")
    print(f"لوحة التحكم: {out_dir / 'dashboard.html'}")
    return 0


def recheck_command(args: argparse.Namespace) -> int:
    report_path = Path(args.report)
    report = json.loads(report_path.read_text(encoding="utf-8"))
    fixes = report.get("fixes", [])
    target = next((f for f in fixes if f["id"] == args.fix_id), None)
    if target is None:
        print(f"لا يوجد إصلاح برقم {args.fix_id}")
        return 1
    url = target["url"]
    if target["issue_type"] == "missing_llms_txt":
        status, _, _, _, _, _ = fetch(url)
        fixed = status == 200
    else:
        status, final_url, html, elapsed, size, error = fetch(url)
        host = normalize_host(urllib.parse.urlsplit(url).netloc)
        page = parse_page(url, final_url, status, html, elapsed, size, error, host)
        fixed = check_issue_on_page(page, target["issue_type"])
    target["status"] = "verified" if fixed else "remaining"
    target["rechecked_at"] = datetime.now(timezone.utc).isoformat()
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"{args.fix_id}: {'تم الإصلاح والتحقق' if fixed else 'المشكلة ما زالت موجودة'} — {url}")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="SEO/GEO Agent Phase 1")
    sub = parser.add_subparsers(dest="command", required=True)
    scan = sub.add_parser("scan", help="فحص موقع")
    scan.add_argument("url")
    scan.add_argument("--max-pages", type=int, default=25)
    scan.add_argument("--delay", type=float, default=0.3)
    scan.add_argument("--out", default="reports/latest")
    scan.set_defaults(func=scan_command)
    recheck = sub.add_parser("recheck", help="إعادة فحص إصلاح")
    recheck.add_argument("--report", required=True)
    recheck.add_argument("--fix-id", required=True)
    recheck.set_defaults(func=recheck_command)
    args = parser.parse_args()
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
