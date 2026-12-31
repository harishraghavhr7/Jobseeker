"""CLI entrypoint for Jobseeker."""

import argparse
import logging
from dotenv import load_dotenv
import yaml

from src.agent import run_agent_search
from src.pipeline import run_pipeline
from src.queries import build_query_combinations


def load_config(path: str) -> dict:
    with open(path, "r", encoding="utf-8") as f:
        return yaml.safe_load(f) or {}


def main() -> None:
    load_dotenv()
    logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")

    parser = argparse.ArgumentParser(description="Jobseeker: AI-based job finder & role sorter")
    parser.add_argument("--config", default="config.yaml", help="Path to YAML config file")
    parser.add_argument(
        "--dry-run-queries",
        action="store_true",
        help="Print generated query combinations and exit without fetching",
    )
    parser.add_argument(
        "--skip-fetch",
        action="store_true",
        help="Skip fetching and only re-sort/export existing SQLite jobs",
    )
    parser.add_argument(
        "--ask",
        type=str,
        default="",
        help="Natural-language job search query for the Jobseeker agent",
    )
    args = parser.parse_args()

    cfg = load_config(args.config)
    if args.ask.strip():
        result = run_agent_search(args.ask, cfg, skip_fetch=args.skip_fetch)
        c = result["criteria"]
        print("\nAgent Extracted Criteria:")
        print(f"  Roles: {', '.join(c['roles'])}")
        print(f"  Experience: {c['experience_level']} (max {c['max_years']} yrs)")
        print(f"  Location: {c['location']} | Remote only: {c['remote_only']} | Max age: {c['max_age_days']}d")
        print(f"  Queries: {', '.join(c['search_queries'])}")
        if c["skills"]:
            print(f"  Skills: {', '.join(c['skills'])}")
        print(
            f"\nFound {result['matched_count']} matching openings "
            f"(fetched={result['fetched']}, filtered={result['filtered']}, new_saved={result['saved_new']}):\n"
        )
        for idx, job in enumerate(result["jobs"][:25], start=1):
            print(
                f"{idx}. [{job.get('relevance_score', 0)}] {job['title']} — {job['company']} "
                f"({job.get('location') or 'India'}) [{job['source']}]\n   {job['url']}"
            )
        return

    queries = build_query_combinations(cfg.get("queries", {}))

    if args.dry_run_queries:
        print(f"Generated {len(queries)} query combinations:")
        for q in queries:
            print(f"  - {q}")
        return

    result = run_pipeline(cfg, skip_fetch=args.skip_fetch)
    print(f"Done! Role-sorted jobs exported to: {result['export_path']}")


if __name__ == "__main__":
    main()
