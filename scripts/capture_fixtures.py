"""Refresh tests/fixtures/*.json from the live APIs (2 jobs each). Run on a machine with internet access."""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from app.sources.base import PoliteClient  # noqa: E402

FX = Path(__file__).resolve().parent.parent / "tests" / "fixtures"
SOURCES = {
    "greenhouse.json": ("https://boards-api.greenhouse.io/v1/boards/stripe/jobs?content=true", "jobs"),
    "lever.json": ("https://api.lever.co/v0/postings/palantir?mode=json", None),
    "ashby.json": ("https://api.ashbyhq.com/posting-api/job-board/ramp", "jobs"),
    "workable.json": ("https://apply.workable.com/api/v1/widget/accounts/huggingface", "jobs"),
    "smartrecruiters.json": ("https://api.smartrecruiters.com/v1/companies/Visa/postings", "content"),
    "remotive.json": ("https://remotive.com/api/remote-jobs?limit=2", "jobs"),
    "arbeitnow.json": ("https://www.arbeitnow.com/api/job-board-api", "data"),
    "themuse.json": ("https://www.themuse.com/api/public/jobs?page=0", "results"),
}


def main():
    c = PoliteClient()
    for name, (url, key) in SOURCES.items():
        try:
            data = c.get_json(url)
        except Exception as e:
            print(f"skip {name}: {e}")
            continue
        if key:
            data[key] = data[key][:2]
        else:
            data = data[:2]
        (FX / name).write_text(json.dumps(data, indent=1))
        print(f"wrote {name}")
    print("Note: the tests assert specific titles; update tests/test_sources.py to match new fixtures.")


if __name__ == "__main__":
    main()
