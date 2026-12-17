"""Decision policy. Deterministic and explainable: the decision comes from which
checks fired, never from an LLM and never from an opaque score."""

APPROVE = "APPROVE"
REVIEW = "REVIEW"
REJECT = "REJECT_RECOMMENDED"

# Findings that recommend rejection (still confirmed by a human).
HARD = {"sanctions_match", "underage", "expired_document", "mrz_invalid"}
# Findings that send the case to an analyst.
SOFT = {"pep_match", "face_mismatch", "duplicate_identity", "shared_contact_ring",
        "low_quality_document", "invalid_data"}
ALL_CHECKS = sorted(HARD | SOFT)

# Used only to order the analyst queue (highest first).
WEIGHTS = {
    "sanctions_match": 100, "underage": 100, "mrz_invalid": 90, "expired_document": 80,
    "duplicate_identity": 50, "shared_contact_ring": 45, "pep_match": 40,
    "face_mismatch": 35, "invalid_data": 20, "low_quality_document": 15,
}

NEXT_STEP = {
    "sanctions_match": "ESCALATE_TO_COMPLIANCE_DO_NOT_TIP_OFF",
    "hard": "DECLINE_AFTER_HUMAN_CONFIRMATION",
    "soft": "ANALYST_REVIEW",
    "none": "AUTO_APPROVE",
}


def decide(checks) -> str:
    checks = set(checks)
    if checks & HARD:
        return REJECT
    if checks & SOFT:
        return REVIEW
    return APPROVE


def next_step(checks) -> str:
    checks = set(checks)
    if "sanctions_match" in checks:
        return NEXT_STEP["sanctions_match"]
    if checks & HARD:
        return NEXT_STEP["hard"]
    if checks & SOFT:
        return NEXT_STEP["soft"]
    return NEXT_STEP["none"]


def priority(checks) -> int:
    return sum(WEIGHTS.get(c, 0) for c in set(checks))
