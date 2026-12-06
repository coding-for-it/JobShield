"""
PART B -> PART A BRIDGE (step 3 of 3): the service that connects the database to the live check.

    job_postings table (loaded by the ETL, Part B)
            |  one GROUP BY query: how many postings, how many fake, per combination of
            |  (has company profile, has logo, has screening questions)
            v
    posting_calibration.build_calibration()   -> measured weights (or defaults)
            v
    PostingChecker.analyze()                  -> signals for the pasted posting
            v
    RiskEngine + VerificationService._save_verification()   (the SAME path email/job/company use)

Safety rules built in:
  * SYNTHETIC sample data is never used for calibration (its fake postings are invented).
  * If the analytics tables are missing or empty, the check still works with default weights.
  * Read-only against job_postings: this file never writes to the Part B tables.
"""
from typing import Any, Dict

import pymysql
from pymysql.connections import Connection

from app.database import fetch_all, fetch_one
from app.schemas.verification import PostingVerificationRequest
from app.services.verification_service import VerificationService
from app.verification.posting_calibration import (
    Calibration, build_calibration, combo_sentence, default_calibration,
)
from app.verification.posting_checker import PostingChecker

# dataset names containing this word are ignored for calibration (same rule the Analytics page uses)
SYNTHETIC_PATTERN = "%synthetic%"

# column names are fixed text here (never user input); only the pattern is a %s value
CELLS_SQL = """SELECT has_company_profile, has_company_logo, has_questions,
                      COUNT(*) AS n, COALESCE(SUM(fraudulent), 0) AS fake
               FROM job_postings
               WHERE LOWER(dataset_name) NOT LIKE %s
               GROUP BY has_company_profile, has_company_logo, has_questions"""


class PostingService:
    @staticmethod
    def get_calibration(db: Connection) -> Calibration:
        """Weights measured from the loaded real dataset, or defaults if there is none."""
        try:
            raw = fetch_all(db, CELLS_SQL, (SYNTHETIC_PATTERN,))
            datasets = [r["dataset_name"] for r in fetch_all(
                db, "SELECT DISTINCT dataset_name FROM job_postings "
                    "WHERE LOWER(dataset_name) NOT LIKE %s ORDER BY dataset_name", (SYNTHETIC_PATTERN,))]
            synthetic = fetch_one(
                db, "SELECT COUNT(*) AS c FROM job_postings WHERE LOWER(dataset_name) LIKE %s",
                (SYNTHETIC_PATTERN,))
        except pymysql.MySQLError:
            # e.g. sql/analytics_schema.sql was never run: the posting check must still work
            return default_calibration("The analytics tables were not found. "
                                       "Using default weights from docs/findings.md.")

        cells = [{"has_company_profile": int(r["has_company_profile"]),
                  "has_company_logo": int(r["has_company_logo"]),
                  "has_questions": int(r["has_questions"]),
                  "n": int(r["n"]), "fake": int(r["fake"])} for r in raw]

        if not cells:
            reason = "No real labelled dataset is loaded. Using default weights from docs/findings.md."
            if synthetic and int(synthetic["c"]) > 0:
                reason = ("Only the SYNTHETIC sample is loaded, and invented data is never used to set "
                          "weights. Using default weights from docs/findings.md.")
            return default_calibration(reason)
        return build_calibration(cells, datasets)

    @classmethod
    def verify_posting(cls, db: Connection, user_id: int, req: PostingVerificationRequest) -> Dict[str, Any]:
        calibration = cls.get_calibration(db)
        posting = req.model_dump()

        signals = PostingChecker.analyze(posting, calibration)
        evidence = combo_sentence(calibration, PostingChecker.known_structure(posting))

        company = None
        if req.company_name:
            company = fetch_one(db, "SELECT * FROM companies WHERE name LIKE %s", (f"%{req.company_name}%",))

        title = req.title if len(req.title) <= 80 else req.title[:77] + "..."
        return VerificationService._save_verification(
            db, user_id, "posting", company["id"] if company else None, signals,
            lambda level, score, _status: (
                f"Job posting check for '{title}'. Risk Level: {level} (Score: {score}/100). "
                f"{len(signals)} risk signals detected. {evidence} {calibration.note}"
            ),
        )
