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


# ---- routes ----
@pytest.fixture
def web(tmp_db, monkeypatch):
    from app import ai, main
    from app.ai_models import ExperienceDraft, ExtractedLibrary
    calls = []

    def fake_extract(text, client=None):
        calls.append(text)
        return ExtractedLibrary(items=[ExperienceDraft(kind="work", title=f"Role from {text}", org="Acme",
                                                       start="2024", end="2025", bullets=["Did x"], skills=["Go"])])
    monkeypatch.setattr(ai, "extract_library", fake_extract)
    monkeypatch.setattr("app.resume.MIN_CHARS", 5)
    monkeypatch.setattr(main, "run_bg", lambda name, fn, *a: fn(*a))
    main.LIBRARY_DRAFTS.clear()
    return TestClient(main.app), main, calls


def _upload(client, url, name, body):
    return client.post(url, files={"file": (name, body, "text/plain")}, follow_redirects=False)


def test_extract_saves_entries_to_library(web, tmp_db):
    """Extracted entries go straight into the library (kept across restarts), linked to their resume."""
    client, main, calls = web
    _upload(client, "/resumes", "a.txt", b"first resume")
    rid = tmp_db.list_resumes()[0]["id"]
    rows = tmp_db.list_experiences()
    assert [(e["title"], e["resume_id"], e["on_resume"], e["bullets"], e["skills"]) for e in rows] == \
        [("Role from first resume", rid, 1, "Did x", "Go")]
    assert main.LIBRARY_DRAFTS == {}
    tmp_db.save_experience(_exp("Manual"))
    r = client.post(f"/resumes/{rid}/extract", follow_redirects=False)  # again: rewrites only this resume's entries
    assert r.status_code == 303
    assert sorted(e["title"] for e in tmp_db.list_experiences()) == ["Manual", "Role from first resume"]
    assert client.post("/resumes/999/extract").status_code == 404


def test_replace_route_swaps_file_and_text(web, tmp_db):
    from pathlib import Path
    client, main, calls = web
    _upload(client, "/resumes", "a.txt", b"first resume")
    old = tmp_db.list_resumes()[0]
    r = _upload(client, f"/resumes/{old['id']}/replace", "a_fixed.txt", b"fixed resume")
    assert r.status_code == 303
    new = tmp_db.get_resume(old["id"])
    assert (new["filename"], new["text"]) == ("a_fixed.txt", "fixed resume")
    assert Path(new["path"]).exists() and not Path(old["path"]).exists()
    assert len(tmp_db.list_resumes()) == 1
    assert [e["title"] for e in tmp_db.list_experiences()] == ["Role from fixed resume"]


def test_replace_bad_file_leaves_resume(web, tmp_db):
    from pathlib import Path
    client, main, calls = web
    _upload(client, "/resumes", "a.txt", b"first resume")
    old = tmp_db.list_resumes()[0]
    before = set(Path(old["path"]).parent.iterdir())
    r = _upload(client, f"/resumes/{old['id']}/replace", "bad.xyz", b"???")
    assert r.status_code == 400
    assert dict(tmp_db.get_resume(old["id"])) == dict(old)
    assert set(Path(old["path"]).parent.iterdir()) == before
    assert _upload(client, "/resumes/999/replace", "a.txt", b"x").status_code == 404


def test_import_rewrites_linked_entries(web, tmp_db):
    client, main, calls = web
    _upload(client, "/resumes", "a.txt", b"first resume")
    rid = tmp_db.list_resumes()[0]["id"]
    tmp_db.save_experience(_exp("Manual"))
    tmp_db.save_experience(_exp("Stale", resume_id=rid))
    main.LIBRARY_DRAFTS[rid] = [{"kind": "work", "title": "Role", "org": "", "start": "", "end": ""}]
    client.post("/library/import", data={"resume_id": rid, "keep_0": "on", "title_0": "Edited title",
                                         "bullets_0": "Did x", "skills_0": "Go"})
    rows = {e["title"]: e for e in tmp_db.list_experiences()}
    assert set(rows) == {"Manual", "Edited title"}
    assert rows["Edited title"]["resume_id"] == rid and rows["Manual"]["resume_id"] is None
    assert rid not in main.LIBRARY_DRAFTS


def test_import_none_kept_clears_linked(web, tmp_db):
    client, main, calls = web
    _upload(client, "/resumes", "a.txt", b"first resume")
    rid = tmp_db.list_resumes()[0]["id"]
    tmp_db.save_experience(_exp("Stale", resume_id=rid))
    main.LIBRARY_DRAFTS[rid] = [{"kind": "work", "title": "Role", "org": "", "start": "", "end": ""}]
    client.post("/library/import", data={"resume_id": rid})
    assert tmp_db.list_experiences() == []


def test_import_without_pending_drafts_keeps_entries(web, tmp_db):
    client, main, calls = web
    _upload(client, "/resumes", "a.txt", b"first resume")
    rid = tmp_db.list_resumes()[0]["id"]
    form = {"resume_id": rid, "keep_0": "on", "title_0": "Saved"}
    main.LIBRARY_DRAFTS[rid] = [{"kind": "work", "title": "Role", "org": "", "start": "", "end": ""}]
    client.post("/library/import", data=form)
    client.post("/library/import", data=form)  # double-click / re-POST / server restarted
    assert [e["title"] for e in tmp_db.list_experiences()] == ["Saved"]


def test_replace_keeps_library_when_extraction_fails(web, tmp_db, monkeypatch):
    from app import ai
    client, main, calls = web
    _upload(client, "/resumes", "a.txt", b"first resume")
    rid = tmp_db.list_resumes()[0]["id"]

    def boom(text, client=None):
        raise ai.AIError("no key")
    monkeypatch.setattr(ai, "extract_library", boom)
    monkeypatch.setattr(main, "run_bg", lambda name, fn, *a: None)  # extraction never finishes
    _upload(client, f"/resumes/{rid}/replace", "a2.txt", b"fixed resume")
    assert [e["title"] for e in tmp_db.list_experiences()] == ["Role from first resume"]  # never emptied


def test_extraction_redoes_if_file_replaced_mid_run(web, tmp_db, monkeypatch):
    from app import ai
    client, main, calls = web
    _upload(client, "/resumes", "a.txt", b"first resume")
    rid = tmp_db.list_resumes()[0]["id"]
    real = ai.extract_library
    swapped = []

    def slow(text, client=None):
        if not swapped:  # the person replaces the file while Claude is still reading the old one
            swapped.append(1)
            tmp_db.replace_resume_file(rid, "a2.txt", "/x/a2", "fixed resume")
        return real(text)
    monkeypatch.setattr(ai, "extract_library", slow)
    client.post(f"/resumes/{rid}/extract")
    assert [e["title"] for e in tmp_db.list_experiences()] == ["Role from fixed resume"]


def test_replace_survives_locked_old_file(web, tmp_db, monkeypatch):
    from pathlib import Path
    client, main, calls = web
    _upload(client, "/resumes", "a.txt", b"first resume")
    rid = tmp_db.list_resumes()[0]["id"]
    real_unlink = Path.unlink

    def locked(self, missing_ok=False):
        if self.name.endswith("_a.txt"):
            raise PermissionError("open in Word")
        return real_unlink(self, missing_ok=missing_ok)
    monkeypatch.setattr(Path, "unlink", locked)
    r = _upload(client, f"/resumes/{rid}/replace", "a2.txt", b"fixed resume")
    assert r.status_code == 303 and [e["title"] for e in tmp_db.list_experiences()] == ["Role from fixed resume"]


def test_active_experiences_with_no_resume(tmp_db):
    tmp_db.save_experience(_exp("Manual"))
    assert [e["title"] for e in tmp_db.active_experiences()] == ["Manual"]


def test_replace_records_time_and_old_name(tmp_db):
    a = tmp_db.add_resume("a.pdf", "/x/a", "old")
    first = tmp_db.get_resume(a)
    tmp_db.replace_resume_file(a, "a_fixed.pdf", "/x/a2", "new")
    r = tmp_db.get_resume(a)
    assert r["uploaded_at"] == first["uploaded_at"]  # original upload time kept
    assert r["replaced_at"] and r["replaced_from"] == "a.pdf"


def test_resumes_page_shows_replaced_note(web, tmp_db):
    client, main, calls = web
    _upload(client, "/resumes", "a.txt", b"first resume")
    rid = tmp_db.list_resumes()[0]["id"]
    r = _upload(client, f"/resumes/{rid}/replace", "a_fixed.txt", b"fixed resume")
    assert r.headers["location"] == f"/resumes?replaced={rid}"
    page = client.get(r.headers["location"]).text
    assert "Replaced a.txt with a_fixed.txt" in page  # one-time banner
    assert "was a.txt" in page                        # lasting note in the table


def test_library_keeps_education_fields(tmp_db):
    rid = tmp_db.add_resume("a.pdf", "/x/a", "t")
    tmp_db.replace_resume_experiences(rid, [
        _exp("B.S. Computer Science", kind="education", org="SBU", degree="B.S.", field_of_study="Computer Science",
             gpa="3.8"),
        _exp("Intern", org="Acme", location="New York, NY"),
        _exp("Old draft")])  # a draft without the new keys still saves
    rows = {e["title"]: e for e in tmp_db.active_experiences()}
    assert rows["B.S. Computer Science"]["gpa"] == "3.8"
    assert rows["B.S. Computer Science"]["field_of_study"] == "Computer Science"
    assert rows["Intern"]["location"] == "New York, NY"
    assert rows["Old draft"]["degree"] in ("", None)


def test_extracted_draft_has_education_fields():
    from app.ai_models import ExperienceDraft
    d = ExperienceDraft(kind="education", title="B.S. CS", org="SBU", start="", end="", bullets=[], skills=[])
    assert d.degree == "" and d.field_of_study == "" and d.gpa == "" and d.location == ""


def test_library_form_saves_education_fields(web, tmp_db):
    client, main, calls = web
    client.post("/library", data={"kind": "education", "title": "B.S. CS", "org": "SBU", "degree": "B.S.",
                                  "field_of_study": "Computer Science", "gpa": "3.9", "on_resume": "on"})
    e = tmp_db.list_experiences()[0]
    assert (e["degree"], e["field_of_study"], e["gpa"]) == ("B.S.", "Computer Science", "3.9")
    assert 'name="gpa"' in client.get(f"/library?edit={e['id']}").text


def test_import_keeps_education_fields(web, tmp_db):
    client, main, calls = web
    _upload(client, "/resumes", "a.txt", b"first resume")
    rid = tmp_db.list_resumes()[0]["id"]
    main.LIBRARY_DRAFTS[rid] = [{"kind": "education", "title": "B.S. CS", "org": "SBU", "start": "", "end": "",
                                 "bullets": [], "skills": [], "degree": "B.S.", "field_of_study": "CS", "gpa": "3.7",
                                 "location": ""}]
    client.post("/library/import", data={"resume_id": rid, "keep_0": "on", "gpa_0": "3.7"})
    e = [x for x in tmp_db.list_experiences() if x["title"] == "B.S. CS"][0]
    assert (e["degree"], e["gpa"]) == ("B.S.", "3.7")
