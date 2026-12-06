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


def test_three_confirms_make_auto(tmp_db):
    answers.record(Q, "select", "Yes", "new", job_id=1)
    for i in range(2):
        r = look(Q)
        assert r.answer == "Yes" and r.auto is False
        answers.record(Q, "select", "Yes", "confirmed", job_id=2 + i, question_id=r.question_id)
    assert look(Q).auto is False
    answers.record(Q, "select", "Yes", "confirmed", job_id=9, question_id=look(Q).question_id)
    assert look(Q).auto is True


def test_change_resets(tmp_db):
    answers.record(Q, "select", "Yes", "new", job_id=1)
    qid = look(Q).question_id
    for _ in range(3):
        answers.record(Q, "select", "Yes", "confirmed", job_id=1, question_id=qid)
    answers.record(Q, "select", "No", "changed", job_id=2, question_id=qid)
    r = look(Q)
    assert r.answer == "No" and r.auto is False and answers.get(qid)["confirm_streak"] == 0


def test_confirm_with_different_answer_counts_as_change(tmp_db):
    answers.record(Q, "select", "Yes", "new", job_id=1)
    qid = look(Q).question_id
    answers.record(Q, "select", "Yes", "confirmed", job_id=1, question_id=qid)
    answers.record(Q, "select", "No", "confirmed", job_id=1, question_id=qid)
    assert answers.get(qid)["confirm_streak"] == 0 and answers.get(qid)["answer"] == "No"


def test_cancel_resets_but_keeps_answer(tmp_db):
    answers.record(Q, "select", "Yes", "new", job_id=1)
    qid = look(Q).question_id
    for _ in range(3):
        answers.record(Q, "select", "Yes", "confirmed", job_id=1, question_id=qid)
    answers.record(Q, "select", "Yes", "cancelled", job_id=2, question_id=qid)
    r = look(Q)
    assert r.answer == "Yes" and r.auto is False


def test_writing_never_auto(tmp_db):
    W = "Why do you want to work here?"
    answers.record(W, "textarea", "Because...", "new", job_id=1)
    qid = look(W, "textarea").question_id
    for _ in range(5):
        answers.record(W, "textarea", "Because...", "confirmed", job_id=1, question_id=qid)
    r = look(W, "textarea")
    assert r.kind == "writing" and r.auto is False and r.answer == "Because..."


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
