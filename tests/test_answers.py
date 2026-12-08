from app import answers

Q = "Are you legally authorized to work in the United States?"


def no_ai_match(text, cands):
    return None


def look(text, ftype="select", match=no_ai_match):
    return answers.lookup(text, ftype, matcher=match, classifier=lambda t, f: answers.rule_kind(t, f))


def test_normalize_us_variants():
    assert answers.normalize("Are you authorized to work in the United States? *") == \
        answers.normalize("are you authorized to work in the US (required)")


def test_unknown_question(tmp_db):
    r = look(Q)
    assert r.question_id is None and r.answer is None and r.auto is False and r.kind == "short"


def test_answer_given_once_is_trusted(tmp_db):
    answers.record(Q, "select", "Yes", "new", job_id=1)
    r = look(Q)
    assert r.answer == "Yes" and r.auto is True  # C chose "Trust after 1 answer"


def test_change_is_trusted_and_resets_count(tmp_db):
    answers.record(Q, "select", "Yes", "new", job_id=1)
    qid = look(Q).question_id
    answers.record(Q, "select", "Yes", "confirmed", job_id=1, question_id=qid)
    answers.record(Q, "select", "No", "changed", job_id=2, question_id=qid)
    r = look(Q)
    assert r.answer == "No" and r.auto is True and answers.get(qid)["confirm_streak"] == 0


def test_confirm_with_different_answer_counts_as_change(tmp_db):
    answers.record(Q, "select", "Yes", "new", job_id=1)
    qid = look(Q).question_id
    answers.record(Q, "select", "Yes", "confirmed", job_id=1, question_id=qid)
    answers.record(Q, "select", "No", "confirmed", job_id=1, question_id=qid)
    assert answers.get(qid)["confirm_streak"] == 0 and answers.get(qid)["answer"] == "No"


def test_skip_stops_trusting_until_confirmed(tmp_db):
    answers.record(Q, "select", "Yes", "new", job_id=1)
    qid = look(Q).question_id
    answers.record(Q, "select", "Yes", "cancelled", job_id=2, question_id=qid)
    r = look(Q)
    assert r.answer == "Yes" and r.auto is False
    answers.record(Q, "select", "Yes", "confirmed", job_id=3, question_id=qid)
    assert look(Q).auto is True


def test_saved_writing_is_reused(tmp_db):
    W = "Why do you want to work here?"
    answers.record(W, "textarea", "Because...", "new", job_id=1)
    qid = look(W, "textarea").question_id
    for _ in range(5):
        answers.record(W, "textarea", "Because...", "confirmed", job_id=1, question_id=qid)
    r = look(W, "textarea")
    assert r.kind == "writing" and r.auto is True and r.answer == "Because..."  # C chose to reuse past essays


def test_lookup_fuzzy_uses_ai_match(tmp_db):
    answers.record(Q, "select", "Yes", "new", job_id=1)
    qid = look(Q).question_id
    r = look("Do you have the legal right to work in this country?", match=lambda t, c: c[0]["id"])
    assert r.question_id == qid and r.answer == "Yes"


def test_writing_history_keeps_every_answer(tmp_db):
    W = "Describe a challenge you overcame."
    answers.record(W, "textarea", "First draft", "new", job_id=1)
    qid = look(W, "textarea").question_id
    answers.record(W, "textarea", "Second version", "changed", job_id=2, question_id=qid)
    hist = answers.writing_history()
    assert len(hist) == 1
    assert [a["answer"] for a in hist[0]["answers"]] == ["First draft", "Second version"]


ODD = "Reminder that you can only apply for one role at a time"


def test_plain_question_stores_alias(tmp_db):
    calls = []
    def interp(label, ftype, options, context):
        calls.append(label)
        return ("Do you understand you can only apply for one role?", "short")
    q = answers.plain_question(ODD, "combobox", ["Yes, I understand"], "", interpreter=interp)
    assert q == "Do you understand you can only apply for one role?"
    assert answers.plain_question(ODD, "combobox", ["Yes, I understand"], "", interpreter=interp) == q
    assert calls == [ODD]


def test_plain_question_uses_alias_without_ai(tmp_db):
    answers.plain_question(ODD, "combobox", [], "", interpreter=lambda *a: ("Plain?", "short"))
    assert answers.plain_question(ODD, "combobox") == "Plain?"


def test_plain_question_skips_ai_for_saved_question(tmp_db):
    answers.record(Q, "select", "Yes", "new", job_id=1)
    def boom(*a):
        raise AssertionError("no Claude for a saved question")
    assert answers.plain_question(Q, "select", ["Yes", "No"], "", interpreter=boom) == Q


def test_plain_question_ai_error_returns_label(tmp_db):
    def boom(*a):
        raise RuntimeError("down")
    assert answers.plain_question(ODD, "combobox", [], "", interpreter=boom) == ODD
    assert answers.plain_question(ODD, "combobox", [], "", interpreter=lambda *a: ("Later", "short")) == "Later"


def test_plain_question_no_ai_returns_label(tmp_db):
    assert answers.plain_question(ODD, "combobox") == ODD


def test_plain_question_unlabelled_uses_context(tmp_db):
    ctx = "Please feel free to write in your GPA below"
    assert answers.plain_question("", "textarea", [], ctx) == ctx
    q = answers.plain_question("", "textarea", [], ctx, interpreter=lambda *a: ("What is your GPA?", "short"))
    assert q == "What is your GPA?"


def _meaning(q, is_q=True, t="text"):
    from app.ai_models import FieldMeaning
    return lambda *a: FieldMeaning(question=q, kind="short", is_question=is_q, answer_type=t)


def test_read_field_stores_verdict_and_type(tmp_db):
    r = answers.read_field(ODD, "combobox", ["Yes, I understand"], "", interpreter=_meaning(PLAINQ, True, "yes_no"))
    assert (r.question, r.is_question, r.answer_type) == (PLAINQ, True, "yes_no")
    again = answers.read_field(ODD, "combobox")  # no Claude: remembered
    assert (again.question, again.is_question, again.answer_type) == (PLAINQ, True, "yes_no")


def test_read_field_remembers_not_a_question(tmp_db):
    answers.read_field("", "text", [], "Select...", interpreter=_meaning("Which option?", False, "choice"))
    r = answers.read_field("", "text", [], "Select...")
    assert r.is_question is False


def test_read_field_without_claude_is_a_question(tmp_db):
    r = answers.read_field(ODD, "text")
    assert (r.question, r.is_question, r.answer_type) == (ODD, True, "")


PLAINQ = "Do you understand you can only apply for one role?"


SAVED = "Are you legally authorized to work in the United States?"
NEW = "Do you have the legal right to work in this country?"


def counting_matcher(result_of):
    calls = []

    def m(text, cands):
        calls.append(text)
        return result_of(cands)
    return m, calls


def counting_classifier():
    calls = []

    def c(text, ftype):
        calls.append(text)
        return answers.rule_kind(text, ftype)
    return c, calls


def test_match_saved(tmp_db):
    qid = answers.record(SAVED, "select", "Yes", "new", job_id=1)
    m, mcalls = counting_matcher(lambda cands: qid)
    c, ccalls = counting_classifier()
    assert answers.lookup(NEW, "select", matcher=m, classifier=c).answer == "Yes"
    r = answers.lookup(NEW, "select", matcher=m, classifier=c)
    assert r.answer == "Yes" and r.question_id == qid
    assert len(mcalls) == 1 and len(ccalls) == 1


def test_match_used_without_claude(tmp_db):
    qid = answers.record(SAVED, "select", "Yes", "new", job_id=1)
    look(NEW, match=lambda t, c: qid)
    assert look(NEW).answer == "Yes"


def test_deleted_question_reasks(tmp_db):
    qid = answers.record(SAVED, "select", "Yes", "new", job_id=1)
    m, calls = counting_matcher(lambda cands: cands[0]["id"] if cands else None)
    answers.lookup(NEW, "select", matcher=m, classifier=answers.rule_kind)
    answers.delete(qid)
    assert answers.lookup(NEW, "select", matcher=m, classifier=answers.rule_kind).answer is None
    assert len(calls) == 1  # no candidates left: nothing to ask
    answers.record(SAVED, "select", "No", "new", job_id=2)
    assert answers.lookup(NEW, "select", matcher=m, classifier=answers.rule_kind).answer == "No"
    assert len(calls) == 2


def test_none_reasked_after_new_question(tmp_db):
    answers.record("What is your GPA?", "text", "3.85", "new", job_id=1)
    m, calls = counting_matcher(lambda cands: None)
    answers.lookup(NEW, "select", matcher=m, classifier=answers.rule_kind)
    answers.lookup(NEW, "select", matcher=m, classifier=answers.rule_kind)
    assert len(calls) == 1
    answers.record(SAVED, "select", "Yes", "new", job_id=2)
    answers.lookup(NEW, "select", matcher=m, classifier=answers.rule_kind)
    assert len(calls) == 2


def test_no_learn_saves_nothing(tmp_db):
    answers.record("What is your GPA?", "text", "3.85", "new", job_id=1)
    answers.lookup(NEW, "select", matcher=lambda t, c: None, classifier=answers.rule_kind, learn=False)
    assert answers.question_matches() == []


def test_stale_no_match_asks_only_about_newer_questions(tmp_db, monkeypatch):
    from app import db
    clock = iter(f"2026-12-08T08:{m:02d}:00+00:00" for m in range(10, 60))
    monkeypatch.setattr(db, "now", lambda: next(clock))
    answers.record("Old question one", "text", "a", "new", None)
    seen, kinds = [], []

    def match(text, cands):
        seen.append([c["text"] for c in cands])
        return None

    def classify(t, f):
        kinds.append(t)
        return "short"
    answers.lookup("Never answered", "text", matcher=match, classifier=classify)
    answers.record("New question two", "text", "b", "new", None)  # the remembered "no match" is now stale
    answers.lookup("Never answered", "text", matcher=match, classifier=classify)
    assert seen == [["Old question one"], ["New question two"]]  # only what was saved since
    assert len(kinds) == 1  # the kind was remembered: classified once
    answers.lookup("Never answered", "text", matcher=match, classifier=classify)
    assert len(seen) == 2  # fresh again: no more Claude


def test_stale_no_match_finds_newer_question(tmp_db):
    answers.lookup("Never answered", "text", matcher=lambda t, c: None, classifier=lambda t, f: "short")
    qid = answers.record("Something else", "text", "yes", "new", None)
    r = answers.lookup("Never answered", "text", matcher=lambda t, c: c[0]["id"], classifier=lambda t, f: "short")
    assert r.question_id == qid and r.answer == "yes"
