"""5-Stage HR Contact Discovery Pipeline.

Stages:
1. identify_company: Resolve clean brand name, official website, and LinkedIn company page.
2. search_recruiters: Query public sources for recruiters, talent acquisition, and job posters.
3. verify_contacts: Verify current company & role; prioritize job posters over general HR.
4. extract_public_work_details: Extract LinkedIn URL and explicitly published recruiting emails (never guess).
5. store_evidence: Persist source URL, date checked, confidence level, and link to application.
"""

from dataclasses import dataclass
from datetime import datetime, timezone
import html
import logging
import os
import re
from typing import Callable
from urllib.parse import unquote, urlparse
import requests

from src.storage import JobStorage

logger = logging.getLogger(__name__)

SERPER_ENDPOINT = "https://google.serper.dev/search"
DDG_HTML_ENDPOINT = "https://html.duckduckgo.com/html/"

GENERIC_COMPANIES = {"", "see posting", "unknown", "unknown company", "n/a", "none"}
GENERIC_LOCATIONS = {"", "india", "remote", "worldwide", "anywhere"}

COMPANY_NOISE_SUFFIXES = (
    "ai innovation lab",
    "innovation lab",
    "technologies",
    "technology",
    "solutions",
    "services",
    "systems",
    "private limited",
    "pvt ltd",
    "pvt. ltd.",
    "limited",
    "ltd",
    "inc",
    "llc",
    "corp",
    "labs",
)

NON_OFFICIAL_DOMAINS = (
    "linkedin.com",
    "indeed.com",
    "glassdoor.",
    "naukri.com",
    "wellfound.com",
    "internshala.com",
    "unstop.com",
    "foundit.in",
    "shine.com",
    "timesjobs.com",
    "instahyre.com",
    "cutshort.io",
    "hirist.tech",
    "ambitionbox.com",
    "tracxn.com",
    "crunchbase.com",
    "zaubacorp.com",
    "wikipedia.org",
    "facebook.com",
    "instagram.com",
    "youtube.com",
    "x.com",
    "twitter.com",
)

HR_ROLE_KEYWORDS = (
    "recruiter",
    "recruiting",
    "recruitment",
    "talent acquisition",
    "talent partner",
    "human resources",
    "people operations",
    "people partner",
    "staffing",
    "campus",
    "university",
    "hr ",
    " hr",
    "hrbp",
    "head of people",
)

LEADERSHIP_KEYWORDS = (
    "founder",
    "co-founder",
    "cofounder",
    "ceo",
    "cto",
    "vp of engineering",
    "head of engineering",
    "head of ai",
    "engineering manager",
    "hiring manager",
)

HIRING_POST_KEYWORDS = (
    "hiring",
    "we are hiring",
    "we're hiring",
    "looking for",
    "join our team",
    "open role",
    "openings",
    "apply now",
    "dm me",
    "reach out",
)

EMAIL_REGEX = re.compile(r"\b[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}\b")


@dataclass
class CompanyIdentity:
    """Resolved company identity used to anchor and disambiguate HR searches."""

    raw_name: str
    clean_name: str
    brand_name: str
    location_hint: str
    website: str = ""
    website_domain: str = ""
    linkedin_url: str = ""


@dataclass
class VerifiedCandidate:
    """Verified public contact candidate with priority score and confidence level."""

    name: str
    job_title: str
    company: str
    linkedin_url: str
    source_url: str
    score: int
    confidence_level: str  # "confirmed_hiring_contact" | "potential_lead"
    is_job_poster: bool = False


SearchFn = Callable[[str], list[dict]]


def _search_duckduckgo_html(query: str) -> list[dict]:
    resp = requests.post(
        DDG_HTML_ENDPOINT,
        data={"q": query},
        headers={
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
            )
        },
        timeout=15,
    )
    resp.raise_for_status()
    body = resp.text
    results: list[dict] = []
    blocks = re.findall(
        r'<a[^>]*class="result__a"[^>]*href="([^"]+)"[^>]*>(.*?)</a>.*?'
        r'(?:<a[^>]*class="result__snippet"[^>]*>(.*?)</a>)?',
        body,
        flags=re.DOTALL | re.IGNORECASE,
    )
    for href, raw_t, raw_s in blocks[:10]:
        clean_t = html.unescape(re.sub(r"<[^>]+>", "", raw_t)).strip()
        clean_s = html.unescape(re.sub(r"<[^>]+>", "", raw_s or "")).strip()
        results.append({"url": href, "title": clean_t, "snippet": clean_s})
    return results


def default_public_search(query: str) -> list[dict]:
    """Run a public web search via Serper.dev (with retries) or DuckDuckGo HTML fallback."""
    import time

    serper_key = os.getenv("SERPER_API_KEY", "").strip()
    if serper_key:
        last_exc: Exception | None = None
        for attempt in range(3):
            try:
                resp = requests.post(
                    SERPER_ENDPOINT,
                    headers={"X-API-KEY": serper_key, "Content-Type": "application/json"},
                    json={"q": query, "gl": "in", "num": 8},
                    timeout=15,
                )
                resp.raise_for_status()
                data = resp.json()
                return [
                    {
                        "url": str(item.get("link") or "").strip(),
                        "title": str(item.get("title") or "").strip(),
                        "snippet": str(item.get("snippet") or "").strip(),
                    }
                    for item in data.get("organic", [])
                ]
            except Exception as exc:
                last_exc = exc
                time.sleep(0.6 * (attempt + 1))
        logger.warning("Serper failed after retries (%s); falling back to DuckDuckGo.", last_exc)

    return _search_duckduckgo_html(query)


def clean_company_name(raw_company: str, fallback_location: str = "") -> tuple[str, str, str]:
    """Split trailing ', City' and derive (clean_name, brand_name, location_hint)."""
    raw = (raw_company or "").strip()
    location_hint = (fallback_location or "").strip()

    if "," in raw:
        left, right = raw.rsplit(",", 1)
        if len(right.strip().split()) <= 3 and len(left.strip()) >= 2:
            raw = left.strip()
            if not location_hint or location_hint.lower() in GENERIC_LOCATIONS:
                location_hint = right.strip()

    clean = re.sub(r"\s+", " ", raw).strip()
    brand = clean
    low = clean.lower()
    for suffix in COMPANY_NOISE_SUFFIXES:
        if low.endswith(" " + suffix):
            candidate = clean[: -(len(suffix) + 1)].strip(" ,-")
            if len(candidate) >= 2:
                brand = candidate
                break

    return clean, brand, location_hint


def normalize_linkedin_profile_url(url: str) -> str | None:
    """Normalize a public LinkedIn /in/<slug> URL, or return None if not a personal profile."""
    if not url:
        return None
    raw = url.strip()
    if "uddg=" in raw:
        match = re.search(r"uddg=([^&]+)", raw)
        if match:
            raw = unquote(match.group(1))

    parsed = urlparse(raw)
    host = (parsed.netloc or "").lower()
    if "linkedin.com" not in host:
        return None

    path = parsed.path.rstrip("/")
    match = re.match(r"^/in/([A-Za-z0-9\-_%]+)$", path)
    if not match:
        return None
    return f"https://www.linkedin.com/in/{match.group(1).lower()}"


def normalize_linkedin_company_url(url: str) -> str | None:
    """Normalize a public LinkedIn /company/<slug> URL."""
    if not url:
        return None
    parsed = urlparse(url.strip())
    if "linkedin.com" not in (parsed.netloc or "").lower():
        return None
    match = re.match(r"^/company/([A-Za-z0-9\-_%]+)", parsed.path.rstrip("/"))
    if not match:
        return None
    return f"https://www.linkedin.com/company/{match.group(1).lower()}"


def _is_official_website(url: str, brand_name: str) -> bool:
    parsed = urlparse(url)
    host = (parsed.netloc or "").lower().replace("www.", "")
    if not host or any(bad in host for bad in NON_OFFICIAL_DOMAINS):
        return False
    brand_slug = re.sub(r"[^a-z0-9]", "", brand_name.lower())
    return bool(brand_slug and brand_slug in re.sub(r"[^a-z0-9]", "", host))


# ---------------------------------------------------------------------------
# Stage 1: Identify Company
# ---------------------------------------------------------------------------
def identify_company(
    company_raw: str,
    location: str,
    search_fn: SearchFn,
) -> CompanyIdentity:
    """Find the company's official website and LinkedIn company page."""
    clean_name, brand_name, loc_hint = clean_company_name(company_raw, location)
    identity = CompanyIdentity(
        raw_name=company_raw,
        clean_name=clean_name,
        brand_name=brand_name,
        location_hint=loc_hint,
    )

    city = loc_hint.split(",")[0].strip() if loc_hint and loc_hint.lower() not in GENERIC_LOCATIONS else ""
    web_query = f'"{brand_name}" official website {city}'.strip()
    li_query = f'"{brand_name}" site:linkedin.com/company {city}'.strip()

    try:
        for item in search_fn(web_query):
            url = item.get("url", "")
            if _is_official_website(url, brand_name):
                parsed = urlparse(url)
                identity.website = f"{parsed.scheme}://{parsed.netloc}"
                identity.website_domain = parsed.netloc.lower().replace("www.", "")
                break
    except Exception as exc:
        logger.warning("Stage 1 website lookup failed for %s: %s", brand_name, exc)

    try:
        for item in search_fn(li_query):
            li_url = normalize_linkedin_company_url(item.get("url", ""))
            if not li_url:
                continue
            text = f"{item.get('title', '')} {item.get('snippet', '')}".lower()
            if brand_name.lower() in text:
                if not city or city.lower() in text or not identity.linkedin_url:
                    identity.linkedin_url = li_url
                    if city and city.lower() in text:
                        break
    except Exception as exc:
        logger.warning("Stage 1 LinkedIn company lookup failed for %s: %s", brand_name, exc)

    return identity


# ---------------------------------------------------------------------------
# Stage 2: Search for Recruiters & Job Posters
# ---------------------------------------------------------------------------
def _shorten_job_title(job_title: str) -> str:
    cleaned = re.sub(r"\(.*?\)", "", job_title or "").strip()
    words = [w for w in cleaned.split() if w.lower() not in {"-", "|", "at", "in"}]
    return " ".join(words[:4]) or "Engineer"


def search_recruiters(
    identity: CompanyIdentity,
    job_title: str,
    location: str,
    search_fn: SearchFn,
) -> list[dict]:
    """Run targeted queries for recruiters, talent acquisition, job posters, and recruiting emails."""
    brand = identity.brand_name
    role_short = _shorten_job_title(job_title)
    city = (
        identity.location_hint.split(",")[0].strip()
        if identity.location_hint and identity.location_hint.lower() not in GENERIC_LOCATIONS
        else ""
    )

    queries = [
        f'"{brand}" "recruiter" site:linkedin.com/in',
        f'"{brand}" "talent acquisition" site:linkedin.com/in',
        f'"{brand}" "{role_short}" hiring',
        f'"{brand}" ("HR" OR "human resources" OR "people" OR "founder") site:linkedin.com/in',
    ]
    if city:
        queries.append(f'"{brand}" ("recruiter" OR "talent acquisition" OR "HR") "{city}" site:linkedin.com/in')
    if identity.website_domain:
        queries.append(f'site:{identity.website_domain} ("careers" OR "hiring" OR "recruiter" OR "hr") email')
    else:
        queries.append(f'"{brand}" ("careers@" OR "hr@" OR "jobs@" OR "talent@")')

    all_results: list[dict] = []
    errors: list[str] = []

    for q in queries:
        try:
            items = search_fn(q)
            for item in items:
                item["_query"] = q
            all_results.extend(items)
        except Exception as exc:
            logger.warning("Stage 2 query failed (%s): %s", q, exc)
            errors.append(str(exc))

    if not all_results and errors:
        raise RuntimeError("; ".join(errors))

    return all_results


# ---------------------------------------------------------------------------
# Stage 3: Verify Each Contact
# ---------------------------------------------------------------------------
def _matches_company(text: str, identity: CompanyIdentity) -> bool:
    low = text.lower()
    for candidate_name in (identity.clean_name.lower(), identity.brand_name.lower()):
        if candidate_name and candidate_name in low:
            if re.search(rf"\b(?:former|ex|previously)\b[^.\n]{{0,25}}\b{re.escape(candidate_name)}", low):
                continue
            return True
    if identity.website_domain and identity.website_domain in low:
        return True
    return False


def _is_job_poster(text: str, job_title: str) -> bool:
    low = text.lower()
    if any(k in low for k in HIRING_POST_KEYWORDS):
        return True
    role_short = _shorten_job_title(job_title).lower()
    return bool(role_short and role_short in low and ("hiring" in low or "role" in low or "apply" in low))


def verify_contacts(
    raw_results: list[dict],
    identity: CompanyIdentity,
    job_title: str,
    location: str,
) -> list[VerifiedCandidate]:
    """Verify current company & role, prioritizing job posters over general HR."""
    seen_urls: set[str] = set()
    verified: list[VerifiedCandidate] = []
    city = (
        identity.location_hint.split(",")[0].strip().lower()
        if identity.location_hint and identity.location_hint.lower() not in GENERIC_LOCATIONS
        else ""
    )

    for item in raw_results:
        raw_url = item.get("url", "")
        norm_url = normalize_linkedin_profile_url(raw_url)
        if not norm_url or norm_url in seen_urls:
            continue
        seen_urls.add(norm_url)

        raw_title = item.get("title", "")
        snippet = item.get("snippet", "")
        clean_title = re.sub(r"\s*[\|\-]\s*LinkedIn.*$", "", raw_title, flags=re.IGNORECASE).strip()
        parts = [p.strip() for p in re.split(r"\s[-–|]\s", clean_title) if p.strip()]
        if not parts:
            continue

        name = parts[0]
        name_words = [w for w in re.split(r"\s+", re.sub(r"[^A-Za-z\s.'-]", "", name).strip()) if w]
        if len(name_words) < 2 or len(name) > 70:
            continue

        headline = " - ".join(parts[1:]) if len(parts) > 1 else ""
        full_text = f"{clean_title} {snippet}"

        if not _matches_company(full_text, identity):
            continue

        is_hr = any(kw in f" {headline.lower()} {snippet.lower()} " for kw in HR_ROLE_KEYWORDS)
        is_leader = any(kw in f" {headline.lower()} {snippet.lower()} " for kw in LEADERSHIP_KEYWORDS)
        poster = _is_job_poster(full_text, job_title)

        if not (is_hr or is_leader or poster):
            continue

        score = 40
        if poster:
            score += 40
        if is_hr:
            score += 30
        elif is_leader:
            score += 15
        if any(k in full_text.lower() for k in ("technical recruiter", "talent acquisition")):
            score += 10
        if city and city in full_text.lower():
            score += 10

        confidence = (
            "confirmed_hiring_contact"
            if (poster or is_hr)
            else "potential_lead"
        )

        found_title = headline or ("Hiring Contact" if poster else "Team / Leadership")
        verified.append(
            VerifiedCandidate(
                name=name,
                job_title=found_title[:120],
                company=identity.clean_name[:120],
                linkedin_url=norm_url,
                source_url=raw_url,
                score=score,
                confidence_level=confidence,
                is_job_poster=poster,
            )
        )

    verified.sort(key=lambda c: c.score, reverse=True)
    return verified


# ---------------------------------------------------------------------------
# Stage 4: Extract Public Work Details (Never Guess Emails)
# ---------------------------------------------------------------------------
def extract_public_work_email(raw_results: list[dict], identity: CompanyIdentity) -> str:
    """Return an explicitly published recruiting/work email from search snippets, or ''."""
    brand_slug = re.sub(r"[^a-z0-9]", "", identity.brand_name.lower())
    domain = identity.website_domain.lower()

    for item in raw_results:
        text = f"{item.get('title', '')} {item.get('snippet', '')}"
        for email in EMAIL_REGEX.findall(text):
            low_email = email.lower()
            email_domain = low_email.split("@", 1)[1]
            if domain and domain in email_domain:
                return low_email
            if brand_slug and brand_slug in email_domain:
                return low_email
    return ""


# ---------------------------------------------------------------------------
# Stage 5: Store Evidence & Orchestrate Pipeline
# ---------------------------------------------------------------------------
def run_hr_pipeline(
    job_id: int,
    cfg: dict,
    search_fn: SearchFn | None = None,
) -> dict:
    """Execute the 5-stage HR contact discovery pipeline for an applied job."""
    db_path = cfg.get("output", {}).get("database_path", "data/jobseeker.db")
    storage = JobStorage(db_path)
    search = search_fn or default_public_search

    job = storage.get_job_by_id(job_id)
    if not job:
        return {"job_id": job_id, "status": "failed", "reason": "Application not found."}

    company_raw = (job["company"] or "").strip()
    job_title = (job["title"] or "").strip()
    location = (job["location"] or "").strip()

    if company_raw.lower() in GENERIC_COMPANIES:
        reason = f"Company name '{company_raw or 'empty'}' is too generic for reliable verification."
        storage.update_hr_search_result(job_id, status="needs_review", reason=reason)
        return {"job_id": job_id, "status": "needs_review", "reason": reason}

    try:
        # Stage 1: Identify Company
        identity = identify_company(company_raw, location, search)

        # Stage 2: Search for Recruiters & Job Posters
        raw_results = search_recruiters(identity, job_title, location, search)

        # Stage 3: Verify Contacts
        candidates = verify_contacts(raw_results, identity, job_title, location)

        # Stage 4: Extract Explicitly Published Work Email (never guessed)
        work_email = extract_public_work_email(raw_results, identity)

        # Stage 5: Store Evidence
        if not candidates:
            provider = "Serper" if os.getenv("SERPER_API_KEY", "").strip() else "DuckDuckGo"
            reason = (
                f"Identified '{identity.brand_name}'"
                + (f" ({identity.website_domain})" if identity.website_domain else "")
                + f" via {provider}, but found no verified recruiter or hiring contact."
            )
            storage.update_hr_search_result(
                job_id,
                status="needs_review",
                reason=reason,
                company_website=identity.website,
                company_linkedin_url=identity.linkedin_url,
            )
            return {
                "job_id": job_id,
                "status": "needs_review",
                "reason": reason,
                "company_website": identity.website,
                "company_linkedin_url": identity.linkedin_url,
            }

        best = candidates[0]
        verified_at = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
        contact_id = storage.upsert_hr_contact(
            name=best.name,
            job_title=best.job_title,
            company=best.company,
            linkedin_url=best.linkedin_url,
            source_url=best.source_url,
            verified_at=verified_at,
            work_email=work_email,
            company_website=identity.website,
            company_linkedin_url=identity.linkedin_url,
            confidence_level=best.confidence_level,
        )

        role_note = (
            "Confirmed hiring contact (job poster / active hiring)"
            if best.is_job_poster
            else (
                "Confirmed hiring contact (HR / Talent Acquisition)"
                if best.confidence_level == "confirmed_hiring_contact"
                else "Potential lead (company leadership / team)"
            )
        )
        storage.update_hr_search_result(
            job_id,
            status="verified",
            reason=role_note,
            contact_id=contact_id,
            confidence_level=best.confidence_level,
            company_website=identity.website,
            company_linkedin_url=identity.linkedin_url,
        )
        return {
            "job_id": job_id,
            "status": "verified",
            "reason": role_note,
            "confidence_level": best.confidence_level,
            "contact": {
                "id": contact_id,
                "name": best.name,
                "job_title": best.job_title,
                "company": best.company,
                "linkedin_url": best.linkedin_url,
                "work_email": work_email,
                "company_website": identity.website,
                "company_linkedin_url": identity.linkedin_url,
                "source_url": best.source_url,
                "verified_at": verified_at,
            },
        }
    except Exception as exc:
        logger.exception("5-stage HR pipeline failed for job_id=%s", job_id)
        reason = f"HR pipeline failed: {exc}"
        storage.update_hr_search_result(job_id, status="failed", reason=reason)
        return {"job_id": job_id, "status": "failed", "reason": reason}
