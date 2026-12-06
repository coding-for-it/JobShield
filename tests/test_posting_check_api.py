"""
API tests for the Part B -> Part A link: POST /verification/posting and GET /analytics/calibration.
Run with the rest of the suite (needs MySQL, like the other API tests):  pytest -v

The dataset is hand-built (same numbers as tests/test_posting_calibration.py):

    A  no profile, no logo,  no questions   40 postings, 20 fake
    B  profile,    logo,     questions     100 postings,  2 fake
    C  profile,    no logo,  no questions   60 postings,  6 fake
    D  profile,    logo,     no questions   40 postings,  2 fake

    measured points:  NO_COMPANY_PROFILE 20,  NO_COMPANY_LOGO 11,  NO_SCREENING_QUESTIONS 7  (= 38)
    default points:   NO_COMPANY_PROFILE 19,  NO_COMPANY_LOGO 17,  NO_SCREENING_QUESTIONS 5   (= 41)
"""
import pandas as pd
import pytest

from app.database import get_connection
from etl.load_postings import load_dataframe

V = "/api/v1/verification"
A = "/api/v1/analytics"

ALL_MISSING = {"has_company_profile": False, "has_company_logo": False, "has_screening_questions": False}


def _posting(job_id, fraud, profile, logo, questions):
    return {
        "job_id": job_id, "title": f"Posting {job_id}", "location": "US, CA, Fresno", "salary_range": "",
        "company_profile": "A real company." if profile else "",
        "description": f"Standard duties for role number {job_id}.", "requirements": "", "benefits": "",
        "telecommuting": 0, "has_company_logo": int(logo), "has_questions": int(questions),
        "employment_type": "Full-time", "required_experience": "", "required_education": "",
        "industry": "IT", "function": "", "fraudulent": fraud,
    }


def _build_rows():
    rows, jid = [], 0
    for profile, logo, questions, n, fake in [(0, 0, 0, 40, 20), (1, 1, 1, 100, 2), (1, 0, 0, 60, 6), (1, 1, 0, 40, 2)]:
        for i in range(n):
            jid += 1
            rows.append(_posting(jid, 1 if i < fake else 0, profile, logo, questions))
    return rows


def _load(dataset_name):
    conn = get_connection()
    try:
        load_dataframe(conn, pd.DataFrame(_build_rows()), dataset_name)
    finally:
        conn.close()


@pytest.fixture
def real_dataset():
    _load("real_unit_test_dataset")


def _post(client, auth_headers, **fields):
    payload = {"title": "Data entry clerk", "description": "Simple work from home job."}
    payload.update(fields)
    return client.post(f"{V}/posting", json=payload, headers=auth_headers)


def _impacts(data):
    return {s["signal_type"]: s["score_impact"] for s in data["signals"]}


def test_posting_check_requires_login(client):
    res = client.post(f"{V}/posting", json={"title": "x y", "description": "Simple work from home job."})
    assert res.status_code == 401


def test_posting_check_validates_input(client, auth_headers):
    res = _post(client, auth_headers, description="too short")
    assert res.status_code == 422 and res.json()["error"]["code"] == "VALIDATION_ERROR"


def test_without_a_dataset_default_weights_are_used(client, auth_headers):
    data = _post(client, auth_headers, **ALL_MISSING).json()
    assert _impacts(data) == {"NO_COMPANY_PROFILE": 19, "NO_COMPANY_LOGO": 17, "NO_SCREENING_QUESTIONS": 5}
    assert data["risk_score"] == 41 and data["risk_level"] == "MODERATE"
    assert data["verification_type"] == "posting"
    assert "default weights" in data["summary"].lower()


def test_loaded_real_dataset_sets_the_weights(client, auth_headers, real_dataset):
    data = _post(client, auth_headers, **ALL_MISSING).json()
    assert _impacts(data) == {"NO_COMPANY_PROFILE": 20, "NO_COMPANY_LOGO": 11, "NO_SCREENING_QUESTIONS": 7}
    assert data["risk_score"] == 38
    # the honest "how many postings looked exactly like this one" evidence
    assert "40 postings matched" in data["summary"] and "50.0% were fake" in data["summary"]
    profile = [s for s in data["signals"] if s["signal_type"] == "NO_COMPANY_PROFILE"][0]
    assert "50.0%" in profile["evidence"]


def test_synthetic_dataset_never_sets_weights(client, auth_headers):
    _load("sample_job_postings_SYNTHETIC")
    data = _post(client, auth_headers, **ALL_MISSING).json()
    assert _impacts(data)["NO_COMPANY_PROFILE"] == 19          # default, not the measured 20
    assert "SYNTHETIC" in data["summary"]


def test_unknown_answers_never_count_against_a_posting(client, auth_headers, real_dataset):
    data = _post(client, auth_headers).json()
    assert data["signals"] == [] and data["risk_level"] == "LOW"


def test_present_details_add_no_points(client, auth_headers, real_dataset):
    data = _post(client, auth_headers, has_company_profile=True, has_company_logo=True,
                 has_screening_questions=True).json()
    assert data["signals"] == []


def test_fee_demand_is_caught_but_negated_fee_is_not(client, auth_headers):
    scam = _post(client, auth_headers, description="Selected without interview. Pay a registration fee today.").json()
    assert {"REGISTRATION_FEE", "NO_INTERVIEW_SELECTION"} <= set(_impacts(scam))
    honest = _post(client, auth_headers, description="Great team. There is no registration fee for applicants.").json()
    assert "REGISTRATION_FEE" not in _impacts(honest)


def test_words_that_misled_the_email_rules_do_not_flag_honest_postings(client, auth_headers):
    data = _post(client, auth_headers,
                 description="Build a crypto exchange with bitcoin and wire transfer support.").json()
    assert data["signals"] == []


def test_result_is_saved_to_history(client, auth_headers):
    created = _post(client, auth_headers, **ALL_MISSING).json()
    history = client.get(f"{V}/history", headers=auth_headers).json()
    assert any(h["id"] == created["id"] and h["verification_type"] == "posting" for h in history)


def test_calibration_endpoint_reports_weights_and_source(client, auth_headers, real_dataset):
    data = client.get(f"{A}/calibration", headers=auth_headers).json()
    assert data["source"] == "dataset" and data["datasets"] == ["real_unit_test_dataset"]
    assert data["total_postings"] == 240 and data["fraud_postings"] == 30 and data["fraud_rate_pct"] == 12.5
    assert {r["signal_type"]: r["impact"] for r in data["rules"]} == {
        "NO_COMPANY_PROFILE": 20, "NO_COMPANY_LOGO": 11, "NO_SCREENING_QUESTIONS": 7}


def test_calibration_endpoint_without_data_returns_defaults(client, auth_headers):
    data = client.get(f"{A}/calibration", headers=auth_headers).json()
    assert data["source"] == "defaults" and data["total_postings"] == 17565
