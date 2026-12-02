#!/usr/bin/env python3
"""Local MCP server for the SEO/GEO agent.

Mirrors the five Rutbot MCP tools over stdio JSON-RPC:
get_site, list_issues, get_fix, report_fix, recheck_page.

One server process is bound to one site report, so an agent can only see
that site. It exposes no billing data. Stop the process or remove it from
the MCP host config to disconnect immediately.
"""

from __future__ import annotations

import argparse
import json
import sys
import urllib.parse
from datetime import datetime, timezone
from pathlib import Path

import audit

PROTOCOL_VERSION = "2024-11-05"
SERVER_NAME = "seo-geo-agent"
SERVER_VERSION = "0.1.0"

TOOLS = [
    {
        "name": "get_site",
        "title": "ملخص الموقع",
        "description": "قراءة فقط من آخر تقرير محفوظ: الموقع والدرجة وعدد المشاكل حسب الأهمية وحالات الإصلاحات. لا تجلب صفحات حية ولا تغيّر التقرير.",
        "inputSchema": {"type": "object", "properties": {}},
        "annotations": {"readOnlyHint": True, "destructiveHint": False, "openWorldHint": False, "idempotentHint": True},
    },
    {
        "name": "list_issues",
        "title": "قائمة المشاكل",
        "description": "قراءة فقط من آخر تقرير محفوظ: المشاكل مرتبة مع النوع وعدد الصفحات وأمثلة الروابط والدليل وسبب الأهمية. لا تجلب صفحات حية ولا تغيّر التقرير.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "severity": {"type": "string", "enum": ["high", "medium", "low"], "description": "اختياري: تصفية حسب الأهمية."},
                "limit": {"type": "integer", "minimum": 1, "maximum": 50, "description": "اختياري: أقصى عدد أنواع مشاكل تُرجع، والافتراضي 20."},
            },
        },
        "annotations": {"readOnlyHint": True, "destructiveHint": False, "openWorldHint": False, "idempotentHint": True},
    },
    {
        "name": "get_fix",
        "title": "الإصلاح الجاهز",
        "description": "حدد fix_id لإصلاح موجود، أو issue_type من list_issues لتوليد إصلاح عند الحاجة وحفظه في التقرير. إذا قُدّم الاثنان يُستخدم fix_id. بدون أي منهما ترجع الأداة خطأ. ترجع الخطوات والقيمة المقترحة والدليل والصفحات المتأثرة، ولا تنشر شيئًا على الموقع.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "fix_id": {"type": "string", "description": "رقم إصلاح موجود مثل F1، من تقرير الموقع أو إصلاح مولد سابقًا."},
                "issue_type": {"type": "string", "description": "نوع مشكلة من list_issues مثل missing_description."},
            },
            "anyOf": [{"required": ["fix_id"]}, {"required": ["issue_type"]}],
        },
        "annotations": {"readOnlyHint": False, "destructiveHint": False, "openWorldHint": False, "idempotentHint": False},
    },
    {
        "name": "report_fix",
        "title": "تسجيل إصلاح",
        "description": "تسجيل ما طبّقه الوكيل بعد النشر: يغيّر حالة الإصلاح إلى applied ويحفظ ملخص التغيير والملفات ووقت التسجيل في التقرير. لا يتحقق من نجاح الإصلاح؛ التحقق يتم بعدها عبر recheck_page.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "fix_id": {"type": "string", "description": "رقم الإصلاح المطبق مثل F1."},
                "summary": {"type": "string", "description": "ملخص ما تغيّر فعليًا."},
                "changed_files": {"type": "array", "items": {"type": "string"}, "description": "اختياري: الملفات أو الصفحات التي تغيّرت."},
            },
            "required": ["fix_id", "summary"],
        },
        "annotations": {"readOnlyHint": False, "destructiveHint": False, "openWorldHint": False, "idempotentHint": False},
    },
    {
        "name": "recheck_page",
        "title": "إعادة فحص صفحة",
        "description": "يجلب الصفحة المنشورة فعليًا ويتحقق هل اختفت المشكلة. حدد fix_id لإعادة فحص إصلاح معروف وتحديث حالته إلى verified أو remaining وحفظ وقت الفحص، أو حدد url مع issue_type لفحص مباشر دون حفظ حالة إصلاح. إذا قُدّم fix_id تُؤخذ الصفحة والنوع من الإصلاح نفسه. لا يُحسب الإصلاح ناجحًا قبل أن ترجع النتيجة fixed=true.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "fix_id": {"type": "string", "description": "رقم إصلاح معروف مثل F1؛ عند تقديمه تُستخدم صفحته ونوع مشكلته وتُحفظ نتيجة الفحص في حالته."},
                "url": {"type": "string", "description": "رابط الصفحة المنشورة، مطلوب مع issue_type عند عدم تقديم fix_id."},
                "issue_type": {"type": "string", "description": "نوع المشكلة المطلوب التحقق منها، مطلوب مع url عند عدم تقديم fix_id."},
            },
            "anyOf": [{"required": ["fix_id"]}, {"required": ["url", "issue_type"]}],
        },
        "annotations": {"readOnlyHint": False, "destructiveHint": False, "openWorldHint": True, "idempotentHint": False},
    },
]


def tool_result(payload: dict, is_error: bool = False) -> dict:
    return {
        "content": [{"type": "text", "text": json.dumps(payload, ensure_ascii=False, indent=2)}],
        "structuredContent": payload,
        "isError": is_error,
    }


def tool_error(message: str) -> dict:
    return tool_result({"error": message}, is_error=True)


class SeoMcpServer:
    def __init__(self, report_path: str | Path, plan: str = "full") -> None:
        self.report_path = Path(report_path)
        self.plan = plan if plan in ("full", "free") else "full"

    def load(self) -> dict:
        return json.loads(self.report_path.read_text(encoding="utf-8"))

    def save(self, report: dict) -> None:
        self.report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

    # -- tools ---------------------------------------------------------
    def get_site(self, report: dict) -> dict:
        by_severity: dict[str, int] = {}
        for issue in report.get("issues", []):
            by_severity[issue.get("severity", "low")] = by_severity.get(issue.get("severity", "low"), 0) + int(issue.get("count", 0))
        by_status: dict[str, int] = {}
        for fix in report.get("fixes", []):
            by_status[fix.get("status", "proposed")] = by_status.get(fix.get("status", "proposed"), 0) + 1
        return tool_result({
            "site": report.get("start_url"),
            "score": report.get("score"),
            "scanned_at": report.get("scanned_at"),
            "pages_scanned": len(report.get("pages", [])),
            "issues_by_severity": by_severity,
            "fixes_by_status": by_status,
            "plan": self.plan,
        })

    def list_issues(self, report: dict, args: dict) -> dict:
        issues = report.get("issues", [])
        if self.plan == "free":
            issues = issues[:1]
        severity = args.get("severity")
        if severity:
            issues = [i for i in issues if i.get("severity") == severity]
        limit = int(args.get("limit", 20))
        trimmed = [{
            "type": i.get("type"),
            "title_ar": i.get("title_ar"),
            "severity": i.get("severity"),
            "count": i.get("count", len(i.get("urls", []))),
            "urls": i.get("urls", [])[:5],
            "evidence": i.get("evidence", []),
            "why_ar": i.get("why_ar"),
        } for i in issues[:limit]]
        return tool_result({"issues": trimmed, "plan": self.plan})

    def _pages_and_issues(self, report: dict) -> tuple[list[audit.Page], list[audit.Issue]]:
        page_fields = {f for f in audit.Page.__dataclass_fields__}
        pages = [audit.Page(**{k: v for k, v in p.items() if k in page_fields}) for p in report.get("pages", [])]
        issues = []
        for item in report.get("issues", []):
            issues.append(audit.Issue(
                type=item.get("type", ""),
                title_ar=item.get("title_ar", ""),
                severity=item.get("severity", "low"),
                why_ar=item.get("why_ar", ""),
                urls=list(item.get("urls", [])),
                evidence=list(item.get("evidence", [])),
            ))
        return pages, issues

    def get_fix(self, report: dict, args: dict) -> dict:
        fixes = report.get("fixes", [])
        fix = None
        if args.get("fix_id"):
            fix = next((f for f in fixes if f.get("id") == args["fix_id"]), None)
            if fix is None:
                return tool_error(f"لا يوجد إصلاح برقم {args['fix_id']}")
        elif args.get("issue_type"):
            fix = next((f for f in fixes if f.get("issue_type") == args["issue_type"]), None)
            if fix is None:
                pages, issues = self._pages_and_issues(report)
                target = [i for i in issues if i.type == args["issue_type"]]
                if not target:
                    return tool_error(f"لا توجد مشكلة من نوع {args['issue_type']} في هذا الفحص")
                if self.plan == "free" and report.get("issues") and report["issues"][0].get("type") != args["issue_type"]:
                    return tool_error("الخطة المجانية تتيح إصلاح أول مشكلة فقط")
                generated = audit.generate_fixes(pages, target, limit=1)
                if not generated:
                    return tool_error("هذه المشكلة تحتاج إصلاحًا يدويًا؛ لا إصلاح مولد لها بعد")
                new_fix = generated[0]
                new_fix.id = f"F{len(fixes) + 1}"
                fix = {
                    "id": new_fix.id, "issue_type": new_fix.issue_type, "url": new_fix.url,
                    "before": new_fix.before, "after": new_fix.after, "copy_text": new_fix.copy_text,
                    "reason_ar": new_fix.reason_ar, "status": new_fix.status,
                }
                fixes.append(fix)
                report["fixes"] = fixes
                self.save(report)
        else:
            return tool_error("حدد fix_id أو issue_type")
        if self.plan == "free" and report.get("issues") and fix.get("issue_type") != report["issues"][0].get("type"):
            return tool_error("الخطة المجانية تتيح إصلاح أول مشكلة فقط")
        issue = next((i for i in report.get("issues", []) if i.get("type") == fix.get("issue_type")), {})
        return tool_result({
            "fix": fix,
            "steps": [
                "اقرأ القيمة المقترحة في after وراجعها",
                "طبقها في كود الموقع أو محتواه ثم انشر",
                "سجل ما غيرته عبر report_fix",
                "أعد الفحص عبر recheck_page ولا تحسب الإصلاح قبل نجاحه",
            ],
            "evidence": issue.get("evidence", []),
            "affected_urls": issue.get("urls", [])[:10],
        })

    def report_fix(self, report: dict, args: dict) -> dict:
        fix_id = args.get("fix_id")
        summary = (args.get("summary") or "").strip()
        if not fix_id or not summary:
            return tool_error("fix_id وsummary مطلوبان")
        fix = next((f for f in report.get("fixes", []) if f.get("id") == fix_id), None)
        if fix is None:
            return tool_error(f"لا يوجد إصلاح برقم {fix_id}")
        fix["status"] = "applied"
        fix["agent_report"] = {
            "summary": summary,
            "changed_files": list(args.get("changed_files", [])),
            "reported_at": datetime.now(timezone.utc).isoformat(),
        }
        self.save(report)
        return tool_result({"fix": fix, "next_step": "أعد الفحص عبر recheck_page بعد النشر"})

    def recheck_page(self, report: dict, args: dict) -> dict:
        fix = None
        url = args.get("url", "")
        issue_type = args.get("issue_type", "")
        if args.get("fix_id"):
            fix = next((f for f in report.get("fixes", []) if f.get("id") == args["fix_id"]), None)
            if fix is None:
                return tool_error(f"لا يوجد إصلاح برقم {args['fix_id']}")
            url = fix.get("url", "")
            issue_type = fix.get("issue_type", "")
        if not url or not issue_type:
            return tool_error("حدد fix_id أو url مع issue_type")
        if issue_type == "missing_llms_txt":
            status, _, _, _, _, _ = audit.fetch(url)
            fixed = status == 200
        else:
            status, final_url, html_text, elapsed, size, error = audit.fetch(url)
            host = audit.normalize_host(urllib.parse.urlsplit(url).netloc)
            page = audit.parse_page(url, final_url, status, html_text, elapsed, size, error, host)
            fixed = audit.check_issue_on_page(page, issue_type)
        result = {
            "url": url,
            "issue_type": issue_type,
            "fixed": fixed,
            "status": "verified" if fixed else "remaining",
            "rechecked_at": datetime.now(timezone.utc).isoformat(),
        }
        if fix is not None:
            fix["status"] = result["status"]
            fix["rechecked_at"] = result["rechecked_at"]
            self.save(report)
            result["fix_id"] = fix.get("id")
        return tool_result(result)

    # -- JSON-RPC ------------------------------------------------------
    def handle(self, request: dict) -> dict | None:
        method = request.get("method", "")
        request_id = request.get("id")
        if method.startswith("notifications/"):
            return None
        if method == "initialize":
            result = {
                "protocolVersion": PROTOCOL_VERSION,
                "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": {"name": SERVER_NAME, "version": SERVER_VERSION},
            }
        elif method == "ping":
            result = {}
        elif method == "tools/list":
            result = {"tools": TOOLS}
        elif method == "resources/list":
            result = {"resources": []}
        elif method == "prompts/list":
            result = {"prompts": []}
        elif method == "tools/call":
            params = request.get("params", {})
            name = params.get("name", "")
            args = params.get("arguments", {}) or {}
            try:
                report = self.load()
            except Exception as exc:
                return {"jsonrpc": "2.0", "id": request_id, "result": tool_error(f"تعذر قراءة تقرير الموقع: {exc}")}
            handlers = {
                "get_site": lambda: self.get_site(report),
                "list_issues": lambda: self.list_issues(report, args),
                "get_fix": lambda: self.get_fix(report, args),
                "report_fix": lambda: self.report_fix(report, args),
                "recheck_page": lambda: self.recheck_page(report, args),
            }
            if name not in handlers:
                return {"jsonrpc": "2.0", "id": request_id, "result": tool_error(f"أداة غير معروفة: {name}")}
            result = handlers[name]()
        else:
            return {"jsonrpc": "2.0", "id": request_id, "error": {"code": -32601, "message": f"Method not found: {method}"}}
        return {"jsonrpc": "2.0", "id": request_id, "result": result}

    def serve(self) -> int:
        for line in sys.stdin:
            line = line.strip()
            if not line:
                continue
            try:
                request = json.loads(line)
            except json.JSONDecodeError:
                continue
            response = self.handle(request)
            if response is not None:
                sys.stdout.write(json.dumps(response, ensure_ascii=False) + "\n")
                sys.stdout.flush()
        return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="SEO/GEO Agent MCP server")
    parser.add_argument("--report", required=True, help="مسار report.json لموقع واحد")
    parser.add_argument("--plan", choices=["full", "free"], default="full")
    args = parser.parse_args()
    return SeoMcpServer(args.report, plan=args.plan).serve()


if __name__ == "__main__":
    sys.exit(main())
