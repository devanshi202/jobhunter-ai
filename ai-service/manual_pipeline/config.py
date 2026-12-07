"""
config.py — Central Configuration for Manual Job Search Pipeline

Easily edit your search terms, target locations, candidate profile,
and weights here. All scripts in manual_pipeline read from this file.
"""

import os
from datetime import date
from pathlib import Path
import json

# ---------------------------------------------------------------------------
# PATHS
# ---------------------------------------------------------------------------
BASE_DIR = Path(__file__).parent
# One folder per scrape run. The folder name becomes the scrape_batch that
# CsvJobImportService reads when the CSV is imported, so keep it stable.
SCRAPE_BATCH = os.environ.get("SCRAPE_BATCH", date.today().isoformat())
OUTPUT_DIR = BASE_DIR / "outputs" / SCRAPE_BATCH
OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

# Shared Data Files
SCRAPED_JOBS_CSV      = OUTPUT_DIR / "swe_jobs_scraped.csv"
MATCHED_JOBS_CSV      = OUTPUT_DIR / "matched_jobs_ranked.csv"
TOP_MATCHES_JSON      = OUTPUT_DIR / "top_matches.json"
RESOLVED_APPLY_CSV    = OUTPUT_DIR / "resolved_apply_links.csv"
RESOLVED_APPLY_JSON   = OUTPUT_DIR / "resolved_apply_links.json"
CONTACTS_CSV          = OUTPUT_DIR / "contacts_summary.csv"
CONTACTS_JSON         = OUTPUT_DIR / "company_contacts.json"
# Outreach queue (valid emails only) + inputs/cache for the finder pipeline
PROSPECTS_CSV         = OUTPUT_DIR / "prospects.csv"
OUTREACH_CSV          = OUTPUT_DIR / "outreach_queue.csv"
PATTERN_CACHE_JSON    = OUTPUT_DIR / "pattern_cache.json"
EMAIL_DRAFTS_JSON     = OUTPUT_DIR / "email_drafts.json"
EMAIL_DRAFTS_MD       = OUTPUT_DIR / "email_drafts_preview.md"
CONNECTION_NOTES_JSON = OUTPUT_DIR / "connection_notes.json"
CONNECTION_NOTES_MD   = OUTPUT_DIR / "connection_notes_preview.md"

# Path to system resume profile if synced
SYSTEM_RESUME_JSON    = BASE_DIR.parent / "resume_profile.json"

# ---------------------------------------------------------------------------
# 1. SCRAPER SETTINGS
# ---------------------------------------------------------------------------

SEARCH_TERMS = [
    "Java Backend Developer",
    "Java Developer",
    "Java Software Engineer",
    "Spring Boot Developer",
    "Java Microservices",
    "Java Backend Engineer",
    "SDE 2 Java",
    "Java Developer Fintech",   
    "Java AI Backend",          
]

# NOTE: "Remote" is intentionally NOT here — 01_scrape_jobs.py owns the Remote
# bucket via its dedicated is_remote=True loop (location="India"), which tags
# those rows search_location="Remote". Adding "Remote" below would double-cover
# the bucket with a plain location query (overlap absorbed by job_url dedupe,
# but wasteful + confusing counts).
LOCATIONS = [
    "Delhi NCR, India",
    "Gurugram, India",
    "Noida, India",
]

SITES = ["linkedin", "indeed"]
RESULTS_PER_QUERY = 15   # modest per term/loc to avoid rate limits
HOURS_OLD = 72           # jobs posted within last 3 days

# ---------------------------------------------------------------------------
# 2. CANDIDATE PROFILE & TARGETS
# ---------------------------------------------------------------------------
CANDIDATE_NAME = "Devanshi Sharma"
CANDIDATE_YOE = 2.5
CANDIDATE_EMAIL = "sharma.devanshi.205@gmail.com"
CANDIDATE_LOCATION = "Gurugram, India"
CANDIDATE_LINKEDIN = "https://www.linkedin.com/in/devanshi-sharma-958887192/"
CANDIDATE_GITHUB = "https://github.com/devanshi202"

# Resume text is NOT stored in this file anymore.
#
# Single source of truth = the DB (resume_profiles). The backend exports a
# derived copy to ai-service/resume_profile.json (and resume_experience.json)
# whenever a resume is uploaded or POST /api/resume/sync-files is called.
# Python tooling reads that export so it can never drift from what the Java
# matcher scores against. The constants above are identity/outreach config only.

def load_candidate_profile() -> dict:
    """Load the DB-derived profile export written by ResumeService."""
    if not SYSTEM_RESUME_JSON.exists():
        raise SystemExit(
            f"Missing derived profile: {SYSTEM_RESUME_JSON}\n"
            "Upload a resume in the app, then POST /api/resume/sync-files "
            "to refresh the export."
        )
    return json.loads(SYSTEM_RESUME_JSON.read_text(encoding="utf-8"))


def load_candidate_text() -> str:
    """Rebuild the same match text shape used by ResumeService.buildMatchText."""
    data = load_candidate_profile()
    parts = []
    if data.get("summary"):
        parts.append(str(data["summary"]).strip())
    if data.get("current_role"):
        parts.append(f"Current role: {data['current_role']}")
    if data.get("experience_years") is not None:
        parts.append(f"Experience: {data['experience_years']} years")

    exp = data.get("experience") or []
    if exp:
        lines = ["Experience:"]
        for e in exp:
            head = str(e.get("role") or "").strip()
            if e.get("company"):
                head = f"{head} at {e['company']}".strip()
            if e.get("duration"):
                head = f"{head} ({e['duration']})"
            lines.append(f"- {head}")
            for bullet in str(e.get("description") or "").splitlines():
                if bullet.strip():
                    lines.append(f"  - {bullet.strip()}")
        parts.append("\n".join(lines))

    projects = data.get("projects") or []
    if projects:
        lines = ["Projects:"]
        for p in projects:
            tech = ", ".join(p.get("technologies") or [])
            line = str(p.get("title") or "").strip()
            if tech:
                line = f"{line} [{tech}]"
            if p.get("description"):
                line = f"{line}\n  {str(p['description']).strip()}"
            lines.append(f"- {line}")
        parts.append("\n".join(lines))

    if data.get("skills"):
        parts.append("Skills: " + ", ".join(map(str, data["skills"])))
    if data.get("education"):
        parts.append("Education: " + "; ".join(map(str, data["education"])))

    text = "\n\n".join(p for p in parts if p).strip()
    if not text:
        raise SystemExit(
            f"Derived profile {SYSTEM_RESUME_JSON} has no usable text. "
            "Re-sync or re-upload the resume."
        )
    return text


def load_candidate_yoe() -> float:
    data = load_candidate_profile()
    yoe = data.get("experience_years")
    return float(yoe) if yoe is not None else CANDIDATE_YOE

# ---------------------------------------------------------------------------
# 3. MATCHING ENGINE WEIGHTS (match_job_v3 5-component scoring)
# ---------------------------------------------------------------------------
EMBEDDING_MODEL = "all-MiniLM-L6-v2"
TOP_N_MATCHES   = 25

MATCH_WEIGHTS = {
    "semantic": 0.40,   # sentence-transformers cosine similarity
    "skill":    0.25,   # weighted Jaccard skill overlap
    "exp":      0.15,   # smooth YOE distance penalty
    "domain":   0.10,   # Capital Markets / BFSI / Fintech bonus
    "location": 0.10,   # Delhi-NCR / Gurugram / Remote bonus
}

# ---------------------------------------------------------------------------
# 4. LLM SETTINGS (Ollama)
# ---------------------------------------------------------------------------
OLLAMA_MODEL = "llama3.1"
OLLAMA_TEMPERATURE = 0.2
DRAFTS_COUNT = 10
MAX_NOTE_CHARS = 280
