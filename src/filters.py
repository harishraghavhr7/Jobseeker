"""Post-fetch filtering for fresher, intern, and remote job postings."""

from datetime import date
import logging
import re
from typing import Iterable

from dateutil import parser as date_parser

from src.models import JobPosting

logger = logging.getLogger(__name__)

FRESHER_NATIVE_SOURCES = (
    "internshala.com",
    "freshersworld.com",
    "unstop.com",
)

SENIOR_TITLE_RE = re.compile(
    r"\b(senior|sr\.?|lead|staff|principal|architect|manager|director|head|vp|chief|iii|iv|tech lead|team lead)\b",
    re.IGNORECASE,
)

# Matches explicit experience requirements like "2+ years", "3-5 yrs", "2 to 4 years".
EXPERIENCE_YEARS_RE = re.compile(
    r"\b(\d{1,2})\s*\+?\s*(?:-\s*\d{1,2}\s*|to\s+\d{1,2}\s*)?(?:years?|yrs?)\b",
    re.IGNORECASE,
)

POSITIVE_SIGNALS = (
    "intern",
    "internship",
    "fresher",
    "freshers",
    "trainee",
    "graduate",
    "entry level",
    "entry-level",
    "junior",
    "jr.",
    "apprentice",
    "0-1",
    "0-2",
    "0 years",
    "0 yrs",
    "no experience",
    "new grad",
    "2025 batch",
    "2026 batch",
    "2027 batch",
)

REMOTE_SIGNALS = (
    "remote",
    "work from home",
    "wfh",
    "anywhere",
    "telecommute",
)

# Collective / search-result title patterns (e.g. "241 AI intern jobs in India", "44 ML Internships in ...")
AGGREGATOR_TITLE_RE = re.compile(
    r"(^\s*[\d,]+\s+.*\b(?:jobs?|internships?)\b|\b(?:jobs|internships)\s+in\b)",
    re.IGNORECASE,
)

# URL path/query patterns that represent search/category listing pages rather than a single job application.
AGGREGATOR_URL_PATTERNS = (
    "/job-search/",
    "/search-jobs/",
    "/role/",
    "-srch_",
    "/job/jobs.htm",
    "-jobs-in-",
    "?page=",
    "&page=",
)

# Domain-specific collective listing prefixes (exact path prefixes that are never single postings).
AGGREGATOR_DOMAIN_PATHS = (
    ("glassdoor.", "/job/"),
    ("internshala.com", "/internships/"),
    ("wellfound.com", "/role/"),
    ("shine.com", "/job-search/"),
    ("foundit.in", "/search/"),
    ("cutshort.io", "/jobs/"),
    ("hirist.tech", "/c/"),
    ("hirist.tech", "/k/"),
    ("timesjobs.com", "/candidate/jobsearch"),
    ("freshersworld.com", "/jobs/jobsearch"),
)


def is_individual_posting(title: str, url: str) -> bool:
    """Return True if the result looks like an individual job opening, not a collective search page."""
    title_s = (title or "").strip()
    url_l = (url or "").strip().lower()

    if AGGREGATOR_TITLE_RE.search(title_s):
        return False

    if any(pat in url_l for pat in AGGREGATOR_URL_PATTERNS):
        return False

    for domain_part, path_part in AGGREGATOR_DOMAIN_PATHS:
        if domain_part in url_l and path_part in url_l:
            return False

    # apna.co listing pages look like /jobs/<slug>-jobs-in-<city> without a specific job ID
    if "apna.co/jobs/" in url_l and "-jobs-" in url_l:
        return False

    return True


def is_remote_job(
    title: str,
    location: str,
    description: str = "",
    is_remote_flag: bool = False,
) -> bool:
    """Return True if the posting indicates remote or work-from-home eligibility."""
    if is_remote_flag:
        return True
    combined = f"{title} {location} {description}".lower()
    return any(sig in combined for sig in REMOTE_SIGNALS)


def is_fresher_or_intern(
    title: str,
    description: str = "",
    source: str = "",
    job_type: str = "",
    job_level: str = "",
    max_years: int = 1,
    require_positive_signal: bool = True,
) -> bool:
    """Return True if the posting matches fresher/intern criteria and has no senior signals."""
    title_l = (title or "").lower()
    desc_l = (description or "").lower()
    source_l = (source or "").lower()
    job_type_l = (job_type or "").lower()
    job_level_l = (job_level or "").lower()

    if SENIOR_TITLE_RE.search(title_l):
        return False

    combined = f"{title_l} {desc_l}"
    for match in EXPERIENCE_YEARS_RE.finditer(combined):
        min_years = int(match.group(1))
        # Ignore large numbers like "25 years in business" that are company history, not role exp.
        if max_years < min_years <= 15:
            return False

    if not require_positive_signal:
        return True

    if any(native in source_l for native in FRESHER_NATIVE_SOURCES):
        return True
    if "intern" in job_type_l or "intern" in job_level_l or "entry" in job_level_l:
        return True

    return any(sig in combined for sig in POSITIVE_SIGNALS)


RELATIVE_AGE_RE = re.compile(
    r"\b(\d+)\s*(minute|hour|day|week|month|year)s?\s+ago\b",
    re.IGNORECASE,
)


def is_within_max_age(date_posted: str, max_age_days: int = 7) -> bool:
    """Return True if date_posted is empty/recent or within max_age_days; False if older."""
    raw = (date_posted or "").strip()
    if not raw:
        return True

    low = raw.lower()
    if low in ("today", "just posted") or low.startswith("in "):
        return True
    if low == "yesterday":
        return max_age_days >= 1

    rel = RELATIVE_AGE_RE.search(low)
    if rel:
        val = int(rel.group(1))
        unit = rel.group(2).lower()
        days = {
            "minute": 0,
            "hour": 0,
            "day": val,
            "week": val * 7,
            "month": val * 30,
            "year": val * 365,
        }.get(unit, 0)
        return days <= max_age_days

    normalized = re.sub(r"\bSept\b", "Sep", raw, flags=re.IGNORECASE)
    try:
        parsed_date = date_parser.parse(normalized, fuzzy=True).date()
    except (ValueError, TypeError, OverflowError):
        return True

    age_days = (date.today() - parsed_date).days
    return age_days <= max_age_days


NOISE_ROLE_TITLE_RE = re.compile(
    r"\b(marketing|sales|hr|human resources|recruiter|content writer|copywriter|graphic designer|"
    r"video editor|business development|customer experience|customer support|accountant|finance|"
    r"data entry|telecaller|operations|ui/ux|product manager|project manager|qa|tester|hardware|"
    r"embedded|mechanical|electrical|civil)\b",
    re.IGNORECASE,
)

DEFAULT_ALLOWED_ROLE_KEYWORDS = (
    "ai",
    "artificial intelligence",
    "genai",
    "generative ai",
    "agentic",
    "ai agent",
    "llm",
    "nlp",
    "deep learning",
    "computer vision",
    "machine learning",
    "ml",
    "mlops",
    "software engineer",
    "software developer",
    "software engineering",
    "sde",
    "swe",
)


def matches_target_role(
    title: str,
    allowed_keywords: Iterable[str] | None = None,
) -> bool:
    """Return True if the job title matches one of the target AI/Agentic AI/ML/Software roles."""
    title_s = (title or "").strip()
    if not title_s or NOISE_ROLE_TITLE_RE.search(title_s):
        return False

    keywords = [kw.strip() for kw in (allowed_keywords or DEFAULT_ALLOWED_ROLE_KEYWORDS) if kw and kw.strip()]
    if not keywords:
        return True

    pattern = re.compile(
        r"\b(?:" + "|".join(re.escape(kw) for kw in keywords) + r")\b",
        re.IGNORECASE,
    )
    return bool(pattern.search(title_s))


def filter_fresher_intern_jobs(
    jobs: list[JobPosting],
    max_years: int = 1,
    require_positive_signal: bool = True,
    individual_only: bool = True,
    max_age_days: int | None = 7,
    allowed_role_keywords: Iterable[str] | None = None,
) -> list[JobPosting]:
    """Filter postings to recent, individual fresher/intern roles in target roles."""
    kept: list[JobPosting] = []
    for job in jobs:
        if max_age_days is not None and not is_within_max_age(job.date_posted, max_age_days=max_age_days):
            continue

        if individual_only and not is_individual_posting(job.title, job.url):
            continue

        if allowed_role_keywords is not None and not matches_target_role(job.title, allowed_role_keywords):
            continue

        if not is_fresher_or_intern(
            title=job.title,
            description=job.description,
            source=job.source,
            job_type=job.job_type,
            job_level=job.job_level,
            max_years=max_years,
            require_positive_signal=require_positive_signal,
        ):
            continue

        if is_remote_job(
            title=job.title,
            location=job.location,
            description=job.description,
            is_remote_flag=job.is_remote,
        ):
            job.is_remote = True
            loc = (job.location or "").strip()
            if "remote" not in loc.lower():
                job.location = f"{loc} (Remote)" if loc else "Remote"

        kept.append(job)

    logger.info(
        "Fresher/intern filter kept %d of %d postings.",
        len(kept),
        len(jobs),
    )
    return kept
