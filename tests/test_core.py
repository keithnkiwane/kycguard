import copy

import pytest

from kycguard import mrz, policy
from kycguard.config import Config
from kycguard.engine import check_document, find_rings, review_queue, screen_batch
from kycguard.generate import generate, make_lists
from kycguard.names import normalize, similarity

CFG = Config()


def person(**kw):
    base = {"applicant_id": "T1", "full_name": "Moses Dlamini", "dob": "1990-05-10", "nationality": "GHA",
            "country_of_residence": "GHA", "id_type": "passport", "id_number": "RZ5771046", "id_check_digit": 8,
            "id_issue_date": "2022-01-01", "id_expiry_date": "2032-01-01", "phone": "+233500000001",
            "address": "1 Test Rd, Accra", "selfie_match": 0.9, "doc_ocr_confidence": 0.9}
    base.update(kw)
    return base


# ---- ICAO 9303 check digits (official specimen values)
def test_icao_specimen_check_digits():
    assert mrz.check_digit("L898902C3") == 6
    assert mrz.check_digit("740812") == 2
    assert mrz.check_digit("120415") == 9


# ---- names
def test_name_matching_tolerates_real_world_variation():
    assert similarity("Mohammed Yusuf Bello", "Muhammad Youssef Bello") >= 0.9
    assert similarity("Bello Mohammed", "Mohamed Bello") >= 0.9          # reordered
    assert similarity("Amina Njeri Zulu", "Amina Zulu") >= 0.8           # dropped middle name


def test_name_matching_separates_different_people():
    assert similarity("Amina Zulu", "Grace Banda") < 0.5


def test_normalize_strips_accents_and_titles():
    assert normalize("Dr. José Álvarez") == ["jose", "alvarez"]


# ---- document checks
def codes(a):
    return {f["check"] for f in check_document(a, CFG)}


def test_clean_document_has_no_findings():
    assert codes(person()) == set()


def test_expired_underage_and_bad_dates():
    assert "expired_document" in codes(person(id_expiry_date="2025-01-01"))
    assert "underage" in codes(person(dob="2015-01-01"))
    assert "invalid_data" in codes(person(dob="not-a-date"))


def test_underage_uses_exact_birthday():
    # as_of 2026-12-01: born 2008-12-02 is still 17, born 2008-12-01 is 18
    assert "underage" in codes(person(dob="2008-12-02"))
    assert "underage" not in codes(person(dob="2008-12-01"))


def test_low_confidence_flags():
    assert "face_mismatch" in codes(person(selfie_match=0.4))
    assert "low_quality_document" in codes(person(doc_ocr_confidence=0.4))


# ---- policy
def test_hard_checks_reject_soft_checks_review():
    assert policy.decide([]) == policy.APPROVE
    assert policy.decide(["pep_match"]) == policy.REVIEW
    assert policy.decide(["pep_match", "sanctions_match"]) == policy.REJECT
    assert policy.next_step(["sanctions_match"]) != policy.next_step(["underage"])


# ---- batch behaviour
def test_sanctions_match_needs_dob_agreement():
    s = [{"id": "S1", "name": "Amina Njeri Zulu", "list": "X", "dob": "1983-05-28",
          "dob_precision": "full", "nationality": "ZWE"}]
    same = person(applicant_id="A", full_name="Amina Zulu Njeri", dob="1983-05-28", nationality="ZWE")
    other = person(applicant_id="B", full_name="Amina Njeri Zulu", dob="1971-01-02", nationality="ZWE")
    r = {x["applicant_id"]: x for x in screen_batch([same, other], s, [], CFG)}
    assert "sanctions_match" in {f["check"] for f in r["A"]["findings"]}
    assert "sanctions_match" not in {f["check"] for f in r["B"]["findings"]}
    assert r["B"]["cleared"], "a cleared near-match must record why it was cleared"


def test_household_is_not_a_ring_but_unrelated_sharers_are():
    house = [person(applicant_id=f"H{i}", full_name=f"Person Number{i}", phone="+2335111", address="9 Home St")
             for i in range(5)]
    ring = [person(applicant_id=f"R{i}", full_name=f"Other Name{i}", phone="+2335222", address=f"{i} Different St")
            for i in range(5)]
    found = find_rings(house + ring, CFG)
    assert not any(a.startswith("H") for a in found)
    assert {f"R{i}" for i in range(5)} <= set(found)


def test_review_queue_is_ordered_and_excludes_approved():
    res = screen_batch([person(applicant_id="OK"), person(applicant_id="EXP", full_name="Grace Banda", dob="1985-03-03",
                                                         id_number="ZZ1234567", phone="+233500000099",
                                                         id_expiry_date="2020-01-01")],
                       [], [], CFG)
    q = review_queue(res)
    assert [r["applicant_id"] for r in q] == ["EXP"]


# ---- generator and evals
def test_generator_is_deterministic_and_labelled():
    a, b = generate(5, 200, "hard"), generate(5, 200, "hard")
    assert a == b
    assert generate(5, 200, "hard") != generate(6, 200, "hard")
    assert set(a["truth"]) == {x["applicant_id"] for x in a["applicants"]}
    assert all("_entry" not in x for x in a["applicants"])


def test_watch_lists_are_marked_synthetic():
    s, p = make_lists(7)
    assert all("SYNTHETIC" in e["list"] for e in s + p)


def test_engine_beats_exact_matching_on_hard_data():
    from kycguard import evals
    data = generate(21, 600, "hard")
    ours = screen_batch(data["applicants"], data["sanctions"], data["peps"], CFG)
    base = evals.baseline_exact(data, CFG)
    scope = evals.SCREEN_SCOPE
    mine = evals.decisions(*evals.scoped(ours, data["truth"], scope), CFG)
    theirs = evals.decisions(*evals.scoped(base, data["truth"], scope), CFG)
    assert mine["unsafe_approvals"] < theirs["unsafe_approvals"]


def test_wilson_interval_bounds():
    from kycguard.evals import wilson
    lo, hi = wilson(50, 100)
    assert 0.40 < lo < 0.5 < hi < 0.60
    assert wilson(0, 0) is None
