"""FastAPI web server for Jobseeker."""

import logging
from pathlib import Path
from dotenv import load_dotenv
from fastapi import FastAPI
from fastapi.responses import FileResponse
from pydantic import BaseModel
import yaml

from src.pipeline import run_pipeline
from src.queries import build_query_combinations
from src.storage import JobStorage

load_dotenv()
logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")

CONFIG_PATH = Path("config.yaml")
STATIC_INDEX = Path("static/index.html")

app = FastAPI(title="Jobseeker UI")


class QueriesUpdate(BaseModel):
    prefixes: list[str]
    titles: list[str]
    suffixes: list[str]
    exact_queries: list[str]
    target_roles: list[str] | None = None


class RunRequest(BaseModel):
    skip_fetch: bool = False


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
    return {"total": total, "grouped": serialized}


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
