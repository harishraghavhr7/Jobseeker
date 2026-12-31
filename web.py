"""FastAPI web server for Jobseeker."""

import logging
from pathlib import Path
from dotenv import load_dotenv
from fastapi import BackgroundTasks, FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
import yaml

from src.agent import run_agent_search
from src.hr_agent import run_hr_contact_agent
from src.pipeline import run_pipeline
from src.queries import build_query_combinations
from src.sorter import export_markdown_by_role
from src.storage import JobStorage

load_dotenv()
logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")

CONFIG_PATH = Path("config.yaml")
STATIC_DIR = Path("static")
STATIC_INDEX = STATIC_DIR / "index.html"

app = FastAPI(title="Jobseeker UI")
app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")


class QueriesUpdate(BaseModel):
    prefixes: list[str]
    titles: list[str]
    suffixes: list[str]
    exact_queries: list[str]
    target_roles: list[str] | None = None


class RunRequest(BaseModel):
    skip_fetch: bool = False


class AgentRequest(BaseModel):
    query: str
    skip_fetch: bool = False


class AppliedUpdate(BaseModel):
    applied: bool


def _load_cfg() -> dict:
    with open(CONFIG_PATH, "r", encoding="utf-8") as f:
        return yaml.safe_load(f) or {}


def _save_cfg(cfg: dict) -> None:
    with open(CONFIG_PATH, "w", encoding="utf-8") as f:
        yaml.safe_dump(cfg, f, sort_keys=False, allow_unicode=True)


def _get_storage(cfg: dict) -> JobStorage:
    db_path = cfg.get("output", {}).get("database_path", "data/jobseeker.db")
    return JobStorage(db_path)


@app.get("/")
def serve_index() -> FileResponse:
    return FileResponse(STATIC_INDEX)


@app.get("/jobs")
def serve_jobs() -> FileResponse:
    return FileResponse(STATIC_DIR / "jobs.html")


@app.get("/agent")
def serve_agent() -> FileResponse:
    return FileResponse(STATIC_DIR / "agent.html")


@app.get("/queries")
def serve_queries() -> FileResponse:
    return FileResponse(STATIC_DIR / "queries.html")


@app.get("/api/config")
def get_config() -> dict:
    cfg = _load_cfg()
    queries_cfg = cfg.get("queries", {})
    return {
        "queries": {
            "prefixes": queries_cfg.get("prefixes", [""]),
            "titles": queries_cfg.get("titles", []),
            "suffixes": queries_cfg.get("suffixes", [""]),
            "exact_queries": queries_cfg.get("exact_queries", []),
        },
        "combinations": build_query_combinations(queries_cfg),
        "target_roles": cfg.get("target_roles", []),
        "location": cfg.get("location", "India"),
        "jobspy_sites": cfg.get("jobspy_sites", []),
        "search_sites": cfg.get("search_sites", []),
    }


@app.put("/api/queries")
def update_queries(payload: QueriesUpdate) -> dict:
    cfg = _load_cfg()
    prefixes = [p.strip() for p in payload.prefixes]
    if not prefixes:
        prefixes = [""]
    suffixes = [s.strip() for s in payload.suffixes]
    if not suffixes:
        suffixes = [""]

    cfg["queries"] = {
        "prefixes": prefixes,
        "titles": [t.strip() for t in payload.titles if t.strip()],
        "suffixes": suffixes,
        "exact_queries": [e.strip() for e in payload.exact_queries if e.strip()],
    }
    if payload.target_roles:
        cleaned_roles = [r.strip() for r in payload.target_roles if r.strip()]
        if cleaned_roles:
            cfg["target_roles"] = cleaned_roles

    _save_cfg(cfg)
    return {
        "queries": cfg["queries"],
        "combinations": build_query_combinations(cfg["queries"]),
        "target_roles": cfg.get("target_roles", []),
    }


@app.get("/api/jobs")
def list_jobs() -> dict:
    cfg = _load_cfg()
    storage = _get_storage(cfg)
    grouped = storage.get_jobs_grouped_by_role()
    serialized = {
        role: [dict(row) for row in rows]
        for role, rows in grouped.items()
    }
    total = sum(len(rows) for rows in serialized.values())
    applied_count = sum(
        1 for rows in serialized.values() for row in rows if row.get("applied")
    )
    return {
        "total": total,
        "applied_count": applied_count,
        "pending_count": total - applied_count,
        "grouped": serialized,
    }


@app.patch("/api/jobs/{job_id}/applied")
def update_job_applied(
    job_id: int, payload: AppliedUpdate, background_tasks: BackgroundTasks
) -> dict:
    cfg = _load_cfg()
    storage = _get_storage(cfg)
    if not storage.set_applied(job_id, payload.applied):
        raise HTTPException(status_code=404, detail="Job not found")

    if payload.applied:
        should_search = storage.create_pending_hr_search_if_missing(job_id)
        if should_search:
            background_tasks.add_task(run_hr_contact_agent, job_id, cfg)

    export_path = cfg.get("output", {}).get("export_markdown_path", "data/sorted_jobs.md")
    export_markdown_by_role(storage.get_jobs_grouped_by_role(), export_path)

    hr_search = storage.get_hr_search(job_id)
    return {
        "id": job_id,
        "applied": payload.applied,
        "hr_search": dict(hr_search) if hr_search else None,
    }


@app.get("/api/jobs/{job_id}/hr-contact")
def get_job_hr_contact(job_id: int) -> dict:
    cfg = _load_cfg()
    storage = _get_storage(cfg)
    if not storage.get_job_by_id(job_id):
        raise HTTPException(status_code=404, detail="Job not found")
    hr_search = storage.get_hr_search(job_id)
    return {
        "job_id": job_id,
        "hr_search": dict(hr_search) if hr_search else None,
    }


@app.post("/api/jobs/{job_id}/hr-contact/retry")
def retry_job_hr_contact(job_id: int, background_tasks: BackgroundTasks) -> dict:
    cfg = _load_cfg()
    storage = _get_storage(cfg)
    if not storage.get_job_by_id(job_id):
        raise HTTPException(status_code=404, detail="Job not found")
    storage.set_hr_search_pending(job_id)
    background_tasks.add_task(run_hr_contact_agent, job_id, cfg)
    hr_search = storage.get_hr_search(job_id)
    return {
        "job_id": job_id,
        "hr_search": dict(hr_search) if hr_search else None,
    }


@app.delete("/api/jobs/{job_id}")
def delete_job(job_id: int) -> dict:
    cfg = _load_cfg()
    storage = _get_storage(cfg)
    if not storage.delete_job(job_id):
        raise HTTPException(status_code=404, detail="Job not found")
    export_path = cfg.get("output", {}).get("export_markdown_path", "data/sorted_jobs.md")
    export_markdown_by_role(storage.get_jobs_grouped_by_role(), export_path)
    return {"deleted": True, "id": job_id}


@app.post("/api/run")
def run_pipeline_endpoint(req: RunRequest) -> dict:
    cfg = _load_cfg()
    result = run_pipeline(cfg, skip_fetch=req.skip_fetch, reclassify_all=req.skip_fetch)
    return {
        "fetched": result["fetched"],
        "filtered": result["filtered"],
        "saved_new": result["saved_new"],
        "classified": result["classified"],
    }


@app.post("/api/agent")
def run_agent_endpoint(req: AgentRequest) -> dict:
    cfg = _load_cfg()
    return run_agent_search(req.query, cfg, skip_fetch=req.skip_fetch)
