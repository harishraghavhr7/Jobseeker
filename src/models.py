"""Data models for Jobseeker."""

from dataclasses import dataclass, field
import hashlib


@dataclass
class JobPosting:
    """Normalized representation of a discovered job posting."""

    title: str
    company: str
    location: str
    url: str
    source: str
    query_used: str
    description: str = ""
    date_posted: str = ""
    job_type: str = ""
    job_level: str = ""
    is_remote: bool = False
    role_category: str = "Unassigned"
    relevance_score: int = 0
    summary: str = ""
    job_hash: str = field(init=False)

    def __post_init__(self) -> None:
        normalized = f"{self.title.strip().lower()}|{self.company.strip().lower()}"
        self.job_hash = hashlib.sha256(normalized.encode("utf-8")).hexdigest()[:16]
