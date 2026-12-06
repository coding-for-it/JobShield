"""
PART B -> PART A BRIDGE (step 2 of 3): the live "Verify Job Posting" rules.

Two kinds of rules, both applied to a posting the user pastes in:

 1. STRUCTURE rules (no company profile / no logo / no screening questions).
    Their point values come from posting_calibration.py, i.e. they are MEASURED on the labelled
    dataset loaded by Part B. The user answers Yes / No / Don't know for each; "don't know"
    never fires a rule.

 2. TEXT rules (fee demands, urgency, "no interview", Telegram/WhatsApp links).
    Part B showed the email keyword list was a poor fit for postings: "crypto", "bitcoin",
    "wire transfer" etc. fired on 96 postings and every one was honest. So here:
      * the noisy words are NOT used,
      * fee phrases must match as whole words ("processing feedback" no longer matches),
      * a fee phrase that is negated ("no registration fee") is ignored.
    Urgency / no-interview / link phrases reuse the email lists (they are specific phrases).
    These text rules were too rare in the dataset to calibrate, so their points stay expert-set.

PostingAnalyzer (used by the ETL for the Part B evaluation) is deliberately NOT changed, so
the numbers in docs/findings.md stay reproducible.

Pure Python: no database, no web framework.
"""
import re
from typing import Any, Dict, List, Optional

from app.verification.email_analyzer import EmailAnalyzer
from app.verification.posting_analyzer import PostingAnalyzer
from app.verification.posting_calibration import STRUCTURE_RULES, Calibration
from app.verification.signal_detector import SignalDetector

# Whole-word fee demands. Group 1 = the kind of fee, group 2 = deposit-style phrases.
_FEE_RE = re.compile(
    r"\b(?:registration|training|laptop|processing|onboarding|joining|application|kit)"
    r"\s+(?:fee|fees|charge|charges)\b"
    r"|\b(?:security|refundable)\s+deposit\b"
    r"|\bpay\s+before\s+(?:starting|joining|you\s+start)\b"
)

# Words that mean the fee is NOT being demanded.
_NEGATORS_BEFORE = {"no", "not", "never", "without", "zero", "nil", "non", "free", "waive", "waived",
                    "neither", "nor", "cannot", "can't", "dont", "don't", "doesnt", "doesn't",
                    "wont", "won't", "isnt", "isn't", "arent", "aren't"}
_NEGATORS_AFTER = {"none", "waived", "free", "nil", "zero", "refunded"}
# a negator before one of these belongs to an earlier clause: "no cost, BUT a registration fee..."
_CLAUSE_BREAKS = {"but", "however", "although", "though", "except", "yet"}
_SENTENCE_END = re.compile(r"[.!?\n;]")
_WORD = re.compile(r"[a-z']+")


def _canonical(match_text: str) -> str:
    """Map a matched phrase to the keyword SignalDetector understands ('registration fee', ...)."""
    words = match_text.split()
    if match_text.startswith("pay before"):
        return "pay before starting"
    if words[-1] == "deposit":
        return f"{words[0]} deposit"
    return f"{words[0]} fee"


def _is_negated(text: str, start: int, end: int) -> bool:
    before = _SENTENCE_END.split(text[:start])[-1]
    words = _WORD.findall(before)[-6:]
    for i in range(len(words) - 1, -1, -1):          # keep only the clause that holds the fee phrase
        if words[i] in _CLAUSE_BREAKS:
            words = words[i + 1:]
            break
    if any(w in _NEGATORS_BEFORE for w in words):
        return True
    after = _SENTENCE_END.split(text[end:], maxsplit=1)[0]
    return any(w in _NEGATORS_AFTER for w in _WORD.findall(after)[:3])


class PostingChecker:
    @staticmethod
    def detect_fee_demands(text: str) -> List[str]:
        """Fee / deposit phrases the posting demands from applicants (whole words, negation-aware)."""
        text = text.replace("\u2019", "'")
        found: List[str] = []
        for m in _FEE_RE.finditer(text):
            if _is_negated(text, m.start(), m.end()):
                continue
            phrase = _canonical(m.group(0))
            if phrase not in found:
                found.append(phrase)
        return found

    @classmethod
    def text_signals(cls, posting: Dict[str, Any]) -> List[Dict[str, Any]]:
        text = PostingAnalyzer.build_text(posting)       # joins title/description/requirements/benefits
        facts = {
            "sender_email": None, "sender_domain": None, "company_domain": None,
            "is_free_email": False, "domain_mismatch": False,
            "detected_payments": cls.detect_fee_demands(text),
            "detected_urgency": [k for k in EmailAnalyzer.URGENCY_KEYWORDS if k in text],
            "detected_no_interview": [k for k in EmailAnalyzer.NO_INTERVIEW_KEYWORDS if k in text],
            "detected_links": [p for p in EmailAnalyzer.SUSPICIOUS_LINK_PATTERNS if p in text],
        }
        return SignalDetector.detect_email_signals(facts)

    @staticmethod
    def known_structure(posting: Dict[str, Any]) -> Dict[str, int]:
        """The structure answers the user actually gave: column name -> 0/1 (unknown answers left out)."""
        known = {}
        for _rule, (column, request_field) in STRUCTURE_RULES.items():
            value: Optional[bool] = posting.get(request_field)
            if value is not None:
                known[column] = int(bool(value))
        return known

    @classmethod
    def structure_signals(cls, posting: Dict[str, Any], calibration: Calibration) -> List[Dict[str, Any]]:
        signals = []
        for rule, (_column, request_field) in STRUCTURE_RULES.items():
            if posting.get(request_field) is not False:      # True = fine, None = unknown -> no signal
                continue
            weight = calibration.rules[rule]
            if weight.impact <= 0:                           # measured: this rule does not help
                continue
            severity, _old_score, title, description = PostingAnalyzer.STRUCTURE_RULES[rule]
            signals.append(SignalDetector.create_signal(
                signal_type=rule, severity=severity, title=title, description=description,
                evidence=weight.evidence, score_impact=weight.impact,
            ))
        return signals

    @classmethod
    def analyze(cls, posting: Dict[str, Any], calibration: Calibration) -> List[Dict[str, Any]]:
        """All signals for one pasted posting: text rules first, then calibrated structure rules."""
        return cls.text_signals(posting) + cls.structure_signals(posting, calibration)
