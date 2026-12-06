"""
Tests for the Part B -> Part A bridge (pure logic, no database needed by the code under test).

Hand-built dataset used below (every number can be checked with a pencil):

    cell                                   postings   fake
    A  no profile, no logo,  no questions     40       20
    B  profile,    logo,     questions       100        2
    C  profile,    no logo,  no questions     60        6
    D  profile,    logo,     no questions     40        2
    total 240 postings, 30 fake  -> overall fraud rate 12.5%

    NO_COMPANY_PROFILE      flagged  40, fake 20 -> 50%  -> lift 4.00 -> 10*log2(4)    = 20 points
    NO_COMPANY_LOGO         flagged 100, fake 26 -> 26%  -> lift 2.08 -> 10*log2(2.08) = 11 points
    NO_SCREENING_QUESTIONS  flagged 140, fake 28 -> 20%  -> lift 1.60 -> 10*log2(1.6)  =  7 points
"""
from app.verification.posting_calibration import (
    MIN_FLAGGED, build_calibration, combo_sentence, combo_stats, default_calibration,
    impact_from_lift, lift_of, rule_stats_from_cells, totals_from_cells,
)
from app.verification.posting_checker import PostingChecker
from app.verification.risk_engine import RiskEngine


def _cell(profile, logo, questions, n, fake):
    return {"has_company_profile": profile, "has_company_logo": logo, "has_questions": questions,
            "n": n, "fake": fake}


CELLS = [_cell(0, 0, 0, 40, 20), _cell(1, 1, 1, 100, 2), _cell(1, 0, 0, 60, 6), _cell(1, 1, 0, 40, 2)]


def _types(signals):
    return {s["signal_type"] for s in signals}


# ------------------------------------------------------------------ the maths

def test_lift_and_impact_formula():
    assert lift_of(40, 20, 240, 30) == 4.0
    assert lift_of(0, 0, 240, 30) is None and lift_of(10, 5, 0, 0) is None
    assert impact_from_lift(4.0) == 20           # each doubling = +10 points
    assert impact_from_lift(2.0) == 10
    assert impact_from_lift(1.0) == 0            # no better than chance -> no points
    assert impact_from_lift(0.5) == 0            # points the wrong way -> no points
    assert impact_from_lift(None) == 0
    assert impact_from_lift(10_000) == 30        # capped


def test_cells_to_totals_rule_stats_and_combos():
    assert totals_from_cells(CELLS) == (240, 30)
    assert rule_stats_from_cells(CELLS) == {
        "NO_COMPANY_PROFILE": (40, 20), "NO_COMPANY_LOGO": (100, 26), "NO_SCREENING_QUESTIONS": (140, 28)}
    assert combo_stats(CELLS, {"has_company_profile": 0, "has_company_logo": 0, "has_questions": 0}) == (40, 20)
    assert combo_stats(CELLS, {"has_company_logo": 0}) == (100, 26)      # unknown fields are ignored
    assert combo_stats(CELLS, {"has_company_profile": 0, "has_questions": 1}) == (0, 0)


# ------------------------------------------------------------------ calibration

def test_defaults_come_from_the_published_findings():
    cal = default_calibration("no data")
    assert cal.source == "defaults" and cal.total_postings == 17565 and cal.fraud_postings == 856
    assert {r: w.impact for r, w in cal.rules.items()} == {
        "NO_COMPANY_PROFILE": 19, "NO_COMPANY_LOGO": 17, "NO_SCREENING_QUESTIONS": 5}
    # the old hard-coded weights (10/5/5) could never reach the MODERATE threshold of 25; these can
    assert sum(w.impact for w in cal.rules.values()) >= 25


def test_measured_weights_replace_defaults():
    cal = build_calibration(CELLS, ["unit_test_dataset"])
    assert cal.source == "dataset" and cal.total_postings == 240 and cal.fraud_rate_pct == 12.5
    assert {r: w.impact for r, w in cal.rules.items()} == {
        "NO_COMPANY_PROFILE": 20, "NO_COMPANY_LOGO": 11, "NO_SCREENING_QUESTIONS": 7}
    assert all(w.source == "dataset" for w in cal.rules.values())
    assert cal.rules["NO_COMPANY_PROFILE"].fraud_rate_pct == 50.0 and cal.rules["NO_COMPANY_PROFILE"].lift == 4.0


def test_rule_with_too_few_postings_keeps_its_default():
    cells = [_cell(0, 1, 1, MIN_FLAGGED - 1, 20), _cell(1, 1, 1, 500, 5), _cell(1, 0, 0, 100, 40)]
    cal = build_calibration(cells, ["small"])
    assert cal.rules["NO_COMPANY_PROFILE"].source == "default"      # only 29 flagged
    assert cal.rules["NO_COMPANY_PROFILE"].impact == 19
    assert cal.rules["NO_COMPANY_LOGO"].source == "dataset"         # 100 flagged


def test_tiny_dataset_falls_back_to_defaults_entirely():
    cal = build_calibration([_cell(0, 0, 0, 5, 2), _cell(1, 1, 1, 5, 0)], ["tiny"])
    assert cal.source == "defaults" and "too small" in cal.note


def test_rule_that_points_the_wrong_way_gets_zero_points():
    # missing questions is LESS fraudulent here (like has_salary in the real data) -> must not be penalised
    cells = [_cell(1, 1, 0, 100, 1), _cell(1, 1, 1, 100, 20), _cell(0, 0, 1, 50, 20)]
    cal = build_calibration(cells, ["odd"])
    assert cal.rules["NO_SCREENING_QUESTIONS"].impact == 0
    posting = {"title": "x", "description": "y", "has_screening_questions": False}
    assert "NO_SCREENING_QUESTIONS" not in _types(PostingChecker.analyze(posting, cal))


def test_combo_sentence_is_honest_about_sample_size():
    cal = build_calibration(CELLS, ["unit_test_dataset"])
    s = combo_sentence(cal, {"has_company_profile": 0, "has_company_logo": 0, "has_questions": 0})
    assert "40 postings matched" in s and "50.0% were fake" in s and "12.5% overall" in s
    assert "too few" in combo_sentence(cal, {"has_company_profile": 0, "has_questions": 1})
    assert "No structure details" in combo_sentence(cal, {})
    assert "not loaded" in combo_sentence(default_calibration("x"), {"has_company_logo": 0})


# ------------------------------------------------------------------ checker: structure rules

def test_unknown_structure_answers_never_fire_a_rule():
    cal = build_calibration(CELLS, ["d"])
    assert PostingChecker.analyze({"title": "Analyst", "description": "Build dashboards."}, cal) == []


def test_missing_details_fire_with_measured_points_and_evidence():
    cal = build_calibration(CELLS, ["d"])
    posting = {"title": "Clerk", "description": "Simple work from home.", "has_company_profile": False,
               "has_company_logo": False, "has_screening_questions": False}
    signals = PostingChecker.analyze(posting, cal)
    assert {s["signal_type"]: s["score_impact"] for s in signals} == {
        "NO_COMPANY_PROFILE": 20, "NO_COMPANY_LOGO": 11, "NO_SCREENING_QUESTIONS": 7}
    assert "50.0%" in [s for s in signals if s["signal_type"] == "NO_COMPANY_PROFILE"][0]["evidence"]
    score, level, _, _ = RiskEngine.calculate_risk_score(signals)
    assert score == 38 and level == "MODERATE"


def test_present_details_do_not_fire():
    cal = build_calibration(CELLS, ["d"])
    posting = {"title": "x", "description": "y", "has_company_profile": True,
               "has_company_logo": True, "has_screening_questions": True}
    assert PostingChecker.analyze(posting, cal) == []
    assert PostingChecker.known_structure(posting) == {
        "has_company_profile": 1, "has_company_logo": 1, "has_questions": 1}
    assert PostingChecker.known_structure({"has_company_logo": False}) == {"has_company_logo": 0}


# ------------------------------------------------------------------ checker: text rules (Part B's lessons)

def test_fee_demand_is_detected():
    assert PostingChecker.detect_fee_demands("pay a registration fee to start.") == ["registration fee"]
    assert PostingChecker.detect_fee_demands("a refundable security deposit of 5000 is required") == ["security deposit"]
    assert PostingChecker.detect_fee_demands("laptop fee and training fees apply") == ["laptop fee", "training fee"]


def test_negated_fee_is_ignored():
    # Part B found a real posting that said "no registration fee" and was wrongly flagged
    assert PostingChecker.detect_fee_demands("there is no registration fee.") == []
    assert PostingChecker.detect_fee_demands("we never charge any training fees") == []
    assert PostingChecker.detect_fee_demands("registration fee: none") == []
    assert PostingChecker.detect_fee_demands("application fee waived for all candidates") == []


def test_fee_after_a_but_is_still_caught():
    text = "there is no cost to apply, but a registration fee of 500 is required after selection"
    assert PostingChecker.detect_fee_demands(text) == ["registration fee"]


def test_noisy_words_from_part_b_no_longer_fire():
    cal = default_calibration("x")
    honest = {"title": "Backend engineer", "description": "Build a crypto exchange. Bitcoin and wire transfer "
              "support. Experience with cryptography. Gift card rewards. We value processing feedback."}
    assert PostingChecker.analyze(honest, cal) == []


def test_text_rules_reuse_email_phrases_and_score_like_emails():
    cal = default_calibration("x")
    posting = {"title": "Data entry", "description": "Selected without interview! Pay a registration fee. "
               "Offer expires in 24 hours. Join t.me/jobs"}
    signals = PostingChecker.analyze(posting, cal)
    assert {"REGISTRATION_FEE", "NO_INTERVIEW_SELECTION", "URGENT_LANGUAGE", "SUSPICIOUS_URL"} <= _types(signals)
    score, level, _, actions = RiskEngine.calculate_risk_score(signals)
    assert score == 60 and level == "HIGH"       # 25 + 10 + 10 + 15
    assert any("DO NOT send money" in a for a in actions)


def test_missing_text_fields_do_not_break_the_checker():
    cal = default_calibration("x")
    nan = float("nan")
    assert PostingChecker.analyze({"title": "Analyst", "description": nan, "requirements": None}, cal) == []
