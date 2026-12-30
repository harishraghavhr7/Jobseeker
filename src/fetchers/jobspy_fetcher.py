"""Tier 1 fetcher using python-jobspy for LinkedIn, Indeed, Naukri, and Glassdoor."""

import logging
import time

from src.models import JobPosting

logger = logging.getLogger(__name__)


def _clean_str(value: object, default: str = "") -> str:
    if value is None:
        return default
    text = str(value).strip()
    return default if text.lower() == "nan" or not text else text


def _rows_to_postings(
    df: object,
    query: str,
    location: str,
) -> list[JobPosting]:
    if df is None or df.empty:
        return []
    items: list[JobPosting] = []
    for row in df.to_dict(orient="records"):
        url = _clean_str(row.get("job_url") or row.get("job_url_direct"))
        title = _clean_str(row.get("title"))
        company = _clean_str(row.get("company"), default="Unknown")
        if not url or not title:
            continue
        row_is_remote = bool(row.get("is_remote")) if row.get("is_remote") is not None else False
        items.append(
            JobPosting(
                title=title,
                company=company,
                location=_clean_str(row.get("location"), default=location),
                url=url,
                source=_clean_str(row.get("site"), default="jobspy"),
                query_used=query,
                description=_clean_str(row.get("description")),
                date_posted=_clean_str(row.get("date_posted")),
                job_type=_clean_str(row.get("job_type")),
                job_level=_clean_str(row.get("job_level")),
                is_remote=row_is_remote,
            )
        )
    return items


def fetch_via_jobspy(
    queries: list[str],
    sites: list[str],
    location: str = "India",
    country_indeed: str = "India",
    results_wanted: int = 15,
    hours_old: int = 168,
    delay_seconds: float = 2.5,
    fetch_description: bool = False,
) -> list[JobPosting]:
    """Run each query combination through python-jobspy and return normalized JobPostings."""
    try:
        from jobspy import scrape_jobs
    except ImportError:
        logger.warning("python-jobspy is not installed; skipping Tier 1 fetch.")
        return []

    if not sites or not queries:
        return []

    postings: list[JobPosting] = []
    has_indeed = any(s.lower() == "indeed" for s in sites)

    for query in queries:
        logger.info("JobSpy searching %s for %r in %s", sites, query, location)
        query_postings: list[JobPosting] = []
        try:
            df = scrape_jobs(
                site_name=sites,
                search_term=query,
                location=location,
                country_indeed=country_indeed,
                results_wanted=results_wanted,
                hours_old=hours_old,
                fetch_description=fetch_description,
            )
            query_postings = _rows_to_postings(df, query, location)
        except Exception as exc:
            logger.error("JobSpy failed for query %r: %s", query, exc)

        # Indeed occasionally drops TLS connections or times out; retry once alone if 0 Indeed rows came back.
        if has_indeed and not any(p.source.lower() == "indeed" for p in query_postings):
            logger.info("Retrying Indeed alone for %r after backoff...", query)
            time.sleep(3.0)
            try:
                indeed_df = scrape_jobs(
                    site_name=["indeed"],
                    search_term=query,
                    location=location,
                    country_indeed=country_indeed,
                    results_wanted=results_wanted,
                    hours_old=hours_old,
                    fetch_description=fetch_description,
                )
                query_postings.extend(_rows_to_postings(indeed_df, query, location))
            except Exception as exc:
                logger.warning("Indeed retry failed for query %r: %s", query, exc)

        postings.extend(query_postings)
        if delay_seconds > 0:
            time.sleep(delay_seconds)

    return postings
