"""AI role classifier & sorter with deterministic keyword fallback."""

import json
import logging
import os
from pathlib import Path
import re
import sqlite3

logger = logging.getLogger(__name__)


def classify_jobs(
    rows: list[sqlite3.Row],
    target_roles: list[str],
) -> list[tuple[int, str, int, str]]:
    """Classify jobs into target roles. Uses LLM if LLM_API_KEY is set, else keyword rules."""
    if not rows:
        return []

    api_key = os.getenv("LLM_API_KEY", "").strip()
    if api_key:
        try:
            return _classify_with_llm(rows, target_roles, api_key)
        except Exception as exc:
            logger.warning("LLM classification failed (%s); falling back to keyword rules.", exc)

    return [_classify_with_rules(row, target_roles) for row in rows]


def get_llm_client(api_key: str | None = None):
    """Return (OpenAI client, model) configured for OpenAI or OpenRouter, or None if no key."""
    key = (api_key if api_key is not None else os.getenv("LLM_API_KEY", "")).strip()
    if not key:
        return None

    from openai import OpenAI

    is_openrouter = key.startswith("sk-or-v1-")
    env_base_url = os.getenv("LLM_BASE_URL", "").strip()
    env_model = os.getenv("LLM_MODEL", "").strip()

    if is_openrouter and (not env_base_url or "api.openai.com" in env_base_url):
        base_url = "https://openrouter.ai/api/v1"
    else:
        base_url = env_base_url or "https://api.openai.com/v1"

    if is_openrouter:
        if not env_model:
            model = "openai/gpt-4o-mini"
        elif "/" not in env_model:
            model = f"openai/{env_model}"
        else:
            model = env_model
    else:
        model = env_model or "gpt-4o-mini"

    return OpenAI(api_key=key, base_url=base_url), model


def _classify_with_llm(
    rows: list[sqlite3.Row],
    target_roles: list[str],
    api_key: str,
) -> list[tuple[int, str, int, str]]:
    client_and_model = get_llm_client(api_key)
    if client_and_model is None:
        return [_classify_with_rules(row, target_roles) for row in rows]
    client, model = client_and_model

    results: list[tuple[int, str, int, str]] = []
    batch_size = 15
    for i in range(0, len(rows), batch_size):
        batch = rows[i : i + batch_size]
        payload = [
            {
                "id": r["id"],
                "title": r["title"],
                "company": r["company"],
                "query_used": r["query_used"],
                "snippet": (r["description"] or "")[:400],
            }
            for r in batch
        ]
        prompt = (
            "Classify each job into exactly one role from target_roles, "
            "assign a relevance_score (1-100) for how well it matches query_used, "
            "and write a 1-sentence summary. "
            "Return JSON object: {\"items\": [{\"id\": int, \"role\": str, \"score\": int, \"summary\": str}]}.\n"
            f"target_roles: {json.dumps(target_roles)}\n"
            f"jobs: {json.dumps(payload)}"
        )
        resp = client.chat.completions.create(
            model=model,
            response_format={"type": "json_object"},
            messages=[
                {"role": "system", "content": "You are a precise job-posting classifier."},
                {"role": "user", "content": prompt},
            ],
            max_tokens=1500,
            temperature=0,
        )
        raw_content = (resp.choices[0].message.content or "{}").strip()
        if raw_content.startswith("```"):
            raw_content = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw_content, flags=re.DOTALL).strip()
        parsed = json.loads(raw_content)
        by_id = {item["id"]: item for item in parsed.get("items", []) if "id" in item}
        for row in batch:
            item = by_id.get(row["id"])
            if item:
                role = item.get("role", "Other")
                if role not in target_roles:
                    role = "Other"
                score = int(max(1, min(100, int(item.get("score", 50)))))
                summary = str(item.get("summary", "")).strip()
                results.append((row["id"], role, score, summary))
            else:
                results.append(_classify_with_rules(row, target_roles))

    return results


def _classify_with_rules(
    row: sqlite3.Row,
    target_roles: list[str],
) -> tuple[int, str, int, str]:
    title_text = (row["title"] or "").lower()
    full_text = f"{title_text} {(row['description'] or '').lower()}"
    keyword_map = {
        "Agentic AI Engineer": ("agentic", "ai agent", "multi-agent", "langgraph", "crewai", "autogen"),
        "ML Engineer": ("machine learning", "ml", "mlops", "deep learning"),
        "AI Engineer": ("ai", "artificial intelligence", "genai", "generative ai", "llm", "nlp", "computer vision"),
        "Software Engineer": ("software engineer", "software developer", "software engineering", "sde", "swe"),
        "AI / ML Engineer": ("ai", "machine learning", "ml", "llm", "nlp", "genai", "deep learning"),
        "Full Stack Developer": ("full stack", "fullstack", "mern", "mean"),
        "Backend Engineer": ("backend", "back-end", "python", "django", "fastapi", "node", "java", "go"),
        "Frontend Developer": ("frontend", "front-end", "react", "angular", "vue", "ui developer"),
        "Data Engineer / Analyst": ("data engineer", "data analyst", "analytics", "spark", "sql", "etl"),
        "DevOps / Cloud Engineer": ("devops", "sre", "kubernetes", "docker", "aws", "cloud"),
    }

    chosen = "Other"
    for search_text in (title_text, full_text):
        for role, keywords in keyword_map.items():
            if role not in target_roles:
                continue
            pat = r"\b(?:" + "|".join(re.escape(kw) for kw in keywords) + r")\b"
            if re.search(pat, search_text):
                chosen = role
                break
        if chosen != "Other":
            break

    query_words = [w for w in (row["query_used"] or "").lower().split() if len(w) > 1]
    title_lower = (row["title"] or "").lower()
    matches = sum(1 for w in query_words if w in title_lower)
    score = min(100, 40 + matches * 20)
    summary = (row["description"] or "").strip().replace("\n", " ")[:140]
    return (row["id"], chosen, score, summary)


def export_markdown_by_role(
    grouped_jobs: dict[str, list[sqlite3.Row]],
    output_path: str,
) -> Path:
    """Write role-sorted job postings to a Markdown report."""
    path = Path(output_path)
    path.parent.mkdir(parents=True, exist_ok=True)

    lines = ["# Jobseeker — Results Sorted by Role\n"]
    if not grouped_jobs:
        lines.append("_No job postings found yet._\n")
    else:
        for role, jobs in grouped_jobs.items():
            lines.append(f"## {role} ({len(jobs)})\n")
            lines.append("| Score | Title | Company | Location | Source | Link |")
            lines.append("| :---: | :--- | :--- | :--- | :--- | :--- |")
            for job in jobs:
                title = (job["title"] or "").replace("|", "-")
                company = (job["company"] or "").replace("|", "-")
                location = (job["location"] or "").replace("|", "-")
                source = (job["source"] or "").replace("|", "-")
                url = job["url"]
                lines.append(
                    f"| {job['relevance_score']} | {title} | {company} | {location} | {source} | [Apply]({url}) |"
                )
            lines.append("")

    path.write_text("\n".join(lines), encoding="utf-8")
    return path
