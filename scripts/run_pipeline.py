"""End-to-end run on synthetic data: screen -> draft notes -> open cases -> simulate analyst decisions
-> write and verify the hash-chained audit log.   python scripts/run_pipeline.py [--n 500] [--seed 3]"""
import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from kycguard import audit  # noqa: E402
from kycguard.agent import draft_note, provider_from_env  # noqa: E402
from kycguard.casework import CaseError, CaseManager  # noqa: E402
from kycguard.config import Config  # noqa: E402
from kycguard.engine import review_queue, screen_batch  # noqa: E402
from kycguard.generate import generate  # noqa: E402

ap = argparse.ArgumentParser()
ap.add_argument("--n", type=int, default=500)
ap.add_argument("--seed", type=int, default=3)
ap.add_argument("--log", default="reports/audit.jsonl")
a = ap.parse_args()

data = generate(a.seed, a.n, "hard")
results = screen_batch(data["applicants"], data["sanctions"], data["peps"], Config())
os.makedirs(os.path.dirname(a.log) or ".", exist_ok=True)
open(a.log, "w").close()
log = audit.AuditLog(path=a.log)
cases, provider = CaseManager(log), provider_from_env()
for r in results:
    cases.open_case(r, draft_note(r, provider) if r["decision"] != "APPROVE" else None)

# stand-in analyst: confirms what the engine found; sanctions hits are escalated, never declined
done = refused = 0
for r in review_queue(results):
    cid = f"C-{r['applicant_id']}"
    decision = "ESCALATE" if "sanctions_match" in cases.cases[cid]["checks"] else "DECLINE"
    try:
        cases.decide(cid, "analyst.1", decision, "Findings confirmed against the evidence shown.")
        done += 1
    except CaseError:
        refused += 1
ok, bad = log.verify()
print(f"applicants={len(results)} cases_decided={done} refused_by_rules={refused} log_entries={len(log.entries)} "
      f"chain_ok={ok} head={log.head[:16]}")
tampered = [dict(e) for e in log.entries]
tampered[len(tampered) // 2] = {**tampered[len(tampered) // 2], "payload": {"tampered": True}}
print("tamper check ->", audit.verify(tampered))
