"""Case workflow with human control points.

- Clean applicants are approved automatically (and logged).
- Everything else waits for a person. Nothing is declined by the system itself.
- A sanctions match can only be escalated to compliance, never declined (declining
  can tip the applicant off), and overriding it needs a second reviewer.
- Overriding any reject recommendation needs a second reviewer and a written reason."""

from . import policy

HUMAN_DECISIONS = {"APPROVE", "DECLINE", "ESCALATE"}


class CaseError(Exception):
    pass


class CaseManager:
    def __init__(self, audit):
        self.audit = audit
        self.cases = {}

    def open_case(self, result: dict, note: dict = None) -> dict:
        auto = result["decision"] == policy.APPROVE
        checks = [f["check"] for f in result["findings"]]
        case = {"case_id": f"C-{result['applicant_id']}", "applicant_id": result["applicant_id"],
                "recommendation": result["decision"], "checks": checks, "next_step": result["next_step"],
                "state": "AUTO_APPROVED" if auto else "PENDING_HUMAN", "human_decision": None,
                "note": note["text"] if note else None}
        self.cases[case["case_id"]] = case
        self.audit.append("case_opened", {"case_id": case["case_id"], "applicant_id": case["applicant_id"],
                                          "recommendation": case["recommendation"], "checks": checks})
        if note:
            self.audit.append("note_drafted", {"case_id": case["case_id"], "provider": note["provider"],
                                               "fallback_used": note["fallback_used"],
                                               "fallback_reason": note["fallback_reason"]})
        if auto:
            self.audit.append("auto_approved", {"case_id": case["case_id"]})
        return case

    def decide(self, case_id: str, reviewer: str, decision: str, reason: str, second_reviewer: str = None):
        case = self.cases.get(case_id)
        if case is None:
            raise CaseError("unknown case")
        if case["state"] != "PENDING_HUMAN":
            raise CaseError(f"case is {case['state']}; it cannot be decided again")
        if decision not in HUMAN_DECISIONS:
            raise CaseError(f"decision must be one of {sorted(HUMAN_DECISIONS)}")
        if not reviewer or not reviewer.strip():
            raise CaseError("reviewer is required")
        if not reason or len(reason.strip()) < 10:
            raise CaseError("a written reason of at least 10 characters is required")
        sanctions = "sanctions_match" in case["checks"]
        if sanctions and decision == "DECLINE":
            raise CaseError("a sanctions match must be escalated to compliance, not declined")
        if case["recommendation"] == policy.REJECT and decision == "APPROVE":
            if not second_reviewer or second_reviewer == reviewer:
                raise CaseError("overriding a reject recommendation needs a different second reviewer")
        case["state"] = "DECIDED"
        case["human_decision"] = {"decision": decision, "reviewer": reviewer, "second_reviewer": second_reviewer}
        self.audit.append("human_decision", {"case_id": case_id, "decision": decision, "reviewer": reviewer,
                                             "second_reviewer": second_reviewer, "reason": reason.strip(),
                                             "overrode_recommendation": (
                                                 (decision == "APPROVE" and case["recommendation"] != policy.APPROVE))})
        return case
