"""
Regression tests for bugs found in the full-project review (pure logic, no database needed by the code).

  1. get_base_domain returned 'co.in' for every .co.in domain, so a fake .co.in sender
     was never flagged as a domain mismatch.
  2. A "security deposit" scam got points but no "do not send money" advice.
  3. Verify Job ignored most of what it computed (URL keywords, subdomains, urgency, ...).
"""
from app.utils.validators import extract_domain, get_base_domain
from app.verification.email_analyzer import EmailAnalyzer
from app.verification.risk_engine import RiskEngine
from app.verification.signal_detector import SignalDetector
from app.verification.url_analyzer import URLAnalyzer


def _types(signals):
    return [s["signal_type"] for s in signals]


# ------------------------------------------------------------------ 1. base domain

def test_base_domain_handles_multi_part_suffixes():
    assert get_base_domain("mail.example.co.uk") == "example.co.uk"
    assert get_base_domain("hr.tcs.co.in") == "tcs.co.in"
    assert get_base_domain("infosys.co.in") == "infosys.co.in"
    assert get_base_domain("a.b.c.example.com.au") == "example.com.au"


def test_base_domain_still_works_for_ordinary_domains():
    assert get_base_domain("careers.google.com") == "google.com"
    assert get_base_domain("google.com") == "google.com"
    assert get_base_domain("jobs.lever.co") == "lever.co"     # '.co' alone is a normal TLD
    assert get_base_domain("") is None


def test_extract_domain_keeps_subdomains_as_documented():
    assert extract_domain("https://careers.google.com/jobs") == "careers.google.com"
    assert extract_domain("https://www.google.com") == "google.com"
    assert extract_domain("recruiter@microsoft.com") == "microsoft.com"


def test_fake_co_in_sender_is_now_a_domain_mismatch():
    fake = EmailAnalyzer.analyze_email("hr@totally-fake-scam.co.in", "Offer", "Join us", "Infosys", "infosys.co.in")
    assert fake["domain_mismatch"] is True
    own = EmailAnalyzer.analyze_email("hr@mail.infosys.co.in", "Offer", "Join us", "Infosys", "infosys.co.in")
    assert own["domain_mismatch"] is False                    # a subdomain of the real company is fine


# ------------------------------------------------------------------ 2. advice engine

def test_every_money_signal_triggers_the_do_not_send_money_advice():
    for signal_type in ["REGISTRATION_FEE", "TRAINING_FEE", "SECURITY_DEPOSIT", "PAYMENT_REQUEST"]:
        signals = [SignalDetector.create_signal(signal_type, "HIGH", "t", "d", "e", 20)]
        _, _, _, actions = RiskEngine.calculate_risk_score(signals)
        assert any("DO NOT send money" in a for a in actions), signal_type


def test_security_deposit_phrase_gets_the_advice():
    signals = SignalDetector.detect_email_signals({"detected_payments": ["security deposit"]})
    assert _types(signals) == ["SECURITY_DEPOSIT"]
    _, _, _, actions = RiskEngine.calculate_risk_score(signals)
    assert any("DO NOT send money" in a for a in actions)


def test_non_money_signals_do_not_get_the_money_advice():
    signals = [SignalDetector.create_signal("URGENT_LANGUAGE", "LOW", "t", "d", "e", 10)]
    _, _, _, actions = RiskEngine.calculate_risk_score(signals)
    assert not any("DO NOT send money" in a for a in actions)


# ------------------------------------------------------------------ URL analyzer changes

def test_job_url_on_a_known_job_platform_is_not_a_domain_mismatch():
    on_board = URLAnalyzer.analyze_url("https://jobs.lever.co/techcorp/123", "techcorp.com")
    assert on_board["on_job_platform"] is True and on_board["domain_mismatch"] is False
    elsewhere = URLAnalyzer.analyze_url("https://techcorp-careers.example.net/apply", "techcorp.com")
    assert elsewhere["domain_mismatch"] is True
    own_site = URLAnalyzer.analyze_url("https://careers.techcorp.com/apply", "techcorp.com")
    assert own_site["domain_mismatch"] is False


def test_subdomain_depth_is_counted_correctly_for_co_in():
    normal = URLAnalyzer.analyze_url("https://careers.tcs.co.in/jobs")
    assert normal["subdomains_count"] == 1 and normal["excessive_subdomains"] is False
    deep = URLAnalyzer.analyze_url("https://a.b.c.tcs.co.in/jobs")
    assert deep["subdomains_count"] == 3 and deep["excessive_subdomains"] is True


def test_garbage_addresses_are_no_longer_treated_as_valid_urls():
    for bad in ["not a url at all", "nonsense", "http://", "https://exa mple.com", "   "]:
        result = URLAnalyzer.analyze_url(bad)
        assert result["valid"] is False and result.get("reason"), bad
    for good in ["https://techcorp.com/jobs", "techcorp.com/jobs", "http://192.168.1.1/job/apply",
                 "https://careers.tcs.co.in"]:
        assert URLAnalyzer.analyze_url(good)["valid"] is True, good


# ------------------------------------------------------------------ 3. job signals

def _job(url="https://techcorp.com/careers/1", **extra):
    analysis = {"valid": True, "url": url, "url_analysis": URLAnalyzer.analyze_url(url, extra.pop("expected", None)),
                "detected_payments": [], "detected_urgency": [], "detected_no_interview": [], "error": None}
    analysis.update(extra)
    return analysis


def test_clean_job_url_has_no_signals():
    assert SignalDetector.detect_job_signals(_job()) == []


def test_company_domain_mismatch_becomes_a_signal():
    signals = SignalDetector.detect_job_signals(_job("https://techcorp-careers.example.net/apply", expected="techcorp.com"))
    mismatch = [s for s in signals if s["signal_type"] == "DOMAIN_MISMATCH"]
    assert len(mismatch) == 1 and mismatch[0]["score_impact"] == 10
    assert "techcorp.com" in mismatch[0]["evidence"]


def test_url_keywords_subdomains_and_length_become_signals():
    url = "https://a.b.c.d.example.com/apply-with-telegram-registration-fee/" + "x" * 130
    signals = SignalDetector.detect_job_signals(_job(url))
    titles = [s["title"] for s in signals]
    assert "Suspicious Words in the URL" in titles
    assert "Unusually Many Subdomains" in titles
    assert "Unusually Long URL" in titles


def test_page_text_signals_are_used():
    signals = SignalDetector.detect_job_signals(_job(
        detected_payments=["registration fee"], detected_urgency=["offer expires in 24 hours"],
        detected_no_interview=["selected without interview"]))
    assert {"PAYMENT_REQUEST", "URGENT_LANGUAGE", "NO_INTERVIEW_SELECTION"} <= set(_types(signals))


def test_blocked_url_is_reported_as_a_high_signal_and_nothing_else():
    signals = SignalDetector.detect_job_signals({"valid": True, "blocked": True, "url": "http://127.0.0.1/x",
                                                 "error": "The address is private, local or internal."})
    assert _types(signals) == ["SUSPICIOUS_URL"] and signals[0]["severity"] == "HIGH"


def test_invalid_url_signal_is_unchanged():
    signals = SignalDetector.detect_job_signals({"valid": False, "url": "nonsense", "error": "bad"})
    assert signals[0]["title"] == "Invalid or Malformed Job URL" and signals[0]["score_impact"] == 15


def test_weak_url_signals_alone_cannot_reach_the_moderate_threshold():
    # long URL (5) + many subdomains (5) must stay below 25 so a harmless long link is never "risky" by itself
    url = "https://a.b.c.d.example.com/" + "x" * 130
    score, level, _, _ = RiskEngine.calculate_risk_score(SignalDetector.detect_job_signals(_job(url)))
    assert score == 10 and level == "LOW"
