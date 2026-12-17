import copy

import pytest

from kycguard import audit, policy
from kycguard.agent import MockProvider, draft_note, facts_from, validate_note
from kycguard.audit import AuditLog
from kycguard.casework import CaseError, CaseManager


def result(checks=(), decision=None, aid="A1"):
    findings = [{"check": c, "summary": f"{c} summary", "evidence": {"k": 1}} for c in checks]
    return {"applicant_id": aid, "decision": decision or policy.decide(list(checks)),
            "next_step": policy.next_step(list(checks)), "priority": 1, "findings": findings, "cleared": []}


# ---- audit log
def test_chain_verifies_and_detects_tampering():
    log = AuditLog(clock=lambda: "T")
    for i in range(5):
        log.append("e", {"i": i})
    assert log.verify() == (True, None)
    forged = copy.deepcopy(log.entries)
    forged[2]["payload"]["i"] = 99
    assert audit.verify(forged) == (False, 3)


def test_detects_deletion_and_reordering():
    log = AuditLog(clock=lambda: "T")
    for i in range(4):
        log.append("e", {"i": i})
    assert audit.verify(log.entries[:1] + log.entries[2:])[0] is False
    assert audit.verify([log.entries[1], log.entries[0]] + log.entries[2:])[0] is False


def test_log_refuses_personal_data():
    log = AuditLog()
    for key in ("full_name", "dob", "phone", "address", "id_number"):
        with pytest.raises(ValueError):
            log.append("x", {"nested": {key: "secret"}})
    assert log.entries == []


def test_log_persists_to_file(tmp_path):
    p = tmp_path / "a.jsonl"
    log = AuditLog(path=str(p))
    log.append("e", {"x": 1})
    assert len(p.read_text().splitlines()) == 1


# ---- agent
class Fixed:
    name = "fixed"

    def __init__(self, text):
        self.text = text

    def write(self, facts):
        return self.text


class Boom:
    name = "boom"

    def write(self, facts):
        raise TimeoutError("down")


def test_mock_note_passes_its_own_validation():
    r = result(["pep_match"])
    n = draft_note(r, MockProvider())
    assert not n["fallback_used"]


def test_note_that_drops_a_finding_is_replaced():
    r = result(["pep_match", "face_mismatch"])
    n = draft_note(r, Fixed(f"Recommendation {r['decision']}. Only [pep_match] seen."))
    assert n["fallback_used"] and "missing findings" in n["fallback_reason"]
    assert "[face_mismatch]" in n["text"]


def test_note_with_invented_finding_or_wrong_recommendation_is_replaced():
    r = result(["pep_match"])
    assert draft_note(r, Fixed("REVIEW [pep_match] [sanctions_match]"))["fallback_used"]
    assert draft_note(r, Fixed("APPROVE [pep_match]"))["fallback_used"]
    assert draft_note(r, Fixed("REVIEW and also REJECT_RECOMMENDED [pep_match]"))["fallback_used"]


def test_provider_failure_falls_back_and_is_recorded():
    n = draft_note(result(["pep_match"]), Boom())
    assert n["fallback_used"] and "TimeoutError" in n["fallback_reason"]


def test_good_external_note_is_kept():
    r = result(["pep_match"])
    n = draft_note(r, Fixed("Recommendation REVIEW. [pep_match] needs enhanced due diligence."))
    assert not n["fallback_used"]


def test_facts_contain_no_personal_fields():
    f = facts_from(result(["pep_match"]))
    assert not ({"full_name", "dob", "phone", "address"} & set(str(f).replace("'", " ").split()))


# ---- case workflow
def manager():
    return CaseManager(AuditLog(clock=lambda: "T"))


def test_clean_applicant_is_auto_approved_and_logged():
    m = manager()
    c = m.open_case(result([]))
    assert c["state"] == "AUTO_APPROVED"
    assert [e["event"] for e in m.audit.entries] == ["case_opened", "auto_approved"]


def test_flagged_applicant_waits_for_a_human():
    c = manager().open_case(result(["pep_match"]))
    assert c["state"] == "PENDING_HUMAN"


def test_decision_needs_reviewer_and_reason():
    m = manager()
    c = m.open_case(result(["pep_match"]))
    with pytest.raises(CaseError):
        m.decide(c["case_id"], "", "APPROVE", "long enough reason here")
    with pytest.raises(CaseError):
        m.decide(c["case_id"], "ana", "APPROVE", "short")
    with pytest.raises(CaseError):
        m.decide(c["case_id"], "ana", "MAYBE", "long enough reason here")


def test_sanctions_match_cannot_be_declined_only_escalated():
    m = manager()
    c = m.open_case(result(["sanctions_match"]))
    with pytest.raises(CaseError, match="escalated"):
        m.decide(c["case_id"], "ana", "DECLINE", "looks like a listed person")
    m.decide(c["case_id"], "ana", "ESCALATE", "send to compliance officer")


def test_overriding_reject_needs_a_different_second_reviewer():
    m = manager()
    c = m.open_case(result(["underage"]))
    with pytest.raises(CaseError):
        m.decide(c["case_id"], "ana", "APPROVE", "document was misread, checked original")
    with pytest.raises(CaseError):
        m.decide(c["case_id"], "ana", "APPROVE", "document was misread, checked original", second_reviewer="ana")
    m.decide(c["case_id"], "ana", "APPROVE", "document was misread, checked original", second_reviewer="ben")
    last = m.audit.entries[-1]
    assert last["event"] == "human_decision" and last["payload"]["overrode_recommendation"] is True


def test_case_cannot_be_decided_twice_and_everything_is_chained():
    m = manager()
    c = m.open_case(result(["pep_match"]))
    m.decide(c["case_id"], "ana", "APPROVE", "enhanced due diligence completed")
    with pytest.raises(CaseError, match="again"):
        m.decide(c["case_id"], "ben", "DECLINE", "changed my mind about this")
    assert m.audit.verify()[0]
    with pytest.raises(CaseError):
        m.decide("C-missing", "ana", "APPROVE", "long enough reason here")
