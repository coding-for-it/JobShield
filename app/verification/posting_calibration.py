"""
PART B -> PART A BRIDGE (step 1 of 3): turn labelled-data results into scoring weights.

Part B measured, on thousands of labelled job postings, how often a posting is fake when a
detail is missing (company profile, logo, screening questions). This module converts those
measurements into the score weights used by the live job-posting check in Part A.

    lift   = (share of fake postings among those with the property) / (share of fake overall)
    impact = round(10 * log2(lift)), limited to 0..30 points

Every doubling of the fraud rate adds 10 points. A rule with lift <= 1 (no help, or it points
the wrong way) gets 0 points and is not applied at all.

This file is PURE PYTHON: no database, no web framework. It receives plain numbers/dicts, so
it can be tested without MySQL. The SQL that fetches the numbers lives in
app/services/posting_service.py.

Honest limits (also shown to the user):
  * A rule needs at least MIN_FLAGGED labelled postings before its measured weight is trusted;
    otherwise the default weight (from docs/findings.md) is used.
  * Profile / logo / questions overlap heavily, so adding their weights double-counts a little.
    The "exact combination" sentence (combo_sentence) is the more accurate evidence to quote.
  * These are associations in ONE old dataset, not proof that a posting is fake.
"""
import math
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

MIN_FLAGGED = 30      # postings a rule must flag before its measured weight is trusted
MIN_COMBO = 30        # postings an exact combination needs before we quote its fraud rate
IMPACT_SCALE = 10     # points per doubling of the fraud rate
MAX_IMPACT = 30

# rule name -> (column in job_postings / key in a cell, field name in the API request)
STRUCTURE_RULES: Dict[str, Tuple[str, str]] = {
    "NO_COMPANY_PROFILE": ("has_company_profile", "has_company_profile"),
    "NO_COMPANY_LOGO": ("has_company_logo", "has_company_logo"),
    "NO_SCREENING_QUESTIONS": ("has_questions", "has_screening_questions"),
}

# Numbers from docs/findings.md (real Kaggle EMSCAD data, 17,565 postings after de-duplication).
# Used ONLY when no real dataset is loaded. rule -> (postings flagged, of which fake)
FINDINGS_TOTAL = 17565
FINDINGS_FRAUD = 856
FINDINGS_RULES: Dict[str, Tuple[int, int]] = {
    "NO_COMPANY_PROFILE": (3277, 580),
    "NO_COMPANY_LOGO": (3618, 574),
    "NO_SCREENING_QUESTIONS": (8913, 607),
}

# words that cancel a fee mention ("no registration fee") are in posting_checker.py


# ----------------------------------------------------------------------------- the maths

def lift_of(flagged: int, fake: int, total: int, fraud: int) -> Optional[float]:
    """How many times more often a posting is fake when the rule fires (None if undefined)."""
    if flagged <= 0 or total <= 0 or fraud <= 0:
        return None
    return (fake / flagged) / (fraud / total)


def impact_from_lift(lift: Optional[float]) -> int:
    """Points for a rule. lift <= 1 -> 0 (the rule does not help)."""
    if lift is None or lift <= 1:
        return 0
    points = int(math.floor(IMPACT_SCALE * math.log2(lift) + 0.5))   # round half up
    return max(0, min(MAX_IMPACT, points))


def _pct(part: int, whole: int) -> Optional[float]:
    return round(100 * part / whole, 2) if whole else None


# ----------------------------------------------------------------------------- cells
# A "cell" is one row of:  SELECT has_company_profile, has_company_logo, has_questions,
#                                 COUNT(*) AS n, SUM(fraudulent) AS fake  ... GROUP BY all three.
# At most 8 cells exist. From them we get totals, per-rule numbers AND exact-combination numbers.

def totals_from_cells(cells: List[Dict[str, Any]]) -> Tuple[int, int]:
    return (sum(int(c["n"]) for c in cells), sum(int(c["fake"]) for c in cells))


def rule_stats_from_cells(cells: List[Dict[str, Any]]) -> Dict[str, Tuple[int, int]]:
    """rule -> (postings where the detail is MISSING, of which fake)."""
    stats = {}
    for rule, (column, _request_field) in STRUCTURE_RULES.items():
        missing = [c for c in cells if not c[column]]
        stats[rule] = (sum(int(c["n"]) for c in missing), sum(int(c["fake"]) for c in missing))
    return stats


def combo_stats(cells: List[Dict[str, Any]], known: Dict[str, int]) -> Tuple[int, int]:
    """(postings, fake) among postings matching every answer in `known` (column -> 0/1)."""
    matching = [c for c in cells if all(int(bool(c[col])) == value for col, value in known.items())]
    return (sum(int(c["n"]) for c in matching), sum(int(c["fake"]) for c in matching))


# ----------------------------------------------------------------------------- calibration object

@dataclass
class RuleWeight:
    signal_type: str
    impact: int
    source: str                       # "dataset" (measured) or "default" (from docs/findings.md)
    postings_flagged: int
    fraud_flagged: int
    fraud_rate_pct: Optional[float]
    lift: Optional[float]
    evidence: str                     # one sentence shown to the user next to the signal


@dataclass
class Calibration:
    source: str                       # "dataset" or "defaults"
    datasets: List[str]
    total_postings: int
    fraud_postings: int
    rules: Dict[str, RuleWeight]
    note: str
    cells: List[Dict[str, Any]] = field(default_factory=list)   # kept for exact-combination lookups

    @property
    def fraud_rate_pct(self) -> Optional[float]:
        return _pct(self.fraud_postings, self.total_postings)

    def to_dict(self) -> Dict[str, Any]:
        """JSON-friendly version for the API (cells are internal and left out)."""
        return {
            "source": self.source,
            "datasets": self.datasets,
            "total_postings": self.total_postings,
            "fraud_postings": self.fraud_postings,
            "fraud_rate_pct": self.fraud_rate_pct,
            "note": self.note,
            "rules": [
                {"signal_type": w.signal_type, "impact": w.impact, "source": w.source,
                 "postings_flagged": w.postings_flagged, "fraud_flagged": w.fraud_flagged,
                 "fraud_rate_pct": w.fraud_rate_pct, "lift": w.lift}
                for w in self.rules.values()
            ],
        }


def _make_weight(rule: str, flagged: int, fake: int, total: int, fraud: int, source: str) -> RuleWeight:
    lift = lift_of(flagged, fake, total, fraud)
    rate = _pct(fake, flagged)
    base = _pct(fraud, total)
    lift_txt = f"{lift:.2f}" if lift is not None else "n/a"
    if source == "dataset":
        evidence = (f"In the labelled data, {flagged:,} postings had this property and {rate}% of them "
                    f"were fake (overall {base}%, lift {lift_txt}x).")
    else:
        evidence = (f"Default weight from the published analysis (docs/findings.md, {total:,} postings): "
                    f"{rate}% of postings with this property were fake (overall {base}%, lift {lift_txt}x). "
                    f"Load the real dataset to recalibrate.")
    return RuleWeight(
        signal_type=rule, impact=impact_from_lift(lift), source=source,
        postings_flagged=flagged, fraud_flagged=fake,
        fraud_rate_pct=rate, lift=round(lift, 2) if lift is not None else None, evidence=evidence,
    )


def default_calibration(reason: str, datasets: Optional[List[str]] = None) -> Calibration:
    """Weights computed (with the same formula) from the numbers published in docs/findings.md."""
    rules = {
        rule: _make_weight(rule, flagged, fake, FINDINGS_TOTAL, FINDINGS_FRAUD, "default")
        for rule, (flagged, fake) in FINDINGS_RULES.items()
    }
    return Calibration(source="defaults", datasets=datasets or [], total_postings=FINDINGS_TOTAL,
                       fraud_postings=FINDINGS_FRAUD, rules=rules, note=reason, cells=[])


def build_calibration(cells: List[Dict[str, Any]], datasets: List[str]) -> Calibration:
    """Weights measured from the loaded dataset (rule by rule, falling back to defaults)."""
    total, fraud = totals_from_cells(cells)
    measured = rule_stats_from_cells(cells)

    rules: Dict[str, RuleWeight] = {}
    any_measured = False
    for rule in STRUCTURE_RULES:
        flagged, fake = measured[rule]
        if flagged >= MIN_FLAGGED and lift_of(flagged, fake, total, fraud) is not None:
            rules[rule] = _make_weight(rule, flagged, fake, total, fraud, "dataset")
            any_measured = True
        else:
            d_flagged, d_fake = FINDINGS_RULES[rule]
            rules[rule] = _make_weight(rule, d_flagged, d_fake, FINDINGS_TOTAL, FINDINGS_FRAUD, "default")

    if not any_measured:
        return default_calibration(
            f"The loaded dataset is too small to measure any rule (each needs at least {MIN_FLAGGED} "
            f"flagged postings). Using default weights from docs/findings.md.", datasets)

    return Calibration(
        source="dataset", datasets=datasets, total_postings=total, fraud_postings=fraud, rules=rules,
        note=f"Weights measured on {total:,} labelled postings ({', '.join(datasets)}).", cells=cells)


# ----------------------------------------------------------------------------- user-facing sentence

_ANSWER_WORDS = {
    "has_company_profile": ("no company profile", "has a company profile"),
    "has_company_logo": ("no company logo", "has a company logo"),
    "has_questions": ("no screening questions", "has screening questions"),
}


def describe_known(known: Dict[str, int]) -> str:
    return ", ".join(_ANSWER_WORDS[col][1 if value else 0] for col, value in known.items())


def combo_sentence(calibration: Calibration, known: Dict[str, int]) -> str:
    """The most honest sentence we can say: how many labelled postings looked exactly like this one."""
    if not known:
        return "No structure details were given, so no comparison with the labelled data was made."
    if calibration.source != "dataset" or not calibration.cells:
        return ("The real labelled dataset is not loaded, so no exact comparison could be made. "
                "Run python -m etl.load_postings --csv data/fake_job_postings.csv to enable it.")
    n, fake = combo_stats(calibration.cells, known)
    base = calibration.fraud_rate_pct
    if n < MIN_COMBO:
        return (f"Only {n} labelled postings match ({describe_known(known)}), too few for a reliable "
                f"fraud rate.")
    return (f"In the labelled data, {n:,} postings matched ({describe_known(known)}); "
            f"{_pct(fake, n)}% were fake, versus {base}% overall.")
