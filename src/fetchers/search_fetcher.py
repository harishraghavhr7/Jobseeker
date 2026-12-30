"""Tier 2 fetcher using site:-scoped Search API (Serper.dev) for Indian job portals."""

import logging
import os
import time
import requests

from src.models import JobPosting

logger = logging.getLogger(__name__)

SERPER_ENDPOINT = "https://google.serper.dev/search"


def fetch_via_search_api(
    queries: list[str],
    domains: list[str],
    location: str = "India",
    results_per_query: int = 10,
    delay_seconds: float = 0.5,
    include_remote: bool = True,
    fresher_only: bool = True,
    max_age_days: int | None = 7,
) -> list[JobPosting]:
    """Search configured domains with job title combinations via Serper.dev."""
    api_key = os.getenv("SERPER_API_KEY", "").strip()
    if not api_key:
        logger.info("SERPER_API_KEY not set; skipping Tier 2 site: search.")
        return []

    if not domains or not queries:
        return []

    site_filter = " OR ".join(f"site:{d}" for d in domains)
    location_clause = f'({location} OR "remote" OR "work from home")' if include_remote else location
    fresher_clause = (
        ' ("intern" OR "internship" OR "fresher" OR "trainee" OR "entry level" OR "0-1 years")'
        ' -"senior" -"lead" -"manager" -"3+ years" -"5+ years"'
        if fresher_only
        else ""
    )
    individual_clause = ' -inurl:/Job/ -inurl:/job-search/ -inurl:/role/ -inurl:/internships/ -intitle:"jobs in"'
    headers = {"X-API-KEY": api_key, "Content-Type": "application/json"}
    postings: list[JobPosting] = []

    for query in queries:
        search_q = f'({site_filter}) "{query}"{fresher_clause}{individual_clause} {location_clause} jobs'
        logger.info("Search API querying: %s", query)
        payload: dict[str, object] = {"q": search_q, "gl": "in", "num": results_per_query}
        if max_age_days is not None:
            if max_age_days <= 1:
                payload["tbs"] = "qdr:d"
            elif max_age_days <= 7:
                payload["tbs"] = "qdr:w"
            elif max_age_days <= 31:
                payload["tbs"] = "qdr:m"
        try:
            resp = requests.post(
                SERPER_ENDPOINT,
                headers=headers,
                json=payload,
                timeout=20,
            )
            resp.raise_for_status()
            data = resp.json()
            for item in data.get("organic", []):
                url = str(item.get("link") or "").strip()
                title = str(item.get("title") or "").strip()
                snippet = str(item.get("snippet") or "").strip()
                if not url or not title:
                    continue
                domain = _extract_domain(url)
                postings.append(
                    JobPosting(
                        title=title,
                        company=_guess_company_from_title(title),
                        location=location,
                        url=url,
                        source=domain,
                        query_used=query,
                        description=snippet,
                        date_posted=str(item.get("date") or ""),
                    )
                )
        except Exception as exc:
            logger.error("Search API failed for query %r: %s", query, exc)

        if delay_seconds > 0:
            time.sleep(delay_seconds)

    return postings


def _extract_domain(url: str) -> str:
    parts = url.split("/")
    return parts[2].replace("www.", "") if len(parts) > 2 else "web"


def _guess_company_from_title(title: str) -> str:
    for sep in (" - ", " | ", " at "):
        if sep in title:
            return title.split(sep)[-1].strip()
    return "See Posting"
