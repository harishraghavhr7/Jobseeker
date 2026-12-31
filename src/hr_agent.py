"""HR Contact Finder Agent entrypoint delegating to the 5-stage HR discovery pipeline."""

from src.hr_pipeline import normalize_linkedin_profile_url, run_hr_pipeline


def run_hr_contact_agent(job_id: int, cfg: dict) -> dict:
    """Run the 5-stage HR contact discovery pipeline for a single applied job."""
    return run_hr_pipeline(job_id, cfg)


__all__ = ["normalize_linkedin_profile_url", "run_hr_contact_agent"]
