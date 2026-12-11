"""Cover letter box on the review form: drafted by Claude, saved as a PDF, attached on Save and fill."""
from pypdf import PdfReader

from app import coverpdf


def _text(p):
    return "\n".join(pg.extract_text() for pg in PdfReader(str(p)).pages)


def test_pdf_has_text(tmp_path):
    p = coverpdf.write_pdf("Dear Hiring Team,\n\nI built a Flask app used by 40 students.", tmp_path / "c.pdf")
    assert p.exists() and "Flask app used by 40 students" in _text(p)


def test_pdf_handles_unicode_punctuation(tmp_path):
    p = coverpdf.write_pdf("I “love” it — really • truly… café 中", tmp_path / "c.pdf")
    t = _text(p)
    assert '"love"' in t and "really" in t and "café" in t


def test_pdf_long_text_wraps_pages(tmp_path):
    p = coverpdf.write_pdf(("word " * 300 + "\n") * 10, tmp_path / "c.pdf")
    assert len(PdfReader(str(p)).pages) >= 2


def test_file_name():
    assert coverpdf.file_name({"first_name": "Ada", "last_name": "Lo"}) == "Ada Lo Cover Letter.pdf"
    assert coverpdf.file_name({}) == "Cover Letter.pdf"
    assert coverpdf.file_name({"first_name": "A/B"}) == "AB Cover Letter.pdf"


# ---- the run drafts the letter and attaches it ----
import pytest

from app import answers, db as _db, runner
from app.ai_models import CoverLetter
from app.filler import Field
from tests.test_runner import FakeSession, seed, states, wait_for

NAME = Field("#n", "Preferred pronouns", "text", required=True)
COVER = Field("#cl", "Cover Letter", "file")
COVER_REQ = Field("#cl", "Cover Letter", "file", required=True)


@pytest.fixture(autouse=True)
def _cleanup():
    yield
    runner.close()


class Session(FakeSession):
    def fill_job(self, job_id, plan, values, resume_path, cover=None, drafted=None):
        self.filled.append((job_id, dict(values), cover))


def _run(db, ids, fake, claude=True):
    def next_job(exclude):
        return next((db.get_job(i) for i in ids if i not in exclude), None)
    runner.close()
    return runner.start_run(1, next_job, lambda label, ftype: answers.lookup(
        label, ftype, matcher=lambda a, b: None, classifier=answers.rule_kind),
        profile=lambda: {"first_name": "Ada", "last_name": "Lo"}, resume_path=lambda: None,
        session=lambda: fake, interpret=(lambda *a: None) if claude else None)


@pytest.fixture
def drafts(monkeypatch):
    calls = []

    def fake(job, resume_text, library, profile, client=None):
        calls.append(job["id"])
        return CoverLetter(text=f"Dear {job['company']} team, I build things.")
    monkeypatch.setattr(runner, "cover_letter", fake)
    return calls


def _trust(label, answer="they/them"):
    qid = answers.record(label, "text", answer, "new", None)
    for _ in range(3):
        answers.record(label, "text", answer, "confirmed", None, qid)


def test_planned_cover_upload_drafts_letter(tmp_db, drafts):
    tmp_db.add_resume("r.txt", "r", "Built a Flask app.")
    ids = seed(tmp_db, 1)
    run = _run(tmp_db, ids, Session(fields=[COVER_REQ]))
    wait_for(lambda: (tmp_db.latest_feedback("cover_letter", ids[0]) or {}).get("text"))
    assert tmp_db.latest_feedback("cover_letter", ids[0])["text"].startswith("Dear Acme team")
    assert drafts == [ids[0]]


def test_no_draft_when_letter_saved(tmp_db, drafts):
    tmp_db.add_resume("r.txt", "r", "Built a Flask app.")
    ids = seed(tmp_db, 1)
    tmp_db.save_feedback("cover_letter", {"text": "Mine."}, job_id=ids[0])
    run = _run(tmp_db, ids, Session(fields=[COVER, NAME]))
    wait_for(lambda: states(run).get(ids[0]) == "ready")
    assert drafts == []


def test_no_draft_without_claude(tmp_db, drafts):
    tmp_db.add_resume("r.txt", "r", "Built a Flask app.")
    ids = seed(tmp_db, 1)
    run = _run(tmp_db, ids, Session(fields=[COVER, NAME]), claude=False)
    wait_for(lambda: states(run).get(ids[0]) == "ready")
    assert drafts == [] and tmp_db.latest_feedback("cover_letter", ids[0]) is None


def test_required_cover_without_letter_blocks_auto_continue(tmp_db):
    _trust(NAME.label)
    ids = seed(tmp_db, 1)  # no resume: no draft, so nothing saved
    fake = Session(fields=[NAME, COVER_REQ])
    run = _run(tmp_db, ids, fake, claude=False)
    wait_for(lambda: states(run).get(ids[0]) == "ready")
    import time; time.sleep(0.2)
    assert states(run)[ids[0]] == "ready" and fake.filled == []


def test_optional_cover_auto_continue_attaches_saved_letter(tmp_db):
    _trust(NAME.label)
    ids = seed(tmp_db, 1)
    tmp_db.save_feedback("cover_letter", {"text": "Dear team, I build things."}, job_id=ids[0])
    fake = Session(fields=[NAME, COVER])
    run = _run(tmp_db, ids, fake, claude=False)
    wait_for(lambda: fake.filled)
    cover = fake.filled[0][2]
    assert cover is not None and cover.name == "Ada Lo Cover Letter.pdf"
    assert "I build things" in _text(cover)
