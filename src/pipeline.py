"""Shared job fetching, filtering, classification, and export pipeline."""

import logging
from pathlib import Path

from src.fetchers.jobspy_fetcher import fetch_via_jobspy
from src.fetchers.search_fetcher import fetch_via_search_api
from src.filters import filter_fresher_intern_jobs
from src.queries import build_query_combinations
from src.sorter import classify_jobs, export_markdown_by_role
from src.storage import JobStorage

logger = logging.getLogger(__name__)


def run_pipeline(
    cfg: dict,
    skip_fetch: bool = False,
    reclassify_all: bool = False,
) -> dict:
    """Execute the end-to-end job discovery, fresher/intern filtering, and export flow."""
    output_cfg = cfg.get("output", {})
    storage = JobStorage(output_cfg.get("database_path", "data/jobseeker.db"))
    queries = build_query_combinations(cfg.get("queries", {}))

    fetched_count = 0
    filtered_count = 0
    saved_count = 0

    if not skip_fetch:
        location = cfg.get("location", "India")
        results_per_query = int(cfg.get("results_per_query", 15))
        include_remote = bool(cfg.get("include_remote", True))
        exp_cfg = cfg.get("experience_filter", {})
        filter_enabled = bool(exp_cfg.get("enabled", True))
        max_age_days = int(exp_cfg.get("max_age_days", 7))
        role_cfg = cfg.get("role_filter", {})
        allowed_role_keywords = (
            role_cfg.get("allowed_keywords")
            if role_cfg.get("enabled", True)
            else None
        )

        tier1_jobs = fetch_via_jobspy(
            queries=queries,
            sites=cfg.get("jobspy_sites", []),
            location=location,
            country_indeed=cfg.get("country_indeed", "India"),
            results_wanted=results_per_query,
            hours_old=int(cfg.get("hours_old", 168)),
        )
        tier2_jobs = fetch_via_search_api(
            queries=queries,
            domains=cfg.get("search_sites", []),
            location=location,
            results_per_query=min(results_per_query, 10),
            include_remote=include_remote,
            fresher_only=filter_enabled,
            max_age_days=max_age_days if filter_enabled else None,
        )

        all_fetched = tier1_jobs + tier2_jobs
        fetched_count = len(all_fetched)

        if filter_enabled:
            all_fetched = filter_fresher_intern_jobs(
                all_fetched,
                max_years=int(exp_cfg.get("max_years", 1)),
                require_positive_signal=bool(exp_cfg.get("require_positive_signal", True)),
                individual_only=bool(exp_cfg.get("individual_only", True)),
                max_age_days=max_age_days,
                allowed_role_keywords=allowed_role_keywords,
            )

        filtered_count = len(all_fetched)
        saved_count = storage.save_new_jobs(all_fetched)
        logger.info(
            "Fetched %d postings; %d passed fresher/intern filter; %d new unique saved.",
            fetched_count,
            filtered_count,
            saved_count,
        )

    rows_to_sort = storage.get_all_jobs() if reclassify_all else storage.get_unsorted_jobs()
    classified_count = 0
    if rows_to_sort:
        target_roles = cfg.get("target_roles") or [
            "Agentic AI Engineer",
            "AI Engineer",
            "ML Engineer",
            "Software Engineer",
        ]
        classifications = classify_jobs(rows_to_sort, target_roles)
        for job_id, role, score, summary in classifications:
            storage.update_role_classification(job_id, role, score, summary)
        classified_count = len(classifications)
        logger.info("Classified %d postings by role.", classified_count)

    grouped = storage.get_jobs_grouped_by_role()
    export_path = export_markdown_by_role(
        grouped, output_cfg.get("export_markdown_path", "data/sorted_jobs.md")
    )

    return {
        "fetched": fetched_count,
        "filtered": filtered_count,
        "saved_new": saved_count,
        "classified": classified_count,
        "export_path": str(Path(export_path).resolve()),
    }
