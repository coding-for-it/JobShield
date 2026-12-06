# How JobShield fits together (Part A + Part B + the bridge)

This explains every step of the project, in the order data actually moves.

---

## 0. The big picture

JobShield has three layers.

| Layer | What it is | Needs a dataset? |
| :--- | :--- | :--- |
| **Part A** | The live checker: email / job URL / company site / **job posting** -> risk score | No |
| **Part B** | The offline lab: load labelled postings, measure how good the rules really are | Yes |
| **The bridge** | Part B's measurements set Part A's posting-check weights | Optional (has defaults) |

Before the bridge, Part B only *evaluated* Part A's rules and fed nothing back. The bridge makes the
dataset useful to the live app.

---

## 1. Part A: what happens when a user checks something

Example: the user submits a recruiter email in the Streamlit page.

1. **Streamlit page** (`streamlit_app/pages/3_Verify_Email.py`) collects the form and calls
   `APIClient.verify_email(...)`, which sends an HTTP POST with the login token.
2. **Route** (`app/api/routes/verification.py`) receives it. FastAPI validates the body against a
   Pydantic schema (`app/schemas/verification.py`) and `get_current_user` (`app/api/deps.py`) checks the
   JWT. A bad body gives 422, a missing/invalid token gives 401.
3. **Service** (`app/services/verification_service.py`) runs the same four steps for every check:
   1. an **analyzer** gathers raw facts (`EmailAnalyzer`: free-mail domain? domain mismatch? fee words?),
   2. **`SignalDetector`** turns facts into *signals*, each with severity, text, evidence and points,
   3. **`RiskEngine`** adds the points (0 to 100) -> level `LOW / MODERATE / HIGH / VERY_HIGH`,
      a status, and recommended actions,
   4. the result and its signals are saved in MySQL in **one transaction**.
4. The JSON goes back and Streamlit shows score, signals with evidence, and advice.

Design points worth being able to explain: plain SQL with `%s` placeholders (no injection), one DB
connection per request, deterministic scoring (every point can be traced to a visible signal), and
each signal shows its evidence instead of claiming "100% fake".

---

## 2. Part B: the offline lab

Run once per dataset, from a terminal:

1. **Read** the CSV (`etl/load_postings.py`).
2. **Clean** (`etl/clean.py`, pure pandas): trim text, blanks -> NULL, split location, parse salary,
   0/1 flags, remove duplicate postings. It *refuses* to guess a missing label.
3. **Score** each posting with `PostingAnalyzer` (the original rules, deliberately unchanged).
4. **Load** postings + the signals that fired into `job_postings` / `posting_signals`, in batches, in one
   transaction. The tables hold one dataset at a time.
5. **Analyse** with ten SQL files in `sql/analysis/` (`python -m etl.run_analysis`), also served through
   `/api/v1/analytics/...` and shown on the Analytics page.
6. **Findings** are written up in `docs/findings.md`.

The key result: the email-style keyword rules caught 1 of 856 fakes (recall 0.12%), while two
*structure* facts (no company profile, no logo) each covered about two thirds of all fakes.

> Why this matters: the ETL does not run when a user checks an email. It is a measurement tool. The
> bridge below is what lets its measurements reach the live app.

---

## 3. The bridge: how Part B now feeds Part A

New feature: the **job-posting check** (`POST /api/v1/verification/posting`, tried from the API docs at `/docs`). The caller
sends a posting and answers three questions: does it describe the company, show a logo, ask screening questions
(Yes / No / Don't know).

### Step 1: measure (`app/services/posting_service.py`)
One SQL query reads Part B's table:

```sql
SELECT has_company_profile, has_company_logo, has_questions,
       COUNT(*) AS n, SUM(fraudulent) AS fake
FROM job_postings WHERE LOWER(dataset_name) NOT LIKE '%synthetic%'
GROUP BY has_company_profile, has_company_logo, has_questions
```
At most 8 rows ("cells") come back. From them we derive the total, the fake rate, each rule's
numbers, and the numbers for the *exact combination* the user described.

### Step 2: convert to points (`app/verification/posting_calibration.py`)
```
lift   = (fake rate when the property is present) / (fake rate overall)
points = round(10 * log2(lift)), limited to 0..30
```
Every doubling of the fraud rate adds 10 points. `lift <= 1` gives 0 points (rule dropped). A rule needs
at least 30 flagged postings to be trusted; otherwise its default is used.

Worked example with the published findings (`docs/findings.md`): overall fake rate 4.87%.

| Rule | Fake rate when missing | Lift | Points |
| :--- | :--- | :--- | :--- |
| No company profile | 17.70% | 3.63 | 19 |
| No company logo | 15.87% | 3.26 | 17 |
| No screening questions | 6.81% | 1.40 | 5 |

All three missing = 41 points = `MODERATE`. (The old hard-coded weights 10/5/5 could never reach the
MODERATE threshold of 25; findings.md section 4 lists this as a design flaw. This fixes it for postings.)

### Step 3: check the pasted posting (`app/verification/posting_checker.py`)
* **Structure rules:** "No" fires the rule with its measured points; "Yes" and "Don't know" add nothing.
* **Text rules:** urgency, "selected without interview" and Telegram/WhatsApp phrases reuse the email
  lists. Fee phrases are rebuilt using Part B's lessons: whole words only, negations ignored
  ("no registration fee"), and the noisy words (`crypto`, `bitcoin`, `wire transfer`, `gift card`,
  `send money`) are dropped, since they fired on 96 honest postings and 0 fake ones.
* Everything goes through the same `RiskEngine` and the same save step as every other check, so the
  result appears in the existing history with type `posting`.

### Safety rules built in
* Synthetic (invented) data is **never** used for weights.
* No dataset, or analytics tables missing -> default weights; the check never crashes.
* The bridge only **reads** Part B's tables.
* `PostingAnalyzer`, `etl/clean.py` and all ten SQL queries are untouched, so `docs/findings.md`
  still reproduces exactly.

---

## 4. Run everything, in order

```bash
# once
python -m venv venv && venv\Scripts\activate        # Linux/macOS: source venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
# MySQL: run the three sql files (see README), create jobshield_user

# the app
python run.py                                       # terminal 1: API on :8000
streamlit run streamlit_app/app.py                  # terminal 2: UI on :8501

# Part B, to measure real weights (optional but recommended)
# put Kaggle's fake_job_postings.csv in data/
python -m etl.load_postings --csv data/fake_job_postings.csv
#   the last lines show the weights the live check now uses; real data should print 19 / 17 / 5
python -m etl.run_analysis
python -m etl.keyword_audit

pytest -v                                           # 127 tests
```

### Quick manual check that the bridge works
1. Open `http://127.0.0.1:8000/docs`, click **Authorize**, and log in.
2. `GET /api/v1/analytics/calibration`: with no dataset `source` is `defaults`; after loading real data it is `dataset`.
3. `POST /api/v1/verification/posting` with a description and `"has_company_profile": false, "has_company_logo": false,
   "has_screening_questions": false`: you should see +19 / +17 / +5 (or your measured values), and a summary sentence
   saying how many labelled postings looked like that.
4. Put `Pay a registration fee` in the description -> a fee signal appears. Use `There is no registration fee` -> it does not.
5. Load only the synthetic sample -> weights stay at defaults, and the summary says why.

---

## 5. What changed in this version

**New files**
* `app/verification/posting_calibration.py`: measured data -> points (pure Python)
* `app/verification/posting_checker.py`: the live posting rules (pure Python)
* `app/services/posting_service.py`: the SQL read + the verify flow
* `tests/test_posting_calibration.py` (17 tests), `tests/test_posting_check_api.py` (12 tests)
(There is no Streamlit page for the posting check; it is API-only.)
* `docs/how-it-all-fits.md`: this file

**Small additive edits** (nothing removed or reworded)
* `app/schemas/verification.py`, `app/schemas/analytics.py`: new request/response models appended
* `app/api/routes/verification.py`: `POST /verification/posting`
* `app/api/routes/analytics.py`: `GET /analytics/calibration`
* `streamlit_app/api_client.py`: two methods; `streamlit_app/app.py`: one nav line
* `etl/load_postings.py`: prints the live weights after a load (can never fail the load)
* `README.md`: new section, folder-name typo fixed, test count updated

**No database change.** `sql/*.sql` are untouched; the check is saved with `verification_type = 'posting'`
in the existing column.

---

## 6. Honest limits

* The weights come from one old English dataset; the structure fields partly describe how that dataset
  was collected, so they may not carry over to postings from other sites.
* Profile / logo / questions overlap heavily, so adding their points double-counts a little. The
  "N postings looked exactly like this" sentence is the more accurate evidence.
* The text rules (fees, urgency, links) were too rare in the dataset to calibrate; their points are
  expert-set, not measured.
* Still keyword/statistics based, not a trained classifier. A natural next step is logistic regression on
  the posting columns with a held-out 30% test split (see `docs/analytics-guide.md` section 7).
* Still open: no user roles (any logged-in user can edit any company or job), no rate limiting, DNS-rebinding-proof
  fetching, and the seeded demo account / public dev JWT secret must be replaced before any deployment.

---

## 7. Fixes from the full-project review

| Problem found | Fix |
| :--- | :--- |
| Companies page crashed (`APIClient.list_companies` did not exist) | Added `list_companies` and `search_companies` to the client; the page searches by name or domain |
| `.co.in` / `.co.uk` sender domains were never flagged as a mismatch (`get_base_domain` returned `co.in`) | Base-domain logic knows common multi-part suffixes |
| "Security deposit" scams got no "do not send money" advice | Advice now keys off the signal type (`RiskEngine.MONEY_SIGNAL_TYPES`) |
| Verify Job ignored the company name and most of what it computed | The name is looked up (exact match, or one unambiguous match); the URL-vs-company-domain check, URL keywords, subdomains, urgency and no-interview phrases now become signals (`SignalDetector.detect_job_signals`). Known job platforms (LinkedIn, Lever, ...) are not treated as a mismatch |
| Page text was scanned with the noisy `crypto` / `bitcoin` word list that Part B showed to be misleading | Uses the whole-word, negation-aware fee rule from the posting check |
| Garbage such as `not a url at all` counted as a valid URL | A host name that looks like a domain or IP is now required |
| Reports with a non-existent company/job id caused a database error (HTTP 500) | Checked first; clean 404 |
| SSRF: the server fetched any user-typed address | `safe_http.py`: http/https only, all resolved addresses must be public, redirects re-checked, 1 MB cap |
| Recruiter e-mail addresses readable without logging in | Recruiter endpoints now need a login |
| Public dev JWT secret used silently | Startup warning while the default secret is in use |
| Company lookup used `LIKE '%name%'` (a `%` matched any company) | No wildcards; never guesses between several companies |
| Dead code and clutter | Removed four unused `*_checker.py` modules; `.dockerignore` added; obsolete `version:` removed from docker-compose |
