"""LangChain-powered Job Search Agent built on the Jobseeker pipeline."""

from dataclasses import asdict, dataclass, field
import json
import logging
import os
import re

from langchain.agents import create_agent
from langchain_core.tools import tool
from langchain_openai import ChatOpenAI
from pydantic import BaseModel, Field

from src.fetchers.jobspy_fetcher import fetch_via_jobspy
from src.fetchers.search_fetcher import fetch_via_search_api
from src.filters import (
    DEFAULT_ALLOWED_ROLE_KEYWORDS,
    filter_fresher_intern_jobs,
    is_individual_posting,
    is_remote_job,
    is_within_max_age,
    matches_target_role,
)
from src.sorter import classify_jobs, export_markdown_by_role
from src.storage import JobStorage

logger = logging.getLogger(__name__)

DEFAULT_TARGET_ROLES = [
    "Agentic AI Engineer",
    "AI Engineer",
    "ML Engineer",
    "Software Engineer",
]

ROLE_KEYWORD_BUNDLES = {
    "Agentic AI Engineer": ["agentic", "ai agent", "multi-agent", "langgraph", "crewai", "autogen"],
    "AI Engineer": ["ai", "artificial intelligence", "genai", "generative ai", "llm", "nlp", "computer vision"],
    "ML Engineer": ["machine learning", "ml", "mlops", "deep learning"],
    "Software Engineer": ["software engineer", "software developer", "software engineering", "sde", "swe"],
}


class SearchCriteriaSchema(BaseModel):
    """Structured schema for LangChain structured output extraction."""

    roles: list[str] = Field(description="Matching role buckets from the available target roles.")
    search_queries: list[str] = Field(description="3 to 5 concise job title search queries.")
    role_keywords: list[str] = Field(description="Lowercase title keywords to keep.")
    experience_level: str = Field(description="One of: intern, fresher, fresher_or_intern, any.")
    max_years: int = Field(default=1, description="Maximum years of experience (0 or 1 for intern/fresher).")
    location: str = Field(default="India", description="City or country name.")
    remote_only: bool = Field(default=False, description="True only if user explicitly requests remote/WFH only.")
    max_age_days: int = Field(default=7, description="Max posting age in days (1, 3, 7, 30).")
    skills: list[str] = Field(default_factory=list, description="Specific tech/skills mentioned by the user.")
    explanation: str = Field(default="", description="One short sentence summarizing the search criteria.")


@dataclass
class SearchCriteria:
    """Structured job search criteria extracted from a user's natural-language query."""

    roles: list[str] = field(default_factory=lambda: list(DEFAULT_TARGET_ROLES))
    search_queries: list[str] = field(default_factory=lambda: ["AI Intern", "Software Engineer Intern"])
    role_keywords: list[str] = field(default_factory=lambda: list(DEFAULT_ALLOWED_ROLE_KEYWORDS))
    experience_level: str = "fresher_or_intern"
    max_years: int = 1
    location: str = "India"
    remote_only: bool = False
    max_age_days: int = 7
    skills: list[str] = field(default_factory=list)
    explanation: str = ""


def _build_langchain_llm() -> ChatOpenAI | None:
    """Return a configured LangChain ChatOpenAI client (OpenRouter-aware), or None."""
    api_key = os.getenv("LLM_API_KEY", "").strip()
    if not api_key:
        return None

    is_openrouter = api_key.startswith("sk-or-v1-")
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

    return ChatOpenAI(
        api_key=api_key,
        base_url=base_url,
        model=model,
        temperature=0,
        max_tokens=1000,
    )


def parse_user_query(user_query: str, default_location: str = "India") -> SearchCriteria:
    """Extract structured search criteria from a natural-language user request via LangChain."""
    cleaned = (user_query or "").strip()
    if not cleaned:
        return SearchCriteria(location=default_location, explanation="Default fresher & intern search.")

    llm = _build_langchain_llm()
    if llm is not None:
        try:
            structured_llm = llm.with_structured_output(SearchCriteriaSchema)
            prompt = (
                "Extract structured job search parameters from the user's request.\n"
                f"Available role buckets: {json.dumps(DEFAULT_TARGET_ROLES)}\n"
                f"Default location if unspecified: {default_location}\n"
                "Set remote_only=true ONLY if the user explicitly asks for remote/WFH only.\n\n"
                f"User request: {cleaned}"
            )
            parsed: SearchCriteriaSchema = structured_llm.invoke(prompt)
            roles = [r for r in parsed.roles if r in DEFAULT_TARGET_ROLES] or list(DEFAULT_TARGET_ROLES)
            queries = [q.strip() for q in parsed.search_queries if q.strip()][:5] or [f"{r} Intern" for r in roles[:4]]
            keywords = [k.strip().lower() for k in parsed.role_keywords if k.strip()]
            if not keywords:
                for role in roles:
                    keywords.extend(ROLE_KEYWORD_BUNDLES.get(role, []))
            exp_level = parsed.experience_level.strip().lower()
            if exp_level not in ("intern", "fresher", "fresher_or_intern", "any"):
                exp_level = "fresher_or_intern"

            return SearchCriteria(
                roles=roles,
                search_queries=queries,
                role_keywords=list(dict.fromkeys(keywords)),
                experience_level=exp_level,
                max_years=max(0, parsed.max_years),
                location=parsed.location.strip() or default_location,
                remote_only=parsed.remote_only,
                max_age_days=max(1, parsed.max_age_days),
                skills=[s.strip() for s in parsed.skills if s.strip()],
                explanation=parsed.explanation.strip(),
            )
        except Exception as exc:
            logger.warning("LangChain structured extraction failed (%s); using rule-based parser.", exc)

    return _parse_with_rules(cleaned, default_location)


def _parse_with_rules(user_query: str, default_location: str) -> SearchCriteria:
    low = user_query.lower()

    roles: list[str] = []
    if re.search(r"\b(agentic|ai agent|multi-agent|langgraph|crewai)\b", low):
        roles.append("Agentic AI Engineer")
    if re.search(r"\b(ml|machine learning|mlops|deep learning)\b", low):
        roles.append("ML Engineer")
    if re.search(r"\b(ai|artificial intelligence|genai|generative ai|llm|nlp)\b", low):
        roles.append("AI Engineer")
    if re.search(r"\b(software|sde|swe|developer)\b", low):
        roles.append("Software Engineer")
    if not roles:
        roles = list(DEFAULT_TARGET_ROLES)

    keywords: list[str] = []
    for role in roles:
        keywords.extend(ROLE_KEYWORD_BUNDLES.get(role, []))

    if "intern" in low and "fresher" not in low:
        exp_level = "intern"
        exp_prefix = "Intern"
    elif "fresher" in low and "intern" not in low:
        exp_level = "fresher"
        exp_prefix = "Fresher"
    else:
        exp_level = "fresher_or_intern"
        exp_prefix = "Intern"

    remote_only = bool(re.search(r"\b(only remote|remote only|wfh only|only wfh)\b", low))

    location = default_location
    loc_match = re.search(
        r"\b(?:in|at|near)\s+([a-z][a-z\s]{1,25}?)(?=\s+(?:for|with|posted|last|remote|intern|fresher|only|role|roles|job|jobs)|$)",
        low,
    )
    if loc_match:
        candidate = loc_match.group(1).strip().title()
        if candidate.lower() not in ("remote", "wfh", "last week", "past week"):
            location = candidate

    max_age_days = 7
    if re.search(r"\b(today|24 hours?|1 day)\b", low):
        max_age_days = 1
    elif re.search(r"\b(last\s+3\s+days|3\s+days)\b", low):
        max_age_days = 3
    elif re.search(r"\b(last\s+month|30\s+days)\b", low):
        max_age_days = 30

    queries = [f"{exp_prefix} {role}" for role in roles][:5]
    if "remote" in low and not any("remote" in q.lower() for q in queries):
        queries.append(f"Remote {roles[0]} {exp_prefix}")

    return SearchCriteria(
        roles=roles,
        search_queries=queries[:5],
        role_keywords=list(dict.fromkeys(keywords)),
        experience_level=exp_level,
        max_years=1,
        location=location,
        remote_only=remote_only,
        max_age_days=max_age_days,
        skills=[],
        explanation=f"Searching {', '.join(roles)} ({exp_level}) in {location} from the last {max_age_days} day(s).",
    )


def run_agent_search(
    user_query: str,
    cfg: dict,
    skip_fetch: bool = False,
) -> dict:
    """Run the LangChain tool-calling Jobseeker agent for a natural-language query."""
    default_location = cfg.get("location", "India")
    output_cfg = cfg.get("output", {})
    storage = JobStorage(output_cfg.get("database_path", "data/jobseeker.db"))

    state: dict = {
        "criteria": None,
        "fetched": 0,
        "filtered": 0,
        "saved_new": 0,
        "classified": 0,
        "jobs": None,
        "agent_summary": "",
    }

    @tool
    def extract_search_criteria(query: str) -> str:
        """Extract structured job search parameters (roles, location, experience, max_age_days, skills) from the user query."""
        criteria = parse_user_query(query, default_location=default_location)
        state["criteria"] = criteria
        return json.dumps(asdict(criteria))

    @tool
    def search_and_filter_jobs(
        search_queries: list[str],
        location: str = "India",
        max_age_days: int = 7,
        max_years: int = 1,
        experience_level: str = "fresher_or_intern",
        role_keywords: list[str] | None = None,
        remote_only: bool = False,
    ) -> str:
        """Search job boards (JobSpy & Serper), filter to individual fresher/intern openings, save new ones, and classify by role."""
        if skip_fetch:
            return "Skipped live web fetch (skip_fetch=True)."

        results_per_query = int(cfg.get("results_per_query", 15))
        tier1 = fetch_via_jobspy(
            queries=search_queries[:5],
            sites=cfg.get("jobspy_sites", []),
            location=location,
            country_indeed=cfg.get("country_indeed", "India"),
            results_wanted=results_per_query,
            hours_old=max_age_days * 24,
        )
        tier2 = fetch_via_search_api(
            queries=search_queries[:5],
            domains=cfg.get("search_sites", []),
            location=location,
            results_per_query=min(results_per_query, 10),
            include_remote=True,
            fresher_only=experience_level != "any",
            max_age_days=max_age_days,
        )
        all_fetched = tier1 + tier2
        state["fetched"] = len(all_fetched)

        filtered = filter_fresher_intern_jobs(
            all_fetched,
            max_years=max_years,
            require_positive_signal=experience_level != "any",
            individual_only=True,
            max_age_days=max_age_days,
            allowed_role_keywords=role_keywords or DEFAULT_ALLOWED_ROLE_KEYWORDS,
        )
        if remote_only:
            filtered = [j for j in filtered if j.is_remote]
        if experience_level == "intern":
            filtered = [
                j
                for j in filtered
                if "intern" in f"{j.title} {j.job_type} {j.description}".lower()
            ]

        state["filtered"] = len(filtered)
        state["saved_new"] = storage.save_new_jobs(filtered)

        unsorted = storage.get_unsorted_jobs()
        if unsorted:
            target_roles = cfg.get("target_roles") or DEFAULT_TARGET_ROLES
            classifications = classify_jobs(unsorted, target_roles)
            for job_id, role, score, summary in classifications:
                storage.update_role_classification(job_id, role, score, summary)
            state["classified"] = len(classifications)

        grouped = storage.get_jobs_grouped_by_role()
        export_markdown_by_role(grouped, output_cfg.get("export_markdown_path", "data/sorted_jobs.md"))
        return (
            f"Fetched {state['fetched']} postings, kept {state['filtered']} after filtering, "
            f"saved {state['saved_new']} new unique jobs, classified {state['classified']}."
        )

    @tool
    def get_matching_jobs(limit: int = 25) -> str:
        """Retrieve and rank stored job postings matching the extracted SearchCriteria."""
        criteria = state["criteria"] or parse_user_query(user_query, default_location=default_location)
        state["criteria"] = criteria
        matches = _select_matching_stored_jobs(storage.get_all_jobs(), criteria)
        state["jobs"] = matches
        preview = [
            f"{m['title']} @ {m['company']} ({m['location']}) [score={m.get('relevance_score', 0)}]"
            for m in matches[:limit]
        ]
        return f"Matched {len(matches)} jobs. Top results: " + "; ".join(preview[:10])

    llm = _build_langchain_llm()
    if llm is not None:
        try:
            tools = [extract_search_criteria, search_and_filter_jobs, get_matching_jobs]
            system_prompt = (
                "You are the Jobseeker AI Agent. For every user job request:\n"
                "1. Call extract_search_criteria(query) to parse the user's requirements.\n"
                + (
                    "2. Skip search_and_filter_jobs because skip_fetch is enabled.\n"
                    if skip_fetch
                    else "2. Call search_and_filter_jobs with the extracted parameters to search the internet and store matching openings.\n"
                )
                + "3. Call get_matching_jobs() to retrieve the ranked openings.\n"
                "4. Reply with a brief 1-2 sentence summary of what you found."
            )
            agent = create_agent(model=llm, tools=tools, system_prompt=system_prompt)
            result = agent.invoke({"messages": [{"role": "user", "content": user_query}]})
            messages = result.get("messages") or []
            if messages:
                state["agent_summary"] = str(getattr(messages[-1], "content", "") or "").strip()
        except Exception as exc:
            logger.warning("LangChain agent execution failed (%s); falling back to direct tool run.", exc)

    if state["criteria"] is None:
        extract_search_criteria.invoke({"query": user_query})
    if not skip_fetch and state["fetched"] == 0 and state["jobs"] is None:
        c: SearchCriteria = state["criteria"]
        search_and_filter_jobs.invoke(
            {
                "search_queries": c.search_queries,
                "location": c.location,
                "max_age_days": c.max_age_days,
                "max_years": c.max_years,
                "experience_level": c.experience_level,
                "role_keywords": c.role_keywords,
                "remote_only": c.remote_only,
            }
        )
    if state["jobs"] is None:
        get_matching_jobs.invoke({"limit": 25})

    criteria: SearchCriteria = state["criteria"]
    if state["agent_summary"]:
        criteria.explanation = state["agent_summary"]

    matches = state["jobs"] or []
    return {
        "criteria": asdict(criteria),
        "fetched": state["fetched"],
        "filtered": state["filtered"],
        "saved_new": state["saved_new"],
        "classified": state["classified"],
        "matched_count": len(matches),
        "jobs": matches,
    }


def _select_matching_stored_jobs(rows, criteria: SearchCriteria) -> list[dict]:
    """Filter and rank stored jobs that satisfy the extracted SearchCriteria."""
    matched: list[dict] = []
    loc_l = criteria.location.lower()
    skill_terms = [s.lower() for s in criteria.skills]

    for row in rows:
        title = row["title"] or ""
        desc = row["description"] or ""
        loc = row["location"] or ""
        url = row["url"] or ""

        if not is_individual_posting(title, url):
            continue
        if not is_within_max_age(row["date_posted"] or "", max_age_days=criteria.max_age_days):
            continue
        if not matches_target_role(title, criteria.role_keywords):
            continue

        remote = is_remote_job(title, loc, desc)
        if criteria.remote_only and not remote:
            continue

        if criteria.experience_level == "intern" and "intern" not in f"{title} {desc}".lower():
            continue

        if loc_l not in ("india", "remote", "anywhere") and not remote:
            if loc_l not in f"{loc} {title} {desc}".lower():
                continue

        item = dict(row)
        item["is_remote"] = remote
        if skill_terms:
            hay = f"{title} {desc}".lower()
            skill_hits = sum(1 for sk in skill_terms if sk in hay)
            item["relevance_score"] = min(100, int(item.get("relevance_score") or 50) + skill_hits * 5)
        matched.append(item)

    matched.sort(
        key=lambda j: (int(j.get("relevance_score") or 0), str(j.get("date_posted") or "")),
        reverse=True,
    )
    return matched
