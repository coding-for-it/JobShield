"""
API-level tests for the fixes from the full-project review (needs MySQL like the other API tests).
"""
from app.verification.safe_http import FetchResult, UnsafeURLError

V = "/api/v1/verification"


def _company(client, auth_headers, name="TechCorp Solutions", website="https://techcorp.com"):
    res = client.post("/api/v1/companies", json={"name": name, "website": website}, headers=auth_headers)
    assert res.status_code == 201
    return res.json()


def _fake_page(html, calls=None):
    async def fake_safe_get(url, **kwargs):
        if calls is not None:
            calls.append(url)
        return FetchResult(200, html, url)
    return fake_safe_get


def _types(data):
    return {s["signal_type"] for s in data["signals"]}


# ------------------------------------------------------------------ reports must point to real things

def test_report_for_a_missing_company_is_a_clean_404(client, auth_headers):
    res = client.post("/api/v1/reports", headers=auth_headers,
                      json={"report_type": "FAKE_OFFER", "description": "Fake offer text here", "company_id": 99999})
    assert res.status_code == 404 and res.json()["error"]["code"] == "COMPANY_NOT_FOUND"


def test_report_for_a_missing_job_is_a_clean_404(client, auth_headers):
    res = client.post("/api/v1/reports", headers=auth_headers,
                      json={"report_type": "FAKE_OFFER", "description": "Fake offer text here", "job_id": 99999})
    assert res.status_code == 404


def test_report_for_a_real_company_still_works(client, auth_headers):
    company = _company(client, auth_headers)
    res = client.post("/api/v1/reports", headers=auth_headers,
                      json={"report_type": "FAKE_OFFER", "description": "Fake offer text here", "company_id": company["id"]})
    assert res.status_code == 201 and res.json()["company_id"] == company["id"]


# ------------------------------------------------------------------ recruiter e-mails need a login

def test_recruiter_details_require_login(client, auth_headers):
    company = _company(client, auth_headers)
    created = client.post("/api/v1/recruiters", headers=auth_headers,
                          json={"company_id": company["id"], "name": "Alice Smith", "email": "alice@techcorp.com"})
    assert created.status_code == 201
    rid = created.json()["id"]
    assert client.get(f"/api/v1/recruiters/{rid}").status_code == 401
    assert client.get(f"/api/v1/companies/{company['id']}/recruiters").status_code == 401
    assert client.get(f"/api/v1/recruiters/{rid}", headers=auth_headers).status_code == 200
    assert client.get(f"/api/v1/companies/{company['id']}/recruiters", headers=auth_headers).status_code == 200


# ------------------------------------------------------------------ Verify Job now uses what it computes

def test_job_check_uses_the_company_name_and_the_page_text(client, auth_headers, monkeypatch):
    company = _company(client, auth_headers)
    monkeypatch.setattr("app.verification.job_analyzer.safe_get", _fake_page(
        "<html><body>Selected without interview. Pay a registration fee. Offer expires in 24 hours.</body></html>"))
    res = client.post(f"{V}/job", headers=auth_headers, json={
        "job_url": "https://techcorp-careers.example.net/apply", "company_name": "TechCorp Solutions"})
    assert res.status_code == 200
    data = res.json()
    assert data["company_id"] == company["id"]                              # the name field is no longer ignored
    assert {"DOMAIN_MISMATCH", "PAYMENT_REQUEST", "NO_INTERVIEW_SELECTION", "URGENT_LANGUAGE"} <= _types(data)
    assert data["risk_level"] in ("HIGH", "VERY_HIGH")


def test_job_on_the_companys_own_domain_is_clean(client, auth_headers, monkeypatch):
    _company(client, auth_headers)
    monkeypatch.setattr("app.verification.job_analyzer.safe_get",
                        _fake_page("<html><body>We build software. There is no registration fee.</body></html>"))
    data = client.post(f"{V}/job", headers=auth_headers, json={
        "job_url": "https://careers.techcorp.com/jobs/1", "company_name": "TechCorp Solutions"}).json()
    assert data["signals"] == [] and data["risk_score"] == 0


def test_unknown_company_name_does_not_create_a_mismatch(client, auth_headers, monkeypatch):
    monkeypatch.setattr("app.verification.job_analyzer.safe_get", _fake_page("<html><body>Hi</body></html>"))
    data = client.post(f"{V}/job", headers=auth_headers, json={
        "job_url": "https://example.org/jobs/1", "company_name": "Nobody Ltd"}).json()
    assert "DOMAIN_MISMATCH" not in _types(data) and data["company_id"] is None


def test_internal_addresses_are_refused_and_reported(client, auth_headers, monkeypatch):
    async def refuse(url, **kwargs):
        raise UnsafeURLError("The address is private, local or internal, so it was not requested.")
    monkeypatch.setattr("app.verification.job_analyzer.safe_get", refuse)
    data = client.post(f"{V}/job", headers=auth_headers, json={"job_url": "https://internal.example/jobs"}).json()
    assert [s["title"] for s in data["signals"]] == ["URL Points to a Private or Internal Address"]


def test_company_check_refuses_internal_addresses(client, auth_headers, monkeypatch):
    async def refuse(url, **kwargs):
        raise UnsafeURLError("The address is private, local or internal, so it was not requested.")
    monkeypatch.setattr("app.verification.company_analyzer.safe_get", refuse)
    res = client.post(f"{V}/company", headers=auth_headers,
                      json={"company_name": "Evil Corp", "website": "http://127.0.0.1:8000"})
    assert res.status_code == 200
    signals = res.json()["signals"]
    assert "UNREACHABLE_WEBSITE" in {s["signal_type"] for s in signals}
    assert any("Not checked" in (s.get("evidence") or "") for s in signals)


def test_company_lookup_by_name_ignores_sql_wildcards(client, auth_headers, monkeypatch):
    # before: company_name "%" matched the first company in the table and linked the result to it
    _company(client, auth_headers)
    monkeypatch.setattr("app.verification.job_analyzer.safe_get", _fake_page("<html><body>Hi</body></html>"))
    data = client.post(f"{V}/job", headers=auth_headers, json={
        "job_url": "https://example.org/jobs/1", "company_name": "%"}).json()
    assert data["company_id"] is None
