"""Command-line quality gates and portable HTML reports."""
from __future__ import annotations
import argparse
import html
import json
from pathlib import Path
import sys
from .audit import audit_asset, scan_assets, compare_reports, AuditError, PROFILES

def _load(path):
    raw=Path(path).read_bytes()
    if len(raw)>32*1024*1024:raise AuditError("Report or configuration exceeds 32 MiB")
    return json.loads(raw)

def _write(path,content):
    if path=="-":print(content);return
    out=Path(path)
    out.parent.mkdir(parents=True,exist_ok=True)
    # Do not overwrite existing asset source files. Reports must have a report extension.
    if out.suffix.lower() not in (".json",".html"):raise AuditError("Output must end in .json or .html")
    out.write_text(content,encoding="utf-8")

def _html(report):
    esc=lambda x:html.escape(str(x),quote=True)
    if report["kind"]=="asset":
        assets=[report];failures=[]
    elif report["kind"]=="scan":
        assets=report["assets"];failures=report["failures"]
    else:
        assets=[];failures=[]
    issues=sum(r["issue_counts"]["error"] for r in assets)
    warnings=sum(r["issue_counts"]["warning"] for r in assets)
    cards="".join(f"""
      <article><div class="asset-title"><h2>{esc(a['asset'])}</h2><span class="{ 'bad' if a['issue_counts']['error'] else 'warn' if a['issue_counts']['warning'] else 'ok' }">{'Errors' if a['issue_counts']['error'] else 'Warnings' if a['issue_counts']['warning'] else 'Passed checks'}</span></div>
      <div class="metrics">{''.join(f'<div><small>{esc(label)}</small><b>{a["metrics"][key]:,}</b><span>{esc(unit)}</span></div>' for key,label,unit in [('triangles','Triangles','unique primitive total'),('vertices','Vertices','accessor count'),('materials','Materials','declared'),('max_texture_size','Max texture','pixels'),('total_bytes','Package size','bytes')])}</div>
      <table><thead><tr><th>Severity</th><th>Rule</th><th>Location</th><th>Finding</th></tr></thead><tbody>{''.join(f'<tr><td><span class="{ "bad" if i["severity"]=="error" else "warn" if i["severity"]=="warning" else "info" }">{esc(i["severity"])}</span></td><td>{esc(i["code"])}</td><td>{esc(i["location"])}</td><td>{esc(i["message"])}</td></tr>' for i in a['issues']) or '<tr><td colspan="4">No findings</td></tr>'}</tbody></table>
      </article>""" for a in assets)
    if report["kind"]=="diff":
        cards="<article><h2>Changes</h2><table><thead><tr><th>Asset</th><th>Change</th><th>Metric deltas</th><th>New issues</th></tr></thead><tbody>"+ "".join(f"<tr><td>{esc(c['asset'])}</td><td>{esc(c['change'])}</td><td>{esc(', '.join(f'{k}: {v:+,}' for k,v in c.get('delta',{}).items()))}</td><td>{esc(len(c.get('new_issues',[])))}</td></tr>" for c in report['changes'])+"</tbody></table></article>"
    if failures:
        cards+="<article><h2>Unprocessed files</h2><ul>"+''.join(f"<li>{esc(f['asset'])}: {esc(f['error'])}</li>" for f in failures)+"</ul></article>"
    summary=(f'<div class="summary"><div><small>Assets</small><b>{len(assets)}</b></div><div><small>Errors</small><b>{issues+len(failures)}</b></div><div><small>Warnings</small><b>{warnings}</b></div></div>' if report['kind']!='diff' else "")
    return f"""<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Asset Passport report</title><style>*{{box-sizing:border-box}}body{{margin:0;background:#101519;color:#edf2f4;font:14px/1.55 system-ui,sans-serif}}main{{max-width:1200px;margin:auto;padding:32px 5vw}}header{{display:flex;align-items:center;justify-content:space-between;border-bottom:1px solid #303b43;margin-bottom:24px;padding-bottom:18px}}h1{{margin:0;font-size:24px;letter-spacing:-.5px}}h2{{font-size:17px;margin:0;overflow-wrap:anywhere}}small{{color:#9aadb8}}.summary,.metrics{{display:grid;grid-template-columns:repeat(auto-fit,minmax(125px,1fr));gap:10px;margin:18px 0}}.summary>div,.metrics>div{{background:#202a31;border-radius:8px;padding:12px;display:flex;flex-direction:column}}b{{font-size:22px}}.metrics span{{font-size:11px;color:#9aadb8}}article{{background:#172027;border:1px solid #303b43;border-radius:13px;padding:20px;margin:15px 0;overflow:auto}}.asset-title{{display:flex;justify-content:space-between;gap:12px;align-items:center}}table{{border-collapse:collapse;width:100%;text-align:left}}td,th{{padding:10px 8px;border-bottom:1px solid #303b43;vertical-align:top;overflow-wrap:anywhere}}th{{color:#9eb0ba}}.ok,.warn,.bad,.info{{padding:3px 8px;border-radius:5px;font-size:12px;font-weight:600;white-space:nowrap}}.ok{{background:#164b42;color:#9fefd2}}.warn{{background:#5c4317;color:#ffdc8b}}.bad{{background:#5a252b;color:#ffbec6}}.info{{background:#25445c;color:#b6ddff}}footer{{color:#9aadb8;font-size:12px;margin-top:20px}}</style></head><body><main><header><div><h1>Asset Passport</h1><small>Local asset quality report</small></div><small>Profile: {esc(report.get('profile',report.get('after_profile','diff')))}</small></header>{summary}{cards}<footer>Metadata inspection only. Budgets are configurable heuristics, not performance guarantees. No assets are modified.</footer></main></body></html>"""

def _gate(report,fail_on):
    if fail_on=="never":return 0
    if report["kind"]=="asset":
        counts=report["issue_counts"]
        return 1 if counts["error"] or (fail_on=="warning" and counts["warning"]) else 0
    if report["kind"]=="scan":
        counts=report["summary"]
        return 1 if counts["failed"] or counts["errors"] or (fail_on=="warning" and counts["warnings"]) else 0
    return 1 if any(i["severity"]=="error" or (fail_on=="warning" and i["severity"]=="warning") for c in report["changes"] for i in c.get("new_issues",[])) else 0

def main(argv=None):
    parser=argparse.ArgumentParser(prog="asset-passport",description="Offline glTF/GLB quality inspection, budgets and regressions.")
    subs=parser.add_subparsers(dest="command",required=True)
    for name in ("audit","scan"):
        p=subs.add_parser(name);p.add_argument("path");p.add_argument("--profile",choices=PROFILES,default="desktop")
        p.add_argument("--budgets",help="JSON file with budget overrides")
        p.add_argument("--output","-o",default="-",help="JSON or HTML report path; stdout by default")
        p.add_argument("--format",choices=("json","html"),default="json")
        p.add_argument("--fail-on",choices=("error","warning","never"),default="error")
    p=subs.add_parser("diff");p.add_argument("before");p.add_argument("after")
    p.add_argument("--output","-o",default="-");p.add_argument("--format",choices=("json","html"),default="json")
    p.add_argument("--fail-on",choices=("error","warning","never"),default="error")
    args=parser.parse_args(argv)
    try:
        if args.command=="diff":report=compare_reports(_load(args.before),_load(args.after))
        else:
            custom=_load(args.budgets) if args.budgets else None
            if custom is not None and not isinstance(custom,dict):raise AuditError("Budget overrides must be an object")
            report=(audit_asset if args.command=="audit" else scan_assets)(args.path,args.profile,custom)
        fmt="html" if args.output.endswith(".html") else args.format
        if args.output!="-":
            output=Path(args.output).resolve()
            source_paths=[Path(args.path).resolve()] if args.command=="audit" else [Path(args.before).resolve(),Path(args.after).resolve()] if args.command=="diff" else []
            # Never overwrite the direct input, and never write a source glTF/GLB.
            if output in source_paths or output.suffix.lower() not in (".json",".html"):raise AuditError("Choose a separate .json or .html output")
        _write(args.output,_html(report) if fmt=="html" else json.dumps(report,indent=2,ensure_ascii=False))
        return _gate(report,args.fail_on)
    except (AuditError,OSError,ValueError,TypeError,KeyError,RecursionError) as exc:
        print(f"asset-passport: {exc}",file=sys.stderr);return 2

if __name__=="__main__":raise SystemExit(main())
