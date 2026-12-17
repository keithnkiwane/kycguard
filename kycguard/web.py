"""Web layer. `route()` is a pure function (method, path, query, body, ip) -> (status, headers, bytes),
so everything is testable without a server. api/index.py adapts it to Vercel; scripts/serve.py runs it locally.

Data handling: uploaded files are processed in memory and are not stored by this application. The hosting
platform keeps its own standard request logs. Screening runs against SYNTHETIC watch lists only."""

import csv
import html
import io
import json
import os
import time
from collections import defaultdict, deque

from . import __version__, policy
from .agent import draft_note, provider_from_env
from .config import Config
from .engine import review_queue, screen_batch
from .generate import generate, make_lists

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MAX_BODY = 1_000_000          # bytes
MAX_APPLICANTS = 500
RATE_LIMIT = 30               # requests per IP per minute, per server instance (best effort, see README)
FIELDS = ["applicant_id", "full_name", "dob", "nationality", "country_of_residence", "id_type", "id_number",
          "id_check_digit", "id_issue_date", "id_expiry_date", "phone", "address", "selfie_match",
          "doc_ocr_confidence", "agent_id"]
NUMERIC = {"id_check_digit": int, "selfie_match": float, "doc_ocr_confidence": float}
_hits = defaultdict(deque)


class BadRequest(Exception):
    pass


# ------------------------------------------------------------------ input handling

def parse_applicants(body: bytes, content_type: str = "") -> list:
    if len(body) > MAX_BODY:
        raise BadRequest(f"upload is larger than {MAX_BODY // 1000} KB")
    try:
        text = body.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise BadRequest("file must be UTF-8 text (JSON or CSV)")
    text = text.strip()
    if not text:
        raise BadRequest("no data received")
    if text[0] in "[{":
        try:
            data = json.loads(text)
        except json.JSONDecodeError as e:
            raise BadRequest(f"invalid JSON: {e.msg}")
        rows = data.get("applicants") if isinstance(data, dict) else data
    else:
        rows = list(csv.DictReader(io.StringIO(text)))
    if not isinstance(rows, list) or not all(isinstance(r, dict) for r in rows):
        raise BadRequest("expected a list of applicant records")
    if not rows:
        raise BadRequest("no applicants in the file")
    if len(rows) > MAX_APPLICANTS:
        raise BadRequest(f"at most {MAX_APPLICANTS} applicants per request (got {len(rows)})")
    return [_clean(r, i) for i, r in enumerate(rows, start=1)]


def _clean(row: dict, i: int) -> dict:
    out = {}
    for k in FIELDS:
        v = row.get(k)
        if v is None or v == "":
            continue
        if k in NUMERIC:
            try:
                v = NUMERIC[k](v)
            except (TypeError, ValueError):
                continue                 # unreadable number: treated as missing, never as a pass
        else:
            v = str(v).strip()[:200]
        out[k] = v
    out.setdefault("applicant_id", f"ROW{i:04d}")
    return out


def screen(applicants: list, with_notes: bool = False) -> dict:
    cfg = Config()
    sanctions, peps = make_lists(seed=7)
    results = screen_batch(applicants, sanctions, peps, cfg)
    queue = review_queue(results)
    counts = {d: sum(1 for r in results if r["decision"] == d)
              for d in (policy.APPROVE, policy.REVIEW, policy.REJECT)}
    if with_notes:
        provider = provider_from_env()
        for r in queue[:25]:             # cap external LLM calls per request
            r["note"] = draft_note(r, provider)
    return {"count": len(results), "counts": counts, "queue_size": len(queue),
            "assumed_analyst_minutes": round(len(queue) * cfg.review_minutes),
            "assumption": f"{cfg.review_minutes:g} minutes per case is an ASSUMPTION, not a measurement",
            "watch_lists": "SYNTHETIC (invented names; not real sanctions or PEP data)",
            "config_digest": cfg.digest(), "queue": queue, "results": results}


# ------------------------------------------------------------------ pages

CSS = """
:root{--ink:#14201b;--mut:#5b6b63;--line:#dfe6e1;--bg:#f7f9f7;--acc:#0b6b4d;--warn:#9a5b00;--bad:#a12622}
*{box-sizing:border-box}body{margin:0;font:16px/1.55 system-ui,-apple-system,Segoe UI,sans-serif;color:var(--ink);background:var(--bg)}
header{border-bottom:1px solid var(--line);background:#fff}
nav{max-width:980px;margin:auto;padding:14px 20px;display:flex;gap:22px;align-items:center;flex-wrap:wrap}
nav b{font-size:18px;margin-right:auto}nav a{color:var(--ink);text-decoration:none;font-size:15px}nav a:hover{color:var(--acc)}
main{max-width:980px;margin:auto;padding:28px 20px 60px}h1{font-size:30px;line-height:1.2;margin:.2em 0 .4em}
h2{font-size:20px;margin:1.8em 0 .5em}.lead{font-size:18px;color:var(--mut);max-width:720px}
.badge{display:inline-block;font-size:12px;letter-spacing:.04em;text-transform:uppercase;border:1px solid var(--line);
border-radius:99px;padding:2px 10px;background:#fff;color:var(--mut)}
.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(200px,1fr));gap:14px;margin:18px 0}
.card{background:#fff;border:1px solid var(--line);border-radius:10px;padding:16px}.card .n{font-size:28px;font-weight:650}
.card .l{color:var(--mut);font-size:14px}table{border-collapse:collapse;width:100%;background:#fff;font-size:14px}
th,td{border:1px solid var(--line);padding:7px 10px;text-align:left;vertical-align:top}th{background:#eef3ef}
.REVIEW{color:var(--warn);font-weight:600}.REJECT_RECOMMENDED{color:var(--bad);font-weight:600}.APPROVE{color:var(--acc);font-weight:600}
textarea{width:100%;min-height:200px;font:13px ui-monospace,Menlo,monospace;padding:10px;border:1px solid var(--line);border-radius:8px}
button,.btn{background:var(--acc);color:#fff;border:0;border-radius:8px;padding:10px 18px;font-size:15px;cursor:pointer}
.btn2{background:#fff;color:var(--acc);border:1px solid var(--acc)}.note{background:#fff8e6;border:1px solid #f0dca0;border-radius:8px;padding:12px 14px;font-size:14px}
code{background:#eef3ef;padding:1px 5px;border-radius:4px;font-size:90%}pre{background:#fff;border:1px solid var(--line);padding:12px;overflow:auto;border-radius:8px}
footer{max-width:980px;margin:auto;padding:0 20px 40px;color:var(--mut);font-size:13px}
"""

NAV = [("/", "Overview"), ("/analyze", "Screen applicants"), ("/evaluation", "Evaluation"), ("/how-it-works", "How it works")]
DATA_NOTICE = ("All data here is <b>synthetic</b>: invented people and invented watch lists. Uploaded files are processed "
               "in memory and are not stored by the application; the hosting platform keeps standard request logs.")


def page(title: str, body: str) -> bytes:
    links = "".join(f'<a href="{h}">{html.escape(t)}</a>' for h, t in NAV)
    return (f"<!doctype html><html lang=en><meta charset=utf-8><meta name=viewport content='width=device-width,initial-scale=1'>"
            f"<title>{html.escape(title)} | KYCGuard</title><style>{CSS}</style><header><nav><b>KYCGuard</b>{links}</nav></header>"
            f"<main>{body}</main><footer>KYCGuard v{__version__}. {DATA_NOTICE}</footer></html>").encode()


def _pct(x):
    return "n/a" if x is None else f"{x * 100:.1f}%"


def _load_report():
    try:
        with open(os.path.join(ROOT, "reports", "results.json"), encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return None


def home() -> bytes:
    rep = _load_report()
    cards = ""
    if rep and "holdout" in rep["datasets"]:
        h = rep["datasets"]["holdout"]["screening_comparison"]
        k, e, f = h["kycguard"]["decisions"], h["exact_name_match"]["decisions"], h["name_only_fuzzy"]["decisions"]
        cards = f"""<h2>Headline result (frozen holdout, {rep['datasets']['holdout']['n']:,} synthetic applicants)</h2>
<div class=grid>
<div class=card><div class=n>{_pct(k['unsafe_approval_rate'])}</div><div class=l>risky applicants wrongly approved by KYCGuard<br>(exact name matching: {_pct(e['unsafe_approval_rate'])})</div></div>
<div class=card><div class=n>{_pct(k['clean_flagged_rate'])}</div><div class=l>clean applicants flagged by KYCGuard<br>(fuzzy name matching alone: {_pct(f['clean_flagged_rate'])})</div></div>
<div class=card><div class=n>{k['analyst_queue']}</div><div class=l>cases for analysts, vs {f['analyst_queue']} for name-only fuzzy matching</div></div>
</div><p class=note>Same four checks for every system (sanctions, PEP, expired, underage). The holdout was scored once, after the settings were frozen.
Synthetic data written by the same author as the engine: read this as evidence the method works, not as a production accuracy claim.</p>"""
    body = f"""<span class=badge>Bank onboarding</span><h1>KYC screening that finds the risky applicants and leaves the clean ones alone</h1>
<p class=lead>KYCGuard checks each new customer's document, screens them against sanctions and PEP lists, and spots duplicate identities and
shared-phone fraud rings. Every flag shows its evidence. Detection is deterministic code. An LLM only drafts the case note, and a validator
rejects the note if it drops or invents a finding. People make every decline decision.</p>
<p><a class=btn href=/analyze>Screen a batch</a> &nbsp; <a class="btn btn2" href=/evaluation>See the evaluation</a></p>{cards}
<h2>What it does</h2><div class=grid>
<div class=card><b>Document checks</b><div class=l>ICAO 9303 check digits, expiry, minimum age, image quality, selfie match.</div></div>
<div class=card><b>List screening</b><div class=l>Fuzzy names across spellings and word order, cleared only with a recorded reason when date of birth disagrees.</div></div>
<div class=card><b>Fraud patterns</b><div class=l>Duplicate identities and phone-sharing rings, with households told apart from rings.</div></div>
<div class=card><b>Control and audit</b><div class=l>Second reviewer to override a reject recommendation. Hash-chained log with no personal data.</div></div></div>"""
    return page("Overview", body)


def analyze_form(msg: str = "") -> bytes:
    body = f"""<h1>Screen a batch of applicants</h1><p class=lead>Paste JSON or CSV (up to {MAX_APPLICANTS} applicants, {MAX_BODY // 1000} KB),
or screen a generated synthetic sample. Fields: <code>{html.escape(', '.join(FIELDS))}</code>.</p>{msg}
<form method=post action=/analyze><textarea name=data placeholder='[{{"applicant_id":"A1","full_name":"...","dob":"1990-05-10", ...}}]'></textarea>
<p><button>Screen pasted data</button> &nbsp; <button class=btn2 name=sample value=1 formnovalidate>Screen a synthetic sample (200)</button></p></form>
<p class=note>{DATA_NOTICE} Screening uses <b>synthetic</b> watch lists, so a real person's name will not match anything meaningful.</p>"""
    return page("Screen applicants", body)


def _evidence(f):
    return html.escape(json.dumps(f["evidence"], sort_keys=True))


def analyze_result(out: dict) -> bytes:
    c = out["counts"]
    rows = ""
    for r in out["queue"][:100]:
        fl = "<br>".join(f"<b>{html.escape(f['check'])}</b>: {html.escape(f['summary'])}<br><small>{_evidence(f)}</small>"
                         for f in r["findings"])
        rows += (f"<tr><td>{html.escape(str(r['applicant_id']))}</td><td class={r['decision']}>{html.escape(r['decision'])}</td>"
                 f"<td>{fl}</td><td>{html.escape(r['next_step'])}</td></tr>")
    more = f"<p>Showing the first 100 of {out['queue_size']} cases. Use the JSON API for the rest.</p>" if out["queue_size"] > 100 else ""
    body = f"""<h1>Screening result</h1><div class=grid>
<div class=card><div class=n>{out['count']}</div><div class=l>applicants</div></div>
<div class=card><div class="n APPROVE">{c[policy.APPROVE]}</div><div class=l>approved automatically</div></div>
<div class=card><div class="n REVIEW">{c[policy.REVIEW]}</div><div class=l>sent to review</div></div>
<div class=card><div class="n REJECT_RECOMMENDED">{c[policy.REJECT]}</div><div class=l>reject recommended (human decides)</div></div></div>
<p>Analyst queue: {out['queue_size']} cases, about {out['assumed_analyst_minutes']} minutes. <small>{html.escape(out['assumption'])}.</small></p>
<table><tr><th>Applicant</th><th>Recommendation</th><th>Findings and evidence</th><th>Next step</th></tr>{rows or '<tr><td colspan=4>No cases need review.</td></tr>'}</table>{more}
<p class=note>Watch lists: {html.escape(out['watch_lists'])}. Nothing is declined automatically.</p><p><a href=/analyze>Screen another batch</a></p>"""
    return page("Result", body)


def evaluation() -> bytes:
    rep = _load_report()
    if not rep:
        return page("Evaluation", "<h1>Evaluation</h1><p>No report found. Run <code>python -m kycguard.evals</code>.</p>")
    body = "<h1>Evaluation</h1><p class=lead>Synthetic applicants with known ground truth. Three datasets: an easy dev set, a harder dev set used for tuning, and a holdout scored once after the settings were frozen.</p>"
    for name, d in rep["datasets"].items():
        sc = d["screening_comparison"]
        rows = "".join(
            f"<tr><td>{html.escape(s)}</td><td>{v['decisions']['unsafe_approvals']}/{v['decisions']['risky_cases']} ({_pct(v['decisions']['unsafe_approval_rate'])})</td>"
            f"<td>{v['decisions']['clean_sent_to_review'] + v['decisions']['clean_wrongly_rejected']}/{v['decisions']['clean_cases']} ({_pct(v['decisions']['clean_flagged_rate'])})</td>"
            f"<td>{v['decisions']['analyst_queue']}</td></tr>" for s, v in sc.items())
        body += (f"<h2>{html.escape(name)} <span class=badge>{html.escape(d['profile'])}, {d['n']:,} applicants, SYNTHETIC</span></h2>"
                 f"<table><tr><th>System (same 4 checks)</th><th>Risky approved</th><th>Clean flagged</th><th>Queue</th></tr>{rows}</table>")
    body += "<p>The full per-check table with confidence intervals and the face-match threshold sweep is in <code>reports/results.md</code> in the repository.</p>"
    return page("Evaluation", body)


def how_it_works() -> bytes:
    body = """<h1>How it works</h1>
<h2>Decision rules</h2><p><b>Hard findings</b> (sanctions match, underage, expired document, invalid document number) produce <code>REJECT_RECOMMENDED</code>.
<b>Soft findings</b> (PEP match, face mismatch, duplicate identity, shared-phone ring, poor image, bad data) produce <code>REVIEW</code>. No findings means <code>APPROVE</code>.
A person makes every decline. A sanctions match can only be escalated to compliance. Overriding a reject recommendation needs a second reviewer.</p>
<h2>Where the LLM fits</h2><p>Nowhere in detection. It drafts the analyst's note from the findings. The note must cite every finding code, add none, and state the exact recommendation,
or it is replaced by a deterministic template and the fallback is logged.</p>
<h2>Known limits</h2><ul><li>Synthetic data from the same author as the engine.</li><li>Phone-sharing rings that also share one address look like households and are missed.</li>
<li>The face-match threshold trades false alarms against missed mismatches; the sweep is published.</li>
<li>Real use needs licensed watch lists, a real face-matching and OCR vendor, and a compliance review.</li></ul>"""
    return page("How it works", body)


LLMS = """# KYCGuard
> KYC screening for bank onboarding: document checks, sanctions and PEP screening, duplicate identities and fraud-ring detection, with evidence for every flag.
> All data is SYNTHETIC. Detection is deterministic; an LLM only drafts case notes and cannot change a decision.

## Pages
- /: overview and headline results
- /analyze: screen a batch (JSON or CSV, max 500 applicants)
- /evaluation: results on dev, hard dev and a frozen holdout
- /how-it-works: rules, controls and limits

## API
- POST /api/screen: body is JSON or CSV applicants, returns JSON. Add ?notes=1 for draft case notes.
- GET /api/sample?n=50&seed=1: synthetic applicants to try it with.
- GET /health
"""


# ------------------------------------------------------------------ routing

def _resp(status, ctype, body, extra=None):
    h = {"Content-Type": ctype, "X-Content-Type-Options": "nosniff", "Referrer-Policy": "no-referrer",
         "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; form-action 'self'; base-uri 'none'",
         "Cache-Control": "no-store"}
    h.update(extra or {})
    return status, h, body if isinstance(body, bytes) else body.encode()


def _json(status, obj):
    return _resp(status, "application/json", json.dumps(obj, sort_keys=True))


def _limited(ip: str, now: float) -> bool:
    q = _hits[ip]
    while q and now - q[0] > 60:
        q.popleft()
    if len(q) >= RATE_LIMIT:
        return True
    q.append(now)
    return False


def _form_value(body: bytes, key: str):
    from urllib.parse import parse_qs
    return parse_qs(body.decode("utf-8", "replace"), keep_blank_values=True).get(key, [None])[0]


def route(method: str, path: str, query: dict = None, body: bytes = b"", ip: str = "-", content_type: str = "",
          now: float = None):
    query = query or {}
    path = path.split("?")[0].rstrip("/") or "/"
    if _limited(ip, time.time() if now is None else now):
        return _json(429, {"error": "too many requests, try again in a minute"})
    if len(body) > MAX_BODY * 2:
        return _json(413, {"error": "request too large"})
    try:
        if method == "GET":
            pages = {"/": home, "/analyze": analyze_form, "/evaluation": evaluation, "/how-it-works": how_it_works}
            if path in pages:
                return _resp(200, "text/html; charset=utf-8", pages[path]())
            if path == "/llms.txt":
                return _resp(200, "text/plain; charset=utf-8", LLMS)
            if path == "/health":
                return _json(200, {"status": "ok", "version": __version__})
            if path == "/api/sample":
                n = max(1, min(MAX_APPLICANTS - 100, int(query.get("n", 50))))
                d = generate(int(query.get("seed", 1)), n, "hard")
                return _json(200, {"synthetic": True, "applicants": d["applicants"]})
        elif method == "POST":
            if path == "/api/screen":
                apps = parse_applicants(body, content_type)
                return _json(200, {k: v for k, v in screen(apps, query.get("notes") == "1").items()})
            if path == "/analyze":
                if _form_value(body, "sample"):
                    apps = generate(int(time.time()) % 1000, 200, "hard")["applicants"]
                else:
                    apps = parse_applicants((_form_value(body, "data") or "").encode(), content_type)
                return _resp(200, "text/html; charset=utf-8", analyze_result(screen(apps)))
        else:
            return _json(405, {"error": "method not allowed"})
        return _json(404, {"error": "not found"})
    except BadRequest as e:
        if path == "/analyze":
            return _resp(400, "text/html; charset=utf-8",
                         analyze_form(f"<p class=note><b>Could not read that:</b> {html.escape(str(e))}</p>"))
        return _json(400, {"error": str(e)})
    except ValueError:
        return _json(400, {"error": "invalid parameter"})
