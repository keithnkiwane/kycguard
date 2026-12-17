"""Deterministic KYC engine. Every finding carries its evidence; every cleared
near-match is recorded with the reason it was cleared. No LLM is involved here."""

from collections import defaultdict
from datetime import date

from . import mrz, policy
from .config import Config
from .names import normalize, similarity


def _parse(d):
    return date.fromisoformat(str(d))


def _swap(d: date):
    return date(d.year, d.day, d.month) if d.day <= 12 else None


def _finding(check, summary, **evidence):
    return {"check": check, "severity": "hard" if check in policy.HARD else "review",
            "weight": policy.WEIGHTS[check], "summary": summary, "evidence": evidence}


# ------------------------------------------------------------ document / data checks

def check_document(a: dict, cfg: Config) -> list:
    out = []
    try:
        today = _parse(cfg.as_of)
        dob, expiry = _parse(a["dob"]), _parse(a["id_expiry_date"])
        _parse(a["id_issue_date"])
    except (KeyError, ValueError, TypeError) as e:
        return [_finding("invalid_data", "A required date is missing or not YYYY-MM-DD.", error=str(e))]

    age = today.year - dob.year - ((today.month, today.day) < (dob.month, dob.day))
    if age < cfg.min_age:
        out.append(_finding("underage", f"Applicant is {age}, below the minimum age {cfg.min_age}.",
                            age=age, min_age=cfg.min_age))
    if expiry < today:
        out.append(_finding("expired_document", f"Document expired {(today - expiry).days} days before the check date.",
                            expiry=expiry.isoformat(), as_of=cfg.as_of))
    number = str(a.get("id_number", ""))
    if not number or not mrz.is_valid(number, a.get("id_check_digit")):
        out.append(_finding("mrz_invalid", "Document number fails its check digit (possible forgery or data-entry error).",
                            number_tail=number[-3:], check_digit=a.get("id_check_digit")))
    face = a.get("selfie_match")
    if isinstance(face, (int, float)) and face < cfg.face_min:
        out.append(_finding("face_mismatch", "Selfie does not match the document photo well enough.",
                            selfie_match=face, threshold=cfg.face_min))
    ocr = a.get("doc_ocr_confidence")
    if isinstance(ocr, (int, float)) and ocr < cfg.ocr_min:
        out.append(_finding("low_quality_document", "Document image is too unclear to read reliably.",
                            ocr_confidence=ocr, threshold=cfg.ocr_min))
    return out


# ------------------------------------------------------------ watch-list screening

def match_list(a: dict, entries: list, cfg: Config, check: str):
    """Returns (findings, cleared). A name hit alone is never enough: DOB (or year +
    nationality for year-only entries) must agree, otherwise the near-match is cleared with a reason."""
    findings, cleared = [], []
    try:
        dob = _parse(a["dob"])
    except (KeyError, ValueError, TypeError):
        return findings, cleared
    for e in entries:
        sim = similarity(a.get("full_name", ""), e["name"], cfg.token_threshold)
        if sim < cfg.name_match_threshold:
            continue
        if e["dob_precision"] == "full":
            ed = _parse(e["dob"])
            if dob == ed:
                basis = "exact DOB"
            elif _swap(ed) == dob or _swap(dob) == ed:
                basis = "DOB with day and month swapped"
            else:
                cleared.append({"check": check, "entry": e["id"], "similarity": round(sim, 3),
                                "reason": "name similar but date of birth differs"})
                continue
        else:
            if str(dob.year) == e["dob"] and a.get("nationality") == e["nationality"]:
                basis = "birth year and nationality"
            else:
                cleared.append({"check": check, "entry": e["id"], "similarity": round(sim, 3),
                                "reason": "name similar but birth year or nationality differs"})
                continue
        summary = ("Matches a sanctions-list entry" if check == "sanctions_match"
                   else "Matches a politically exposed person entry")
        findings.append(_finding(check, f"{summary} on name and {basis}.",
                                 entry=e["id"], list=e["list"], similarity=round(sim, 3), basis=basis))
    return findings, cleared


# ------------------------------------------------------------ batch-level checks

def find_duplicates(applicants: list, cfg: Config) -> dict:
    """applicant_id -> list of evidence. Same document number, or same DOB with a similar name."""
    out = defaultdict(list)
    by_number, by_dob = defaultdict(list), defaultdict(list)
    for a in applicants:
        num = str(a.get("id_number", "")).strip().upper()
        if num:
            by_number[num].append(a)
        by_dob[str(a.get("dob", ""))].append(a)
    for num, group in by_number.items():
        ids = {g["applicant_id"] for g in group}
        if len(ids) > 1:
            for g in group:
                out[g["applicant_id"]].append({"basis": "same document number",
                                               "other_applicants": sorted(ids - {g["applicant_id"]})})
    for dob, group in by_dob.items():
        if len(group) < 2:
            continue
        for i, x in enumerate(group):
            for y in group[i + 1:]:
                if x["applicant_id"] == y["applicant_id"]:
                    continue
                sim = similarity(x.get("full_name", ""), y.get("full_name", ""), cfg.token_threshold)
                if sim >= cfg.name_match_threshold:
                    for p, q in ((x, y), (y, x)):
                        out[p["applicant_id"]].append({"basis": "same date of birth and similar name",
                                                       "similarity": round(sim, 3),
                                                       "other_applicants": [q["applicant_id"]]})
    return out


def find_rings(applicants: list, cfg: Config) -> dict:
    """applicant_id -> evidence, for phone numbers shared by many distinct applicants."""
    by_phone = defaultdict(list)
    for a in applicants:
        digits = "".join(c for c in str(a.get("phone", "")) if c.isdigit())
        if digits:
            by_phone[digits].append(a)
    out = {}
    for digits, group in by_phone.items():
        ids = sorted({g["applicant_id"] for g in group})
        if len(ids) < cfg.ring_min_applicants:
            continue
        # A household shares a phone AND an address; a ring shares a phone across different addresses.
        addresses = {" ".join(str(g.get("address", "")).lower().split()) for g in group}
        if len(addresses) / len(ids) <= 0.5:
            continue
        agents = sorted({g.get("agent_id", "") for g in group if g.get("agent_id")})
        for g in group:
            out[g["applicant_id"]] = {"phone_tail": digits[-4:], "applicants_sharing": len(ids),
                                      "distinct_addresses": len(addresses), "agents": agents}
    return out


# ------------------------------------------------------------ orchestration

def screen_batch(applicants: list, sanctions: list, peps: list, cfg: Config = Config()) -> list:
    dups = find_duplicates(applicants, cfg)
    rings = find_rings(applicants, cfg)
    results = []
    for a in applicants:
        aid = a.get("applicant_id")
        findings = check_document(a, cfg)
        f, c1 = match_list(a, sanctions, cfg, "sanctions_match")
        g, c2 = match_list(a, peps, cfg, "pep_match")
        findings += f + g
        if aid in dups:
            findings.append(_finding("duplicate_identity", "Another application looks like the same person.",
                                     matches=dups[aid]))
        if aid in rings:
            findings.append(_finding("shared_contact_ring",
                                     "Phone number shared by many unrelated applicants.", **rings[aid]))
        checks = [x["check"] for x in findings]
        results.append({
            "applicant_id": aid, "decision": policy.decide(checks), "next_step": policy.next_step(checks),
            "priority": policy.priority(checks), "findings": findings, "cleared": c1 + c2,
        })
    return results


def review_queue(results: list) -> list:
    """Cases that need a person, highest priority first."""
    return sorted((r for r in results if r["decision"] != policy.APPROVE),
                  key=lambda r: (-r["priority"], r["applicant_id"]))
