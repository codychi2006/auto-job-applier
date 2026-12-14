import pytest


@pytest.fixture(autouse=True)
def _own_data_dir(tmp_path, monkeypatch):
    """Every test keeps its data (database, remembered lists, page log) in its own folder, never the app's."""
    monkeypatch.setenv("JOBAPP_DATA_DIR", str(tmp_path / "data"))


@pytest.fixture(autouse=True)
def _no_real_git_gh_claude(monkeypatch):
    """Diagnose and fix / Update app never run real git, gh or claude in tests (they'd reach GitHub)."""
    import subprocess
    from app import autofix

    def refuse(args, **kw):
        return subprocess.CompletedProcess(args, 127, "", "not run in tests")
    monkeypatch.setattr(autofix, "_subprocess_run", refuse)
    autofix._SETUP_CACHE.update(at=0.0, problems=None)


@pytest.fixture
def tmp_db(tmp_path, monkeypatch):
    monkeypatch.setenv("JOBAPP_DATA_DIR", str(tmp_path))
    from app import db
    db.init_db()
    from app import runner as _r
    _r._EXTRAS.clear()  # ticked extras are kept per job id for the app's lifetime; each test has its own db
    yield db
    from app import runner
    runner.close()


def make_job(**kw):
    job = {"source": "greenhouse:acme", "external_id": "1", "title": "Software Engineer",
           "company": "Acme", "location": "New York, NY", "remote": False,
           "url": "https://boards.greenhouse.io/acme/jobs/1", "apply_url": None,
           "description": "Build things with Python.", "posted_at": None}
    job.update(kw)
    return job
