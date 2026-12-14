import base64
import hashlib
import json
import os
import re
import smtplib
import time
from collections import Counter
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage
from urllib.parse import quote_plus, urljoin

import requests
from bs4 import BeautifulSoup
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from google import genai
from google.genai import types
from playwright.sync_api import sync_playwright
from pydantic import BaseModel, Field

# --- CONFIGURATION ---
KEYWORDS = ["claims", "operations", "director", "vice president", "avp", "manager"]
MAX_RESULTS_PER_QUERY = 100   # Paginate up to 100 results per keyword per site
MAX_DALLAS_RESULTS = 300      # Pull all open City of Dallas roles (up to 300)
MAX_POSTING_AGE_DAYS = 60     # Exclude postings older than 60 days when posting date is known
MAX_TOTAL_JOBS = 300          # Display up to 300 qualifying jobs total

STATE_FILE = "seen_jobs.json"
ENCRYPTED_DATA_FILE = "jobs_data.enc.json"
HTML_REPORT_FILE = "index.html"  # Serves automatically as the GitHub Pages homepage

PBKDF2_ITERATIONS = 250_000

GEMINI_MODEL = "gemini-4-hydrogen"  # Or "gemini-3.5-flash-lite" for lower-cost high volume
MIN_ALERT_SCORE = 4                 # Only alert on NEW jobs scoring 4 or 5

# Fast pre-filter: skip technology, mechanic, attorney, and medical director roles before calling Gemini (whole-word matched)
EXCLUDED_TITLE_KEYWORDS = [
    "software", "developer", "engineer", "devops", "cloud", "cyber",
    "infosec", "cybersecurity", "architect", "data scientist", "machine learning",
    "database", "dba", "network", "infrastructure", "help desk",
    "desktop support", "systems admin", "scrum", "sre", "full stack",
    "frontend", "backend", "information technology", "it", "qa",
    "mechanic", "attorney", "medical director",
]

LEADERSHIP_KEYWORDS = [
    "chief", "svp", "evp", "vp", "avp", "vice president", "assistant vice president",
    "senior director", "executive director", "managing director", "director",
    "head of", "general manager", "senior manager", "sr. manager", "sr manager",
    "leadership", "executive", "officer", "practice lead", "operations lead",
    "deputy director", "assistant director", "administrator", "superintendent",
]

REMOTE_MARKERS = [
    "remote", "work from home", "work-from-home", "wfh", "virtual",
    "telecommute", "home-based", "home based", "nationwide", "anywhere in the us",
    "us-remote", "us remote", "remote-us", "remote - us", "remote (us)",
]

TEXAS_MARKERS = [
    "texas", "dallas", "richardson", "plano", "irving", "frisco", "fort worth",
    "houston", "austin", "san antonio", "arlington", "el paso", "garland",
    "mckinney", "allen", "carrollton", "lewisville", "las colinas", "westlake",
    "southlake", "coppell", "denton", "sugar land", "the woodlands", "katy",
    "round rock", "addison", "grapevine", "flower mound", "mesquite", "grand prairie",
    "dfw", "metroplex",
]

US_STATE_CODES = {
    "al", "ak", "az", "ar", "ca", "co", "ct", "de", "fl", "ga",
    "hi", "id", "il", "in", "ia", "ks", "ky", "la", "me", "md",
    "ma", "mi", "mn", "ms", "mo", "mt", "ne", "nv", "nh", "nj",
    "nm", "ny", "nc", "nd", "oh", "ok", "or", "pa", "ri", "sc",
    "sd", "tn", "tx", "ut", "vt", "va", "wa", "wv", "wi", "wy", "dc",
}

US_MARKERS = [
    "united states", "u.s.", "usa", "us remote", "remote - us", "remote (us)",
    "remote-us", "us-remote", "nationwide",
] + TEXAS_MARKERS

FOREIGN_MARKERS = [
    "canada", "united kingdom", "uk", "england", "scotland", "wales", "ireland",
    "india", "china", "hong kong", "singapore", "japan", "australia", "new zealand",
    "germany", "france", "spain", "italy", "switzerland", "netherlands", "belgium",
    "poland", "mexico", "brazil", "colombia", "argentina", "chile", "peru",
    "bermuda", "philippines", "malaysia", "thailand", "vietnam", "indonesia",
    "south korea", "taiwan", "uae", "united arab emirates", "dubai", "south africa",
    "israel", "sweden", "norway", "denmark", "finland", "austria", "portugal",
    "czech", "romania", "hungary", "greece", "turkey", "luxembourg", "slovakia",
    "costa rica", "panama", "puerto rico", "emea", "apac", "latam",
    "ontario", "quebec", "british columbia", "alberta", "manitoba", "nova scotia",
    "toronto", "montreal", "vancouver", "calgary", "waterloo", "ottawa", "mississauga",
    "london", "manchester", "birmingham", "edinburgh", "glasgow", "dublin", "belfast",
    "zurich", "geneva", "paris", "madrid", "barcelona", "milan", "frankfurt", "munich",
    "amsterdam", "brussels", "warsaw", "krakow", "wroclaw", "prague", "lisbon",
    "mumbai", "bengaluru", "bangalore", "hyderabad", "pune", "gurgaon", "gurugram",
    "noida", "chennai", "kolkata", "new delhi", "manila", "cebu", "kuala lumpur",
    "sydney", "melbourne", "brisbane", "auckland", "tokyo", "seoul", "shanghai",
    "beijing", "mexico city", "sao paulo", "bogota", "buenos aires", "santiago",
    "hamilton, bermuda",
]

TARGET_CRITERIA = """
- Location Priority: Must be located in TEXAS (especially Dallas/Fort Worth, Richardson, Plano, Irving, Austin, Houston, San Antonio) OR US REMOTE. Score non-Texas on-site roles or foreign-only roles as 1.
- Leadership Priority: Score LEADERSHIP positions HIGH (4-5) — especially VP, SVP, AVP, Head of, Senior Director, Director, Deputy Director, Assistant Director, Managing Director, Executive, Administrator, and Senior Manager roles.
- Compensation: Best-scoring roles (4-5) have a posted salary range ABOVE $170,000, OR if salary is NOT listed, have a leadership/seniority level that typically pays above $170,000.
- Missing salary rule: NEVER exclude or penalize a job simply because salary is not listed. Score unlisted-salary roles based on leadership level and role fit.
- Target focus: Claims Operations, Operations Leadership, Strategy, Execution, Financial Services / Insurance Operations, or Municipal Operations Leadership.
- STRICT EXCLUSION: Score ALL technology, IT, software engineering, data engineering, cybersecurity, technical systems, mechanic, attorney, or medical director roles as 1.
"""

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36"
)

HEADERS = {
    "User-Agent": USER_AGENT,
    "Accept": "application/json, text/html, */*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9",
}

# Tuple format: (Display Name, Base URL, Tenant, Site, Default Location Fallback, Pull All Roles)
WORKDAY_SITES = [
    ("Arch", "https://archgroup.wd1.myworkdayjobs.com", "archgroup", "Careers", "", False),
    ("The Hartford", "https://thehartford.wd5.myworkdayjobs.com", "thehartford", "Careers_External", "", False),
    ("Cigna", "https://cigna.wd5.myworkdayjobs.com", "cigna", "cignacareers", "", False),
    ("Sun Life", "https://sunlife.wd3.myworkdayjobs.com", "sunlife", "Experienced", "", False),
    ("City of Dallas", "https://dallascityhall.wd5.myworkdayjobs.com", "dallascityhall", "CODCareers", "Dallas, TX", True),
]

# Tuple format: (Display Name, Base URL, Site Number)
ORACLE_HCM_SITES = [
    ("Chubb", "https://fa-ewgu-saasfaprod1.fa.ocs.oraclecloud.com", "CX_2001"),
    ("Chase", "https://jpmc.fa.oraclecloud.com", "CX_1001"),
]

ICIMS_SITES = [
    ("Crum & Forster", "https://careers-cfins.icims.com"),
    ("Berkley", "https://careers-berkley.icims.com"),
]

# Corrected Dayforce tenant URL for The Hanover Insurance Group (thg / ALLCAREERS)
HANOVER_DAYFORCE_URL = "https://jobs.dayforcehcm.com/en-US/thg/ALLCAREERS"


# --- ENCRYPTION & PRIVACY HELPERS ---
def hash_job_key(unique_key):
    """Stores only opaque SHA-256 hashes in seen_jobs.json so public repo leaks zero job titles."""
    return hashlib.sha256(unique_key.encode("utf-8")).hexdigest()


def encrypt_payload(payload_dict, password):
    """Encrypts a JSON-serializable dict with PBKDF2-HMAC-SHA256 + AES-256-GCM (Web Crypto compatible)."""
    plaintext = json.dumps(payload_dict, separators=(",", ":")).encode("utf-8")
    salt = os.urandom(16)
    iv = os.urandom(12)
    key = hashlib.pbkdf2_hmac(
        "sha256", password.encode("utf-8"), salt, PBKDF2_ITERATIONS, dklen=32
    )
    ciphertext = AESGCM(key).encrypt(iv, plaintext, None)
    return {
        "v": 1,
        "alg": "AES-256-GCM",
        "kdf": "PBKDF2-SHA256",
        "iter": PBKDF2_ITERATIONS,
        "salt": base64.b64encode(salt).decode("ascii"),
        "iv": base64.b64encode(iv).decode("ascii"),
        "ct": base64.b64encode(ciphertext).decode("ascii"),
    }


def decrypt_payload(envelope, password):
    """Helper for testing/verification: decrypts an envelope produced by encrypt_payload()."""
    salt = base64.b64decode(envelope["salt"])
    iv = base64.b64decode(envelope["iv"])
    ct = base64.b64decode(envelope["ct"])
    iterations = int(envelope["iter"])
    key = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, iterations, dklen=32)
    plaintext = AESGCM(key).decrypt(iv, ct, None)
    return json.loads(plaintext.decode("utf-8"))


# --- HTTP RETRY HELPER (429 / TRANSIENT BACKOFF FOR ALL SITES) ---
def request_with_retry(client, method, url, label="", max_retries=3, **kwargs):
    """Sends an HTTP request with automatic retry + backoff on 429 / 502 / 503 / 504."""
    last_resp = None
    for attempt in range(max_retries):
        resp = client.request(method, url, **kwargs)
        last_resp = resp
        if resp.status_code in (429, 502, 503, 504):
            retry_after = resp.headers.get("Retry-After", "")
            try:
                wait_sec = int(float(retry_after))
            except (ValueError, TypeError):
                wait_sec = 5 * (2 ** attempt)
            wait_sec = max(2, min(wait_sec, 30))
            if attempt < max_retries - 1:
                print(
                    f"[INFO] {label or url} returned {resp.status_code}. "
                    f"Waiting {wait_sec}s before retry ({attempt + 1}/{max_retries - 1})..."
                )
                time.sleep(wait_sec)
                continue
        return resp
    return last_resp


# --- HELPERS ---
def is_excluded_tech_role(title):
    """Whole-word match so 'it' does not accidentally exclude 'Audit', 'Transit', 'Permit', or 'Unit'."""
    t = (title or "").lower()
    return any(re.search(rf"\b{re.escape(kw)}\b", t) for kw in EXCLUDED_TITLE_KEYWORDS)


def is_leadership_role(title):
    t = (title or "").lower()
    return any(re.search(rf"\b{re.escape(kw.strip())}\b", t) for kw in LEADERSHIP_KEYWORDS)


def is_foreign_only_location(location):
    if not location:
        return False
    loc = location.strip().lower()
    if loc in {"n/a", "see posting", "remote", "virtual", "work from home", "wfh", "multiple locations", ""}:
        return False
    if any(re.search(rf"\b{re.escape(m)}\b", loc) for m in US_MARKERS):
        return False
    state_tokens = re.findall(r"(?:,\s*|\(|\b)([a-z]{2})(?:\b|\))", loc)
    for st in state_tokens:
        if st in US_STATE_CODES:
            if st == "ca" and "canada" in loc:
                continue
            return False
    if re.search(r"\bus\b", loc):
        return False
    if any(re.search(rf"\b{re.escape(m)}\b", loc) for m in FOREIGN_MARKERS):
        return True
    return False


def is_texas_location(text):
    t = (text or "").lower()
    if any(re.search(rf"\b{re.escape(m)}\b", t) for m in TEXAS_MARKERS):
        return True
    if re.search(r"(?:,\s*|\(|\b|-)\btx\b(?:\b|\)|-)", t):
        return True
    return False


def is_remote_location(text):
    t = (text or "").lower()
    return any(marker in t for marker in REMOTE_MARKERS)


def is_texas_or_remote(title, location):
    """Returns True ONLY if the job is in Texas OR US Remote (never foreign-only)."""
    if is_foreign_only_location(location):
        return False
    combined = f"{title} {location}"
    return is_texas_location(combined) or is_remote_location(combined)


def is_within_max_age(posted_str, max_days=MAX_POSTING_AGE_DAYS, now_dt=None):
    """
    Returns True if posting date is unknown/unparseable OR within `max_days` (default 60 days).
    Returns False ONLY when a known posting date is clearly older than `max_days`.
    """
    if not posted_str:
        return True
    raw = str(posted_str).strip()
    if not raw or raw in {"—", "-", "N/A", "n/a"}:
        return True

    now = now_dt or datetime.now(timezone.utc)
    low = raw.lower()

    if "today" in low or "yesterday" in low or "just posted" in low:
        return True

    m_days = re.search(r"(\d+)\s*(\+)?\s*day", low)
    if m_days:
        days = int(m_days.group(1))
        has_plus = bool(m_days.group(2))
        if has_plus:
            return days < max_days
        return days <= max_days

    m_weeks = re.search(r"(\d+)\s*\+?\s*week", low)
    if m_weeks:
        return (int(m_weeks.group(1)) * 7) <= max_days

    m_months = re.search(r"(\d+)\s*(\+)?\s*month", low)
    if m_months:
        months = int(m_months.group(1))
        has_plus = bool(m_months.group(2))
        if has_plus:
            return (months * 30) < max_days
        return (months * 30) <= max_days

    if re.search(r"\d+\s*\+?\s*year", low):
        return False

    cleaned = re.sub(r"^(posted\s*(on)?\s*:?\s*)", "", raw, flags=re.I).strip()

    iso_match = re.search(r"(\d{4}-\d{2}-\d{2})", cleaned)
    if iso_match:
        try:
            dt = datetime.strptime(iso_match.group(1), "%Y-%m-%d").replace(tzinfo=timezone.utc)
            return (now - dt) <= timedelta(days=max_days)
        except ValueError:
            pass

    for fmt in ("%m/%d/%Y", "%m-%d-%Y", "%b %d, %Y", "%B %d, %Y", "%d %b %Y", "%d %B %Y", "%d-%b-%Y"):
        try:
            dt = datetime.strptime(cleaned, fmt).replace(tzinfo=timezone.utc)
            return (now - dt) <= timedelta(days=max_days)
        except ValueError:
            continue

    return True


# --- FETCHERS ---
def fetch_workday(company, base_url, tenant, site, default_location="", pull_all=False):
    url = f"{base_url}/wday/cxs/{tenant}/{site}/jobs"
    portal_url = f"{base_url}/en-US/{site}"
    jobs = []
    search_terms = [""] if pull_all else (KEYWORDS if KEYWORDS else [""])
    max_results = MAX_DALLAS_RESULTS if pull_all else MAX_RESULTS_PER_QUERY
    page_size = 20

    session = requests.Session()
    session.headers.update({
        "User-Agent": USER_AGENT,
        "Accept": "application/json",
        "Accept-Language": "en-US,en;q=0.9",
        "Content-Type": "application/json",
        "Origin": base_url,
        "Referer": portal_url,
    })
    try:
        request_with_retry(session, "GET", portal_url, label=f"{company} warmup", timeout=15)
        time.sleep(1)
    except Exception:
        pass

    for term in search_terms:
        offset = 0
        while offset < max_results:
            payload = {"appliedFacets": {}, "limit": page_size, "offset": offset, "searchText": term}
            try:
                r = request_with_retry(
                    session, "POST", url,
                    label=f"{company} ({term or 'ALL'})",
                    json=payload, timeout=20,
                )
                r.raise_for_status()
                data = r.json()
                postings = data.get("jobPostings", [])
                if not postings:
                    break
                for item in postings:
                    req_id = (item.get("bulletFields") or [item.get("externalPath", "")])[0]
                    ext_path = item.get("externalPath", "")
                    loc_text = item.get("locationsText", "") or default_location or "N/A"
                    if default_location and default_location.lower() not in loc_text.lower():
                        loc_text = f"{loc_text} ({default_location})"
                    remote_type = item.get("remoteType", "")
                    if remote_type and remote_type.lower() not in loc_text.lower():
                        loc_text = f"{loc_text} ({remote_type})"
                    jobs.append({
                        "unique_key": f"{company}:{req_id}",
                        "company": company,
                        "title": item.get("title", "").strip(),
                        "location": loc_text,
                        "posted": item.get("postedOn", ""),
                        "url": f"{base_url}/en-US/{site}{ext_path}",
                    })
                total = data.get("total", 0)
                offset += page_size
                if len(postings) < page_size or (total and offset >= total):
                    break
                time.sleep(3.0 if pull_all else 0.8)
            except Exception as e:
                print(f"[WARN] {company} ({term or 'ALL'}, offset={offset}): {e}")
                break
    return jobs


def fetch_city_of_dallas_playwright(page):
    """Playwright fallback for City of Dallas using realistic browser context + broad selectors."""
    base = "https://dallascityhall.wd5.myworkdayjobs.com"
    url = f"{base}/CODCareers"
    jobs = []
    seen_ids = set()
    try:
        page.goto(url, wait_until="domcontentloaded", timeout=40000)
        page.wait_for_selector("a[data-automation-id='jobTitle'], a[href*='/job/']", timeout=25000)
        for _ in range(15):
            page.wait_for_timeout(2000)
            links = page.locator("a[data-automation-id='jobTitle']").all()
            if not links:
                links = page.locator("a[href*='/job/']").all()
            if not links:
                break
            for link in links:
                href = link.get_attribute("href") or ""
                title = link.inner_text().strip()
                if not title or not href or "/job/" not in href:
                    continue
                full_url = urljoin(base, href).split("?")[0]
                job_id = full_url.rstrip("/").split("_")[-1] or full_url.rstrip("/").split("/")[-1]
                if job_id in seen_ids:
                    continue
                seen_ids.add(job_id)
                posted = ""
                try:
                    card_text = link.locator("xpath=ancestor::li[1]").inner_text()
                    m_post = re.search(
                        r"(Posted\s+(?:Today|Yesterday|\d+\+?\s+(?:Day|Week|Month|Year)s?\s+Ago))",
                        card_text,
                        re.I,
                    )
                    if m_post:
                        posted = m_post.group(1).strip()
                except Exception:
                    pass
                jobs.append({
                    "unique_key": f"City of Dallas:{job_id}",
                    "company": "City of Dallas",
                    "title": title,
                    "location": "Dallas, TX",
                    "posted": posted,
                    "url": full_url,
                })
            next_btn = page.locator("button[aria-label='next'], button[data-uxi-element-id='next']")
            if next_btn.count() == 0 or next_btn.first.is_disabled():
                break
            next_btn.first.click()
    except Exception as e:
        print(f"[WARN] City of Dallas (Playwright fallback): {e}")
    return jobs


def fetch_oracle_hcm(company, base_url, site_number):
    """Reusable fetcher for Oracle Cloud HCM (Chubb & Chase/JPMC) with 429 retry/backoff."""
    url = f"{base_url}/hcmRestApi/resources/latest/recruitingCEJobRequisitions"
    jobs = []
    queries = []
    for kw in (KEYWORDS if KEYWORDS else [""]):
        queries.append(f"{kw} Texas".strip())
        queries.append(f"{kw} Remote".strip())
    page_size = 25

    session = requests.Session()
    session.headers.update(HEADERS)

    for term in queries:
        offset = 0
        while offset < MAX_RESULTS_PER_QUERY:
            params = {
                "onlyData": "true",
                "expand": "requisitionList.secondaryLocations",
                "finder": f"findReqs;siteNumber={site_number},limit={page_size},offset={offset},keyword={term}",
            }
            try:
                r = request_with_retry(
                    session, "GET", url,
                    label=f"{company} ({term})",
                    params=params, timeout=20,
                )
                r.raise_for_status()
                items = r.json().get("items", [])
                reqs = items[0].get("requisitionList", []) if items else []
                if not reqs:
                    break
                for req in reqs:
                    req_id = str(req.get("Id", ""))
                    primary_loc = req.get("PrimaryLocation", "N/A")
                    sec_locs = [
                        loc.get("Name", "")
                        for loc in (req.get("secondaryLocations") or [])
                        if loc.get("Name")
                    ]
                    workplace = req.get("WorkplaceType", "") or req.get("WorkLocation", "")
                    parts = [primary_loc] + sec_locs
                    if workplace and workplace.lower() not in " ".join(parts).lower():
                        parts.append(workplace)
                    full_loc = "; ".join(p for p in parts if p)
                    jobs.append({
                        "unique_key": f"{company}:{req_id}",
                        "company": company,
                        "title": req.get("Title", "").strip(),
                        "location": full_loc,
                        "posted": req.get("PostedDate", ""),
                        "url": f"{base_url}/hcmUI/CandidateExperience/en/sites/{site_number}/job/{req_id}",
                    })
                offset += page_size
                if len(reqs) < page_size:
                    break
                time.sleep(0.6)
            except Exception as e:
                print(f"[WARN] {company} ({term}, offset={offset}): {e}")
                break
    return jobs


def fetch_icims(company, base_url):
    """Fast HTTP fetcher for iCIMS; returns [] if WAF/405 blocks it so Playwright fallback takes over."""
    jobs = []
    search_terms = KEYWORDS if KEYWORDS else [""]
    session = requests.Session()
    session.headers.update(HEADERS)

    for term in search_terms:
        for geo in ("Texas", "Remote"):
            query_term = f"{term} {geo}".strip()
            for page_num in range(2):
                url = f"{base_url}/jobs/search?pr={page_num}&ss=1&searchKeyword={quote_plus(query_term)}&in_iframe=1"
                try:
                    r = request_with_retry(
                        session, "GET", url,
                        label=f"{company} ({query_term})",
                        timeout=20,
                    )
                    if r.status_code in (403, 405):
                        print(f"[INFO] {company} HTTP blocked ({r.status_code}); will use Playwright fallback.")
                        return []
                    r.raise_for_status()
                    soup = BeautifulSoup(r.text, "html.parser")
                    links = soup.select("a.iCIMS_Anchor, a[href*='/jobs/']")
                    found = 0
                    for link in links:
                        href = link.get("href", "")
                        title = link.get_text(" ", strip=True)
                        if "/jobs/" not in href or "/jobs/search" in href or not title:
                            continue
                        m_id = re.search(r"/jobs/(\d+)", href)
                        if not m_id:
                            continue
                        found += 1
                        job_id = m_id.group(1)
                        row_el = link.find_parent("div", class_=re.compile("row|iCIMS_JobsTable")) or link.parent
                        row_text = row_el.get_text(" ", strip=True) if row_el else ""
                        if is_texas_location(row_text) and is_remote_location(row_text):
                            loc = "Texas / Remote"
                        elif is_texas_location(row_text):
                            loc = "Texas (See posting)"
                        elif is_remote_location(row_text):
                            loc = "Remote (See posting)"
                        else:
                            loc = "See posting"
                        jobs.append({
                            "unique_key": f"{company}:{job_id}",
                            "company": company,
                            "title": title,
                            "location": loc,
                            "posted": "",
                            "url": urljoin(base_url, href).split("?")[0],
                        })
                    if found == 0:
                        break
                    time.sleep(0.6)
                except Exception as e:
                    print(f"[WARN] {company} ({query_term}, p={page_num}): {e}")
                    break
    return jobs


def fetch_icims_playwright(page, company, base_url):
    """Playwright fallback for iCIMS portals (Crum & Forster, Berkley) that block plain HTTP with 405/WAF."""
    jobs = []
    seen_ids = set()
    queries = ["Texas", "Remote"] + [f"{kw} Texas" for kw in KEYWORDS[:3]]

    for q in queries:
        url = f"{base_url}/jobs/search?ss=1&searchKeyword={quote_plus(q)}"
        try:
            page.goto(url, wait_until="domcontentloaded", timeout=35000)
            page.wait_for_timeout(3000)

            # iCIMS often renders job listings inside an iframe named icims_content_iframe
            target_frame = page
            for frame in page.frames:
                if "icims" in (frame.name or "").lower() or "in_iframe=1" in (frame.url or ""):
                    target_frame = frame
                    break

            links = target_frame.locator("a.iCIMS_Anchor, a[href*='/jobs/']").all()
            for link in links:
                href = link.get_attribute("href") or ""
                title = link.inner_text().strip()
                if not title or "/jobs/" not in href or "/jobs/search" in href:
                    continue
                m_id = re.search(r"/jobs/(\d+)", href)
                if not m_id:
                    continue
                job_id = m_id.group(1)
                if job_id in seen_ids:
                    continue
                seen_ids.add(job_id)

                row_text = ""
                try:
                    row_text = link.locator("xpath=ancestor::div[contains(@class,'row')][1]").inner_text()
                except Exception:
                    try:
                        row_text = link.locator("xpath=..").inner_text()
                    except Exception:
                        pass

                if is_texas_location(row_text) and is_remote_location(row_text):
                    loc = "Texas / Remote"
                elif is_texas_location(row_text) or "texas" in q.lower():
                    loc = "Texas (See posting)"
                elif is_remote_location(row_text) or "remote" in q.lower():
                    loc = "Remote (See posting)"
                else:
                    loc = "See posting"

                jobs.append({
                    "unique_key": f"{company}:{job_id}",
                    "company": company,
                    "title": title,
                    "location": loc,
                    "posted": "",
                    "url": urljoin(base_url, href).split("?")[0],
                })
        except Exception as e:
            print(f"[WARN] {company} Playwright ({q}): {e}")
    return jobs


def fetch_metlife(page):
    """MetLife (metlifecareers.com) — uses US filter (12310=[116627]) via HTTP with Playwright fallback."""
    base = "https://www.metlifecareers.com"
    jobs = []
    seen_ids = set()
    skip_labels = {"apply", "apply now", "view details", "save", "share"}
    session = requests.Session()
    session.headers.update(HEADERS)

    # 1. Try paginated US job search via HTTP (12310=[116627] is MetLife's United States filter)
    for offset in (0, 25, 50, 75):
        url = (
            f"{base}/en_US/ml/SearchJobs/"
            f"?12310=%5B116627%5D&12310_format=9873&listFilterMode=1"
            f"&jobRecordsPerPage=25&jobOffset={offset}"
        )
        try:
            r = request_with_retry(session, "GET", url, label=f"MetLife (offset={offset})", timeout=20)
            if r.status_code != 200:
                break
            soup = BeautifulSoup(r.text, "html.parser")
            links = soup.select("a[href*='/JobDetail/']")
            if not links:
                break
            for link in links:
                href = urljoin(base, link.get("href", ""))
                title = link.get_text(" ", strip=True)
                if not title or title.lower() in skip_labels:
                    continue
                match = re.search(r"/(\d+)(?:\?|$)", href)
                job_id = match.group(1) if match else href
                if job_id in seen_ids:
                    continue
                seen_ids.add(job_id)
                card = link.find_parent("article") or link.parent
                card_text = card.get_text(" ", strip=True) if card else ""
                m_date = re.search(r"(\d{2}-[A-Za-z]{3}-\d{4})", card_text)
                posted = m_date.group(1) if m_date else ""
                if is_texas_location(card_text) and is_remote_location(card_text):
                    loc = "Texas / Remote"
                elif is_texas_location(card_text):
                    loc = "Texas (See posting)"
                elif is_remote_location(card_text):
                    loc = "Remote (See posting)"
                else:
                    loc = card_text[:80] if card_text else "United States (Other)"
                jobs.append({
                    "unique_key": f"MetLife:{job_id}",
                    "company": "MetLife",
                    "title": title,
                    "location": loc,
                    "posted": posted,
                    "url": href.split("?")[0],
                })
            time.sleep(0.8)
        except Exception as e:
            print(f"[WARN] MetLife HTTP (offset={offset}): {e}")
            break

    if jobs:
        return jobs

    # 2. Playwright fallback if HTTP returned 0
    try:
        url = (
            f"{base}/en_US/ml/SearchJobs/"
            f"?12310=%5B116627%5D&12310_format=9873&listFilterMode=1&jobRecordsPerPage=25"
        )
        page.goto(url, wait_until="domcontentloaded", timeout=35000)
        page.wait_for_selector("a[href*='/JobDetail/']", timeout=15000)
        for link in page.locator("a[href*='/JobDetail/']").all():
            href = urljoin(base, link.get_attribute("href") or "")
            title = link.inner_text().strip()
            if not title or title.lower() in skip_labels:
                continue
            match = re.search(r"/(\d+)(?:\?|$)", href)
            job_id = match.group(1) if match else href
            if job_id in seen_ids:
                continue
            seen_ids.add(job_id)
            card_text = ""
            try:
                card_text = link.locator("xpath=ancestor::article[1]").inner_text()
            except Exception:
                pass
            loc = "Texas / Remote" if (is_texas_location(card_text) and is_remote_location(card_text)) else (
                "Texas (See posting)" if is_texas_location(card_text) else (
                    "Remote (See posting)" if is_remote_location(card_text) else "United States (Other)"
                )
            )
            jobs.append({
                "unique_key": f"MetLife:{job_id}",
                "company": "MetLife",
                "title": title,
                "location": loc,
                "posted": "",
                "url": href.split("?")[0],
            })
    except Exception as e:
        print(f"[WARN] MetLife Playwright fallback: {e}")

    return jobs


def fetch_massmutual():
    base = "https://careers.massmutual.com"
    jobs = []
    search_terms = KEYWORDS if KEYWORDS else [""]
    session = requests.Session()
    session.headers.update(HEADERS)

    for term in search_terms:
        for geo in ("Texas", "Remote"):
            query_term = f"{term} {geo}".strip()
            for page_num in range(1, 3):
                url = f"{base}/search-jobs/{quote_plus(query_term)}?p={page_num}"
                try:
                    r = request_with_retry(
                        session, "GET", url,
                        label=f"MassMutual ({query_term})",
                        timeout=20,
                    )
                    r.raise_for_status()
                    soup = BeautifulSoup(r.text, "html.parser")
                    links = soup.select("#search-results-list a[data-job-id], a[href*='/job/']")
                    found = 0
                    for link in links:
                        href = urljoin(base, link.get("href", ""))
                        title = link.get_text(" ", strip=True)
                        if not title or "/job/" not in href:
                            continue
                        found += 1
                        job_id = link.get("data-job-id") or href.rstrip("/").split("/")[-1]
                        loc_el = link.find(class_=re.compile("location", re.I))
                        card_text = link.parent.get_text(" ", strip=True) if link.parent else ""
                        if loc_el:
                            loc = loc_el.get_text(" ", strip=True)
                        elif is_texas_location(card_text):
                            loc = "Texas (See posting)"
                        elif is_remote_location(card_text):
                            loc = "Remote"
                        else:
                            loc = "See posting"
                        jobs.append({
                            "unique_key": f"MassMutual:{job_id}",
                            "company": "MassMutual",
                            "title": title,
                            "location": loc,
                            "posted": "",
                            "url": href.split("?")[0],
                        })
                    if found == 0:
                        break
                    time.sleep(0.6)
                except Exception as e:
                    print(f"[WARN] MassMutual ({query_term}, p={page_num}): {e}")
                    break
    return jobs


def fetch_state_farm(page):
    """State Farm (jobs.statefarm.com — Jibe API with 429 retry + Playwright fallback)."""
    jobs = []
    search_terms = KEYWORDS if KEYWORDS else [""]
    api_worked = False
    session = requests.Session()
    session.headers.update(HEADERS)

    for term in search_terms:
        for loc_filter in ("Texas", "Remote"):
            for page_num in range(1, 4):
                url = "https://jobs.statefarm.com/api/jobs"
                params = {"keywords": term, "location": loc_filter, "page": page_num, "limit": 25}
                try:
                    r = request_with_retry(
                        session, "GET", url,
                        label=f"State Farm ({term}, {loc_filter})",
                        params=params, timeout=20,
                    )
                    if r.status_code != 200:
                        break
                    data = r.json()
                    items = data.get("jobs", [])
                    api_worked = True
                    if not items:
                        break
                    for item in items:
                        d = item.get("data", item)
                        req_id = str(d.get("slug") or d.get("req_id") or d.get("id", ""))
                        title = (d.get("title") or "").strip()
                        if not title or not req_id:
                            continue
                        loc = d.get("location_name") or d.get("full_location") or d.get("city") or loc_filter
                        if d.get("state") and str(d["state"]).lower() not in str(loc).lower():
                            loc = f"{loc}, {d['state']}"
                        posted = (d.get("posted_date") or d.get("create_date") or "")[:10]
                        job_url = f"https://jobs.statefarm.com/main/jobs/{req_id}?lang=en-us"
                        jobs.append({
                            "unique_key": f"State Farm:{req_id}",
                            "company": "State Farm",
                            "title": title,
                            "location": str(loc),
                            "posted": posted,
                            "url": job_url,
                        })
                    if len(items) < 25:
                        break
                    time.sleep(0.6)
                except Exception:
                    break

    if api_worked and jobs:
        return jobs

    for term in search_terms:
        url = f"https://jobs.statefarm.com/main/jobs?keywords={quote_plus(term)}&location=Texas"
        try:
            page.goto(url, wait_until="domcontentloaded", timeout=30000)
            page.wait_for_selector("a[href*='/main/jobs/']", timeout=12000)
            for link in page.locator("a[href*='/main/jobs/']").all():
                href = link.get_attribute("href") or ""
                title = link.inner_text().strip()
                if not title or "/main/jobs/" not in href:
                    continue
                full_url = urljoin("https://jobs.statefarm.com", href).split("?")[0]
                job_id = full_url.rstrip("/").split("/")[-1]
                card_text = link.locator("xpath=..").inner_text()
                loc = "Texas / Remote" if is_remote_location(card_text) else "Texas (See posting)"
                jobs.append({
                    "unique_key": f"State Farm:{job_id}",
                    "company": "State Farm",
                    "title": title,
                    "location": loc,
                    "posted": "",
                    "url": full_url,
                })
            page.wait_for_timeout(800)
        except Exception as e:
            print(f"[WARN] State Farm ({term}): {e}")
    return jobs


def fetch_axa_xl(page):
    jobs = []
    search_terms = KEYWORDS if KEYWORDS else [""]

    for term in search_terms:
        for page_num in range(1, 3):
            url = (
                f"https://careers.axa.com/careers-home/jobs"
                f"?keywords={quote_plus(term)}&brands=AXA%20XL&country=United%20States&page={page_num}"
            )
            try:
                page.goto(url, wait_until="domcontentloaded", timeout=30000)
                page.wait_for_selector("a[href*='/jobs/']", timeout=10000)
                links = page.locator("a[href*='/jobs/']").all()
                if not links:
                    break
                for link in links:
                    href = link.get_attribute("href") or ""
                    title = link.inner_text().strip()
                    if not title or "/jobs/" not in href:
                        continue
                    full_url = urljoin("https://careers.axa.com", href).split("?")[0]
                    job_id = full_url.rstrip("/").split("/")[-1]
                    card_text = link.locator("xpath=..").inner_text()
                    if is_texas_location(card_text) and is_remote_location(card_text):
                        loc = "Texas / Remote"
                    elif is_texas_location(card_text):
                        loc = "Texas, United States"
                    elif is_remote_location(card_text):
                        loc = "United States - Remote"
                    else:
                        loc = "United States (Other)"
                    jobs.append({
                        "unique_key": f"AXA XL:{job_id}",
                        "company": "AXA XL",
                        "title": title,
                        "location": loc,
                        "posted": "",
                        "url": full_url,
                    })
                page.wait_for_timeout(800)
            except Exception as e:
                if page_num == 1:
                    print(f"[WARN] AXA XL ({term}): {e}")
                break
    return jobs


def fetch_hanover(page):
    """The Hanover Insurance Group (corrected Dayforce URL: /en-US/thg/ALLCAREERS)."""
    jobs = []
    seen_ids = set()
    try:
        page.goto(HANOVER_DAYFORCE_URL, wait_until="domcontentloaded", timeout=35000)
        page.wait_for_selector("a[href*='/jobs/']", timeout=15000)
        page.wait_for_timeout(2000)
        for link in page.locator("a[href*='/jobs/']").all():
            href = link.get_attribute("href") or ""
            title = link.inner_text().strip()
            if not title or "/jobs/" not in href:
                continue
            full_url = urljoin(HANOVER_DAYFORCE_URL, href).split("?")[0]
            job_id = full_url.rstrip("/").split("/")[-1]
            if job_id in seen_ids:
                continue
            seen_ids.add(job_id)
            card_text = ""
            try:
                card_text = link.locator("xpath=ancestor::li[1]").inner_text()
            except Exception:
                try:
                    card_text = link.locator("xpath=..").inner_text()
                except Exception:
                    pass
            if is_texas_location(card_text) and is_remote_location(card_text):
                loc = "Texas / Remote"
            elif is_texas_location(card_text):
                loc = "Texas (See posting)"
            elif is_remote_location(card_text):
                loc = "Remote (See posting)"
            else:
                loc = "Other US Location"
            jobs.append({
                "unique_key": f"The Hanover:{job_id}",
                "company": "The Hanover",
                "title": title,
                "location": loc,
                "posted": "",
                "url": full_url,
            })
    except Exception as e:
        print(f"[WARN] The Hanover: {e}")
    return jobs


# --- AI SCORING ---
class JobScore(BaseModel):
    score: int = Field(ge=1, le=5, description="Match score from 1 (poor/excluded) to 5 (strong Texas/Remote leadership fit)")
    reason: str = Field(description="One-sentence explanation of the score")


def score_new_jobs(new_jobs):
    api_key = os.getenv("GEMINI_API_KEY")
    if not api_key or not new_jobs:
        for job in new_jobs:
            if is_leadership_role(job["title"]):
                job["ai_score"] = 4
                job["ai_reason"] = "Texas/Remote leadership role (heuristic score; add GEMINI_API_KEY for AI analysis)"
            else:
                job["ai_score"] = 2
                job["ai_reason"] = "Texas/Remote role (heuristic score)"
        return new_jobs

    client = genai.Client(api_key=api_key)

    for job in new_jobs:
        leadership_flag = "YES" if is_leadership_role(job["title"]) else "NO"
        prompt = (
            f"Score this job posting from 1 to 5 against the candidate criteria.\n\n"
            f"Criteria:\n{TARGET_CRITERIA}\n\n"
            f"Job:\nCompany: {job['company']}\nTitle: {job['title']}\n"
            f"Location: {job['location']}\nDetected Leadership Title: {leadership_flag}"
        )
        try:
            response = client.models.generate_content(
                model=GEMINI_MODEL,
                contents=prompt,
                config=types.GenerateContentConfig(
                    response_mime_type="application/json",
                    response_schema=JobScore,
                    temperature=0.1,
                ),
            )
            result = JobScore.model_validate_json(response.text)
            job["ai_score"] = result.score
            job["ai_reason"] = result.reason
        except Exception as e:
            print(f"[WARN] Gemini scoring failed for {job['title']}: {e}")
            job["ai_score"] = 4 if is_leadership_role(job["title"]) else 2
            job["ai_reason"] = "Scoring error (used leadership fallback)"

    return new_jobs


# --- ENCRYPTED_HTML_SECTION ---
def write_encrypted_html_report(rows, updated_at_iso, updated_at_display, password):
    export_rows = []
    for r in rows:
        export_rows.append({
            "status": r["status"],
            "ai_score": r["ai_score"] if isinstance(r.get("ai_score"), int) else 0,
            "leadership": is_leadership_role(r["title"]),
            "company": r["company"],
            "title": r["title"],
            "location": r["location"],
            "ai_reason": r.get("ai_reason", ""),
            "posted": r.get("posted", "") or "—",
            "first_seen": r["first_seen"],
            "url": r["url"],
        })

    payload = {
        "updated_at_iso": updated_at_iso,
        "updated_at_display": updated_at_display,
        "total_jobs": len(export_rows),
        "jobs": export_rows,
    }

    envelope = encrypt_payload(payload, password)

    with open(ENCRYPTED_DATA_FILE, "w", encoding="utf-8") as f:
        json.dump(envelope, f, indent=2)

    embedded_envelope = json.dumps(envelope).replace("</", "<\\/")

    doc = f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <title>Texas &amp; Remote Job Tracker</title>
  <script src="https://cdn.sheetjs.com/xlsx-0.20.3/package/dist/xlsx.full.min.js"></script>
  <style>
    :root {{
      --bg: #f8fafc;
      --card: #ffffff;
      --text: #0f172a;
      --muted: #475569;
      --border: #e2e8f0;
      --header: #1e293b;
      --accent: #2563eb;
      --green: #16a34a;
      --purple: #7c3aed;
      --danger: #dc2626;
    }}
    * {{ box-sizing: border-box; }}
    body {{
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
      margin: 0; padding: 20px; background: var(--bg); color: var(--text);
    }}
    .hidden {{ display: none !important; }}
    .lock-wrap {{
      min-height: 85vh; display: flex; align-items: center; justify-content: center;
    }}
    .lock-card {{
      width: 100%; max-width: 400px; background: var(--card); padding: 28px;
      border-radius: 12px; box-shadow: 0 8px 24px rgba(15, 23, 42, 0.1);
      border: 1px solid var(--border);
    }}
    .lock-card h1 {{ margin: 0 0 8px 0; font-size: 22px; }}
    .lock-card p {{ margin: 0 0 18px 0; font-size: 14px; color: var(--muted); line-height: 1.5; }}
    .lock-card label {{ display: block; font-size: 13px; font-weight: 600; margin-bottom: 6px; }}
    .lock-card input[type="password"] {{
      width: 100%; padding: 10px 12px; border: 1px solid #cbd5e1; border-radius: 6px;
      font-size: 15px; margin-bottom: 14px;
    }}
    .lock-card button {{
      width: 100%; padding: 11px; border: none; border-radius: 6px;
      background: var(--header); color: #fff; font-size: 15px; font-weight: 600; cursor: pointer;
    }}
    .lock-card button:hover {{ background: #334155; }}
    .lock-card button:disabled {{ opacity: 0.65; cursor: wait; }}
    .lock-error {{
      color: var(--danger); font-size: 13px; margin-top: 10px; min-height: 18px;
    }}
    .container {{ max-width: 1440px; margin: 0 auto; }}
    .top-bar {{
      display: flex; flex-wrap: wrap; justify-content: space-between;
      align-items: flex-start; gap: 16px; margin-bottom: 16px;
    }}
    h1 {{ margin: 0 0 6px 0; font-size: 24px; }}
    .timestamps {{ font-size: 13px; color: var(--muted); line-height: 1.5; }}
    .timestamps strong {{ color: var(--text); }}
    .actions {{ display: flex; flex-wrap: wrap; gap: 10px; align-items: center; }}
    .btn {{
      display: inline-flex; align-items: center; gap: 6px;
      padding: 9px 14px; border-radius: 6px; font-size: 13px; font-weight: 600;
      text-decoration: none; cursor: pointer; border: 1px solid transparent;
    }}
    .btn-excel {{ background: #15803d; color: #fff; }}
    .btn-excel:hover {{ background: #166534; }}
    .btn-secondary {{ background: #fff; color: var(--text); border-color: #cbd5e1; }}
    .btn-secondary:hover {{ background: #f1f5f9; }}
    .btn-lock {{ background: #fef2f2; color: #991b1b; border-color: #fecaca; }}
    .btn-lock:hover {{ background: #fee2e2; }}
    .controls {{
      display: flex; flex-wrap: wrap; gap: 10px; margin-bottom: 14px;
      background: var(--card); padding: 12px; border-radius: 8px;
      box-shadow: 0 1px 2px rgba(0,0,0,0.06); align-items: center;
    }}
    .controls input, .controls select {{
      padding: 8px 10px; border: 1px solid #cbd5e1; border-radius: 6px;
      font-size: 14px; background: #fff; color: var(--text);
    }}
    .controls input {{ flex: 1 1 240px; }}
    .count-pill {{
      margin-left: auto; font-size: 13px; font-weight: 600; color: var(--muted);
    }}
    .table-wrap {{
      overflow-x: auto; background: var(--card); border-radius: 8px;
      box-shadow: 0 1px 3px rgba(0,0,0,0.08);
    }}
    table {{ width: 100%; border-collapse: collapse; min-width: 900px; }}
    th, td {{
      padding: 10px 12px; border-bottom: 1px solid var(--border);
      text-align: left; font-size: 14px; vertical-align: top;
    }}
    th {{
      background: var(--header); color: #fff; position: sticky; top: 0;
      cursor: pointer; user-select: none; white-space: nowrap;
    }}
    th:hover {{ background: #334155; }}
    th .sort-arrow {{ font-size: 11px; margin-left: 5px; opacity: 0.7; }}
    th.active-sort .sort-arrow {{ opacity: 1; color: #93c5fd; }}
    tr:hover {{ background: #f1f5f9; }}
    a.job-link {{ color: var(--accent); text-decoration: none; font-weight: 500; }}
    a.job-link:hover {{ text-decoration: underline; }}
    .badge {{
      display: inline-block; padding: 3px 8px; border-radius: 4px;
      font-size: 11px; font-weight: 700; color: #fff;
    }}
    .badge-new {{ background: var(--green); }}
    .badge-open {{ background: #64748b; }}
    .badge-lead {{ background: var(--purple); margin-left: 6px; }}
    .score-cell {{ font-weight: 700; text-align: center; white-space: nowrap; }}
    .empty-msg {{ text-align: center; padding: 28px; color: var(--muted); }}
  </style>
</head>
<body>
  <div id="lockScreen" class="lock-wrap">
    <form id="unlockForm" class="lock-card">
      <h1>&#128274; Texas &amp; Remote Job Tracker</h1>
      <p>This dashboard is encrypted. Enter your access password to decrypt the latest job postings and enable Excel export.</p>
      <label for="passwordInput">Access Password</label>
      <input type="password" id="passwordInput" autocomplete="current-password" placeholder="Enter password" required>
      <button type="submit" id="unlockBtn">Unlock Dashboard</button>
      <div id="lockError" class="lock-error"></div>
    </form>
  </div>

  <div id="dashboard" class="container hidden">
    <div class="top-bar">
      <div>
        <h1>Texas &amp; Remote Job Tracker</h1>
        <div class="timestamps">
          <div>Data Last Updated: <strong id="dataUpdated">Loading...</strong> (Last {MAX_POSTING_AGE_DAYS} days when posting date is known)</div>
          <div>Page Last Refreshed: <strong id="pageRefreshed">Loading...</strong> <span id="refreshStatus"></span></div>
        </div>
      </div>
      <div class="actions">
        <button class="btn btn-excel" id="exportXlsxBtn" type="button">&#128229; Export to Excel (.xlsx)</button>
        <button class="btn btn-secondary" id="exportCsvBtn" type="button">Export Filtered View (.csv)</button>
        <button class="btn btn-secondary" id="refreshBtn" type="button">&#8635; Refresh Now</button>
        <button class="btn btn-lock" id="lockBtn" type="button">&#128274; Lock</button>
      </div>
    </div>

    <div class="controls">
      <input type="text" id="searchInput" placeholder="Search title, company, location, or notes...">
      <select id="companyFilter"><option value="">All Companies</option></select>
      <select id="quickFilter">
        <option value="all">All Postings</option>
        <option value="new">NEW Only</option>
        <option value="leadership">Leadership Only</option>
        <option value="texas">Texas Locations</option>
        <option value="remote">Remote Locations</option>
      </select>
      <span class="count-pill" id="rowCount">0 jobs</span>
    </div>

    <div class="table-wrap">
      <table id="jobsTable">
        <thead>
          <tr>
            <th data-key="status">Status <span class="sort-arrow">&#8597;</span></th>
            <th data-key="ai_score" class="active-sort">Score <span class="sort-arrow">&#9660;</span></th>
            <th data-key="company">Company <span class="sort-arrow">&#8597;</span></th>
            <th data-key="title">Title <span class="sort-arrow">&#8597;</span></th>
            <th data-key="location">Location <span class="sort-arrow">&#8597;</span></th>
            <th data-key="ai_reason">AI Notes <span class="sort-arrow">&#8597;</span></th>
            <th data-key="posted">Posted <span class="sort-arrow">&#8597;</span></th>
            <th data-key="first_seen">First Seen <span class="sort-arrow">&#8597;</span></th>
          </tr>
        </thead>
        <tbody id="tableBody"></tbody>
      </table>
    </div>
  </div>

  <script>
    const EMBEDDED_ENVELOPE = {embedded_envelope};
    const SESSION_KEY = "tx_tracker_pw";
    let activePassword = null;
    let allJobs = [];
    let lastDataDisplay = "";
    let refreshTimer = null;
    let currentSort = {{ key: "ai_score", dir: "desc" }};

    function b64ToBytes(b64) {{
      const bin = atob(b64);
      const bytes = new Uint8Array(bin.length);
      for (let i = 0; i < bin.length; i++) bytes[i] = bin.charCodeAt(i);
      return bytes;
    }}

    async function decryptEnvelope(envelope, password) {{
      const enc = new TextEncoder();
      const baseKey = await crypto.subtle.importKey(
        "raw", enc.encode(password), "PBKDF2", false, ["deriveKey"]
      );
      const aesKey = await crypto.subtle.deriveKey(
        {{
          name: "PBKDF2",
          salt: b64ToBytes(envelope.salt),
          iterations: envelope.iter,
          hash: "SHA-256"
        }},
        baseKey,
        {{ name: "AES-GCM", length: 256 }},
        false,
        ["decrypt"]
      );
      const plainBuf = await crypto.subtle.decrypt(
        {{ name: "AES-GCM", iv: b64ToBytes(envelope.iv) }},
        aesKey,
        b64ToBytes(envelope.ct)
      );
      return JSON.parse(new TextDecoder().decode(plainBuf));
    }}

    function escapeHtml(str) {{
      return String(str ?? "")
        .replace(/&/g, "&amp;")
        .replace(/</g, "&lt;")
        .replace(/>/g, "&gt;")
        .replace(/"/g, "&quot;")
        .replace(/'/g, "&#39;");
    }}

    function formatLocalTime(isoOrDate) {{
      const d = isoOrDate ? new Date(isoOrDate) : new Date();
      if (isNaN(d.getTime())) return String(isoOrDate || "");
      return d.toLocaleString(undefined, {{
        year: "numeric", month: "short", day: "numeric",
        hour: "numeric", minute: "2-digit", second: "2-digit", timeZoneName: "short"
      }});
    }}

    function populateCompanies() {{
      const sel = document.getElementById("companyFilter");
      const current = sel.value;
      const companies = [...new Set(allJobs.map(j => j.company))].sort();
      sel.innerHTML = '<option value="">All Companies</option>' +
        companies.map(c => `<option value="${{escapeHtml(c)}}">${{escapeHtml(c)}}</option>`).join("");
      sel.value = current;
    }}

    function getFilteredSortedJobs() {{
      const q = document.getElementById("searchInput").value.trim().toLowerCase();
      const comp = document.getElementById("companyFilter").value;
      const quick = document.getElementById("quickFilter").value;

      let list = allJobs.filter(j => {{
        if (comp && j.company !== comp) return false;
        if (quick === "new" && j.status !== "NEW") return false;
        if (quick === "leadership" && !j.leadership) return false;
        if (quick === "texas" && !/texas|\btx\b|dallas|richardson|plano|irving|houston|austin|san antonio|fort worth/i.test(j.location + " " + j.title)) return false;
        if (quick === "remote" && !/remote|work from home|wfh|virtual/i.test(j.location + " " + j.title)) return false;
        if (q) {{
          const hay = `${{j.company}} ${{j.title}} ${{j.location}} ${{j.ai_reason}} ${{j.status}}`.toLowerCase();
          if (!hay.includes(q)) return false;
        }}
        return true;
      }});

      const {{ key, dir }} = currentSort;
      const mult = dir === "asc" ? 1 : -1;
      list.sort((a, b) => {{
        if (key === "ai_score") {{
          const diff = (Number(a.ai_score) || 0) - (Number(b.ai_score) || 0);
          if (diff !== 0) return diff * mult;
          if (a.status !== b.status) return a.status === "NEW" ? -1 : 1;
          return a.company.localeCompare(b.company);
        }}
        if (key === "status") {{
          const av = a.status === "NEW" ? 0 : 1;
          const bv = b.status === "NEW" ? 0 : 1;
          if (av !== bv) return (av - bv) * mult;
        }}
        const av = String(a[key] ?? "").toLowerCase();
        const bv = String(b[key] ?? "").toLowerCase();
        return av.localeCompare(bv) * mult;
      }});

      return list;
    }}

    function renderTable() {{
      const list = getFilteredSortedJobs();
      const tbody = document.getElementById("tableBody");
      document.getElementById("rowCount").textContent = `${{list.length}} of ${{allJobs.length}} jobs`;

      if (!list.length) {{
        tbody.innerHTML = '<tr><td colspan="8" class="empty-msg">No matching jobs found.</td></tr>';
        return;
      }}

      tbody.innerHTML = list.map(j => {{
        const statusCls = j.status === "NEW" ? "badge-new" : "badge-open";
        const scoreText = j.ai_score ? `${{j.ai_score}}/5` : "—";
        const leadBadge = j.leadership ? '<span class="badge badge-lead">LEADERSHIP</span>' : "";
        return `
          <tr>
            <td><span class="badge ${{statusCls}}">${{escapeHtml(j.status)}}</span></td>
            <td class="score-cell">${{escapeHtml(scoreText)}}</td>
            <td>${{escapeHtml(j.company)}}</td>
            <td><a class="job-link" href="${{escapeHtml(j.url)}}" target="_blank" rel="noopener">${{escapeHtml(j.title)}}</a>${{leadBadge}}</td>
            <td>${{escapeHtml(j.location)}}</td>
            <td>${{escapeHtml(j.ai_reason)}}</td>
            <td>${{escapeHtml(j.posted)}}</td>
            <td>${{escapeHtml(j.first_seen)}}</td>
          </tr>`;
      }}).join("");
    }}

    function updateSortHeaders() {{
      document.querySelectorAll("th[data-key]").forEach(th => {{
        const arrow = th.querySelector(".sort-arrow");
        if (th.dataset.key === currentSort.key) {{
          th.classList.add("active-sort");
          arrow.innerHTML = currentSort.dir === "asc" ? "&#9650;" : "&#9660;";
        }} else {{
          th.classList.remove("active-sort");
          arrow.innerHTML = "&#8597;";
        }}
      }});
    }}

    function applyDecryptedData(data) {{
      allJobs = data.jobs || [];
      lastDataDisplay = formatLocalTime(data.updated_at_iso) || data.updated_at_display || "";
      document.getElementById("dataUpdated").textContent = lastDataDisplay;
      document.getElementById("pageRefreshed").textContent = formatLocalTime(new Date());
      document.getElementById("refreshStatus").textContent = "(auto-refreshes every 15 min)";
      populateCompanies();
      updateSortHeaders();
      renderTable();
    }}

    async function fetchAndDecryptLatest(password) {{
      let envelope = EMBEDDED_ENVELOPE;
      try {{
        const resp = await fetch("{ENCRYPTED_DATA_FILE}?t=" + Date.now(), {{ cache: "no-store" }});
        if (resp.ok) envelope = await resp.json();
      }} catch (e) {{}}
      return await decryptEnvelope(envelope, password);
    }}

    async function unlockWithPassword(password) {{
      const data = await fetchAndDecryptLatest(password);
      activePassword = password;
      try {{ sessionStorage.setItem(SESSION_KEY, password); }} catch (e) {{}}
      document.getElementById("lockScreen").classList.add("hidden");
      document.getElementById("dashboard").classList.remove("hidden");
      applyDecryptedData(data);
      if (refreshTimer) clearInterval(refreshTimer);
      refreshTimer = setInterval(() => refreshData(false), 15 * 60 * 1000);
    }}

    async function refreshData(isManual = false) {{
      if (!activePassword) return;
      const statusEl = document.getElementById("refreshStatus");
      if (isManual) statusEl.textContent = "(refreshing...)";
      try {{
        const data = await fetchAndDecryptLatest(activePassword);
        applyDecryptedData(data);
      }} catch (e) {{
        statusEl.textContent = "(refresh failed; re-enter password if updated)";
      }}
    }}

    function lockDashboard() {{
      activePassword = null;
      allJobs = [];
      if (refreshTimer) clearInterval(refreshTimer);
      try {{ sessionStorage.removeItem(SESSION_KEY); }} catch (e) {{}}
      document.getElementById("tableBody").innerHTML = "";
      document.getElementById("passwordInput").value = "";
      document.getElementById("lockError").textContent = "";
      document.getElementById("dashboard").classList.add("hidden");
      document.getElementById("lockScreen").classList.remove("hidden");
      document.getElementById("passwordInput").focus();
    }}

    function exportToExcel() {{
      if (!activePassword || !allJobs.length) return;
      if (typeof XLSX === "undefined") {{
        alert("Excel library is still loading. Please try again in a moment, or use Export Filtered View (.csv).");
        return;
      }}
      const list = getFilteredSortedJobs();
      const rows = [
        ["Texas & Remote Job Tracker"],
        ["Last Updated: " + lastDataDisplay + " | Exported Jobs: " + list.length],
        [],
        ["Status", "Score", "Leadership", "Company", "Job Title", "Location", "AI Notes", "Posted", "First Seen", "Apply Link"]
      ];

      list.forEach(j => {{
        rows.push([
          j.status, j.ai_score || "", j.leadership ? "Yes" : "",
          j.company, j.title, j.location, j.ai_reason, j.posted, j.first_seen, j.url
        ]);
      }});

      const ws = XLSX.utils.aoa_to_sheet(rows);
      for (let i = 0; i < list.length; i++) {{
        const rIdx = i + 5;
        const url = list[i].url;
        if (url) {{
          if (ws["E" + rIdx]) ws["E" + rIdx].l = {{ Target: url, Tooltip: "Open job posting" }};
          if (ws["J" + rIdx]) ws["J" + rIdx].l = {{ Target: url, Tooltip: "Open job posting" }};
        }}
      }}
      ws["!cols"] = [
        {{ wch: 11 }}, {{ wch: 8 }}, {{ wch: 12 }}, {{ wch: 18 }}, {{ wch: 42 }},
        {{ wch: 28 }}, {{ wch: 46 }}, {{ wch: 16 }}, {{ wch: 20 }}, {{ wch: 36 }}
      ];
      ws["!autofilter"] = {{ ref: "A4:J" + (list.length + 4) }};

      const wb = XLSX.utils.book_new();
      XLSX.utils.book_append_sheet(wb, ws, "Texas & Remote Jobs");
      XLSX.writeFile(wb, "texas_jobs_report.xlsx");
    }}

    function exportFilteredCsv() {{
      if (!activePassword) return;
      const list = getFilteredSortedJobs();
      const headers = ["Status", "Score", "Leadership", "Company", "Title", "Location", "AI Notes", "Posted", "First Seen", "URL"];
      const csvRows = [headers.join(",")];
      list.forEach(j => {{
        const vals = [
          j.status, j.ai_score || "", j.leadership ? "Yes" : "",
          j.company, j.title, j.location, j.ai_reason, j.posted, j.first_seen, j.url
        ].map(v => `"${{String(v ?? "").replace(/"/g, '""')}}"`);
        csvRows.push(vals.join(","));
      }});
      const blob = new Blob([csvRows.join("\\n")], {{ type: "text/csv;charset=utf-8;" }});
      const link = document.createElement("a");
      link.href = URL.createObjectURL(blob);
      link.download = "texas_jobs_filtered.csv";
      link.click();
    }}

    document.getElementById("unlockForm").addEventListener("submit", async (e) => {{
      e.preventDefault();
      const pw = document.getElementById("passwordInput").value;
      const btn = document.getElementById("unlockBtn");
      const err = document.getElementById("lockError");
      err.textContent = "";
      btn.disabled = true;
      btn.textContent = "Decrypting...";
      try {{
        await unlockWithPassword(pw);
      }} catch (ex) {{
        err.textContent = "Incorrect password. Please try again.";
      }} finally {{
        btn.disabled = false;
        btn.textContent = "Unlock Dashboard";
      }}
    }});

    document.querySelectorAll("th[data-key]").forEach(th => {{
      th.addEventListener("click", () => {{
        const key = th.dataset.key;
        if (currentSort.key === key) {{
          currentSort.dir = currentSort.dir === "asc" ? "desc" : "asc";
        }} else {{
          currentSort.key = key;
          currentSort.dir = (key === "ai_score" || key === "first_seen") ? "desc" : "asc";
        }}
        updateSortHeaders();
        renderTable();
      }});
    }});

    document.getElementById("searchInput").addEventListener("input", renderTable);
    document.getElementById("companyFilter").addEventListener("change", renderTable);
    document.getElementById("quickFilter").addEventListener("change", renderTable);
    document.getElementById("refreshBtn").addEventListener("click", () => refreshData(true));
    document.getElementById("exportXlsxBtn").addEventListener("click", exportToExcel);
    document.getElementById("exportCsvBtn").addEventListener("click", exportFilteredCsv);
    document.getElementById("lockBtn").addEventListener("click", lockDashboard);

    (async () => {{
      try {{
        const saved = sessionStorage.getItem(SESSION_KEY);
        if (saved) await unlockWithPassword(saved);
      }} catch (e) {{
        try {{ sessionStorage.removeItem(SESSION_KEY); }} catch (_) {{}}
      }}
    }})();
  </script>
</body>
</html>"""

    with open(HTML_REPORT_FILE, "w", encoding="utf-8") as f:
        f.write(doc)


# --- NOTIFICATIONS ---
def send_slack_alert(alert_jobs):
    webhook_url = os.getenv("SLACK_WEBHOOK_URL")
    if not webhook_url:
        return

    lines = [f"*Found {len(alert_jobs)} high-scoring NEW Texas/Remote job posting(s):*"]
    for job in alert_jobs:
        lines.append(
            f"• *[{job['ai_score']}/5]* *{job['company']}* — <{job['url']}|{job['title']}> ({job['location']})\n"
            f"   _{job['ai_reason']}_"
        )

    try:
        r = requests.post(webhook_url, json={"text": "\n".join(lines)}, timeout=15)
        r.raise_for_status()
        print("Slack alert sent.")
    except Exception as e:
        print(f"[WARN] Slack notification failed: {e}")


def send_email_alert(alert_jobs):
    sender = os.getenv("EMAIL_SENDER")
    password = os.getenv("EMAIL_PASSWORD")
    recipient = os.getenv("EMAIL_RECIPIENT", sender)
    if not (sender and password and recipient):
        return

    lines = [f"Found {len(alert_jobs)} high-scoring NEW Texas/Remote job posting(s):\n"]
    for job in alert_jobs:
        lines.append(
            f"- [{job['ai_score']}/5] {job['company']} | {job['title']} ({job['location']})\n"
            f"  Why: {job['ai_reason']}\n"
            f"  {job['url']}"
        )

    msg = EmailMessage()
    msg["Subject"] = f"Texas & Remote Job Tracker: {len(alert_jobs)} Top New Posting(s)"
    msg["From"] = sender
    msg["To"] = recipient
    msg.set_content("\n".join(lines))

    try:
        with smtplib.SMTP("smtp.gmail.com", 587) as server:
            server.ehlo()
            server.starttls()
            server.ehlo()
            server.login(sender, password)
            server.send_message(msg)
        print("Email alert sent.")
    except Exception as e:
        print(f"[WARN] Email notification failed: {e}")


# --- MAIN PIPELINE ---
def run_tracker():
    dashboard_password = os.getenv("DASHBOARD_PASSWORD", "").strip()
    if not dashboard_password:
        raise RuntimeError(
            "DASHBOARD_PASSWORD secret is not set! Add DASHBOARD_PASSWORD in "
            "Settings -> Secrets and variables -> Actions so job data is never published unencrypted."
        )

    raw_seen = {}
    if os.path.exists(STATE_FILE):
        with open(STATE_FILE, "r", encoding="utf-8") as f:
            raw_seen = json.load(f)

    seen = {}
    for k, v in raw_seen.items():
        first_seen_val = v.get("first_seen", "") if isinstance(v, dict) else str(v)
        hashed_k = k if re.fullmatch(r"[0-9a-f]{64}", k) else hash_job_key(k)
        seen[hashed_k] = first_seen_val

    raw_jobs = []
    dallas_count = 0
    for company, base_url, tenant, site, default_loc, pull_all in WORKDAY_SITES:
        site_jobs = fetch_workday(company, base_url, tenant, site, default_loc, pull_all=pull_all)
        if company == "City of Dallas":
            dallas_count = len(site_jobs)
        print(f"[INFO] {company}: fetched {len(site_jobs)} raw jobs")
        raw_jobs.extend(site_jobs)

    for company, base_url, site_num in ORACLE_HCM_SITES:
        site_jobs = fetch_oracle_hcm(company, base_url, site_num)
        print(f"[INFO] {company}: fetched {len(site_jobs)} raw jobs")
        raw_jobs.extend(site_jobs)

    icims_missing = []
    for company, base_url in ICIMS_SITES:
        site_jobs = fetch_icims(company, base_url)
        print(f"[INFO] {company} (HTTP): fetched {len(site_jobs)} raw jobs")
        if site_jobs:
            raw_jobs.extend(site_jobs)
        else:
            icims_missing.append((company, base_url))

    mm_jobs = fetch_massmutual()
    print(f"[INFO] MassMutual: fetched {len(mm_jobs)} raw jobs")
    raw_jobs.extend(mm_jobs)

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        context = browser.new_context(
            user_agent=USER_AGENT,
            viewport={"width": 1280, "height": 800},
            locale="en-US",
        )
        page = context.new_page()

        if dallas_count < 50:
            print(f"[INFO] City of Dallas API returned only {dallas_count} jobs (likely rate-limited on page 2+); running Playwright fallback...")
            dallas_pw_jobs = fetch_city_of_dallas_playwright(page)
            print(f"[INFO] City of Dallas (Playwright): fetched {len(dallas_pw_jobs)} raw jobs")
            raw_jobs.extend(dallas_pw_jobs)

        for company, base_url in icims_missing:
            print(f"[INFO] {company} HTTP returned 0; trying Playwright fallback...")
            icims_pw_jobs = fetch_icims_playwright(page, company, base_url)
            print(f"[INFO] {company} (Playwright): fetched {len(icims_pw_jobs)} raw jobs")
            raw_jobs.extend(icims_pw_jobs)

        metlife_jobs = fetch_metlife(page)
        print(f"[INFO] MetLife: fetched {len(metlife_jobs)} raw jobs")
        raw_jobs.extend(metlife_jobs)

        sf_jobs = fetch_state_farm(page)
        print(f"[INFO] State Farm: fetched {len(sf_jobs)} raw jobs")
        raw_jobs.extend(sf_jobs)

        axa_jobs = fetch_axa_xl(page)
        print(f"[INFO] AXA XL: fetched {len(axa_jobs)} raw jobs")
        raw_jobs.extend(axa_jobs)

        hanover_jobs = fetch_hanover(page)
        print(f"[INFO] The Hanover: fetched {len(hanover_jobs)} raw jobs")
        raw_jobs.extend(hanover_jobs)

        browser.close()

    now_dt = datetime.now(timezone.utc)
    now_iso = now_dt.isoformat()
    now_display = now_dt.strftime("%Y-%m-%d %H:%M UTC")

    fetched = {}
    skipped_old = 0
    for job in raw_jobs:
        if is_excluded_tech_role(job["title"]):
            continue
        if not is_texas_or_remote(job["title"], job.get("location", "")):
            continue
        if not is_within_max_age(job.get("posted", ""), max_days=MAX_POSTING_AGE_DAYS, now_dt=now_dt):
            skipped_old += 1
            continue
        fetched[job["unique_key"]] = job

    company_counts = Counter(j["company"] for j in fetched.values())
    print(f"[INFO] Filtered out {skipped_old} postings older than {MAX_POSTING_AGE_DAYS} days.")
    print(f"[INFO] Final tracked counts by company: {dict(sorted(company_counts.items()))}")

    rows = []
    for key, job in fetched.items():
        h_key = hash_job_key(key)
        if h_key not in seen:
            status = "NEW"
            seen[h_key] = now_display
        else:
            status = "OPEN"

        rows.append({
            "status": status,
            "first_seen": seen[h_key],
            "company": job["company"],
            "title": job["title"],
            "location": job["location"],
            "posted": job["posted"],
            "url": job["url"],
        })

    new_jobs = [r for r in rows if r["status"] == "NEW"]
    score_new_jobs(new_jobs)

    for r in rows:
        r.setdefault("ai_score", "")
        r.setdefault("ai_reason", "")

    rows.sort(
        key=lambda x: (
            0 if x["status"] == "NEW" else 1,
            -(x["ai_score"] if isinstance(x["ai_score"], int) else 0),
            0 if is_leadership_role(x["title"]) else 1,
            x["company"],
            x["title"],
        )
    )

    if len(rows) > MAX_TOTAL_JOBS:
        print(f"[INFO] Capping displayed results from {len(rows)} to top {MAX_TOTAL_JOBS} qualifying jobs.")
        rows = rows[:MAX_TOTAL_JOBS]

    all_expected_companies = (
        [c[0] for c in WORKDAY_SITES]
        + [c[0] for c in ORACLE_HCM_SITES]
        + [c[0] for c in ICIMS_SITES]
        + ["MetLife", "MassMutual", "State Farm", "AXA XL", "The Hanover"]
    )
    missing_companies = [c for c in all_expected_companies if company_counts.get(c, 0) == 0]
    if missing_companies:
        print(f"[INFO] Employers with 0 qualifying Texas/Remote jobs this run: {missing_companies}")

    with open(STATE_FILE, "w", encoding="utf-8") as f:
        json.dump(seen, f, indent=2)

    write_encrypted_html_report(rows, now_iso, now_display, dashboard_password)

    alert_jobs = [
        j for j in new_jobs
        if isinstance(j.get("ai_score"), int) and j["ai_score"] >= MIN_ALERT_SCORE
    ]
    alert_jobs.sort(key=lambda x: x["ai_score"], reverse=True)

    if alert_jobs:
        send_slack_alert(alert_jobs)
        send_email_alert(alert_jobs)

    print(
        f"Done: {len(rows)} Texas/Remote non-tech jobs encrypted and published "
        f"({len(new_jobs)} NEW, {len(alert_jobs)} alerted)."
    )


if __name__ == "__main__":
    run_tracker()
