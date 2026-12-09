from pathlib import Path

from tests.conftest import make_job

FIX = Path(__file__).parent / "fixtures" / "onsite"
LI_URL = "https://www.linkedin.com/jobs/view/123/?trk=abc"
HS_URL = "https://app.joinhandshake.com/stu/jobs/9876"


def _html(name):
    return (FIX / name).read_text()


def test_site_for():
    from app import onsite
    assert onsite.site_for("https://www.linkedin.com/jobs/view/123") == "linkedin"
    assert onsite.site_for("https://app.joinhandshake.com/jobs/9") == "handshake"
    assert onsite.site_for("https://boards.greenhouse.io/x") is None
    assert onsite.site_for("") is None


def test_external_id():
    from app import onsite
    assert onsite.external_id_for("linkedin", LI_URL) == "123"
    assert onsite.external_id_for("linkedin", "https://www.linkedin.com/jobs/search/?currentJobId=456&k=x") == "456"
    assert onsite.external_id_for("handshake", HS_URL) == "9876"


def test_extract_linkedin_without_jsonld():
    from app import onsite
    job = onsite.extract_job(LI_URL, _html("linkedin_job.html"))
    assert job["title"] == "Software Engineer Intern"
    assert job["company"] == "Acme"
    assert job["location"] == "New York, NY"
    assert "Python" in job["description"]
    assert job["source"] == "linkedin" and job["external_id"] == "123"
    assert job["apply_mode"] == "manual"


def test_extract_jsonld():
    from app import onsite
    job = onsite.extract_job(HS_URL, _html("handshake_job.html"))
    assert (job["title"], job["company"], job["location"]) == ("Data Science Intern", "Globex", "Boston, MA")
    assert job["source"] == "handshake" and job["external_id"] == "9876"


def test_extract_blank_returns_none():
    from app import onsite
    assert onsite.extract_job(LI_URL, _html("blank.html")) is None
    assert onsite.extract_job("https://example.com/x", _html("linkedin_job.html")) is None


def test_add_new_then_seen_again_counts_once(tmp_db):
    from app import onsite
    r = onsite.add_job_from_page(LI_URL, _html("linkedin_job.html"))
    assert r.created and not r.already_known and r.job_id
    r2 = onsite.add_job_from_page(LI_URL, _html("linkedin_job.html"))
    assert not r2.created and r2.job_id == r.job_id
    assert onsite.seen_counts()["linkedin"] == {"added": 1, "known": 0}


def test_add_known_from_greenhouse(tmp_db):
    from app import onsite
    from app.sources.base import make_job as mk
    tmp_db.upsert_job(mk(**make_job(title="Software Engineer Intern", location="New York, NY")))
    r = onsite.add_job_from_page(LI_URL, _html("linkedin_job.html"))
    assert r.already_known and not r.created and r.known_source == "greenhouse:acme"
    assert onsite.seen_counts()["linkedin"] == {"added": 0, "known": 1}


def test_known_only_from_other_onsite_site_is_not_known(tmp_db):
    from app import onsite
    html = _html("linkedin_job.html")
    onsite.add_job_from_page("https://app.joinhandshake.com/stu/jobs/55", html)
    r = onsite.add_job_from_page(LI_URL, html)
    assert not r.already_known and not r.created
    assert onsite.seen_counts()["linkedin"] == {"added": 1, "known": 0}


def test_unreadable_page_returns_none(tmp_db):
    from app import onsite
    assert onsite.add_job_from_page(LI_URL, _html("blank.html")) is None
    assert onsite.seen_counts() == {}


# ---- one form step ----
from app import filler
from app.answers import Lookup

F = filler.Field


def _plan(fields, lookups, profile=None):
    return filler.plan_fill(fields, profile or {"email": "other@x.com", "first_name": "Jordan"},
                            lambda label, ft: lookups.get(label, Lookup(None, "short", None, False)))


def test_step_values_skips_fields_with_user_text():
    from app import onsite
    plan = _plan([F("#email", "Email", "email"), F("#fn", "First name", "text")], {})
    vals = onsite.step_values(plan, {"#email": "me@x.com", "#fn": ""}, None)
    assert vals == {"#fn": "Jordan"}


def test_step_values_fills_choice_from_saved_answer():
    from app import onsite
    plan = _plan([F("#sel", "Authorized?", "select", options=["Yes", "No"])],
                 {"Authorized?": Lookup(5, "short", "Yes", False)})
    assert onsite.step_values(plan, {"#sel": ""}, None) == {"#sel": "Yes"}


def test_second_fill_keeps_user_edit():
    from app import onsite
    plan = _plan([F("#q", "Pronouns", "text")], {"Pronouns": Lookup(3, "short", "old", False)})
    prev = onsite.StepState(1, plan, {"#q": "old"})
    assert onsite.step_values(plan, {"#q": "edited"}, prev) == {}
    assert onsite.step_values(plan, {"#q": "old"}, prev) == {"#q": "old"}


def test_unlabelled_field_is_not_filled_from_memory():
    from app import onsite
    plan = _plan([F("input[name=\"x1\"]", "x1", "text", labelled=False)], {"x1": Lookup(3, "short", "zzz", True)})
    assert onsite.step_values(plan, {}, None) == {}


def test_highlight_selectors():
    from app import onsite
    fields = [F("#fn", "First name", "text"), F("#a", "Auth?", "select", options=["Yes"]),
              F("#w", "Why us?", "textarea"), F("#auto", "Sponsorship?", "text"), F("#cv", "Resume", "file")]
    plan = _plan(fields, {"Auth?": Lookup(5, "short", "Yes", False), "Sponsorship?": Lookup(6, "short", "No", True)})
    assert set(onsite.highlight_selectors(plan)) == {"#a", "#w", "#cv"}


def test_safe_lookup_falls_back(tmp_db):
    from app import onsite

    def boom(label, ft):
        raise RuntimeError("no key")
    lk = onsite.safe_lookup(boom)("Why us?", "textarea")
    assert isinstance(lk, Lookup) and lk.answer is None


def test_scan_scoped_to_dialog():
    import shutil
    from playwright.sync_api import sync_playwright
    exe = shutil.which("google-chrome") or shutil.which("chromium")
    with sync_playwright() as p:
        b = p.chromium.launch(headless=True, executable_path=exe) if exe else p.chromium.launch(headless=True)
        page = b.new_page()
        page.goto((FIX / "easy_apply_step.html").as_uri())
        root = page.evaluate(filler.ROOT_JS)
        labels = [f.label for f in filler.scan_form(page, root)]
        assert "Search jobs" not in labels and "First name" in labels and len(labels) == 6
        assert "Search jobs" in [f.label for f in filler.scan_form(page)]
        b.close()


# ---- learning on Next ----
def _q(tmp_db, text, answer, streak=0, auto=0, kind="short"):
    from app import answers
    with tmp_db.db() as c:
        cur = c.execute("INSERT INTO questions(norm_text, text, kind, answer, confirm_streak, auto, updated_at) "
                        "VALUES(?,?,?,?,?,?,?)", (answers.normalize(text), text, kind, answer, streak, auto, tmp_db.now()))
        return cur.lastrowid


def _row(tmp_db, qid):
    with tmp_db.db() as c:
        return c.execute("SELECT * FROM questions WHERE id=?", (qid,)).fetchone()


def _actions(tmp_db):
    with tmp_db.db() as c:
        return [r["action"] for r in c.execute("SELECT action FROM question_log ORDER BY id")]


def _state(fields, lookups, filled=None):
    from app import onsite
    return onsite.StepState(1, _plan(fields, lookups, profile={}), filled or {})


def test_learn_confirm_and_change(tmp_db):
    from app import onsite
    a = _q(tmp_db, "Authorized?", "Yes", streak=1)
    b = _q(tmp_db, "Pronouns", "he/him", streak=2)
    st = _state([F("#a", "Authorized?", "select", options=["Yes", "No"]), F("#b", "Pronouns", "text")],
                {"Authorized?": Lookup(a, "short", "Yes", False), "Pronouns": Lookup(b, "short", "he/him", False)},
                {"#a": "Yes", "#b": "he/him"})
    assert onsite.learn_step(st, {"#a": "Yes", "#b": "they/them"}) == 2
    assert _row(tmp_db, a)["confirm_streak"] == 2
    assert _row(tmp_db, b)["confirm_streak"] == 0 and _row(tmp_db, b)["answer"] == "they/them"


def test_learn_new_question(tmp_db):
    from app import onsite
    st = _state([F("#w", "Why us?", "textarea")], {"Why us?": Lookup(None, "writing", None, False)})
    assert onsite.learn_step(st, {"#w": "Because"}) == 1
    with tmp_db.db() as c:
        r = c.execute("SELECT * FROM questions").fetchone()
    assert (r["text"], r["answer"], r["kind"]) == ("Why us?", "Because", "writing")


def test_learn_cleared_saved_answer_is_cancelled(tmp_db):
    from app import onsite
    a = _q(tmp_db, "Pronouns", "he/him", streak=2)
    st = _state([F("#b", "Pronouns", "text")], {"Pronouns": Lookup(a, "short", "he/him", False)}, {"#b": "he/him"})
    onsite.learn_step(st, {"#b": ""})
    assert _actions(tmp_db) == ["cancelled"] and _row(tmp_db, a)["confirm_streak"] == 0


def test_learn_empty_new_question_skipped_and_none_state(tmp_db):
    from app import onsite
    st = _state([F("#w", "Why us?", "textarea")], {})
    assert onsite.learn_step(st, {"#w": ""}) == 0
    assert onsite.learn_step(None, {"#w": "x"}) == 0
    assert _actions(tmp_db) == []


def test_learn_never_records_unlabelled(tmp_db):
    from app import onsite
    st = _state([F('input[name="x1"]', "x1", "text", labelled=False)], {})
    assert onsite.learn_step(st, {'input[name="x1"]': "hello"}) == 0


def test_learn_auto_answer(tmp_db):
    from app import onsite
    a = _q(tmp_db, "Sponsorship?", "No", streak=3, auto=1)
    st = _state([F("#s", "Sponsorship?", "text")], {"Sponsorship?": Lookup(a, "short", "No", True)}, {"#s": "No"})
    onsite.learn_step(st, {"#s": "No"})
    assert _actions(tmp_db) == ["auto"]


def test_learn_again_after_rejected_next_records_only_changes(tmp_db):
    from app import onsite
    a = _q(tmp_db, "Authorized?", "Yes", streak=0)
    st = _state([F("#a", "Authorized?", "select", options=["Yes", "No"]), F("#w", "Why us?", "textarea")],
                {"Authorized?": Lookup(a, "short", "Yes", False), "Why us?": Lookup(None, "writing", None, False)},
                {"#a": "Yes"})
    assert onsite.learn_step(st, {"#a": "Yes", "#w": ""}) == 1        # site rejects: Why us? empty
    assert onsite.learn_step(st, {"#a": "Yes", "#w": "Because"}) == 1  # C fixes it, clicks Next again
    assert _actions(tmp_db) == ["confirmed", "new"]
    assert _row(tmp_db, a)["confirm_streak"] == 1


def test_learn_auto_answer_app_could_not_set_is_ignored(tmp_db):
    from app import onsite
    a = _q(tmp_db, "Sponsorship?", "No", streak=3, auto=1)
    st = _state([F("#s", "Sponsorship?", "select", options=["Y"])], {"Sponsorship?": Lookup(a, "short", "No", True)})
    assert onsite.learn_step(st, {"#s": ""}) == 0
    assert _row(tmp_db, a)["auto"] == 1


def test_strict_extract_skips_apply_step_pages():
    from app import onsite
    html = "<html><body><h1>Contact information</h1></body></html>"
    url = "https://smartapply.indeed.com/beta/indeedapply/form/contact-info"
    assert onsite.extract_job(url, html, strict=True) is None
    assert onsite.extract_job(LI_URL, _html("linkedin_job.html"), strict=True)["external_id"] == "123"
    assert onsite.external_id_for("glassdoor", "https://www.glassdoor.com/job-listing/x.htm?jl=777") == "777"


def test_learn_step_records_under_plain_question(tmp_db):
    from app import answers, filler, onsite
    q = filler.PlanQuestion(filler.Field("#r", "Reminder: one role only", "text"),
                            answers.Lookup(None, "short", None, False), ask="Do you understand you can apply for one role?")
    st = onsite.StepState(1, filler.FillPlan(questions=[q]), {})
    onsite.learn_step(st, {"#r": "Yes"})
    got = answers.lookup("Do you understand you can apply for one role?", "text",
                         matcher=lambda *a: None, classifier=answers.rule_kind)
    assert got.answer == "Yes"


def test_remembered_not_a_question_is_dropped_onsite(tmp_db):
    from app import answers, filler, onsite
    from app.ai_models import FieldMeaning
    answers.read_field("", "text", [], "Select...",
                       interpreter=lambda *a: FieldMeaning(question="Which?", kind="short", is_question=False))
    helper = filler.PlanQuestion(filler.Field("#h", "q9", "text", labelled=False, context="Select..."), None)
    real = filler.PlanQuestion(filler.Field("#r", "Visa?", "text"), None)
    assert onsite.read_questions([helper, real]) == [real]
    assert helper.not_question and helper.no_memory


# ---- human-style filling: rule exceptions, flags ----
def test_apply_exceptions_answers_question_and_profile_field(tmp_db):
    from app import filler, onsite, rules
    rules.save_exception("www.linkedin.com", "Pronouns", "question_match", "they/them", "value", "r")
    rules.save_exception("www.linkedin.com", "First name", "profile_map", "preferred_name", "profile_key", "r")
    rules.save_exception("www.linkedin.com", "Fax", "reading", "", "skip", "r")
    plan = _plan([F("#fn", "First name", "text"), F("#p", "Pronouns", "text"), F("#x", "Fax", "text")], {})
    onsite.apply_exceptions("www.linkedin.com", plan, {"first_name": "Jordan", "preferred_name": "Jo"})
    assert "#fn" not in plan.known
    by = {q.field.selector: q for q in plan.questions}
    assert by["#fn"].lookup.answer == "Jo" and by["#fn"].lookup.auto
    assert by["#p"].lookup.answer == "they/them" and by["#p"].refs[0].kind == "exception"
    assert by["#x"].not_question and by["#x"].no_memory
    assert onsite.step_values(plan, {}, None) == {"#fn": "Jo", "#p": "they/them"}


def test_apply_exceptions_other_site_untouched(tmp_db):
    from app import onsite, rules
    rules.save_exception("other.test", "Pronouns", "question_match", "they/them", "value", "r")
    plan = _plan([F("#p", "Pronouns", "text")], {})
    onsite.apply_exceptions("www.linkedin.com", plan, {})
    assert plan.questions[0].lookup.answer is None


def test_flag_notes_and_highlights():
    from app import onsite
    plan = _plan([F("#g", "Gender", "text"), F("#w", "Why us?", "textarea"), F("#d", "Doubt", "text"),
                  F("#c", "Changed", "text"), F("#y", "Plain", "text")], {})
    by = {q.field.selector: q for q in plan.questions}
    by["#g"].guess_note = "assumed from resume"
    by["#w"].guess_note = "Claude's draft: read it before you submit."
    by["#d"].claude_note = "Claude thinks: No — reason"
    by["#c"].changed_rule = "wrong choice"
    notes = onsite.flag_notes(plan)
    assert notes == {"#g": "Claude's guess: assumed from resume", "#w": "Claude's draft: read it before you submit.",
                     "#d": "Claude thinks: No — reason", "#c": "Claude changed a rule: wrong choice"}
    assert set(onsite.highlight_selectors(plan)) == {"#y"}


def test_learn_changed_exception_answer_forgets_it(tmp_db):
    from app import onsite, readpage, rules
    rules.save_exception("www.linkedin.com", "Pronouns", "question_match", "they/them", "value", "r")
    plan = _plan([F("#p", "Pronouns", "text")], {})
    onsite.apply_exceptions("www.linkedin.com", plan, {})
    st = onsite.StepState(1, plan, {"#p": "they/them"}, host="www.linkedin.com")
    onsite.learn_step(st, {"#p": "she/her"})
    assert rules.exception_for("www.linkedin.com", "Pronouns") is None


def test_learn_kept_exception_answer_stays(tmp_db):
    from app import onsite, rules
    rules.save_exception("www.linkedin.com", "Pronouns", "question_match", "they/them", "value", "r")
    plan = _plan([F("#p", "Pronouns", "text")], {})
    onsite.apply_exceptions("www.linkedin.com", plan, {})
    st = onsite.StepState(1, plan, {"#p": "they/them"}, host="www.linkedin.com")
    onsite.learn_step(st, {"#p": "they/them"})
    assert rules.exception_for("www.linkedin.com", "Pronouns") is not None


# ---- Claude's read: known pages and follow-up rounds (no browser) ----
class _Sess:
    def call(self, fn, timeout=None):
        return fn(None)


def _maps(monkeypatch, size):
    """page_map returns a map with size["n"] controls (a test grows it when the app fills something)."""
    from app import pagemap
    from app.pagemap import CTRL, MapControl, PageMap

    def pm(page):
        n = size["n"]
        cs = {f"c{i}": MapControl(id=f"c{i}", kind="text", label=f"Q{i}") for i in range(1, n + 1)}
        return PageMap(lines=[CTRL + k for k in cs], controls=cs, sig=f"sig{n}")
    monkeypatch.setattr(pagemap, "page_map", pm)
    monkeypatch.setattr(pagemap, "link_fields", lambda page, fields: {})


def test_known_page_is_not_read(tmp_db, monkeypatch):
    from app import onsite, rules
    from app.ai_models import PageRead
    _maps(monkeypatch, {"n": 1})
    calls = []
    a = onsite.OnsiteAssistant(lambda: _Sess(), reader=lambda *x, **k: calls.append(1) or PageRead(items=[], disagree=[]))
    plan = _plan([], {})
    a._read(None, plan, None, "www.linkedin.com")
    assert calls == [1] and rules.read_page_known("www.linkedin.com", "sig1")
    a._read(None, plan, None, "www.linkedin.com")
    assert calls == [1]  # already read in full, nothing unanswered: no second read


def test_followups_stop_after_three_rounds(tmp_db, monkeypatch):
    from app import onsite
    from app.ai_models import PageRead, ReadItem
    size = {"n": 1}
    _maps(monkeypatch, size)
    reads = []

    def reader(outline, *a, **k):
        reads.append(outline)
        cid = outline.splitlines()[-1].split("]")[0][1:]
        return PageRead(items=[ReadItem(question="Q", controls=[cid], do="type", value="x", source="guess")], disagree=[])
    a = onsite.OnsiteAssistant(lambda: _Sess(), reader=reader)

    def put(page, plan, prev, only):
        size["n"] += 1  # every fill reveals another question
        return {s: "x" for s in only}
    monkeypatch.setattr(a, "_put", put)
    plan = _plan([], {})
    _, pm = a._read(None, plan, None, "")
    size["n"] += 1  # the first fill revealed one
    typed, cut = a._followups(None, plan, None, "", pm)
    assert cut and len(reads) == 1 + 3 and len(typed) == 3
    assert "(new)" in reads[1]


def test_read_out_of_usage_turns_reads_off(tmp_db, monkeypatch):
    from app import ai, onsite
    _maps(monkeypatch, {"n": 1})
    calls = []

    def reader(*a, **k):
        calls.append(1)
        raise ai.AIStop("out")
    a = onsite.OnsiteAssistant(lambda: _Sess(), reader=reader)
    assert a._read(None, _plan([], {}), None, "")[0] is None
    assert a._read(None, _plan([], {}), None, "") == (None, None) and calls == [1]


def test_fill_message():
    from app import onsite
    plan = _plan([F("#g", "Gender", "text"), F("#y", "Plain", "text")], {})
    plan.questions[0].guess_note = "x"
    assert onsite.fill_message(3, plan) == ("Filled 3. 1 is Claude's guess (orange): check them. 1 needs you (yellow)."
                                            " Click Next yourself; your answers are remembered.")
    assert "kept appearing" in onsite.fill_message(0, _plan([], {}), cut=True)


class _FilePage:
    def __init__(self, has_file=False):
        self.uploads = []
        self.has_file = has_file

    def eval_on_selector(self, sel, js, arg=None):
        return self.has_file

    def set_input_files(self, sel, path, timeout=None):
        self.uploads.append((sel, str(path)))


def test_resume_uploaded_when_assistant_has_one(tmp_path):
    from app import onsite
    from app.filler import FillPlan
    r = tmp_path / "r.pdf"
    r.write_bytes(b"%PDF")
    a = onsite.OnsiteAssistant(lambda: None, resume_path=lambda: str(r), reader=None)
    page = _FilePage()
    assert a._upload(page, FillPlan(resume_selector="#resume")) is True
    assert page.uploads == [("#resume", str(r))]


def test_resume_not_uploaded_on_linkedin_box_or_when_already_chosen(tmp_path):
    from app import onsite
    from app.filler import FillPlan
    r = tmp_path / "r.pdf"
    r.write_bytes(b"%PDF")
    page = _FilePage()
    assert onsite.OnsiteAssistant(lambda: None, reader=None)._upload(page, FillPlan(resume_selector="#resume")) is False
    chosen = _FilePage(has_file=True)
    a = onsite.OnsiteAssistant(lambda: None, resume_path=lambda: str(r), reader=None)
    assert a._upload(chosen, FillPlan(resume_selector="#resume")) is False
    assert a._upload(page, FillPlan()) is False
    assert page.uploads == [] and chosen.uploads == []
