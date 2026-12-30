"""Job title query combination generator."""

from itertools import product


def build_query_combinations(queries_cfg: dict) -> list[str]:
    """Generate deduplicated job title queries from prefixes, titles, suffixes, and exact queries."""
    prefixes = queries_cfg.get("prefixes") or [""]
    titles = queries_cfg.get("titles") or []
    suffixes = queries_cfg.get("suffixes") or [""]
    exact_queries = queries_cfg.get("exact_queries") or []

    seen: set[str] = set()
    result: list[str] = []

    def _add(q: str) -> None:
        cleaned = " ".join(q.split()).strip()
        if cleaned and cleaned.lower() not in seen:
            seen.add(cleaned.lower())
            result.append(cleaned)

    for prefix, title, suffix in product(prefixes, titles, suffixes):
        _add(f"{prefix} {title} {suffix}")

    for exact in exact_queries:
        _add(exact)

    return result
