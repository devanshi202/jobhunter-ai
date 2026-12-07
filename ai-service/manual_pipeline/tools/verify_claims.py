"""
verify_email_claims.py — Fabrication guardrail for generated cold emails

Cross-checks every generated email draft's body text against your ACTUAL
resume text. Flags any specific technology/tool mentioned in a draft that
does NOT appear anywhere in your resume — these are candidates for LLM
fabrication (pulling a technology from the JD and presenting it as your own
proven experience).

This does not catch everything (it's vocabulary-based, not full semantic
fact-checking) but it will reliably catch the two failure modes seen so far:
  - naming a specific version (e.g. "Java 21") not in your resume
  - naming a whole technology (e.g. "RabbitMQ") not in your resume

Usage:
    python verify_email_claims.py
"""

import re
import json
import sys
from pathlib import Path

DRAFTS_FILE = "email_drafts.json"

# DB is the single source of truth. Read the backend-exported profile so this
# guardrail always checks against what Java actually scored with.
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import config

RESUME_TEXT = config.load_candidate_text()

# Watch-list of specific technologies/version-strings worth checking for —
# add to this as you notice new ones in drafts.
WATCH_TERMS = [
    "Java 8", "Java 11", "Java 17", "Java 21",
    "Kafka", "RabbitMQ", "gRPC", "GraphQL", "WebSocket",
    "Kubernetes", "Terraform", "Redis", "Elasticsearch",
    "Node.js", "React", "Angular", "TypeScript",
    "JUnit", "Mockito", "TDD",
]

def contains_term(text: str, term: str) -> bool:
    pattern = r"\b" + re.escape(term) + r"\b"
    return bool(re.search(pattern, text, re.IGNORECASE))


with open(DRAFTS_FILE, "r", encoding="utf-8") as f:
    drafts = json.load(f)

resume_terms_present = {t for t in WATCH_TERMS if contains_term(RESUME_TEXT, t)}

print(f"Watch-list terms confirmed present in your resume: "
      f"{sorted(resume_terms_present) or '(none)'}\n")
print("=" * 80)

flagged_count = 0
for draft in drafts:
    body = draft.get("body", "")
    subject = draft.get("subject", "")
    full_text = f"{subject} {body}"

    unverified = [
        t for t in WATCH_TERMS
        if contains_term(full_text, t) and t not in resume_terms_present
    ]

    if unverified:
        flagged_count += 1
        print(f"[FLAGGED] Rank {draft.get('rank')} — {draft.get('company')} "
              f"({draft.get('title')})")
        print(f"  Unverified claims: {', '.join(unverified)}")
        print(f"  --> These technologies are NOT in your resume text but "
              f"appear in this draft. Review/remove before sending.\n")

print("=" * 80)
print(f"{flagged_count} of {len(drafts)} drafts flagged for unverified "
      f"technology claims.")
if flagged_count == 0:
    print("No watch-list mismatches found — still read every draft before "
          "sending; this only catches vocabulary-based fabrication, not all "
          "possible inaccuracies (e.g. fabricated soft claims about the "
          "target company).")