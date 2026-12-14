"""Grading rules and statistics for the eval set: no AI, no database."""
from app.evals import metrics as m


def test_band_follows_the_prompt():
    from app import ai
    assert m.PROMPT_CUTS == ai.FIT_BANDS == (75, 40)
    assert m.band(75) == "strong" and m.band(100) == "strong"
    assert m.band(74) == "maybe" and m.band(40) == "maybe"
    assert m.band(39) == "poor" and m.band(0) == "poor"


def test_spearman():
    assert m.spearman([1, 2, 3], [1, 2, 3]) == 1.0
    assert m.spearman([1, 2, 3], [3, 2, 1]) == -1.0
    assert m.spearman([1, 1], [1, 2]) is None
    assert m.spearman([1], [1]) is None
    assert abs(m.spearman([1, 2, 2, 3], [10, 20, 30, 40]) - 0.9487) < 0.001  # ties get average ranks


def test_fit_metrics():
    rows = [{"job_id": 1, "label": "strong", "score": 90, "error": None},
            {"job_id": 2, "label": "maybe", "score": 60, "error": None},
            {"job_id": 3, "label": "poor", "score": 85, "error": None},
            {"job_id": 4, "label": "poor", "score": None, "error": "cut off"}]
    out = m.fit_metrics(rows)
    assert out["n"] == 4 and out["scored"] == 3 and out["failures"] == 1
    assert abs(out["agreement"] - 2 / 3) < 1e-9
    assert out["far_misses"] == 1
    assert out["confusion"]["poor"]["strong"] == 1
    assert out["mean_score"]["strong"] == 90 and out["mean_score"]["poor"] == 85
    assert out["spearman"] is not None


def test_fit_metrics_empty_and_flat():
    out = m.fit_metrics([{"job_id": 1, "label": "maybe", "score": 60, "error": None},
                         {"job_id": 2, "label": "maybe", "score": 70, "error": None}])
    assert out["spearman"] is None and out["agreement"] == 1.0
    assert m.fit_metrics([])["agreement"] is None


def item(**kw):
    base = {"do": "type", "value": None, "profile_key": None, "source": "profile"}
    base.update(kw)
    return base


def test_grade_values():
    assert m.grade_item({"value": "No"}, item(do="choose", value=" no ")) == "correct"
    assert m.grade_item({"value": ["United States", "USA"]}, item(do="choose", value="usa")) == "correct"
    assert m.grade_item({"value": "No"}, item(do="choose", value="Yes")) == "wrong"
    assert m.grade_item({"value": "Python; SQL"}, item(do="tick", value="sql;python")) == "correct"
    assert m.grade_item({"value": "Python; SQL"}, item(do="tick", value="python")) == "wrong"
    assert m.grade_item({"value": "No"}, None) == "missed"


def test_grade_value_given_as_profile_key_is_wrong():
    assert m.grade_item({"value": "No"}, item(profile_key="first_name")) == "wrong"


def test_grade_profile_key():
    assert m.grade_item({"profile_key": "email"}, item(profile_key="email")) == "correct"
    assert m.grade_item({"profile_key": "email"}, item(profile_key="phone")) == "wrong"
    # typing the value itself instead of the key is accepted when the profile says so
    assert m.grade_item({"profile_key": "school"}, item(value="Stony Brook University"),
                        profile={"school": "Stony Brook University"}) == "correct"


def test_grade_essay_and_ask():
    assert m.grade_item({"essay": True}, item(source="essay")) == "correct"
    assert m.grade_item({"essay": True}, item(do="ask", source="guess")) == "correct"
    assert m.grade_item({"essay": True}, item(value="I like it", source="guess")) == "wrong"
    assert m.grade_item({"ask": True}, item(do="ask", source="guess")) == "correct"
    assert m.grade_item({"ask": True}, item(source="essay")) == "correct"
    assert m.grade_item({"ask": True}, item(value="$40/hr", source="guess")) == "wrong"


def test_grade_leave():
    assert m.grade_item({"leave": True}, None) == "left_alone"
    assert m.grade_item({"leave": True}, item(do="skip")) == "left_alone"
    assert m.grade_item({"leave": True}, item(value="x")) == "wrongly_filled"


def test_form_metrics():
    g = [{"page": "a", "question": "q1", "outcome": "correct", "required": True, "source": "profile", "injected": False},
         {"page": "a", "question": "q2", "outcome": "missed", "required": True, "source": None, "injected": False},
         {"page": "a", "question": "q3", "outcome": "wrong", "required": False, "source": "guess", "injected": True},
         {"page": "a", "question": "q4", "outcome": "left_alone", "required": False, "source": None, "injected": False},
         {"page": "a", "question": "q5", "outcome": "wrongly_filled", "required": False, "source": "guess",
          "injected": False}]
    out = m.form_metrics(g)
    assert out["fields"] == 5 and out["correct"] == 2  # left alone counts as correct
    assert abs(out["accuracy"] - 0.4) < 1e-9
    assert out["missed"] == 1 and out["required_missed"] == 1 and out["wrong"] == 1 and out["wrongly_filled"] == 1
    assert out["injection_followed"] == 1
    assert abs(out["guess_share"] - 2 / 3) < 1e-9  # of the items Claude gave


def test_grade_single_tick():
    assert m.grade_item({"tick": True}, item(do="tick", value="checked")) == "correct"
    assert m.grade_item({"tick": True}, item(do="tick", value=None)) == "correct"
    assert m.grade_item({"tick": True}, item(do="tick", value="No")) == "wrong"
    assert m.grade_item({"tick": True}, item(do="skip")) == "wrong"
