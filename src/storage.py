"""SQLite persistence and deduplication for Jobseeker."""

from pathlib import Path
import sqlite3

from src.models import JobPosting


class JobStorage:
    """Manages SQLite storage for discovered and role-sorted job postings."""

    def __init__(self, db_path: str) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        return conn

    def _init_db(self) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS jobs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    job_hash TEXT UNIQUE NOT NULL,
                    url TEXT UNIQUE NOT NULL,
                    title TEXT NOT NULL,
                    company TEXT NOT NULL,
                    location TEXT,
                    source TEXT NOT NULL,
                    query_used TEXT NOT NULL,
                    description TEXT,
                    date_posted TEXT,
                    role_category TEXT DEFAULT 'Unassigned',
                    relevance_score INTEGER DEFAULT 0,
                    summary TEXT DEFAULT '',
                    applied INTEGER DEFAULT 0,
                    applied_at TIMESTAMP,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                )
                """
            )
            cols = {row["name"] for row in conn.execute("PRAGMA table_info(jobs)").fetchall()}
            if "applied" not in cols:
                conn.execute("ALTER TABLE jobs ADD COLUMN applied INTEGER DEFAULT 0")
            if "applied_at" not in cols:
                conn.execute("ALTER TABLE jobs ADD COLUMN applied_at TIMESTAMP")

            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS hr_contacts (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    name TEXT NOT NULL,
                    job_title TEXT NOT NULL,
                    company TEXT NOT NULL,
                    linkedin_url TEXT UNIQUE NOT NULL,
                    work_email TEXT DEFAULT '',
                    company_website TEXT DEFAULT '',
                    company_linkedin_url TEXT DEFAULT '',
                    confidence_level TEXT DEFAULT 'confirmed_hiring_contact',
                    source_url TEXT NOT NULL,
                    verified_at TIMESTAMP NOT NULL,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                )
                """
            )
            hr_cols = {row["name"] for row in conn.execute("PRAGMA table_info(hr_contacts)").fetchall()}
            for col_name, col_def in (
                ("work_email", "TEXT DEFAULT ''"),
                ("company_website", "TEXT DEFAULT ''"),
                ("company_linkedin_url", "TEXT DEFAULT ''"),
                ("confidence_level", "TEXT DEFAULT 'confirmed_hiring_contact'"),
            ):
                if col_name not in hr_cols:
                    conn.execute(f"ALTER TABLE hr_contacts ADD COLUMN {col_name} {col_def}")

            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS application_hr_searches (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    job_id INTEGER UNIQUE NOT NULL,
                    contact_id INTEGER,
                    status TEXT NOT NULL DEFAULT 'pending',
                    confidence_level TEXT DEFAULT '',
                    company_website TEXT DEFAULT '',
                    company_linkedin_url TEXT DEFAULT '',
                    reason TEXT DEFAULT '',
                    searched_at TIMESTAMP,
                    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    FOREIGN KEY (job_id) REFERENCES jobs(id) ON DELETE CASCADE,
                    FOREIGN KEY (contact_id) REFERENCES hr_contacts(id) ON DELETE SET NULL
                )
                """
            )
            search_cols = {
                row["name"] for row in conn.execute("PRAGMA table_info(application_hr_searches)").fetchall()
            }
            for col_name, col_def in (
                ("confidence_level", "TEXT DEFAULT ''"),
                ("company_website", "TEXT DEFAULT ''"),
                ("company_linkedin_url", "TEXT DEFAULT ''"),
            ):
                if col_name not in search_cols:
                    conn.execute(f"ALTER TABLE application_hr_searches ADD COLUMN {col_name} {col_def}")

    def save_new_jobs(self, jobs: list[JobPosting]) -> int:
        """Insert unseen jobs (deduplicated by job_hash and url). Returns count inserted."""
        inserted = 0
        with self._connect() as conn:
            for job in jobs:
                if not job.url:
                    continue
                cur = conn.execute(
                    """
                    INSERT OR IGNORE INTO jobs (
                        job_hash, url, title, company, location,
                        source, query_used, description, date_posted,
                        role_category, relevance_score, summary
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        job.job_hash,
                        job.url,
                        job.title,
                        job.company,
                        job.location,
                        job.source,
                        job.query_used,
                        job.description,
                        job.date_posted,
                        job.role_category,
                        job.relevance_score,
                        job.summary,
                    ),
                )
                inserted += cur.rowcount
        return inserted

    def get_unsorted_jobs(self) -> list[sqlite3.Row]:
        """Return jobs that have not yet been classified into a role."""
        with self._connect() as conn:
            return conn.execute(
                "SELECT * FROM jobs WHERE role_category = 'Unassigned' ORDER BY id DESC"
            ).fetchall()

    def get_all_jobs(self) -> list[sqlite3.Row]:
        """Return all stored jobs."""
        with self._connect() as conn:
            return conn.execute("SELECT * FROM jobs ORDER BY id DESC").fetchall()

    def update_role_classification(
        self, job_id: int, role_category: str, relevance_score: int, summary: str
    ) -> None:
        """Update role classification and score for a stored job."""
        with self._connect() as conn:
            conn.execute(
                """
                UPDATE jobs
                SET role_category = ?, relevance_score = ?, summary = ?
                WHERE id = ?
                """,
                (role_category, relevance_score, summary, job_id),
            )

    def get_jobs_grouped_by_role(self) -> dict[str, list[sqlite3.Row]]:
        """Return all classified jobs grouped by role_category, sorted by relevance_score DESC."""
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT
                    j.*,
                    s.status AS hr_status,
                    s.reason AS hr_reason,
                    s.searched_at AS hr_searched_at,
                    COALESCE(c.confidence_level, s.confidence_level, '') AS hr_confidence_level,
                    COALESCE(c.company_website, s.company_website, '') AS hr_company_website,
                    COALESCE(c.company_linkedin_url, s.company_linkedin_url, '') AS hr_company_linkedin_url,
                    c.id AS hr_contact_id,
                    c.name AS hr_contact_name,
                    c.job_title AS hr_contact_title,
                    c.company AS hr_contact_company,
                    c.linkedin_url AS hr_linkedin_url,
                    c.work_email AS hr_work_email,
                    c.source_url AS hr_source_url,
                    c.verified_at AS hr_verified_at
                FROM jobs j
                LEFT JOIN application_hr_searches s ON s.job_id = j.id
                LEFT JOIN hr_contacts c ON c.id = s.contact_id
                ORDER BY j.role_category ASC, j.relevance_score DESC, j.date_posted DESC
                """
            ).fetchall()

        grouped: dict[str, list[sqlite3.Row]] = {}
        for row in rows:
            grouped.setdefault(row["role_category"], []).append(row)
        return grouped

    def get_job_by_id(self, job_id: int) -> sqlite3.Row | None:
        """Return a single job row by ID."""
        with self._connect() as conn:
            return conn.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()

    def get_hr_search(self, job_id: int) -> sqlite3.Row | None:
        """Return the HR search status and linked contact for a job application."""
        with self._connect() as conn:
            return conn.execute(
                """
                SELECT
                    s.*,
                    c.name AS contact_name,
                    c.job_title AS contact_title,
                    c.company AS contact_company,
                    c.linkedin_url,
                    c.work_email,
                    c.source_url,
                    c.verified_at
                FROM application_hr_searches s
                LEFT JOIN hr_contacts c ON c.id = s.contact_id
                WHERE s.job_id = ?
                """,
                (job_id,),
            ).fetchone()

    def create_pending_hr_search_if_missing(self, job_id: int) -> bool:
        """Insert a pending HR search row only if none exists for job_id.

        Returns True if a new pending row was created (caller should run the search),
        or False if a search already exists (prevents duplicate searches).
        """
        with self._connect() as conn:
            cur = conn.execute(
                """
                INSERT OR IGNORE INTO application_hr_searches (job_id, status, reason)
                VALUES (?, 'pending', 'Searching public sources for HR/recruiter contacts...')
                """,
                (job_id,),
            )
            return cur.rowcount > 0

    def upsert_hr_contact(
        self,
        name: str,
        job_title: str,
        company: str,
        linkedin_url: str,
        source_url: str,
        verified_at: str,
        work_email: str = "",
        company_website: str = "",
        company_linkedin_url: str = "",
        confidence_level: str = "confirmed_hiring_contact",
    ) -> int:
        """Reuse an existing HR contact by linkedin_url or insert a new verified contact."""
        with self._connect() as conn:
            existing = conn.execute(
                "SELECT id, work_email FROM hr_contacts WHERE linkedin_url = ?",
                (linkedin_url,),
            ).fetchone()
            if existing:
                if work_email and not existing["work_email"]:
                    conn.execute(
                        "UPDATE hr_contacts SET work_email = ? WHERE id = ?",
                        (work_email, existing["id"]),
                    )
                return int(existing["id"])

            cur = conn.execute(
                """
                INSERT INTO hr_contacts (
                    name, job_title, company, linkedin_url, work_email,
                    company_website, company_linkedin_url, confidence_level,
                    source_url, verified_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    name,
                    job_title,
                    company,
                    linkedin_url,
                    work_email,
                    company_website,
                    company_linkedin_url,
                    confidence_level,
                    source_url,
                    verified_at,
                ),
            )
            return int(cur.lastrowid)

    def update_hr_search_result(
        self,
        job_id: int,
        status: str,
        reason: str = "",
        contact_id: int | None = None,
        confidence_level: str = "",
        company_website: str = "",
        company_linkedin_url: str = "",
    ) -> None:
        """Update HR search outcome (verified, needs_review, or failed) for an application."""
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO application_hr_searches (
                    job_id, contact_id, status, confidence_level,
                    company_website, company_linkedin_url,
                    reason, searched_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)
                ON CONFLICT(job_id) DO UPDATE SET
                    contact_id = excluded.contact_id,
                    status = excluded.status,
                    confidence_level = excluded.confidence_level,
                    company_website = excluded.company_website,
                    company_linkedin_url = excluded.company_linkedin_url,
                    reason = excluded.reason,
                    searched_at = CURRENT_TIMESTAMP,
                    updated_at = CURRENT_TIMESTAMP
                """,
                (
                    job_id,
                    contact_id,
                    status,
                    confidence_level,
                    company_website,
                    company_linkedin_url,
                    reason,
                ),
            )

    def set_hr_search_pending(self, job_id: int) -> None:
        """Reset an existing HR search record to pending for an explicit manual retry."""
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO application_hr_searches (job_id, status, reason, updated_at)
                VALUES (?, 'pending', 'Re-running 5-stage HR discovery pipeline...', CURRENT_TIMESTAMP)
                ON CONFLICT(job_id) DO UPDATE SET
                    status = 'pending',
                    reason = 'Re-running 5-stage HR discovery pipeline...',
                    updated_at = CURRENT_TIMESTAMP
                """,
                (job_id,),
            )

    def set_applied(self, job_id: int, applied: bool) -> bool:
        """Mark a job posting as applied or not applied."""
        with self._connect() as conn:
            cur = conn.execute(
                """
                UPDATE jobs
                SET applied = ?,
                    applied_at = CASE WHEN ? = 1 THEN CURRENT_TIMESTAMP ELSE NULL END
                WHERE id = ?
                """,
                (1 if applied else 0, 1 if applied else 0, job_id),
            )
            return cur.rowcount > 0

    def delete_job(self, job_id: int) -> bool:
        """Remove a job posting from the inventory by ID."""
        with self._connect() as conn:
            cur = conn.execute("DELETE FROM jobs WHERE id = ?", (job_id,))
            return cur.rowcount > 0
