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
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                )
                """
            )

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
                SELECT * FROM jobs
                ORDER BY role_category ASC, relevance_score DESC, date_posted DESC
                """
            ).fetchall()

        grouped: dict[str, list[sqlite3.Row]] = {}
        for row in rows:
            grouped.setdefault(row["role_category"], []).append(row)
        return grouped
