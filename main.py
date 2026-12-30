"""CLI entrypoint for Jobseeker."""

import argparse
import logging
from dotenv import load_dotenv
import yaml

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
    args = parser.parse_args()

    cfg = load_config(args.config)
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
