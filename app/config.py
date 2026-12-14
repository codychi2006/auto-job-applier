import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

MODEL = os.environ.get("JOBAPP_MODEL", "claude-opus-5-5")
USER_AGENT = "auto-job-applier/0.1 (personal job search tool)"
HTTP_TIMEOUT = 20.0
HOST_DELAY = 1.0
# Public job-board APIs built for this: half the gap, back to HOST_DELAY once one says "slow down" (HTTP 429).
FAST_HOSTS = ("boards-api.greenhouse.io", "api.lever.co", "api.ashbyhq.com", "apply.workable.com",
              "api.smartrecruiters.com")
FAST_HOST_DELAY = 0.5
BLOCKED_DOMAINS = ("linkedin.com", "indeed.com", "joinhandshake.com", "glassdoor.com")


def data_dir() -> Path:
    d = Path(os.environ.get("JOBAPP_DATA_DIR", ROOT / "data"))
    d.mkdir(parents=True, exist_ok=True)
    return d


def db_path() -> Path:
    return data_dir() / "jobs.db"


def upload_dir() -> Path:
    d = data_dir() / "uploads"
    d.mkdir(parents=True, exist_ok=True)
    return d
