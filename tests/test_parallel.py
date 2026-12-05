import sqlite3
import threading
import time
from types import SimpleNamespace

from app import ai
from app.ai_models import ConnectionCheck


class BlockingClient:
    def __init__(self):
        self.now = self.max_seen = 0
        self.lock = threading.Lock()
        self.release = threading.Event()
        self.beta = SimpleNamespace(messages=SimpleNamespace(parse=self._parse))

    def _parse(self, **kw):
        with self.lock:
            self.now += 1
            self.max_seen = max(self.max_seen, self.now)
        self.release.wait(5)
        with self.lock:
            self.now -= 1
        return SimpleNamespace(stop_reason="end_turn", parsed_output=ConnectionCheck(ok=True), stop_details=None)


def test_claude_calls_never_exceed_limit(tmp_db):
    tmp_db.set_setting("parallel_lookups", "2")
    fake = BlockingClient()
    threads = [threading.Thread(target=ai._call, args=(ConnectionCheck, "i", "u"), kwargs={"client": fake})
               for _ in range(6)]
    for t in threads:
        t.start()
    time.sleep(0.3)
    assert fake.max_seen == 2
    fake.release.set()
    for t in threads:
        t.join(5)
    assert fake.max_seen == 2


def test_parallel_limit_default_and_clamp(tmp_db):
    assert ai.parallel_limit() == 3
    tmp_db.set_setting("parallel_lookups", "9")
    assert ai.parallel_limit() == 5
    tmp_db.set_setting("parallel_lookups", "junk")
    assert ai.parallel_limit() == 3


def test_prep_error_column_migrates(tmp_path, monkeypatch):
    monkeypatch.setenv("JOBAPP_DATA_DIR", str(tmp_path))
    con = sqlite3.connect(tmp_path / "jobs.db")
    con.execute("CREATE TABLE jobs (id INTEGER PRIMARY KEY, source TEXT NOT NULL, external_id TEXT NOT NULL, "
                "title TEXT NOT NULL, UNIQUE(source, external_id))")
    con.commit(); con.close()
    from app import db
    db.init_db()
    with db.db() as c:
        assert "prep_error" in {r["name"] for r in c.execute("PRAGMA table_info(jobs)")}
