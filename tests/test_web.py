import json
from urllib.parse import urlencode

import pytest

from kycguard import web

P = {"applicant_id": "A1", "full_name": "Moses Dlamini", "dob": "1990-05-10", "nationality": "GHA",
     "id_number": "RZ5771046", "id_check_digit": 8, "id_issue_date": "2022-01-01", "id_expiry_date": "2032-01-01",
     "phone": "+233500000001", "address": "1 Test Rd", "selfie_match": 0.9, "doc_ocr_confidence": 0.9}


@pytest.fixture(autouse=True)
def fresh_limits():
    web._hits.clear()


def call(method, path, body=b"", query=None, **kw):
    if isinstance(body, (dict, list)):
        body = json.dumps(body).encode()
    return web.route(method, path, query or {}, body, **kw)


def test_pages_render_and_carry_security_headers():
    for path in ("/", "/analyze", "/evaluation", "/how-it-works"):
        status, headers, body = call("GET", path)
        assert status == 200 and b"SYNTHETIC" in body.upper()
        assert headers["X-Content-Type-Options"] == "nosniff" and "default-src 'none'" in headers["Content-Security-Policy"]
    assert b"demo" not in call("GET", "/")[2].lower()


def test_unknown_path_and_method():
    assert call("GET", "/nope")[0] == 404
    assert call("DELETE", "/")[0] == 405


def test_api_screen_json_and_csv():
    s, _, b = call("POST", "/api/screen", [P])
    assert s == 200 and json.loads(b)["counts"]["APPROVE"] == 1
    csv_text = ",".join(P) + "\n" + ",".join(str(v) for v in P.values())
    s, _, b = call("POST", "/api/screen", csv_text.encode())
    assert s == 200 and json.loads(b)["count"] == 1


def test_bad_input_is_a_400_not_a_crash():
    for body in (b"", b"{not json", b"[1,2]", b"[]", b"\xff\xfe"):
        assert call("POST", "/api/screen", body)[0] == 400


def test_limits():
    assert call("POST", "/api/screen", [dict(P, applicant_id=str(i)) for i in range(web.MAX_APPLICANTS + 1)])[0] == 400
    assert call("POST", "/api/screen", b"x" * (web.MAX_BODY * 2 + 1))[0] == 413


def test_garbage_values_go_to_a_human_never_to_approve():
    bad = dict(P, dob="not-a-date", selfie_match="abc")
    r = json.loads(call("POST", "/api/screen", [bad])[2])["results"][0]
    assert r["decision"] != "APPROVE"


def test_missing_ids_are_generated_and_extra_fields_dropped():
    row = {k: v for k, v in P.items() if k != "applicant_id"}
    row["ssn"] = "secret"
    apps = web.parse_applicants(json.dumps([row]).encode())
    assert apps[0]["applicant_id"] == "ROW0001" and "ssn" not in apps[0]


def test_html_output_escapes_user_input():
    evil = dict(P, applicant_id="<script>alert(1)</script>", id_expiry_date="2020-01-01")
    body = urlencode({"data": json.dumps([evil])}).encode()
    s, _, out = call("POST", "/analyze", body)
    assert s == 200 and b"<script>alert" not in out and b"&lt;script&gt;" in out
    s, _, out = call("POST", "/analyze", urlencode({"data": "<img src=x onerror=1>"}).encode())
    assert s == 400 and b"<img src=x" not in out


def test_sample_button_and_sample_api_round_trip():
    s, _, out = call("POST", "/analyze", urlencode({"sample": "1"}).encode())
    assert s == 200 and b"Screening result" in out
    s, _, b = call("GET", "/api/sample", query={"n": "999"})
    apps = json.loads(b)["applicants"]
    assert len(apps) <= web.MAX_APPLICANTS and json.loads(b)["synthetic"] is True


def test_rate_limit():
    codes = [call("GET", "/health", ip="1.2.3.4", now=1000.0)[0] for _ in range(web.RATE_LIMIT + 1)]
    assert codes[-1] == 429 and set(codes[:-1]) == {200}
    assert call("GET", "/health", ip="1.2.3.4", now=1061.0)[0] == 200      # window passes
    assert call("GET", "/health", ip="5.6.7.8", now=1000.0)[0] == 200      # other client unaffected


def test_notes_use_validated_agent_and_stay_free_of_personal_data():
    out = json.loads(call("POST", "/api/screen", [dict(P, id_expiry_date="2020-01-01")], query={"notes": "1"})[2])
    note = out["queue"][0]["note"]
    assert not note["fallback_used"] and "Moses" not in note["text"]
