# Jobseeker

An AI-based job seeking application that discovers job postings directly from user-provided sources, runs through combinations of job title queries, and sorts the extracted job details by role.

---

## Architecture

Jobseeker uses a tiered collection pipeline backed by SQLite deduplication and AI role sorting:

1. **Query Combination Engine (`src/queries.py`)** — Generates deduplicated search queries from your `prefixes × titles × suffixes` and `exact_queries` in `config.yaml`.
2. **Tier 1 Fetcher (`src/fetchers/jobspy_fetcher.py`)** — Uses `python-jobspy` to fetch structured postings from **LinkedIn, Indeed, Naukri, and Glassdoor**.
3. **Tier 2 Fetcher (`src/fetchers/search_fetcher.py`)** — Uses a `site:`-scoped Search API (**Serper.dev**) to surface public job postings across your configured Indian job portals (**Foundit, Shine, TimesJobs, Instahyre, Wellfound, Cutshort, Hirist, iimjobs, Internshala, Unstop, Freshersworld, Apna**, etc.).
4. **SQLite Deduplication (`src/storage.py`)** — Stores unseen postings in `data/jobseeker.db`, deduplicated by URL and normalized `(title, company)` hash.
5. **AI Role Sorter (`src/sorter.py`)** — Classifies postings into `target_roles` and scores relevance using an OpenAI-compatible LLM (with a deterministic keyword fallback if `LLM_API_KEY` is not set), then exports `data/sorted_jobs.md`.

---

## Project Structure

```text
jobseeker/
├── main.py                        # CLI entrypoint
├── web.py                         # FastAPI web server for the frontend UI
├── config.yaml                    # Sources, query combinations, and target roles
├── requirements.txt               # Python dependencies
├── .env.example                   # Environment variable template
├── static/
│   └── index.html                 # Web UI for editing queries & viewing sorted jobs
└── src/
    ├── models.py                  # JobPosting dataclass & deduplication hash
    ├── queries.py                 # Job title query combination builder
    ├── storage.py                 # SQLite persistence & deduplication
    ├── sorter.py                  # AI role classifier, fallback rules & Markdown exporter
    └── fetchers/
        ├── jobspy_fetcher.py      # Tier 1: python-jobspy (LinkedIn, Indeed, Naukri, Glassdoor)
        └── search_fetcher.py      # Tier 2: site:-scoped Serper Search API
```

---

## Setup & Usage

1. **Create a virtual environment & install dependencies**
   ```powershell
   python -m venv .venv
   .\.venv\Scripts\Activate.ps1
   pip install -r requirements.txt
   ```

2. **Configure environment variables (optional for Tier 2 & AI sorting)**
   ```powershell
   Copy-Item .env.example .env
   ```
   - Add `SERPER_API_KEY` to enable Tier 2 `site:` search across Indian job boards.
   - Add `LLM_API_KEY` (OpenAI-compatible) to enable AI role classification and summaries (otherwise, keyword-based role sorting is used automatically).

3. **Customize `config.yaml`**
   Edit `jobspy_sites`, `search_sites`, `queries`, and `target_roles` to match your search goals.

4. **Preview generated query combinations**
   ```powershell
   python main.py --dry-run-queries
   ```

5. **Run Jobseeker (CLI)**
   ```powershell
   python main.py
   ```
   Results are saved to `data/jobseeker.db` and exported grouped by role to `data/sorted_jobs.md`.

6. **Run the Web Frontend**
   ```powershell
   uvicorn web:app --reload
   ```
   Open `http://127.0.0.1:8000` in your browser to edit role title combinations, preview generated queries, trigger fetching/sorting, and browse sorted job applications by role.
