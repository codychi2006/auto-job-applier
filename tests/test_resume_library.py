import sqlite3

import pytest
from fastapi.testclient import TestClient

from tests.conftest import make_job


def _exp(title, **kw):
    return {"kind": "work", "title": title, "org": "", "start": "", "end": "", "bullets": "", "skills": "",
            "on_resume": 1, **kw}


def test_migration_adds_resume_id(tmp_path, monkeypatch):
    monkeypatch.setenv("JOBAPP_DATA_DIR", str(tmp_path))
    from app import db
    conn = sqlite3.connect(db.db_path())
    conn.execute("CREATE TABLE experiences (id INTEGER PRIMARY KEY, kind TEXT DEFAULT 'work', title TEXT NOT NULL,"
                 " org TEXT, start TEXT, end TEXT, bullets TEXT, skills TEXT, on_resume INTEGER DEFAULT 1)")
    conn.execute("INSERT INTO experiences(title) VALUES('Old')")
    conn.commit()
    conn.close()
    db.init_db()
    rows = db.list_experiences()
    assert rows[0]["title"] == "Old" and rows[0]["resume_id"] is None


def test_edit_keeps_resume_link(tmp_db):
    rid = tmp_db.add_resume("a.pdf", "/x/a.pdf", "text")
    eid = tmp_db.save_experience(_exp("Intern", resume_id=rid))
    tmp_db.save_experience(_exp("Intern edited"), eid)
    row = tmp_db.list_experiences()[0]
    assert row["title"] == "Intern edited" and row["resume_id"] == rid and row["resume_filename"] == "a.pdf"


def test_replace_resume_experiences_keeps_hand_added_and_other_resume(tmp_db):
    a = tmp_db.add_resume("a.pdf", "/x/a", "t")
    b = tmp_db.add_resume("b.pdf", "/x/b", "t")
    tmp_db.save_experience(_exp("Manual"))
    tmp_db.save_experience(_exp("A old", resume_id=a))
    tmp_db.save_experience(_exp("B entry", resume_id=b))
    assert tmp_db.replace_resume_experiences(a, [_exp("A new 1"), _exp("A new 2")]) == 2
    titles = sorted(e["title"] for e in tmp_db.list_experiences())
    assert titles == ["A new 1", "A new 2", "B entry", "Manual"]
    assert {e["resume_id"] for e in tmp_db.list_experiences() if e["title"].startswith("A new")} == {a}


def test_active_experiences_default_plus_manual(tmp_db):
    a = tmp_db.add_resume("a.pdf", "/x/a", "t")  # first upload becomes default
    b = tmp_db.add_resume("b.pdf", "/x/b", "t")
    tmp_db.save_experience(_exp("Manual"))
    tmp_db.save_experience(_exp("From A", resume_id=a))
    tmp_db.save_experience(_exp("From B", resume_id=b))
    assert sorted(e["title"] for e in tmp_db.active_experiences()) == ["From A", "Manual"]
    tmp_db.set_default_resume(b)
    assert sorted(e["title"] for e in tmp_db.active_experiences()) == ["From B", "Manual"]


def test_replace_resume_file_clears_only_its_scores(tmp_db):
    a = tmp_db.add_resume("a.pdf", "/x/a", "old text")
    b = tmp_db.add_resume("b.pdf", "/x/b", "t")
    tmp_db.upsert_job(make_job(external_id="1", url="u1"))
    tmp_db.upsert_job(make_job(external_id="2", url="u2", title="Other role"))
    j1, j2 = (tmp_db.job_id_for("greenhouse:acme", x) for x in ("1", "2"))
    tmp_db.update_job(j1, scored_resume_id=a, fit_score=80)
    tmp_db.update_job(j2, scored_resume_id=b, fit_score=70)
    old = tmp_db.replace_resume_file(a, "a2.pdf", "/x/a2", "new text")
    assert old == "/x/a"
    r = tmp_db.get_resume(a)
    assert (r["filename"], r["path"], r["text"]) == ("a2.pdf", "/x/a2", "new text")
    assert tmp_db.get_job(j1)["scored_resume_id"] is None
    assert tmp_db.get_job(j2)["scored_resume_id"] == b


def test_prescore_ignores_non_default_resume_entries(tmp_db):
    from app import prescore
    a = tmp_db.add_resume("a.pdf", "/x/a", "")
    b = tmp_db.add_resume("b.pdf", "/x/b", "")
    tmp_db.save_experience(_exp("A", skills="zigzaglang", resume_id=a))
    tmp_db.save_experience(_exp("B", skills="fortranx", resume_id=b))
    tmp_db.upsert_job(make_job(title="Dev", description="Requires fortranx"))
    prescore.rescore_all()
    jid = tmp_db.list_jobs()[0]["id"]
    low = tmp_db.get_job(jid)["pre_score"]
    tmp_db.set_default_resume(b)
    prescore.rescore_all()
    assert tmp_db.get_job(jid)["pre_score"] > low
