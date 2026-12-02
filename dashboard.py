#!/usr/bin/env python3
"""Build a standalone Arabic RTL dashboard from a Phase 1 report.json."""

from __future__ import annotations

import html
import json
import sys
from pathlib import Path

SEVERITY_AR = {"high": "عالية", "medium": "متوسطة", "low": "منخفضة"}
STATUS_AR = {
    "proposed": "مقترح — ينتظر الموافقة",
    "approved": "معتمد",
    "applied": "مطبق — ينتظر إعادة الفحص",
    "verified": "تم التحقق من الإصلاح",
    "remaining": "المشكلة ما زالت موجودة",
}


def esc(value: object) -> str:
    return html.escape(str(value or ""), quote=True)


def status_text(code: object) -> str:
    return "متاح" if code == 200 else f"غير متاح ({esc(code)})"


def build_dashboard(report: dict) -> str:
    score = int(report.get("score", 0))
    pages = report.get("pages", [])
    issues = report.get("issues", [])
    fixes = report.get("fixes", [])
    prompts = report.get("geo_prompts", [])
    meta = report.get("site_meta", {})
    blocked = meta.get("ai_bots_blocked", [])

    issue_cards = []
    for issue in issues:
        severity = issue.get("severity", "low")
        evidence_items = "".join(f"<li>{esc(item)}</li>" for item in issue.get("evidence", []))
        url_items = "".join(
            f'<li><a href="{esc(url)}" target="_blank" rel="noopener">{esc(url)}</a></li>'
            for url in issue.get("urls", [])[:20]
        )
        issue_cards.append(
            f"""
            <article class="card issue sev-{esc(severity)}">
              <div class="row"><h3>{esc(issue.get('title_ar'))}</h3>
              <span class="badge">{esc(SEVERITY_AR.get(severity, severity))} · {esc(issue.get('count', len(issue.get('urls', []))))} صفحة</span></div>
              <p>{esc(issue.get('why_ar'))}</p>
              <h4>الدليل</h4><ul>{evidence_items}</ul>
              <details><summary>الصفحات المتأثرة</summary><ul>{url_items}</ul></details>
            </article>"""
        )

    fix_cards = []
    for fix in fixes:
        status = fix.get("status", "proposed")
        fix_cards.append(
            f"""
            <article class="card fix" data-fix-id="{esc(fix.get('id'))}">
              <div class="row"><h3>{esc(fix.get('id'))} — إصلاح جاهز للمراجعة</h3>
              <span class="badge status">{esc(STATUS_AR.get(status, status))}</span></div>
              <p class="url"><a href="{esc(fix.get('url'))}" target="_blank" rel="noopener">{esc(fix.get('url'))}</a></p>
              <div class="before-after">
                <div><h4>قبل</h4><pre>{esc(fix.get('before'))}</pre></div>
                <div><h4>بعد</h4><pre>{esc(fix.get('after'))}</pre></div>
              </div>
              <p>{esc(fix.get('reason_ar'))}</p>
              <div class="actions">
                <button type="button" class="copy" data-copy="{esc(fix.get('copy_text'))}">نسخ الإصلاح</button>
                <button type="button" class="approve">اعتماد محلي للمراجعة</button>
              </div>
              <p class="note">الاعتماد هنا للمراجعة داخل اللوحة فقط. النشر الفعلي يتم في موقعك، وبعده تعيد الأداة الفحص للتحقق.</p>
            </article>"""
        )

    prompt_items = "".join(
        f'<li><span>{esc(item.get("prompt"))}</span><button type="button" class="copy small" data-copy="{esc(item.get("prompt"))}">نسخ</button></li>'
        for item in prompts[:20]
    )

    page_rows = "".join(
        f"<tr><td><a href=\"{esc(p.get('final_url') or p.get('url'))}\" target=\"_blank\" rel=\"noopener\">{esc(p.get('final_url') or p.get('url'))}</a></td>"
        f"<td>{esc(p.get('status'))}</td><td>{esc(p.get('title'))}</td><td>{esc(p.get('word_count'))}</td><td>{esc(p.get('elapsed_s'))} ث</td></tr>"
        for p in pages
    )

    return f"""<!doctype html>
<html lang="ar" dir="rtl">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>لوحة تحكم وكيل SEO وGEO</title>
<style>
  :root {{ --bg:#07181d; --panel:#0d242c; --panel2:#10303a; --text:#eef7f5; --muted:#a9c4bf; --accent:#35d0ba; --warn:#f5b84c; --bad:#ff7a7a; --line:#1d4652; }}
  * {{ box-sizing:border-box; }}
  body {{ margin:0; font-family:system-ui,-apple-system,"Segoe UI",Tahoma,Arial,sans-serif; background:radial-gradient(1000px 500px at 80% -10%, #14505f, var(--bg)); color:var(--text); }}
  main {{ max-width:1180px; margin:0 auto; padding:28px 18px 48px; }}
  header {{ display:flex; gap:22px; align-items:center; justify-content:space-between; flex-wrap:wrap; }}
  h1 {{ margin:0 0 8px; font-size:34px; }} h2 {{ margin:30px 0 14px; font-size:24px; }} h3 {{ margin:0; font-size:19px; }} h4 {{ margin:14px 0 6px; color:var(--muted); }}
  a {{ color:var(--accent); overflow-wrap:anywhere; }} p {{ line-height:1.8; }}
  .score {{ width:150px; height:150px; border-radius:50%; display:grid; place-items:center; background:conic-gradient(var(--accent) {score}%, #1d4652 0); }}
  .score div {{ width:118px; height:118px; border-radius:50%; background:var(--panel); display:grid; place-items:center; text-align:center; }}
  .score b {{ font-size:36px; display:block; }}
  .grid {{ display:grid; grid-template-columns:repeat(auto-fit,minmax(180px,1fr)); gap:14px; margin-top:22px; }}
  .card {{ background:linear-gradient(180deg,var(--panel2),var(--panel)); border:1px solid var(--line); border-radius:18px; padding:18px; margin:14px 0; box-shadow:0 12px 30px rgba(0,0,0,.25); }}
  .stat b {{ font-size:30px; display:block; }} .stat span,.note {{ color:var(--muted); }}
  .row {{ display:flex; justify-content:space-between; gap:12px; align-items:center; flex-wrap:wrap; }}
  .badge {{ border:1px solid var(--line); border-radius:999px; padding:5px 10px; color:var(--muted); white-space:nowrap; }}
  .sev-high {{ border-inline-start:5px solid var(--bad); }} .sev-medium {{ border-inline-start:5px solid var(--warn); }} .sev-low {{ border-inline-start:5px solid var(--accent); }}
  ul {{ line-height:1.9; padding-inline-start:22px; }} pre {{ white-space:pre-wrap; overflow-wrap:anywhere; background:#07181d; border:1px solid var(--line); border-radius:12px; padding:12px; line-height:1.7; }}
  .before-after {{ display:grid; grid-template-columns:1fr 1fr; gap:14px; }} @media (max-width:760px) {{ .before-after {{ grid-template-columns:1fr; }} }}
  button {{ border:0; border-radius:999px; padding:10px 16px; cursor:pointer; font-weight:700; background:var(--accent); color:#04231e; }}
  button.approve {{ background:transparent; color:var(--text); border:1px solid var(--accent); }} button.small {{ padding:5px 10px; }}
  .actions {{ display:flex; gap:10px; flex-wrap:wrap; margin-top:12px; }}
  .prompts li {{ display:flex; justify-content:space-between; gap:12px; align-items:center; margin:8px 0; }}
  table {{ width:100%; border-collapse:collapse; overflow:hidden; }} th,td {{ border-bottom:1px solid var(--line); padding:10px; text-align:right; vertical-align:top; }} th {{ color:var(--muted); }}
  .table-wrap {{ overflow-x:auto; }} .approved {{ outline:2px solid var(--accent); }}
</style>
</head>
<body>
<main>
  <header>
    <div>
      <h1>لوحة تحكم وكيل SEO وGEO</h1>
      <p>الموقع: <a href="{esc(report.get('start_url'))}" target="_blank" rel="noopener">{esc(report.get('start_url'))}</a><br>
      تاريخ الفحص: {esc(report.get('scanned_at'))}</p>
    </div>
    <div class="score" aria-label="درجة الموقع {score} من 100"><div><span><b>{score}</b>من 100</span></div></div>
  </header>

  <section class="grid">
    <div class="card stat"><b>{len(pages)}</b><span>صفحة فُحصت</span></div>
    <div class="card stat"><b>{len(issues)}</b><span>نوع مشكلة</span></div>
    <div class="card stat"><b>{len(fixes)}</b><span>إصلاح جاهز</span></div>
    <div class="card stat"><b>{len(prompts)}</b><span>سؤال GEO للتتبع</span></div>
    <div class="card stat"><b>{'ممنوع: ' + esc(', '.join(blocked)) if blocked else 'مسموح'}</b><span>وصول برامج الذكاء الاصطناعي</span></div>
    <div class="card stat"><b>{status_text(meta.get('sitemap_status'))} / {status_text(meta.get('llms_status'))}</b><span>خريطة الموقع / ملف llms.txt</span></div>
  </section>

  <h2>المشاكل مرتبة من الأهم</h2>
  {''.join(issue_cards) or '<div class="card">لا مشاكل في الفحوصات الحالية.</div>'}

  <h2>الإصلاحات الجاهزة للمراجعة</h2>
  {''.join(fix_cards) or '<div class="card">لا إصلاحات جاهزة في هذا الفحص.</div>'}

  <h2>أسئلة GEO المقترحة للتتبع</h2>
  <div class="card"><p>هذه أسئلة عملاء جاهزة للقياس في مرحلة تتبع الظهور، ولم تُرسل لأي أداة ذكاء اصطناعي في هذا الفحص.</p><ul class="prompts">{prompt_items}</ul></div>

  <h2>الصفحات المفحوصة</h2>
  <div class="card table-wrap"><table><thead><tr><th>الرابط</th><th>الحالة</th><th>العنوان</th><th>الكلمات</th><th>الاستجابة</th></tr></thead><tbody>{page_rows}</tbody></table></div>

  <div class="card"><h3>حدود الفحص</h3><p>زمن الاستجابة قياس خادم فقط وليس قياس سرعة جوال كاملًا. لا يُنشر أي إصلاح قبل موافقة صاحب الموقع، ولا ضمان لمركز أول في جوجل.</p></div>
</main>
<script>
  document.querySelectorAll('button.copy').forEach(function(btn) {{
    btn.addEventListener('click', async function() {{
      try {{ await navigator.clipboard.writeText(btn.dataset.copy || ''); btn.textContent = 'تم النسخ'; }}
      catch (e) {{ btn.textContent = 'انسخ يدويًا من النص'; }}
      setTimeout(function() {{ btn.textContent = btn.classList.contains('small') ? 'نسخ' : 'نسخ الإصلاح'; }}, 1800);
    }});
  }});
  document.querySelectorAll('.fix').forEach(function(card) {{
    var id = card.dataset.fixId;
    var btn = card.querySelector('button.approve');
    try {{ if (localStorage.getItem('seo-agent-approved-' + id) === '1') {{ card.classList.add('approved'); btn.textContent = 'معتمد محليًا'; }} }} catch (e) {{}}
    btn.addEventListener('click', function() {{
      card.classList.toggle('approved');
      var on = card.classList.contains('approved');
      btn.textContent = on ? 'معتمد محليًا' : 'اعتماد محلي للمراجعة';
      try {{ localStorage.setItem('seo-agent-approved-' + id, on ? '1' : '0'); }} catch (e) {{}}
    }});
  }});
</script>
</body>
</html>"""


def main() -> int:
    if len(sys.argv) < 2:
        print("الاستخدام: python3 dashboard.py report.json [dashboard.html]")
        return 1
    report_path = Path(sys.argv[1])
    out_path = Path(sys.argv[2]) if len(sys.argv) > 2 else report_path.with_name("dashboard.html")
    report = json.loads(report_path.read_text(encoding="utf-8"))
    out_path.write_text(build_dashboard(report), encoding="utf-8")
    print(f"لوحة التحكم: {out_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
