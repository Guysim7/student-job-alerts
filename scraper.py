"""
student-job-alerts scraper
--------------------------
Fetches student/intern job postings from top tech companies and
reports any newly seen ones since the last run.

Currently supported companies: Amazon, Microsoft, Apple, Google, Meta, NVIDIA,
Palo Alto Networks (incl. CyberArk), monday.com.
Only Meta needs Playwright (a real browser); everything else is plain HTTP.

How it works:
  1. Each company has its own fetch function that returns a list of Job objects.
  2. run_all_scrapers() calls every company and collects all jobs.
  3. load_seen_jobs() / save_seen_jobs() track which job IDs we've already reported,
     so we only alert on truly new postings.
  4. notify_new_jobs() sends a Telegram message for each new job found.

Usage:
  python scraper.py
"""

import html
import json
import os
import time
from datetime import datetime, date, timedelta
from zoneinfo import ZoneInfo
# curl_cffi impersonates Chrome's TLS fingerprint, which bypasses Cloudflare bot
# detection on sites like NVIDIA. It is API-compatible with the requests library.
from curl_cffi import requests
from dotenv import load_dotenv

# Load TELEGRAM_TOKEN and TELEGRAM_CHAT_ID from the .env file
load_dotenv()

TELEGRAM_TOKEN   = os.getenv("TELEGRAM_TOKEN")
TELEGRAM_CHAT_ID = os.getenv("TELEGRAM_CHAT_ID")

# ── Configuration ────────────────────────────────────────────────────────────

# Keywords used to filter job titles for student-relevant roles.
STUDENT_KEYWORDS = ["intern", "internship", "new grad", "new college grad", "entry level", "student", "graduate", "co-op", "coop"]

# Jobs whose titles contain any of these are excluded — they target PhD/MSc candidates,
# not BSc students.
DEGREE_EXCLUDE_KEYWORDS = [
    "phd", "ph.d", "doctorate", "doctoral",
    "msc", "m.sc", "masters", "master's", "master ",
    "postdoc", "post-doc", "post doc",
    "research scientist",  # almost always requires a PhD
]

# Jobs must contain at least one of these to be considered CS-relevant.
# This filters out unrelated intern roles (HR, marketing, finance, legal, etc.).
CS_KEYWORDS = [
    "software", "engineer", "developer", "programming",
    "data", "machine learning", "ml", "ai", "artificial intelligence",
    "security", "cyber", "network", "systems", "infrastructure",
    "backend", "frontend", "full stack", "fullstack", "web",
    "algorithm", "computer", "cloud", "devops", "platform",
    "research intern",  # keep research internships (often CS-relevant)
    "product",          # product roles can be relevant for CS students
    "soc", "qa", "firmware", "embedded", "verification", "automation",
]

# Only jobs located in Israel will be reported.
ISRAEL_KEYWORDS = ["israel", "tel aviv", "tel-aviv", "haifa", "jerusalem", "herzliya", "beer sheva", "petah tikva", "petah tiqwa", "rehovot", "ramat gan", "rishon", "yakum", "il,",
                   "petah-tikva", "petach tikva", "yokneam", "raanana", "ra'anana", "netanya", "kiryat", "beer-sheva",
                   "be'er sheva", "caesarea", "hod hasharon", "kfar saba", "modiin", "modi'in"]

# State files. In GitHub Actions these are carried between runs via actions/cache.
STATE_DIR             = os.getenv("STATE_DIR", ".")   # "state" in GitHub Actions (cached as one folder)
SEEN_JOBS_FILE        = os.path.join(STATE_DIR, "seen_jobs.json")
SEEN_JOBS_EXPIRY_DAYS = 90   # forget jobs not seen open for this many days
TELEGRAM_OFFSET_FILE  = os.path.join(STATE_DIR, "telegram_offset.json")
NOTIFY_SETTINGS_FILE  = os.path.join(STATE_DIR, "notify_settings.json")
SCRAPER_HEALTH_FILE   = os.path.join(STATE_DIR, "scraper_health.json")
REQUIREMENTS_FILE     = os.path.join(STATE_DIR, "requirements_cache.json")

# Base URL used when building full links to Amazon job listings.
AMAZON_BASE_URL = "https://www.amazon.jobs"

# NVIDIA Workday API — base URL (location facet filter causes intermittent 400s so we
# paginate all intern results and filter Israel client-side instead).
# Workday career sites. Both expose the same public JSON API ("cxs"), which
# answers direct requests even though the human-facing pages sit behind Cloudflare.
WORKDAY_SITES = {
    "NVIDIA": {
        "api":  "https://nvidia.wd5.myworkdayjobs.com/wday/cxs/nvidia/NVIDIAExternalCareerSite/jobs",
        "base": "https://nvidia.wd5.myworkdayjobs.com/en-US/NVIDIAExternalCareerSite",
        "id_prefix": "nvidia",
    },
    # CyberArk was acquired by Palo Alto Networks; its Israel roles are posted here now.
    "Palo Alto Networks": {
        "api":  "https://paloaltonetworks.wd5.myworkdayjobs.com/wday/cxs/paloaltonetworks/PANWExternalCareers/jobs",
        "base": "https://paloaltonetworks.wd5.myworkdayjobs.com/en-US/PANWExternalCareers",
        "id_prefix": "panw",
    },
}

# Microsoft careers API
MICROSOFT_SEARCH_URL = "https://apply.careers.microsoft.com/api/pcsx/search"
MICROSOFT_BASE_URL = "https://jobs.careers.microsoft.com"

# Apple careers (server-side rendered — job data is embedded in the HTML)
APPLE_SEARCH_URL = "https://jobs.apple.com/en-us/search"   # ?location=israel-ISR&page=N
APPLE_BASE_URL   = "https://jobs.apple.com/en-us/details"

# monday.com — Ashby, public job-board API
MONDAY_ASHBY_URL = "https://api.ashbyhq.com/posting-api/job-board/monday.com"

# Google careers (server-side rendered — job data is embedded in the HTML)
GOOGLE_SEARCH_URL = "https://www.google.com/about/careers/applications/jobs/results/"
GOOGLE_JOB_URL    = "https://www.google.com/about/careers/applications/jobs/results/{id}"

# Meta careers (client-side GraphQL — needs a real browser via Playwright)
META_PAGE_URL = "https://www.metacareers.com/jobsearch/?offices[0]=Israel"

# A scraper that fails this many runs in a row (18 runs ≈ 6 hours at one run
# every 20 minutes) triggers a one-time Telegram warning, and a follow-up when it recovers.
SCRAPER_FAILURE_ALERT_THRESHOLD = 18


ISRAEL_TZ = ZoneInfo("Asia/Jerusalem")
TELEGRAM_MAX_LEN = 4000   # Telegram's hard limit is 4096; leave headroom


def http(method: str, url: str, retries: int = 3, **kwargs):
    """
    curl_cffi request (Chrome fingerprint) with retries on transient errors:
    connection failures, 429 (rate limited) and 5xx. Honors Retry-After up to 30s.
    Raises on the final failure; returns the response otherwise (caller checks status).
    """
    kwargs.setdefault("impersonate", "chrome")
    kwargs.setdefault("timeout", 20)
    for attempt in range(retries):
        last = attempt == retries - 1
        try:
            response = requests.request(method, url, **kwargs)
        except Exception:
            if last:
                raise
            time.sleep(2 * 3 ** attempt)   # 2s, 6s
            continue
        if response.status_code == 429 or response.status_code >= 500:
            if last:
                return response
            retry_after = response.headers.get("Retry-After", "")
            wait = min(int(retry_after), 30) if retry_after.isdigit() else 2 * 3 ** attempt
            print(f"[HTTP] {response.status_code} from {url[:60]} — retrying in {wait}s")
            time.sleep(wait)
            continue
        return response


class ScraperError(Exception):
    """Raised when a scraper can't reach or parse its source (as opposed to finding 0 jobs)."""


def _matches_words(text: str, keywords: list[str], whole_word: bool) -> bool:
    """
    Case-insensitive keyword match on word boundaries.

    whole_word=True:  keyword must be a whole word (plural "s" allowed).
    whole_word=False: keyword must start at a word boundary; short keywords
                      (≤ 3 chars, e.g. "ai", "ml") still require a whole word.
    """
    import re as _re
    text = text.lower()
    for kw in keywords:
        k = _re.escape(kw.lower())
        if whole_word or len(kw) <= 3:
            pattern = rf"(?<![a-z0-9]){k}s?(?![a-z0-9])"
        else:
            pattern = rf"(?<![a-z0-9]){k}"
        if _re.search(pattern, text):
            return True
    return False


DEGREE_LABELS = ["B.Sc", "M.Sc", "PhD"]

# Patterns are matched against lowercase plain text. Hebrew is included because
# some Israeli postings are written in Hebrew.
DEGREE_PATTERNS = {
    "B.Sc": [
        r"\bb\.?\s?sc\b", r"\bbachelor", r"\bundergrad", r"\bb\.s\.", r"\bbs\s*/", r"/\s*bs\b",
        r"\bbs (degree|student|in)\b", r"\bb\.?a\.? (degree|in)\b", r"\bfirst degree\b",
        r"תואר ראשון",
    ],
    "M.Sc": [
        r"\bm\.?\s?sc\b", r"\bmaster'?s\b", r"\bmaster (degree|of|student)", r"\bm\.s\.",
        r"\bms\s*/", r"/\s*ms\b", r"\bms (degree|student|in)\b", r"\bsecond degree\b",
        r"תואר שני",
    ],
    "PhD": [
        r"\bph\.?\s?d\b", r"\bdoctora(l|te)\b",
        r"תואר שלישי", r"דוקטורט",
    ],
}

# Stage 2 field check: the description must mention a relevant field of study...
CS_FIELD_PATTERNS = [
    r"computer science", r"software engineering", r"computer engineering", r"information systems",
    r"data science", r"electrical (and computer )?engineering", r"mathematics", r"\bmath\b", r"statistics",
    r"\bcs\b", r"\bee\b",
    r"מדעי המחשב", r"הנדסת תוכנה", r"הנדסת מחשבים", r"מערכות מידע", r"מדעי הנתונים", r"הנדסת חשמל", r"מתמטיקה",
]
# ...or ask for programming / CS skills.
CS_SKILL_PATTERNS = [
    r"\bpython\b", r"c\+\+", r"\bjava\b", r"javascript", r"typescript", r"\bgo(lang)?\b(?= |,)",
    r"\bprogramming\b", r"\bcoding\b", r"software development", r"\balgorithms?\b",
    r"data structures", r"machine learning", r"deep learning", r"\bsql\b", r"\blinux\b",
    r"תכנות", r"פיתוח תוכנה",
]

# Where the requirements usually start. If none is found the whole text is used.
REQUIREMENTS_MARKERS = [
    "minimum qualifications", "basic qualifications", "qualifications", "requirements",
    "what you'll need", "what you will need", "what we're looking for", "what we are looking for",
    "who you are", "about you", "you have", "your background", "you'll bring", "you will bring",
    "דרישות",
]


def html_to_text(raw: str) -> str:
    import re as _re
    text = _re.sub(r"<[^>]+>", " ", raw or "")
    return _re.sub(r"\s+", " ", html.unescape(text)).strip()


def is_cs_relevant_text(text: str) -> bool:
    """True if a job description mentions a CS-related field of study or programming skills."""
    import re as _re
    plain = html_to_text(text).lower()
    return any(_re.search(p, plain) for p in CS_FIELD_PATTERNS + CS_SKILL_PATTERNS)


# Stage-2 results per job ID, so a description is fetched once, not every run.
# Loaded/saved by main(); entries expire with the same rule as seen jobs.
_REQUIREMENTS_CACHE: dict[str, dict] = {}


def classify_degrees(text: str) -> set[str]:
    """
    Return which degree levels ("B.Sc", "M.Sc", "PhD") the requirements mention.

    Looks from the first requirements heading onward, so that company blurbs
    above it ("our team of PhDs...") don't count.
    """
    import re as _re
    plain = html_to_text(text).lower()
    starts = [plain.find(m) for m in REQUIREMENTS_MARKERS if m in plain]
    if starts:
        plain = plain[min(starts):]
    return {label for label, patterns in DEGREE_PATTERNS.items()
            if any(_re.search(p, plain) for p in patterns)}


class Job:
    """Represents a single job posting."""

    def __init__(self, job_id: str, title: str, company: str, location: str, url: str, posted: str = "", summary: str = ""):
        """
        Args:
            job_id:   Unique identifier for the job (used to detect duplicates).
            title:    Job title (e.g. "Software Development Engineer Intern").
            company:  Company name (e.g. "Amazon").
            location: City / country of the role.
            url:      Direct link to the job posting.
            posted:   Date the job was posted, as a human-readable string.
            summary:  Short summary of key requirements, shown in the notification.
        """
        self.job_id   = job_id
        self.title    = title
        self.company  = company
        self.location = location
        self.url      = url
        self.posted   = posted
        self.summary  = summary
        # Degree levels found in the job's requirements, e.g. ["B.Sc", "M.Sc"].
        # [] = requirements read but no degree mentioned; None = not checked / couldn't read.
        self.degrees: list[str] | None = None

    def is_in_israel(self) -> bool:
        """Return True if the job location is in Israel."""
        location_lower = self.location.lower()
        return any(kw in location_lower for kw in ISRAEL_KEYWORDS)

    def passes_title_filter(self) -> bool:
        """
        Stage 1 (cheap, title only): a student role whose title doesn't say
        PhD/MSc. Keywords match whole words, so "International" isn't "intern".
        Everything else (degree level, field) is decided from the description.
        """
        title_lower = self.title.lower()
        if any(kw in title_lower for kw in DEGREE_EXCLUDE_KEYWORDS):
            return False
        return _matches_words(self.title, STUDENT_KEYWORDS, whole_word=True)

    def title_looks_cs(self) -> bool:
        """Fallback CS check on the title, used only when the description can't be read."""
        return _matches_words(self.title, CS_KEYWORDS, whole_word=False)

    def check_requirements(self, fetch_text) -> bool:
        """
        Stage 2: read the job's description and decide by degree and field.

        fetch_text: callable returning the description (HTML is fine).
        Skips the job if the requirements mention only M.Sc / PhD, or if the
        description has nothing CS-related (no relevant field, no programming).
        Results are cached per job ID. If the description can't be fetched,
        falls back to the title CS keywords and shows the degree as unknown.
        """
        cached = _REQUIREMENTS_CACHE.get(self.job_id)
        if cached is not None:
            self.degrees = cached.get("degrees")
            # Some sources fill in the URL/summary while fetching details (Microsoft).
            self.url     = cached.get("url") or self.url
            self.summary = cached.get("summary") or self.summary
            cached["seen"] = date.today().isoformat()
            return cached["keep"]

        try:
            text = fetch_text() or ""
        except Exception as e:
            print(f"[{self.company}] Couldn't read description for {self.title!r}: {e}")
            return self.title_looks_cs()
        if not html_to_text(text):
            print(f"[{self.company}] Empty description for {self.title!r}")
            return self.title_looks_cs()

        found = classify_degrees(text)
        self.degrees = [d for d in DEGREE_LABELS if d in found]
        if found and "B.Sc" not in found:
            keep, reason = False, f"requires {'/'.join(self.degrees)}"
        elif not is_cs_relevant_text(text):
            keep, reason = False, "not CS-related"
        else:
            keep, reason = True, ""
        if not keep:
            print(f"[{self.company}] Skipped ({reason}): {self.title!r}")

        _REQUIREMENTS_CACHE[self.job_id] = {
            "keep": keep, "degrees": self.degrees, "seen": date.today().isoformat(),
            "url": self.url, "summary": self.summary,
        }
        return keep

    def degree_label(self) -> str:
        if self.degrees is None:
            return "unknown (couldn't read requirements)"
        return " / ".join(self.degrees) if self.degrees else "not specified"

    def age_in_days(self) -> int | None:
        """
        Return how many days ago the job was posted, or None if unparseable.

        Handles multiple formats returned by different job APIs:
          - 'November  4, 2025'   (Amazon)
          - '2025-11-04'          (ISO format, for future scrapers)
          - 'Posted Today' / 'Posted Yesterday' / 'Posted 3 Days Ago' (Workday)
          - 'Posted 30+ Days Ago' (NVIDIA / Workday — treated as 30 days)
        """
        text = self.posted.strip()

        # Workday format: "Posted 3 Days Ago" or "Posted 30+ Days Ago"
        if text.lower().startswith("posted"):
            import re
            if "today" in text.lower():
                return 0
            if "yesterday" in text.lower():
                return 1
            match = re.search(r"(\d+)\+?\s+days?\s+ago", text, re.IGNORECASE)
            if match:
                return int(match.group(1))

        # Unix timestamp (Microsoft)
        if text.isdigit():
            posted_date = datetime.fromtimestamp(int(text))
            return (datetime.now() - posted_date).days

        # Standard date formats
        for fmt in ("%B %d, %Y", "%b %d, %Y", "%Y-%m-%d"):
            try:
                posted_date = datetime.strptime(text, fmt)
                return (datetime.now() - posted_date).days
            except ValueError:
                continue

        return None

    def freshness_indicator(self) -> tuple[str, str]:
        """
        Return a color label based on how old the posting is.

        Rules:
          < 7 days  → green  (fresh)
          7-14 days → yellow (getting old)
          > 14 days → red    (stale)

        Returns:
            A tuple of (terminal_color_code, emoji) for use in output.
            Terminal uses ANSI escape codes; Telegram uses colored circle emojis.
        """
        days = self.age_in_days()
        if days is None:
            return ("\033[0m", "⚪")   # unknown — no color
        if days < 7:
            return ("\033[92m", "🟢")  # green
        if days < 14:
            return ("\033[93m", "🟡")  # yellow
        return ("\033[91m", "🔴")      # red

    def __repr__(self) -> str:
        return f"Job({self.company} | {self.title} | {self.location})"


# ── Scrapers ─────────────────────────────────────────────────────────────────

def fetch_amazon_jobs() -> list[Job]:
    """
    Fetch student / intern job postings from Amazon's public search API.

    Amazon exposes a JSON endpoint that accepts query parameters:
      - base_query:     keyword search
      - category_type:  'student-programs' narrows to intern / new-grad roles
      - result_limit:   max number of results per request
      - offset:         for pagination

    Returns:
        A list of Job objects for roles that match student keywords.
    """
    url = (
        "https://www.amazon.jobs/en/search.json"
        "?base_query=software+intern"
        "&category_type=student-programs"
        "&result_limit=50"
        "&offset=0"
    )

    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"
    }

    try:
        response = http("GET", url, headers=headers, timeout=10, impersonate="chrome")
        response.raise_for_status()
    except Exception as e:
        raise ScraperError(f"[Amazon] Request failed: {e}")

    try:
        data = response.json()
    except Exception as e:
        raise ScraperError(f"[Amazon] Failed to parse response: {e}")
    raw_jobs = data.get("jobs", [])
    jobs     = []

    for item in raw_jobs:
        # Strip HTML tags from basic_qualifications and trim to a short summary
        import re as _re
        raw_quals = item.get("basic_qualifications", "")
        clean_quals = _re.sub(r"<[^>]+>", " ", raw_quals)
        clean_quals = _re.sub(r"\s+", " ", clean_quals).strip()
        summary = clean_quals[:400] + "…" if len(clean_quals) > 400 else clean_quals

        job = Job(
            job_id   = str(item.get("id", "")),
            title    = item.get("title", ""),
            company  = "Amazon",
            location = item.get("location", ""),
            url      = AMAZON_BASE_URL + item.get("job_path", ""),
            posted   = item.get("posted_date", ""),
            summary  = summary,
        )
        # Search results already include the full requirements — no extra request.
        if job.is_in_israel() and job.passes_title_filter() and job.check_requirements(
            lambda item=item: " ".join(item.get(k, "") or "" for k in
                                       ("basic_qualifications", "preferred_qualifications", "description"))
        ):
            jobs.append(job)

    return jobs


def _fetch_microsoft_details(position_id: int) -> tuple[str, str, str]:
    """
    Fetch the job description for a single Microsoft position and extract
    the qualifications section as a short summary.

    Also returns the public URL for the job listing, which is the correct
    link to share (the search API returns an internal path that redirects
    to the homepage instead of the job page).

    Args:
        position_id: The numeric job ID from the search results.

    Returns:
        A tuple of (summary, public_url, full_description_html).
    """
    try:
        r = http("GET", 
            f"https://apply.careers.microsoft.com/api/pcsx/position_details"
            f"?position_id={position_id}&domain=microsoft.com&hl=en",
            impersonate="chrome",
            timeout=10,
        )
        r.raise_for_status()
        data = r.json().get("data", {})

        # Strip HTML tags from the job description
        import re as _re
        desc = _re.sub(r"<[^>]+>", " ", data.get("jobDescription", ""))
        desc = _re.sub(r"\s+", " ", desc).strip()

        # Extract from the "Qualifications" section onward
        qual_idx = desc.lower().find("qualif")
        summary = desc[qual_idx:qual_idx + 500] + "…" if qual_idx >= 0 else desc[:400] + "…"

        public_url = data.get("publicUrl", "")
        return summary, public_url, data.get("jobDescription", "")

    except Exception as e:
        raise ScraperError(f"[Microsoft] Details fetch failed for {position_id}: {e}")


def fetch_microsoft_jobs() -> list[Job]:
    """
    Fetch student / intern job postings from Microsoft's careers API.

    Microsoft's careers site (jobs.careers.microsoft.com) loads job data via
    an internal API at apply.careers.microsoft.com. This endpoint was discovered
    by intercepting XHR network calls on the careers page using Playwright.

    For each matching job we fetch position_details to get:
      - A qualifications summary for the Telegram notification.
      - The correct public URL (the search API returns an internal path that
        redirects to the homepage rather than the job page).

    Returns:
        A list of Job objects for student roles located in Israel.
    """
    params = {
        "domain": "microsoft.com",
        "query": "intern",
        "location": "Israel",
        "start": "0",
        "num": "50",
    }

    try:
        response = http("GET", 
            MICROSOFT_SEARCH_URL,
            params=params,
            impersonate="chrome",
            timeout=10,
        )
        response.raise_for_status()
    except Exception as e:
        raise ScraperError(f"[Microsoft] Request failed: {e}")

    try:
        positions = response.json().get("data", {}).get("positions", [])
    except Exception as e:
        raise ScraperError(f"[Microsoft] Failed to parse response: {e}")
    jobs = []

    for item in positions:
        location = ", ".join(item.get("locations", []))
        position_id = item.get("id", "")

        job = Job(
            job_id   = f"microsoft_{position_id}",
            title    = item.get("name", ""),
            company  = "Microsoft",
            location = location,
            posted   = datetime.fromtimestamp(item["postedTs"]).strftime("%B %d, %Y") if item.get("postedTs") else "",
            url      = "",      # filled in below after fetching details
            summary  = "",      # filled in below after fetching details
        )

        if not job.passes_title_filter():
            continue
        job.url = MICROSOFT_BASE_URL + item.get("positionUrl", "")

        def fetch_details(job=job, position_id=position_id):
            summary, public_url, description = _fetch_microsoft_details(position_id)
            job.summary = summary
            job.url = public_url or job.url
            return description

        if job.check_requirements(fetch_details):
            jobs.append(job)

    return jobs


def fetch_apple_jobs() -> list[Job]:
    """
    Fetch student / intern job postings from Apple's careers site.

    Apple renders job data server-side and embeds it in the page HTML as
    window.__staticRouterHydrationData (a JSON-encoded string inside a <script>
    tag). The search page gives titles; each matching job's own page gives the
    full qualifications, which we read for the degree check.

    We page through all Israel postings (location=israel-ISR) rather than a
    keyword search, because student roles are often titled "... Student"
    without the word "intern".
    """
    import re as _re

    results: list[dict] = []
    seen_ids: set = set()
    for page in range(1, 16):
        try:
            response = http("GET",
                APPLE_SEARCH_URL,
                params={"location": "israel-ISR", "page": page},
                headers={
                    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
                    "Accept-Language": "en-US,en;q=0.9",
                },
            )
            response.raise_for_status()
        except Exception as e:
            raise ScraperError(f"[Apple] Request failed: {e}")

        data = _apple_hydration(response.text)
        if data is None:
            raise ScraperError("[Apple] Could not find hydration data in page HTML — layout changed?")
        batch = [r for r in data.get("loaderData", {}).get("search", {}).get("searchResults", [])
                 if r.get("positionId") not in seen_ids]
        if not batch:
            break
        seen_ids.update(r.get("positionId") for r in batch)
        results.extend(batch)
        time.sleep(0.5)
    print(f"[Apple] {len(results)} Israel posting(s).")

    jobs = []
    for item in results:
        position_id = item.get("positionId", "")
        slug        = item.get("transformedPostingTitle", "")
        location    = ", ".join(filter(None, (
            loc.get("name") or loc.get("countryName", "") for loc in item.get("locations", [])
        )))
        summary = _re.sub(r"\s+", " ", _re.sub(r"<[^>]+>", " ", item.get("jobSummary", ""))).strip()

        job = Job(
            job_id   = f"apple_{position_id}",
            title    = item.get("postingTitle", ""),
            company  = "Apple",
            location = location,
            url      = f"{APPLE_BASE_URL}/{position_id}/{slug}",
            posted   = item.get("postingDate", ""),   # "Apr 29, 2026" — parsed by %b %d, %Y
            summary  = summary,
        )
        if job.passes_title_filter() and job.check_requirements(lambda url=job.url: _apple_requirements(url)):
            jobs.append(job)

    return jobs


def _apple_hydration(page_html: str) -> dict | None:
    """Extract Apple's server-rendered page data (window.__staticRouterHydrationData)."""
    import re as _re
    m = _re.search(
        r'window\.__staticRouterHydrationData\s*=\s*JSON\.parse\("(.+?)"\);\s*</script>',
        page_html,
        _re.DOTALL,
    )
    if not m:
        return None
    # The JSON is double-encoded (a JSON string containing escaped JSON).
    try:
        decoded = m.group(1).encode("utf-8").decode("unicode_escape").encode("latin-1").decode("utf-8")
        return json.loads(decoded)
    except Exception as e:
        print(f"[Apple] Failed to parse hydration JSON: {e}")
        return None


def _apple_requirements(url: str) -> str:
    """Fetch an Apple job page and return its qualification/description text."""
    import re as _re
    response = http("GET", url)
    response.raise_for_status()
    data = _apple_hydration(response.text)
    if data is None:
        raise ScraperError("no hydration data on job page")

    parts: list[str] = []

    def walk(node, key=""):
        if isinstance(node, dict):
            for k, v in node.items():
                walk(v, k)
        elif isinstance(node, list):
            for v in node:
                walk(v, key)
        elif isinstance(node, str) and _re.search(r"qualif|requirement|description|summary", key, _re.I):
            parts.append(node)

    walk(data.get("loaderData", {}))
    return " ".join(parts)


def _workday_post(api_url: str, label: str, body: dict) -> dict:
    try:
        response = http("POST", api_url, json=body, impersonate="chrome", timeout=20)
        response.raise_for_status()
        return response.json()
    except Exception as e:
        raise ScraperError(f"[{label}] Workday request failed: {e}")


def _workday_israel_facet(facets: list[dict]) -> tuple[str, list[str]]:
    """
    Find the Israel location filter in a Workday `facets` response.

    Workday nests location facets under a "locationMainGroup" parent. Sites
    differ in which children they expose: a country-level facet
    (locationCountry / locationHierarchy1) or only per-city "locations". We
    prefer a country-level facet and fall back to all Israeli city IDs.

    Returns (facet_parameter, [ids]) or ("", []) if Israel isn't listed.
    """
    found: dict[str, list[str]] = {}
    for facet in facets:
        for value in facet.get("values") or []:
            if isinstance(value.get("values"), list):          # nested group
                param, entries = value.get("facetParameter", ""), value["values"]
            else:
                param, entries = facet.get("facetParameter", ""), [value]
            for entry in entries:
                if "israel" in str(entry.get("descriptor", "")).lower() and entry.get("id"):
                    found.setdefault(param, []).append(entry["id"])

    for preferred in ("locationCountry", "locationHierarchy1"):
        if preferred in found:
            return preferred, found[preferred]
    if "locations" in found:
        return "locations", found["locations"]
    if found:
        return next(iter(found.items()))
    return "", []


def _workday_fetch(label: str) -> list[Job]:
    """
    Fetch all Israel postings from a Workday site and keep the student roles.

    1. POST with no filters to read the facet list and find Israel's ID(s).
    2. POST again filtered to Israel, paging 20 at a time (Workday's max).
       Israel-only volume is small enough (a few hundred at most) to fetch in
       full, then filter titles locally — Workday's searchText also matches
       descriptions, so "intern" returns many senior roles anyway.
    """
    site = WORKDAY_SITES[label]
    api_url = site["api"]

    first = _workday_post(api_url, label, {"appliedFacets": {}, "limit": 20, "offset": 0, "searchText": ""})
    param, ids = _workday_israel_facet(first.get("facets", []))
    if not ids:
        print(f"[{label}] No Israel location facet found — no Israel postings right now?")
        return []

    postings: list[dict] = []
    total, offset = None, 0
    while total is None or offset < min(total, 1000):
        page = _workday_post(api_url, label, {
            "appliedFacets": {param: ids}, "limit": 20, "offset": offset, "searchText": "",
        })
        if total is None:
            total = page.get("total", 0)   # only reliable on the first page
        batch = page.get("jobPostings", [])
        if not batch:
            break
        postings.extend(batch)
        offset += len(batch)
        time.sleep(0.3)

    candidates = sum(1 for p in postings if _matches_words(p.get("title", ""), STUDENT_KEYWORDS, True))
    print(f"[{label}] {len(postings)} Israel posting(s) (facet {param}), {candidates} with student keywords in the title.")

    jobs = []
    for item in postings:
        path = item.get("externalPath", "")
        fields = item.get("bulletFields") or []
        req_id = fields[-1] if fields else path   # some sites put location first, ID last
        job = Job(
            job_id   = f"{site['id_prefix']}_{req_id}",
            title    = item.get("title", ""),
            company  = label,
            location = item.get("locationsText", "") or "Israel",
            url      = site["base"] + path,
            posted   = item.get("postedOn", ""),
        )
        if job.passes_title_filter() and job.check_requirements(
            lambda path=path: _workday_job_text(api_url, path)
        ):
            jobs.append(job)
    return jobs


def _workday_job_text(api_url: str, external_path: str) -> str:
    """Fetch one Workday posting's full description (HTML)."""
    detail_url = api_url[: -len("/jobs")] + external_path   # …/cxs/<tenant>/<site>/job/<loc>/<title>_<id>
    response = http("GET", detail_url, headers={"Accept": "application/json"})
    response.raise_for_status()
    return response.json().get("jobPostingInfo", {}).get("jobDescription", "")


def fetch_nvidia_jobs() -> list[Job]:
    return _workday_fetch("NVIDIA")


def fetch_paloalto_jobs() -> list[Job]:
    """Palo Alto Networks — includes former CyberArk roles after the acquisition."""
    return _workday_fetch("Palo Alto Networks")


def fetch_monday_jobs() -> list[Job]:
    """Fetch monday.com postings from their Ashby job board."""
    try:
        response = http("GET", MONDAY_ASHBY_URL, impersonate="chrome", timeout=20)
        response.raise_for_status()
        raw = response.json().get("jobs", [])
    except Exception as e:
        raise ScraperError(f"[monday.com] Request failed: {e}")

    jobs = []
    for item in raw:
        if not item.get("isListed", True):
            continue
        country = (((item.get("address") or {}).get("postalAddress") or {}).get("addressCountry") or "")
        locs = [item.get("location", "")] + [l.get("location", "") for l in item.get("secondaryLocations") or []]
        location = ", ".join(filter(None, locs))
        if country.lower() != "israel" and not any(kw in location.lower() for kw in ISRAEL_KEYWORDS):
            continue

        job = Job(
            job_id   = f"monday_{item.get('id', '')}",
            title    = item.get("title", ""),
            company  = "monday.com",
            location = location or "Israel",
            url      = item.get("jobUrl", ""),
            posted   = (item.get("publishedAt") or "")[:10],
        )
        # The job-board API already includes the full description.
        if job.passes_title_filter() and job.check_requirements(
            lambda item=item: item.get("descriptionPlain") or item.get("descriptionHtml") or ""
        ):
            jobs.append(job)
    return jobs


def fetch_google_jobs() -> list[Job]:
    """
    Fetch Google intern postings in Israel.

    The careers site renders results server-side and embeds them in the HTML
    as AF_initDataCallback({key: 'ds:1', data: [...]}). The data is
    [jobs, null, total, page_size]; each job is a positional array:
      [0] id  [1] title  [4] [null, qualifications_html]  [9] locations
    where each location is [display_name, [address], city, ..., country_code].
    """
    import re as _re

    jobs: list[Job] = []
    page, total = 1, None
    while page <= 10:
        try:
            response = http("GET", 
                GOOGLE_SEARCH_URL,
                params={"location": "Israel", "target_level": "INTERN_AND_APPRENTICE", "page": page},
                impersonate="chrome",
                timeout=20,
            )
            response.raise_for_status()
        except Exception as e:
            raise ScraperError(f"[Google] Request failed: {e}")

        m = _re.search(r"AF_initDataCallback\(\{key: 'ds:1'.*?data:(.*?), sideChannel: \{\}\}\);</script>",
                       response.text, _re.S)
        if not m:
            raise ScraperError("[Google] Job data (ds:1) not found in page — layout changed?")
        try:
            data = json.loads(m.group(1))
        except Exception as e:
            raise ScraperError(f"[Google] Failed to parse job data: {e}")

        entries = data[0] or []
        total   = data[2] if len(data) > 2 and isinstance(data[2], int) else len(entries)

        for entry in entries:
            try:
                job_id, title = entry[0], entry[1]
                locations = entry[9] or []
                location  = "; ".join(loc[0] for loc in locations if loc and loc[0])
                quals     = (entry[4] or [None, ""])[1] or ""
                duties    = (entry[3] or [None, ""])[1] or ""
            except (IndexError, TypeError) as e:
                print(f"[Google] Skipping unparseable entry: {e}")
                continue
            summary = _re.sub(r"\s+", " ", _re.sub(r"<[^>]+>", " ", quals)).strip()
            job = Job(
                job_id   = f"google_{job_id}",
                title    = title,
                company  = "Google",
                location = location,
                url      = GOOGLE_JOB_URL.format(id=job_id),
                summary  = summary[:400],
            )
            # Qualifications are already in the page data — no extra request.
            if job.is_in_israel() and job.passes_title_filter() and job.check_requirements(
                lambda quals=quals, duties=duties: quals + " " + duties
            ):
                jobs.append(job)

        if not entries or page * max(len(entries), 1) >= total:
            break
        page += 1
        time.sleep(0.5)

    print(f"[Google] {total} intern posting(s) in Israel before BSc/CS filtering.")
    return jobs


def fetch_meta_jobs() -> list[Job]:
    """
    Fetch Meta intern jobs in Israel using Playwright response interception.

    Meta's careers site uses a Relay/GraphQL API that requires DTSGInitialData
    and LSD tokens obtained from the page — impossible to call directly. We
    navigate to the pre-filtered URL and intercept the GraphQL response that
    the page fires during load.
    """
    from playwright.sync_api import sync_playwright
    import json as _json

    META_GQL_HINT = "metacareers.com/graphql"

    captured: list[tuple[str, str]] = []

    with sync_playwright() as p:
        browser = p.chromium.launch(
            headless=True,
            args=["--disable-blink-features=AutomationControlled"],
        )
        context = browser.new_context(
            user_agent=(
                "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
                "(KHTML, like Gecko) Chrome/136.0.0.0 Safari/537.36"
            )
        )
        page = context.new_page()
        page.add_init_script("Object.defineProperty(navigator, 'webdriver', {get: () => undefined})")

        def on_response(response):
            url = response.url
            if META_GQL_HINT in url and response.status == 200:
                try:
                    text = response.text()
                    if "job_search" in text:
                        captured.append((url, text))
                except Exception:
                    pass

        page.on("response", on_response)

        try:
            page.goto(META_PAGE_URL, wait_until="load", timeout=45000)
            page.wait_for_timeout(8000)   # let the GraphQL search requests finish
        except Exception as e:
            context.close()
            browser.close()
            raise ScraperError(f"[Meta] Page load failed: {e}")

        context.close()
        browser.close()

    if not captured:
        raise ScraperError("[Meta] No job-search GraphQL responses captured — page changed?")

    print(f"[Meta] Captured {len(captured)} responses")

    jobs = []
    for url, text in captured:
        print(f"[Meta] Response from {url[:100]} ({len(text)} bytes)")

        try:
            data = _json.loads(text)
        except Exception as e:
            print(f"[Meta] JSON parse failed: {e}. Sample: {repr(text[:200])}")
            continue

        # Search results live in data.job_search_with_featured_jobs_v2.all_jobs.
        # Ignore "featured_jobs" — those are global promos, not search results.
        payload = data.get("data", {}) if isinstance(data, dict) else {}
        search  = payload.get("job_search_with_featured_jobs_v2") or payload.get("job_search") or {}
        if "all_jobs" in search or "job_count" in search:
            results = search.get("all_jobs") or []
            if not results:
                continue
        else:
            results = search.get("results") or search.get("jobs") or []

        if not results and "job_search_filters" in payload:
            continue
        if not results:
            # Try to find any list with job-like objects
            def find_results(node, depth=0):
                if depth > 5:
                    return []
                if isinstance(node, list) and node and isinstance(node[0], dict) and "title" in node[0]:
                    return node
                if isinstance(node, dict):
                    for v in node.values():
                        found = find_results(v, depth + 1)
                        if found:
                            return found
                return []
            results = find_results(data)

        if not results:
            print(f"[Meta] Could not locate job list. Keys: {list(data.keys()) if isinstance(data, dict) else type(data)}")
            continue

        print(f"[Meta] Found {len(results)} raw job entries")

        for item in results:
            if not isinstance(item, dict):
                continue

            title    = item.get("title", "")
            locs     = item.get("locations")
            location = (
                item.get("location", "")
                or (", ".join(locs) if isinstance(locs, list) else "")
                or item.get("city", "")
            )
            if isinstance(location, dict):
                location = location.get("name", "") or location.get("city", "")
            job_id   = str(item.get("id", "") or item.get("req_id", ""))
            url      = item.get("url", "") or f"https://www.metacareers.com/jobs/{job_id}"
            posted   = item.get("created_time", "") or item.get("posted_date", "")

            job = Job(
                job_id   = f"meta_{job_id}",
                title    = title,
                company  = "Meta",
                location = location,
                url      = url,
                posted   = str(posted),
            )
            # The description isn't in the search data; fall back to the title.
            if job.is_in_israel() and job.passes_title_filter() and job.title_looks_cs():
                jobs.append(job)

    return jobs


# ── Persistence (seen-jobs tracking) ─────────────────────────────────────────

def load_seen_jobs() -> dict[str, str]:
    """
    Load seen job IDs from disk.

    Returns a dict mapping job_id → ISO date the job was last seen open.
    Entries not seen for SEEN_JOBS_EXPIRY_DAYS are dropped automatically.
    Migrates transparently from the old list format.
    """
    if not os.path.exists(SEEN_JOBS_FILE):
        return {}

    with open(SEEN_JOBS_FILE, "r") as f:
        data = json.load(f)

    # Migrate from old list-of-strings format
    if isinstance(data, list):
        today = date.today().isoformat()
        data = {job_id: today for job_id in data}

    cutoff = (date.today() - timedelta(days=SEEN_JOBS_EXPIRY_DAYS)).isoformat()
    return {job_id: seen_date for job_id, seen_date in data.items() if seen_date >= cutoff}


def load_requirements_cache() -> None:
    """Load cached stage-2 decisions, dropping entries not seen for SEEN_JOBS_EXPIRY_DAYS."""
    _REQUIREMENTS_CACHE.clear()
    if not os.path.exists(REQUIREMENTS_FILE):
        return
    try:
        with open(REQUIREMENTS_FILE) as f:
            data = json.load(f)
    except Exception as e:
        print(f"[Cache] Couldn't read {REQUIREMENTS_FILE}: {e}")
        return
    cutoff = (date.today() - timedelta(days=SEEN_JOBS_EXPIRY_DAYS)).isoformat()
    _REQUIREMENTS_CACHE.update({k: v for k, v in data.items() if v.get("seen", "") >= cutoff})


def save_requirements_cache() -> None:
    with open(REQUIREMENTS_FILE, "w") as f:
        json.dump(_REQUIREMENTS_CACHE, f, indent=1)


def save_seen_jobs(seen: dict[str, str]) -> None:
    """Persist the seen-job dict to disk."""
    with open(SEEN_JOBS_FILE, "w") as f:
        json.dump(seen, f, indent=2)


# ── Notifications ────────────────────────────────────────────────────────────

def _format_bullets(summary: str, max_bullets: int = 4, max_len: int = 80) -> str:
    """
    Convert a raw qualifications string into a short bullet-point list.

    Splits on common delimiters (hyphens, semicolons, newlines), takes the
    first max_bullets non-empty items, and trims each to max_len characters.

    Args:
        summary:     Raw qualifications text.
        max_bullets: Maximum number of bullet points to return.
        max_len:     Maximum character length per bullet.

    Returns:
        A string of bullet points separated by newlines, e.g. "• ...\n• ..."
    """
    import re as _re

    # Split on common list delimiters
    parts = _re.split(r"\s*[-•]\s+|\n|;\s*", summary)
    bullets = []
    for part in parts:
        part = part.strip()
        # Skip very short fragments, headers like "Required Qualifications", etc.
        if len(part) < 15 or part.lower() in ("required qualifications", "qualifications"):
            continue
        # Trim long items
        trimmed = part[:max_len] + "…" if len(part) > max_len else part
        bullets.append(f"• {trimmed}")
        if len(bullets) >= max_bullets:
            break

    return "\n".join(bullets)

def send_telegram_message(text: str, silent: bool = False) -> bool:
    """
    Send a message to your Telegram chat via the bot. Returns True on success.

    Uses HTML formatting. If Telegram rejects the HTML (400), retries once as
    plain text so the content still gets through.
    """
    url = f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage"
    payload = {
        "chat_id": TELEGRAM_CHAT_ID,
        "text": text,
        "parse_mode": "HTML",
        "disable_web_page_preview": True,
        "disable_notification": silent,
    }
    try:
        response = http("POST", url, json=payload, timeout=15)
        if response.status_code == 400:
            print(f"[Telegram] HTML rejected ({response.text[:200]}); resending as plain text.")
            import re as _re
            payload.pop("parse_mode")
            payload["text"] = html.unescape(_re.sub(r"<[^>]+>", "", text))
            response = http("POST", url, json=payload, timeout=15)
        response.raise_for_status()
        return True
    except Exception as e:
        print(f"[Telegram] Failed to send message: {e}")
        return False


def send_long_message(lines: list[str], silent: bool = False) -> bool:
    """Send lines as one or more messages, splitting on line boundaries under Telegram's size limit."""
    chunks, current = [], ""
    for line in lines:
        line = line[:TELEGRAM_MAX_LEN]
        if current and len(current) + len(line) + 1 > TELEGRAM_MAX_LEN:
            chunks.append(current)
            current = line.lstrip("\n")
        else:
            current = f"{current}\n{line}" if current else line
    if current:
        chunks.append(current)
    ok = True
    for chunk in chunks:
        ok = send_telegram_message(chunk, silent=silent) and ok
    return ok


def esc(text: str) -> str:
    """Escape text for Telegram HTML (job titles like "R&D Intern" would otherwise break it)."""
    return html.escape(text or "", quote=True)


def _job_link(job: "Job") -> str:
    return f'• <a href="{esc(job.url)}">{esc(job.title)}</a>'


def notify_new_jobs(new_jobs: list[Job]) -> set[str]:
    """
    Send a Telegram alert for each new job, and print a summary to the terminal.

    Each job gets its own message so your phone shows a clear, readable notification.
    Also prints to the terminal so you can see what was sent when running locally.

    Args:
        new_jobs: Jobs that have not been reported in a previous run.

    Returns:
        IDs of the jobs whose alert was delivered. Jobs whose alert failed are
        left out so they get retried on the next run instead of being lost.
    """
    sent: set[str] = set()
    if not new_jobs:
        print("No new student jobs found.")
        return sent

    print(f"\n{'='*60}")
    print(f"  {len(new_jobs)} NEW STUDENT JOB(S) FOUND")
    print(f"{'='*60}\n")

    RESET = "\033[0m"

    for job in new_jobs:
        color, emoji = job.freshness_indicator()
        days         = job.age_in_days()
        age_label    = f"{days} days ago" if days is not None else "unknown date"

        # Terminal output — job title is colored by freshness
        print(f"  Company  : {job.company}")
        print(f"  Title    : {color}{job.title}{RESET}")
        print(f"  Location : {job.location}")
        print(f"  Degree   : {job.degree_label()}")
        print(f"  Posted   : {color}{job.posted} ({age_label}){RESET}")
        if job.summary:
            print(f"  Summary  : {job.summary[:200]}")
        print(f"  Link     : {job.url}")
        print(f"  {'-'*56}")

        # Build requirements block — formatted as bullet points
        if job.summary:
            bullets = _format_bullets(job.summary)
            summary_block = f"\n\n📋 <b>Requirements:</b>\n{esc(bullets)}" if bullets else ""
        else:
            summary_block = ""

        # Telegram message — concise, bullet-formatted
        message = (
            f"{emoji} <b>{esc(job.company)} — {esc(job.title)}</b>\n"
            f"📍 {esc(job.location)}\n"
            f"🎓 {esc(job.degree_label())}\n"
            f"📅 {esc(job.posted)} <i>({age_label})</i>"
            f"{summary_block}\n\n"
            f"🔗 <a href=\"{esc(job.url)}\">View Job</a>"
        )
        if send_telegram_message(message):
            sent.add(job.job_id)

    return sent


# ── Bot commands ─────────────────────────────────────────────────────────────

def _load_telegram_offset() -> int:
    if not os.path.exists(TELEGRAM_OFFSET_FILE):
        return 0
    with open(TELEGRAM_OFFSET_FILE) as f:
        return json.load(f).get("offset", 0)


def _save_telegram_offset(offset: int) -> None:
    with open(TELEGRAM_OFFSET_FILE, "w") as f:
        json.dump({"offset": offset}, f)


def _load_notify_settings() -> dict:
    if not os.path.exists(NOTIFY_SETTINGS_FILE):
        return {"notify_success": False}
    with open(NOTIFY_SETTINGS_FILE) as f:
        return json.load(f)


def _save_notify_settings(settings: dict) -> None:
    with open(NOTIFY_SETTINGS_FILE, "w") as f:
        json.dump(settings, f)


def get_pending_commands() -> list[str]:
    """
    Poll getUpdates for any bot messages sent since the last run.
    Returns a deduplicated list of command strings (e.g. ["/list", "/stats"]).
    """
    offset = _load_telegram_offset()
    url = f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/getUpdates"
    try:
        r = http("GET", url, params={"offset": offset, "timeout": 0}, timeout=10, impersonate="chrome")
        data = r.json()
    except Exception as e:
        print(f"[Telegram] getUpdates failed: {e}")
        return []

    commands = []
    max_id = offset
    for update in data.get("result", []):
        update_id = update["update_id"]
        max_id = max(max_id, update_id)
        message = update.get("message") or {}
        text = message.get("text", "")
        chat_id = str((message.get("chat") or {}).get("id", ""))
        if chat_id != str(TELEGRAM_CHAT_ID):
            if text.startswith("/"):
                print(f"[Bot] Ignoring {text.split()[0]!r} from unknown chat {chat_id}")
            continue
        if text.startswith("/"):
            cmd = text.split()[0].lower().split("@")[0]  # strip /cmd@botname
            if cmd not in commands:
                commands.append(cmd)

    if max_id >= offset:
        _save_telegram_offset(max_id + 1)

    return commands


def send_list(all_jobs: list[Job]) -> None:
    """Reply to /list with all currently open student roles grouped by company."""
    if not all_jobs:
        send_telegram_message("📋 No open student roles found right now.")
        return

    by_company: dict[str, list[Job]] = {}
    for job in all_jobs:
        by_company.setdefault(job.company, []).append(job)

    lines = [f"📋 <b>Open student roles ({len(all_jobs)} total)</b>"]
    for company, jobs in sorted(by_company.items()):
        lines.append(f"\n<b>{esc(company)}</b>")
        lines.extend(_job_link(job) for job in jobs)

    send_long_message(lines)


def send_stats(all_jobs: list[Job]) -> None:
    """Reply to /stats with a per-company count of open roles."""
    if not all_jobs:
        send_telegram_message("📊 No open student roles found right now.")
        return

    by_company: dict[str, int] = {}
    for job in all_jobs:
        by_company[job.company] = by_company.get(job.company, 0) + 1

    lines = ["📊 <b>Open roles by company</b>\n"]
    for company, count in sorted(by_company.items(), key=lambda x: -x[1]):
        lines.append(f"• {esc(company)}: {count}")
    lines.append(f"\n<b>Total: {len(all_jobs)}</b>")

    send_telegram_message("\n".join(lines))


# ── Weekly digest ─────────────────────────────────────────────────────────────

def send_weekly_digest(all_jobs: list[Job]) -> bool:
    """Send a silent Sunday morning summary of all currently open roles."""
    if not all_jobs:
        return send_telegram_message("📋 <b>Weekly digest</b>\n\nNo open student roles this week.", silent=True)

    by_company: dict[str, list[Job]] = {}
    for job in all_jobs:
        by_company.setdefault(job.company, []).append(job)

    lines = [f"📋 <b>Weekly digest — {len(all_jobs)} open role(s)</b>"]
    for company, jobs in sorted(by_company.items()):
        lines.append(f"\n<b>{esc(company)}</b>")
        lines.extend(_job_link(job) for job in jobs)

    return send_long_message(lines, silent=True)


# ── Scraper health ───────────────────────────────────────────────────────────

def _load_health() -> dict[str, int]:
    if not os.path.exists(SCRAPER_HEALTH_FILE):
        return {}
    try:
        with open(SCRAPER_HEALTH_FILE) as f:
            return json.load(f)
    except Exception:
        return {}


def update_scraper_health(failures: dict[str, str], succeeded: list[str]) -> None:
    """
    Track consecutive failures per scraper and alert on sustained breakage.

    A single failed run is usually a blip, so we only warn once a scraper has
    failed SCRAPER_FAILURE_ALERT_THRESHOLD runs in a row, and send a single
    "recovered" note when it starts working again. This is what keeps a site
    redesign from silently turning a scraper into a permanent "0 jobs".
    """
    health = _load_health()

    for name, error in failures.items():
        count = health.get(name, 0) + 1
        health[name] = count
        if count == SCRAPER_FAILURE_ALERT_THRESHOLD:
            send_telegram_message(
                f"⚠️ <b>{esc(name)}</b> has failed {count} runs in a row — it may need fixing.\n"
                f"<code>{esc(error[:300])}</code>"
            )

    for name in succeeded:
        if health.get(name, 0) >= SCRAPER_FAILURE_ALERT_THRESHOLD:
            send_telegram_message(f"✅ <b>{esc(name)}</b> is working again.", silent=True)
        health.pop(name, None)

    with open(SCRAPER_HEALTH_FILE, "w") as f:
        json.dump(health, f, indent=2)


# ── Main ─────────────────────────────────────────────────────────────────────

SCRAPERS = {
    "Amazon":             fetch_amazon_jobs,
    "Microsoft":          fetch_microsoft_jobs,
    "Apple":              fetch_apple_jobs,
    "Google":             fetch_google_jobs,
    "Meta":               fetch_meta_jobs,
    "NVIDIA":             fetch_nvidia_jobs,
    "Palo Alto Networks": fetch_paloalto_jobs,
    "monday.com":         fetch_monday_jobs,
}


def run_all_scrapers() -> tuple[list[Job], dict[str, str], list[str]]:
    """
    Run every scraper.

    Returns (jobs, failures, succeeded) where failures maps scraper name to the
    error message. A scraper that returns 0 jobs counts as succeeded — only an
    exception (network error, changed page layout) counts as a failure.
    """
    all_jobs: list[Job] = []
    failures: dict[str, str] = {}
    succeeded: list[str] = []

    for name, scraper in SCRAPERS.items():
        try:
            company_jobs = scraper()
            # Some sites list one posting once per location (e.g. Apple) — keep one.
            unique: dict[str, Job] = {}
            for job in company_jobs:
                unique.setdefault(job.job_id, job)
            company_jobs = list(unique.values())
            print(f"[{name}] Found {len(company_jobs)} student role(s).")
            all_jobs.extend(company_jobs)
            succeeded.append(name)
        except Exception as e:
            print(f"[{name}] FAILED: {e}")
            failures[name] = str(e)

    return all_jobs, failures, succeeded


def main():
    """Entry point — run scrapers, report new jobs, handle bot commands and weekly digest."""
    os.makedirs(STATE_DIR, exist_ok=True)
    print("Checking for new student job postings...\n")

    commands = get_pending_commands()
    if commands:
        print(f"[Bot] Pending commands: {commands}")

    notify_settings = _load_notify_settings()

    if "/mute" in commands:
        notify_settings["notify_success"] = False
        _save_notify_settings(notify_settings)
        send_telegram_message("🔕 Success notifications muted. Send /unmute to re-enable.")
        print("[Bot] Success notifications muted.")
    if "/unmute" in commands:
        notify_settings["notify_success"] = True
        _save_notify_settings(notify_settings)
        send_telegram_message("🔔 Success notifications enabled.")
        print("[Bot] Success notifications unmuted.")

    # Cold start: no seen-jobs file (first run ever, or the GitHub Actions cache
    # expired after 7+ days without runs). Mark everything currently open as seen
    # and send one summary instead of an alert per job.
    cold_start = not os.path.exists(SEEN_JOBS_FILE)
    seen = load_seen_jobs()
    load_requirements_cache()
    all_jobs, failures, succeeded = run_all_scrapers()

    update_scraper_health(failures, succeeded)
    save_requirements_cache()

    if "/list" in commands:
        send_list(all_jobs)
    if "/stats" in commands:
        send_stats(all_jobs)

    new_jobs = [j for j in all_jobs if j.job_id not in seen]
    if cold_start:
        if not succeeded:
            # Nothing worked — don't create the file, or the next run would
            # treat every open role as new.
            print("[Cold start] All scrapers failed; staying in cold-start mode.")
            return
        print(f"[Cold start] Seeding {len(all_jobs)} job(s) as seen without alerting.")
        companies = len({j.company for j in all_jobs})
        broken = f"\n⚠️ Not working right now: {esc(', '.join(failures))}" if failures else ""
        sent_ok = send_telegram_message(
            "🔄 <b>Job alerts are back online</b>\n"
            f"Watching {len(SCRAPERS)} companies; {len(all_jobs)} matching role(s) open "
            f"right now across {companies} of them.\n"
            "You'll get an alert for each new posting from here on. Send /list to see current ones."
            f"{broken}"
        )
        if not sent_ok:
            print("[Cold start] Couldn't send the summary; will try again next run.")
            return
        delivered = {j.job_id for j in all_jobs}
    else:
        delivered = notify_new_jobs(new_jobs)

    # Weekly digest — Sunday from 10:00 Israel time. Tracked by date rather than
    # an exact hour, because GitHub often starts scheduled runs late.
    now_il = datetime.now(ISRAEL_TZ)
    today_il = now_il.date().isoformat()
    if (now_il.weekday() == 6 and now_il.hour >= 10
            and notify_settings.get("last_digest") != today_il):
        print("[Digest] Sending weekly digest...")
        if send_weekly_digest(all_jobs):
            notify_settings["last_digest"] = today_il
            _save_notify_settings(notify_settings)

    # Persist seen jobs. Every job still open gets today's date ("last seen"),
    # so long-running postings don't expire and get re-alerted. New jobs are
    # only recorded once their alert was actually delivered.
    today = date.today().isoformat()
    for job in all_jobs:
        if job.job_id in seen or job.job_id in delivered:
            seen[job.job_id] = today
    save_seen_jobs(seen)

    # Silent success ping — off by default, turned on with /unmute
    if notify_settings.get("notify_success", False):
        send_telegram_message("✅ Scraper ran successfully", silent=True)


if __name__ == "__main__":
    main()
