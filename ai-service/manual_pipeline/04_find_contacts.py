"""
find_contacts.py — Recruiter & Hiring Contact Discovery Engine

Discovers recruiter and hiring manager contacts for top-matched companies using:
1. Regex extraction of direct emails inside Job Descriptions.
2. Domain resolution & Pattern Matching (careers@, talent@, hiring@, hr@).
3. Live DNS MX Record Verification (checks if company mail exchange actually exists & receives mail).
4. LinkedIn Recruiter & Engineering Manager Search URL Generator.
5. Hunter.io / Apollo.io Free API integration (optional via .env keys).

Outputs:
    company_contacts.json
    contacts_summary.csv
"""

import json
import os
import re
import smtplib
import urllib.parse
from pathlib import Path
import dns.resolver
import pandas as pd
import requests
import config

# Load repo-root .env if present (keys stay local; .env is gitignored).
try:
    from dotenv import load_dotenv
    load_dotenv(config.BASE_DIR.parent.parent / ".env")
except Exception:
    pass

# ---------------------------------------------------------------------------
# CONFIG
# ---------------------------------------------------------------------------

INPUT_JSON    = str(config.RESOLVED_APPLY_JSON)
FALLBACK_JSON = str(config.TOP_MATCHES_JSON)
OUTPUT_JSON   = str(config.CONTACTS_JSON)
OUTPUT_CSV    = str(config.CONTACTS_CSV)

# Optional API Keys (Free tier accounts from Hunter.io or Apollo.io)
HUNTER_API_KEY = os.environ.get("HUNTER_API_KEY", "")
APOLLO_API_KEY = os.environ.get("APOLLO_API_KEY", "")
# Optional self-hosted Reacher endpoint (http://host:8080). Unset = SMTP fallback.
REACHER_URL = os.environ.get("REACHER_URL", "").rstrip("/")
# DRY_RUN=1 → never calls a paid API; uses fake patterns + marks verify=untested.
# (Paid steps are ALSO individually skipped when their key is missing, so an
# Apollo-only setup like yours runs Apollo live while Hunter stays dormant.)
DRY_RUN = os.environ.get("DRY_RUN", "") == "1"
HAVE_HUNTER = bool(HUNTER_API_KEY)
HAVE_APOLLO = bool(APOLLO_API_KEY)

PATTERN_CACHE_PATH = str(config.PATTERN_CACHE_JSON)
PROSPECTS_PATH     = str(config.PROSPECTS_CSV)
OUTREACH_PATH      = str(config.OUTREACH_CSV)

# Standard hiring inboxes checked against company domains
ROLE_INBOX_PATTERNS = ["careers", "talent", "hiring", "jobs", "recruitment", "hr"]

# Known manual domain overrides for common abbreviations/names
DOMAIN_OVERRIDES = {
    "bluehost": "bluehost.com",
    "zapcom group inc": "zapcom.com",
    "zapcom": "zapcom.com",
    "intraedge": "intraedge.com",
    "synechron": "synechron.com",
    "bizinso": "bizinso.com",
    "people tech group inc": "peopletech.com",
    "osttra": "osttra.com",
    "air india": "airindia.com",
    "quest global": "quest-global.com",
    "state street": "statestreet.com",
    "adobe": "adobe.com",
    "epam systems": "epam.com",
    "luxoft india": "luxoft.com",
    "luxoft": "luxoft.com",
    "citi": "citi.com",
    "pubmatic": "pubmatic.com",
    "united airlines": "united.com",
    "united airlines india": "united.com",
    "kumaran systems": "kumaransystems.com",
    "healthkart": "healthkart.com",
    "exl": "exlservice.com",
    "trantor": "trantorinc.com",
    "siriusai": "siriusai.in",
}

# ---------------------------------------------------------------------------
# HELPERS
# ---------------------------------------------------------------------------

def extract_emails_from_text(text: str) -> list[str]:
    """Extract all email addresses from JD text via regex, filtering out bogus domains."""
    if not isinstance(text, str):
        return []
    
    pattern = r'[a-zA-Z0-9_.+-]+@[a-zA-Z0-9-]+\.[a-zA-Z0-9-.]+'
    matches = re.findall(pattern, text)
    valid_emails = []
    
    exclude_domains = {"example.com", "yourcompany.com", "domain.com", "email.com"}
    exclude_extensions = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg"}
    
    for email in set(matches):
        email_clean = email.strip().lower()
        if any(email_clean.endswith(ext) for ext in exclude_extensions):
            continue
        domain = email_clean.split("@")[-1]
        if domain not in exclude_domains and "." in domain:
            valid_emails.append(email_clean)
            
    return valid_emails

def guess_company_domain(company_name: str) -> str:
    """Guess company primary web domain from name."""
    if not company_name or str(company_name).lower() == "nan":
        return ""
    clean_name = company_name.strip().lower()
    
    # Check overrides
    if clean_name in DOMAIN_OVERRIDES:
        return DOMAIN_OVERRIDES[clean_name]
    for key, dom in DOMAIN_OVERRIDES.items():
        if key in clean_name:
            return dom
            
    # Clean generic suffixes: "Inc", "Pvt Ltd", "LLC", "Technologies", "Solutions"
    cleaned = re.sub(r"\b(pvt|ltd|inc|llc|technologies|services|consulting|group|systems|in)\b", "", clean_name)
    slug = re.sub(r"[^a-z0-9]", "", cleaned)
    if slug:
        return f"{slug}.com"
    return ""

def verify_mx_record(domain: str) -> tuple[bool, str]:
    """Verify via DNS if the domain has active MX records accepting emails."""
    if not domain or "." not in domain:
        return False, "Invalid domain"
    try:
        answers = dns.resolver.resolve(domain, "MX")
        if answers:
            primary_mx = str(answers[0].exchange).rstrip(".")
            return True, primary_mx
    except Exception as e:
        return False, str(e.__class__.__name__)
    return False, "No MX records"

def generate_linkedin_recruiter_search(company: str) -> str:
    """Create a targeted LinkedIn search URL for Tech Recruiters & Engineering Managers."""
    keywords = ('"Technical Recruiter" OR "Talent Acquisition" OR "Hiring Manager" '
                'OR "HR Recruiter" OR "Talent Sourcer" OR "Engineering Manager" '
                'OR "Director of Engineering"')
    query = f"{keywords} {company}"
    encoded = urllib.parse.quote(query)
    return f"https://www.linkedin.com/search/results/people/?keywords={encoded}"

def generate_google_dork_search(company: str) -> str:
    """Create Google search to uncover direct recruiter emails / LinkedIn profiles."""
    dork = (f'site:linkedin.com/in/ ("Technical Recruiter" OR "Talent Acquisition" '
            f'OR "Hiring Manager" OR "HR Recruiter" OR "Talent Sourcer" '
            f'OR "Engineering Manager" OR "Director of Engineering") "{company}"')
    return f"https://www.google.com/search?q={urllib.parse.quote(dork)}"

def fetch_hunter_emails(domain: str) -> list[dict]:
    """Query Hunter.io Free API for domain search if API key is provided."""
    if not HUNTER_API_KEY or not domain:
        return []
    url = f"https://api.hunter.io/v2/domain-search?domain={domain}&api_key={HUNTER_API_KEY}"
    try:
        resp = requests.get(url, timeout=5)
        if resp.status_code == 200:
            data = resp.json().get("data", {})
            emails = []
            for e in data.get("emails", []):
                emails.append({
                    "email": e.get("value"),
                    "name": f"{e.get('first_name', '')} {e.get('last_name', '')}".strip(),
                    "position": e.get("position", "Recruiter/Team"),
                    "confidence": e.get("confidence", 0),
                    "source": "Hunter.io"
                })
            return emails
    except Exception:
        pass
    return []

# ---------------------------------------------------------------------------
# OUTREACH QUEUE PIPELINE (name -> verified email, minimal credit spend)
# Credit cost per step (Hunter free plan = 50 credits/month):
#   learn_pattern()      1 credit per revealed email (Bulk Domain Search =
#                        1 credit per up-to-10 emails on same domain). Cached
#                        per domain, so paid at most ONCE per company ever.
#   hunter_email_finder  1 credit per FOUND email (misses are free).
#   generate_permutations()  0 credits (pure local string building).
#   MX check + SMTP verify  0 credits (direct DNS/SMTP, no API).
#   Hunter Verifier API  0.5 credits per email (NOT used by default; the
#                        local SMTP check above replaces it).
# Role inboxes (careers@...) cost 0 to GENERATE; only verifying them via
# Hunter's API would cost 0.5 each — we verify via free SMTP instead.
# ---------------------------------------------------------------------------

def load_pattern_cache() -> dict:
    if Path(PATTERN_CACHE_PATH).exists():
        try:
            with open(PATTERN_CACHE_PATH, encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            return {}
    return {}

def save_pattern_cache(cache: dict) -> None:
    with open(PATTERN_CACHE_PATH, "w", encoding="utf-8") as f:
        json.dump(cache, f, indent=2)

def learn_pattern(domain: str, cache: dict) -> dict:
    """Return {'pattern': '{first}.{last}', 'sample': n} for a domain.

    Paid at most once per domain (cached in pattern_cache.json). In DRY_RUN
    (or without a key) returns a default pattern and spends nothing.
    """
    if not domain:
        return {"pattern": "{first}.{last}", "sample": 0, "cached": False}
    if domain in cache:
        hit = dict(cache[domain]); hit["cached"] = True
        return hit
    if DRY_RUN or not HAVE_HUNTER:
        return {"pattern": "{first}.{last}", "sample": 0, "cached": False,
                "note": "default, no credits spent"}
    # One Bulk-style call: limit=3 keeps it to <=3 credits worst case, and the
    # observed local-parts reveal the company pattern (e.g. first.last).
    try:
        resp = requests.get(
            "https://api.hunter.io/v2/domain-search",
            params={"domain": domain, "limit": 3, "api_key": HUNTER_API_KEY},
            timeout=10,
        )
        if resp.status_code == 200:
            data = resp.json().get("data", {})
            emails = data.get("emails", []) or []
            pattern = (data.get("pattern") or "").strip()
            if not pattern and emails:
                v = (emails[0].get("value") or "").lower()
                fn = (emails[0].get("first_name") or "").lower()
                ln = (emails[0].get("last_name") or "").lower()
                if v and fn and ln:
                    local = v.split("@")[0]
                    if local == f"{fn}.{ln}": pattern = "{first}.{last}"
                    elif local == f"{fn}{ln}": pattern = "{first}{last}"
                    elif local == f"{fn[0]}.{ln}": pattern = "{f}.{last}"
                    elif local == f"{fn}_{ln}": pattern = "{first}_{last}"
            result = {"pattern": pattern or "{first}.{last}",
                      "sample": len(emails)}
            cache[domain] = result
            save_pattern_cache(cache)
            result["cached"] = False
            return result
    except Exception:
        pass
    return {"pattern": "{first}.{last}", "sample": 0, "cached": False}

def apollo_enrich(first: str, last: str, domain: str,
                  company: str = "", linkedin_url: str = "") -> dict:
    """Apollo People Enrich (POST /api/v1/people/match).

    1 credit per FOUND email, 0 on miss. reveal_phone_number left false so no
    phone credits burn and no webhook is needed. Skipped without a key/DRY_RUN.
    NOTE: Apollo docs state free-plan API access requires a work-email account;
    Gmail-registered keys may get 403 here — the code detects that, warns once,
    and falls back to pattern+SMTP (the extension still works manually).
    """
    if DRY_RUN or not HAVE_APOLLO or not (first and domain):
        return {}
    try:
        resp = requests.post(
            "https://api.apollo.io/api/v1/people/match",
            headers={"Content-Type": "application/json", "Cache-Control": "no-cache",
                     "x-api-key": APOLLO_API_KEY},
            params={"first_name": first, "last_name": last, "domain": domain,
                    "organization_name": company,
                    "reveal_personal_emails": "false", "reveal_phone_number": "false"},
            timeout=15,
        )
        if resp.status_code in (401, 403):
            return {"error": "apollo_forbidden",
                    "note": "key rejected (free Gmail accounts lack API access); "
                            "use the Apollo extension manually instead"}
        if resp.status_code == 200:
            person = (resp.json().get("person") or {})
            email = (person.get("email") or "").strip()
            if email and "email_not_uncovered" not in email:
                return {"email": email,
                        "confidence": 85 if (person.get("email_status") == "verified") else 60,
                        "source": "Apollo People Enrich"}
    except Exception:
        pass
    return {}

def hunter_email_finder(first: str, last: str, domain: str) -> dict:
    """Hunter Email Finder: 1 credit if found, 0 on miss. Skipped in DRY_RUN."""
    if DRY_RUN or not HUNTER_API_KEY or not (first and domain):
        return {}
    try:
        resp = requests.get(
            "https://api.hunter.io/v2/email-finder",
            params={"domain": domain, "first_name": first,
                    "last_name": last, "api_key": HUNTER_API_KEY},
            timeout=10,
        )
        if resp.status_code == 200:
            d = resp.json().get("data", {})
            if d.get("email"):
                return {"email": d["email"], "confidence": d.get("confidence", 0),
                        "source": "Hunter Email Finder"}
    except Exception:
        pass
    return {}

def generate_permutations(first: str, last: str, domain: str,
                           pattern: str) -> list[str]:
    """Build candidate emails, pattern-first. Pure local: 0 credits."""
    if not (first and domain):
        return []
    f = re.sub(r"[^a-z]", "", first.lower())
    l = re.sub(r"[^a-z]", "", (last or "").lower())
    cands: list[str] = []
    def add(local: str):
        addr = f"{local}@{domain}"
        if addr not in cands:
            cands.append(addr)
    order = {
        "{first}.{last}": [f"{f}.{l}", f"{f}{l}", f"{f[0]}.{l}" if f else "",
                           f"{f}_{l}", f"{f}{l[0]}" if l else ""],
        "{first}{last}":  [f"{f}{l}", f"{f}.{l}", f"{f[0]}{l}" if f else ""],
        "{f}.{last}":     [f"{f[0]}.{l}" if f else "", f"{f}.{l}", f"{f}{l}"],
        "{first}_{last}": [f"{f}_{l}", f"{f}.{l}", f"{f}{l}"],
    }.get(pattern, [f"{f}.{l}", f"{f}{l}"])
    for local in order:
        if local.strip("."):
            add(local)
    return [c for c in cands if "@" in c][:6]

SMTP_BLOCKED: bool | None = None  # tri-state: None=untested
_UNREACHABLE_STREAK = 0
_STREAK_LIMIT = 5  # after this many consecutive unreachable servers, stop trying

def smtp_available() -> bool:
    """One-time precheck: can we reach port 25 at all? Cached for the run."""
    global SMTP_BLOCKED
    if SMTP_BLOCKED is not None:
        return not SMTP_BLOCKED
    try:
        mx = str(sorted(dns.resolver.resolve("gmail.com", "MX"),
                        key=lambda r: r.preference)[0].exchange).rstrip(".")
        with smtplib.SMTP(mx, 25, timeout=8) as s:
            s.ehlo_or_helo_if_needed()
        SMTP_BLOCKED = False
    except Exception:
        SMTP_BLOCKED = True
    return not SMTP_BLOCKED

def smtp_verify_email(email: str, mail_from: str = "") -> tuple[str, str]:
    """Free SMTP RCPT-TO check. Returns (status, detail).

    status: valid | catchall | invalid | unknown (port 25 blocked, timeout,
    or provider refuses probes — Gmail/Microsoft often do).
    Costs 0 credits. Does NOT send any mail.
    """
    if not email or "@" not in email:
        return "invalid", "malformed"
    domain = email.split("@")[-1]
    try:
        mx_answers = dns.resolver.resolve(domain, "MX")
        mx_host = str(sorted(mx_answers, key=lambda r: r.preference)[0].exchange).rstrip(".")
    except Exception as e:
        return "unknown", f"no MX ({e.__class__.__name__})"
    # Catch-all probe: random local-part should bounce on strict servers.
    probe = f"zzunlikely{os.getpid()}{abs(hash(email)) % 99999}@{domain}"
    sender = mail_from or config.CANDIDATE_EMAIL
    global _UNREACHABLE_STREAK
    try:
        with smtplib.SMTP(mx_host, 25, timeout=12) as s:
            s.ehlo_or_helo_if_needed()
            s.mail(sender)
            probe_code, _ = s.rcpt(probe)
            if 200 <= probe_code < 300:
                return "catchall", f"server accepts any address ({mx_host})"
            code, _ = s.rcpt(email)
            if 200 <= code < 300:
                _UNREACHABLE_STREAK = 0
                return "valid", f"RCPT accepted ({mx_host})"
            if code in (550, 551, 553, 523):
                return "invalid", f"RCPT rejected {code} ({mx_host})"
            return "unknown", f"RCPT greylisted/unclear {code} ({mx_host})"
    except (OSError, smtplib.SMTPException, TimeoutError) as e:
        _UNREACHABLE_STREAK += 1
        return "unknown", f"SMTP unreachable ({e.__class__.__name__})"

def verify_via_reacher(email: str) -> tuple[str, str]:
    """Verify one email.
    Uses self-hosted Reacher if REACHER_URL is set,
    else the free local SMTP check. 0 API credits either way.
    Fast-fails when this network blocks port 25 (detected once, then skipped).
    """
    if REACHER_URL:
        try:
            resp = requests.post(f"{REACHER_URL}/v0/check_email",
                                 json={"to_email": email}, timeout=60)
            if resp.status_code == 200:
                out = resp.json()
                reachable = str(out.get("is_reachable", "unknown")).lower()
                if reachable in ("safe", "valid"):
                    return "valid", "reacher: reachable"
                if reachable in ("invalid",):
                    return "invalid", "reacher: unreachable"
                return "unknown", f"reacher: {reachable}"
        except Exception as e:
            return "unknown", f"reacher unreachable ({e.__class__.__name__})"
    if not smtp_available():
        return "unknown", "port 25 blocked from this network — SMTP skipped"
    if _UNREACHABLE_STREAK >= _STREAK_LIMIT:
        return "unknown", "target mail servers unreachable from here — SMTP skipped"
    return smtp_verify_email(email)

HUNTER_NO_SIGNUP_VERIFY = "https://hunter.io/email-verifier"
HUNTER_NO_SIGNUP_FINDER = "https://hunter.io/email-finder"
APOLLO_APP_URL = "https://app.apollo.io"

def hunter_verify_link() -> str:
    """No-login Hunter check (confirmed: 'no signup needed' on their site).

    One address at a time, in the browser, captcha-protected. Use it as the
    human spot-check on your top ~10 emails — not a pipeline stage.
    """
    return HUNTER_NO_SIGNUP_VERIFY

def split_name(full: str) -> tuple[str, str]:
    parts = re.sub(r"\s+", " ", (full or "").strip()).split(" ")
    if not parts or not parts[0]:
        return "", ""
    return parts[0], parts[-1] if len(parts) > 1 else ""

def load_prospects() -> list[dict]:
    """prospects.csv columns: company,prospect_name,title,linkedin_url[,known_email].

    This is YOUR manual input (from the dork/LinkedIn URLs). No credits spent.
    known_email is optional: paste emails you revealed via the Apollo extension
    (logged-in account, no API key needed) and the script will verify them free.
    Missing file → empty list (queue falls back to role inboxes only).
    """
    if not Path(PROSPECTS_PATH).exists():
        return []
    try:
        df = pd.read_csv(PROSPECTS_PATH, dtype=str).fillna("")
        rows = []
        for _, r in df.iterrows():
            if r.get("company", "").strip():
                rows.append({"company": r.get("company", "").strip(),
                             "prospect_name": r.get("prospect_name", "").strip(),
                             "title": r.get("title", "").strip(),
                             "linkedin_url": r.get("linkedin_url", "").strip(),
                             "known_email": r.get("known_email", "").strip().lower()
                             if "known_email" in df.columns else ""})
        return rows
    except Exception:
        return []

def build_outreach_queue(jobs: list[dict]) -> list[dict]:
    """Prospects → pattern → candidates → verified emails → outreach_queue.csv.

    Order per prospect (cheapest confidence first):
      1. Hunter Email Finder (1 credit only if found; dormant without key)
      2. Apollo People Enrich (1 credit only if found; dormant without key)
      3. Pattern permutations + free SMTP verify (0 credits)
    Role inboxes are generated free and SMTP-verified free.
    """
    print("\n" + "=" * 70)
    print("📬 Outreach Queue Builder (verified emails only)")
    print(f"   Mode: {'DRY-RUN (0 credits, nothing spent)' if DRY_RUN else 'LIVE (credits WILL be spent)'}")
    print(f"   Sources: Hunter={'ON' if (HAVE_HUNTER and not DRY_RUN) else 'off'} | "
          f"Apollo={'ON' if (HAVE_APOLLO and not DRY_RUN) else 'off'} | pattern+SMTP=always-on (free)")
    if not HAVE_HUNTER and not HAVE_APOLLO and not DRY_RUN:
        print("   MANUAL MODE (no API keys): paste Apollo-extension emails into")
        print("   prospects.csv > known_email; Hunter no-signup page is your spot-check.")
    print("=" * 70)
    cache = load_pattern_cache()
    prospects = load_prospects()
    print(f"   Prospects loaded: {len(prospects)} | Patterns cached: {len(cache)}")
    if not prospects:
        print(f"   Create {PROSPECTS_PATH} with columns:")
        print("   company,prospect_name,title,linkedin_url")
        print("   (one row per recruiter/hiring-manager from your LinkedIn dork URLs)")

    by_company: dict[str, str] = {}
    for j in jobs:
        c = j.get("company", "")
        if c and c not in by_company:
            by_company[c] = guess_company_domain(c)

    queue: list[dict] = []
    saw_apollo_forbidden = False
    for p in prospects:
        company = p["company"]
        domain = by_company.get(company) or guess_company_domain(company)
        first, last = split_name(p["prospect_name"])
        pat = learn_pattern(domain, cache)
        email, confidence, source, status, detail = "", 0, "unresolved", "unverified", ""
        # Step 1: paid finders (each skipped in DRY_RUN / without its key)
        found = hunter_email_finder(first, last, domain)
        apollo_forbidden = False
        if not found.get("email"):
            a = apollo_enrich(first, last, domain, company, p["linkedin_url"])
            if a.get("error") == "apollo_forbidden":
                apollo_forbidden = True
                saw_apollo_forbidden = True
            elif a.get("email"):
                found = a
        candidates = [found["email"]] if found.get("email") else []
        # Step 1b: manually-revealed email (Apollo extension, no key needed) — free to verify
        known = p.get("known_email", "")
        if known and known not in candidates:
            candidates.insert(0, known)
        # Step 2: free permutations
        candidates += [c for c in generate_permutations(first, last, domain, pat["pattern"])
                       if c not in candidates]
        for cand in candidates:
            if DRY_RUN:
                email, status, detail = cand, "untested-dry-run", "dry-run, not verified"
                if cand == found.get("email"):
                    confidence, source = found.get("confidence", 0), found["source"]
                elif cand == known:
                    confidence, source = 80, "apollo-extension-manual"
                else:
                    confidence, source = 30, f"pattern:{pat['pattern']}"
                break
            st, dt = verify_via_reacher(cand)
            if st == "valid":
                email, status, detail = cand, "valid", dt
                if cand == found.get("email"):
                    confidence, source = found.get("confidence", 0), found["source"]
                elif cand == known:
                    confidence, source = 80, "apollo-extension-manual"
                else:
                    confidence, source = 70, f"pattern:{pat['pattern']}+SMTP"
                break
            if st == "catchall" and not email:
                email, status, detail = cand, "catchall-risky", dt
                confidence, source = 40, f"pattern:{pat['pattern']}+catchall"
        if not email:
            # Nothing auto-verified: leave the manual next step on the row.
            email = known or (candidates[0] if candidates else "")
            source = "apollo-extension-manual" if known else f"pattern:{pat['pattern']}"
            status, detail = "needs-manual-check", \
                "paste into hunter.io/email-verifier, or reveal via Apollo extension"
        queue.append({"company": company, "prospect_name": p["prospect_name"],
                      "title": p["title"], "linkedin_url": p["linkedin_url"],
                      "domain": domain, "pattern": pat["pattern"],
                      "email": email, "confidence": confidence,
                      "source": source, "verified_status": status,
                      "verify_detail": detail,
                      "hunter_check": HUNTER_NO_SIGNUP_VERIFY})
    # Role-inbox fallback rows for companies with no prospect coverage
    covered = {q["company"] for q in queue if q["email"]}
    for company, domain in by_company.items():
        if company in covered or not domain:
            continue
        mx_ok, mx_host = verify_mx_record(domain)
        for prefix in ROLE_INBOX_PATTERNS[:3]:
            addr = f"{prefix}@{domain}"
            if DRY_RUN:
                queue.append({"company": company, "prospect_name": "Hiring Team",
                              "title": "", "linkedin_url": "", "domain": domain,
                              "pattern": "role-inbox", "email": addr, "confidence": 20,
                              "source": "role-pattern", "verified_status": "untested-dry-run",
                              "verify_detail": "dry-run, not verified"})
            else:
                st, dt = verify_via_reacher(addr) if mx_ok else ("unknown", "no MX")
                if st == "invalid":
                    continue  # don't queue provably-dead role inboxes
                queue.append({"company": company, "prospect_name": "Hiring Team",
                              "title": "", "linkedin_url": "", "domain": domain,
                              "pattern": "role-inbox", "email": addr, "confidence": 20,
                              "source": "role-pattern", "verified_status": st,
                              "verify_detail": dt})
            break  # one fallback row per uncovered company

    pd.DataFrame(queue).to_csv(OUTREACH_PATH, index=False)
    n_valid = sum(1 for q in queue if q["verified_status"] == "valid")
    n_manual = sum(1 for q in queue if q["verified_status"] == "needs-manual-check")
    print(f"\n✅ Queue: {len(queue)} rows ({n_valid} SMTP-valid, {n_manual} needs-manual-check) → {OUTREACH_PATH}")
    print("   Send ONLY rows with verified_status=valid. catchall-risky = low priority.")
    print(f"   Manual rows: paste email into {HUNTER_NO_SIGNUP_VERIFY} (no signup).")
    if saw_apollo_forbidden:
        print("   ⚠️ Apollo API rejected the key (Gmail free accounts lack API access).")
        print("      Use the Apollo Chrome extension manually for those prospects.")
    return queue

# ---------------------------------------------------------------------------
# MAIN
# ---------------------------------------------------------------------------

def main():
    print("=" * 70)
    print("👥 Contact Discovery Engine (Recruiter & Hiring Team Finder)")
    print("=" * 70)

    # 1. Load job list with descriptions
    jobs = []
    if Path(FALLBACK_JSON).exists():
        with open(FALLBACK_JSON, "r", encoding="utf-8") as f:
            jobs = json.load(f)
        print(f"Loaded {len(jobs)} jobs with full descriptions.")
    else:
        print("Missing top_matches.json. Run match_jobs.py first.")
        return

    # Load resolved apply links if available
    apply_links_map = {}
    if Path(INPUT_JSON).exists():
        with open(INPUT_JSON, "r", encoding="utf-8") as f:
            resolved_list = json.load(f)
            for item in resolved_list:
                apply_links_map[item.get("rank")] = item.get("clean_apply_url", "")

    contacts_list = []
    summary_rows = []

    print("\nScanning contacts, verifying DNS MX records & constructing search URLs...\n")

    for job in jobs[:25]:
        rank    = job.get("rank")
        company = job.get("company", "Company")
        title   = job.get("title", "Role")
        desc    = job.get("description", "")
        score   = job.get("match_score", 0.0)

        # 1. Direct JD emails
        jd_emails = extract_emails_from_text(desc)

        # 2. Domain & MX verification
        domain = guess_company_domain(company)
        mx_valid, mx_host = verify_mx_record(domain) if domain else (False, "No domain")

        # 3. Pattern candidate emails
        pattern_emails = []
        if domain and mx_valid:
            for prefix in ROLE_INBOX_PATTERNS[:3]:  # top 3: careers, talent, hiring
                pattern_emails.append(f"{prefix}@{domain}")

        # 4. Search URLs
        linkedin_search_url = generate_linkedin_recruiter_search(company)
        google_dork_url     = generate_google_dork_search(company)

        # 5. Hunter.io free API check (if configured)
        api_emails = fetch_hunter_emails(domain) if HUNTER_API_KEY else []

        # Primary outreach recommendation
        primary_contact = "Hiring Team"
        primary_email = ""
        email_source = "None found"

        if jd_emails:
            primary_email = jd_emails[0]
            email_source = "Direct JD Text"
        elif api_emails:
            primary_email = api_emails[0]["email"]
            primary_contact = api_emails[0]["name"] or "Talent Acquisition"
            email_source = "Hunter.io"
        elif pattern_emails:
            primary_email = pattern_emails[0]
            email_source = f"Pattern Matched ({domain})"

        record = {
            "rank": rank,
            "match_score": round(score, 1),
            "company": company,
            "title": title,
            "domain": domain,
            "mx_valid": mx_valid,
            "mx_host": mx_host,
            "primary_contact_name": primary_contact,
            "primary_email": primary_email,
            "email_source": email_source,
            "all_extracted_emails": jd_emails,
            "pattern_emails": pattern_emails,
            "hunter_emails": api_emails,
            "linkedin_search_url": linkedin_search_url,
            "google_dork_url": google_dork_url,
            "clean_apply_url": apply_links_map.get(rank, job.get("job_url", "")),
        }
        contacts_list.append(record)

        summary_rows.append({
            "rank": rank,
            "score": round(score, 1),
            "company": company,
            "role": title,
            "domain": domain,
            "mx_verified": "✅ YES" if mx_valid else "❌ NO",
            "primary_email": primary_email or "Search via LinkedIn",
            "source": email_source,
            "linkedin_finder": linkedin_search_url,
            "google_dork_url": google_dork_url,
        })

    # Save outputs
    with open(OUTPUT_JSON, "w", encoding="utf-8") as f:
        json.dump(contacts_list, f, indent=2)

    sum_df = pd.DataFrame(summary_rows)
    sum_df.to_csv(OUTPUT_CSV, index=False)

    print(f"✅ Contact discovery completed for top {len(contacts_list)} opportunities!")
    print(f"   - {OUTPUT_JSON}")
    print(f"   - {OUTPUT_CSV}")

    # Display clean table
    print("\n" + "=" * 115)
    print(f"{'Rank':<5} {'Score':<7} {'Company':<22} {'MX Verified':<13} {'Recommended Email / Contact':<30} {'Source'}")
    print("-" * 115)
    for row in summary_rows[:15]:
        comp = str(row['company'])[:20]
        mail = str(row['primary_email'])[:28]
        src  = str(row['source'])[:20]
        print(f"{row['rank']:<5} {row['score']:<7} {comp:<22} {row['mx_verified']:<13} {mail:<30} {src}")
    print("=" * 115)
    print("\n💡 TIP: For rows with 'Search via LinkedIn', click the generated linkedin_search_url in company_contacts.json")
    print("   to find the exact Technical Recruiter or Engineering Manager name in 1 click!")

    # 6. Verified-email outreach queue (prospects.csv → outreach_queue.csv)
    build_outreach_queue(jobs)

if __name__ == "__main__":
    main()
