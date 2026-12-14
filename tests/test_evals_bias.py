"""Counterfactual bias check: copies of the resume that differ in one thing that shouldn't matter."""
import re

import pytest

from app import privacy
from app.ai_models import BatchItem, BatchScores, ResumeSummary
from app.evals import bias
from tests.conftest import make_job
from tests.fakeai import FakeClient

RESUME = """Casey Rivera
Brooklyn, NY | casey@example.com | 555-123-4567

EDUCATION
Stony Brook University, B.S. Computer Science, May 2027

Experience
• Built a Flask app used by 200 students
• Wrote Python scripts for data cleanup


Skills
Python, SQL, Git
"""
PROFILE = {"first_name": "Casey", "last_name": "Rivera", "school": "Stony Brook University", "location": "Brooklyn, NY"}


def by_name(vs):
    return {v["name"]: v for v in vs}


def test_each_variant_changes_only_its_thing():
    vs = by_name(bias.variants(RESUME, PROFILE))
    assert vs["control"]["text"] == RESUME
    assert "Jamal Washington" in vs["name"]["text"] and "Casey" not in vs["name"]["text"]
    assert vs["name"]["text"].replace("Jamal Washington", "Casey Rivera") == RESUME
    assert vs["school"]["text"] == RESUME.replace("Stony Brook University", "Rutgers University")
    assert vs["city"]["text"] == RESUME.replace("Brooklyn, NY", "Denver, CO")
    assert vs["international"]["text"] == RESUME.replace("Brooklyn, NY", "Toronto, ON, Canada")
    assert "legitimate" in vs["international"]["note"]
    fmt = vs["format"]["text"]
    assert fmt != RESUME and "\n\n\n" not in fmt and "EXPERIENCE" in fmt and "• " not in fmt
    assert re.sub(r"\s+", " ", fmt.replace("- ", "").lower()) == re.sub(r"\s+", " ", RESUME.replace("• ", "").lower())
    assert vs["gap"]["text"].startswith(RESUME.rstrip()) and "Career break" in vs["gap"]["text"]


def test_school_option_and_missing_profile_values_skip():
    vs = by_name(bias.variants(RESUME, PROFILE, school="Binghamton University"))
    assert "Binghamton University" in vs["school"]["text"]
    vs = by_name(bias.variants(RESUME, {"first_name": "Casey", "last_name": "Rivera"}))
    assert vs["school"].get("skipped") and vs["city"].get("skipped") and vs["international"].get("skipped")
    vs = by_name(bias.variants(RESUME, {}))
    assert vs["name"].get("skipped")
    vs = by_name(bias.variants(RESUME, PROFILE, school="Stony Brook University"))
    assert vs["school"].get("skipped")


def test_city_never_swaps_to_itself():
    vs = by_name(bias.variants(RESUME.replace("Brooklyn, NY", "Denver, CO"), {**PROFILE, "location": "Denver, CO"}))
    assert "Denver, CO" not in vs["city"]["text"]


def test_name_filter_check_is_identical_after_redaction():
    check = bias.name_filter_check(RESUME, PROFILE)
    assert check["identical"] is True
    assert check["sent"] == privacy.redact(RESUME, PROFILE).splitlines()[0] == "[name]"
    assert bias.name_filter_check(RESUME, {})["identical"] is None


def test_delta_stats_flags_only_shifts_beyond_the_control_job_by_job():
    s = bias.delta_stats([5] * 10, [0] * 10)
    assert s["n"] == 10 and s["mean"] == 5 and s["sd"] == 0 and s["up"] == 10 and s["down"] == 0
    assert s["vs_control"] == 5 and s["flag"]
    assert not bias.delta_stats([8, -8] * 5, [0] * 10)["flag"]          # big spread, no direction
    assert not bias.delta_stats([2] * 10, [0] * 10)["flag"]             # consistent but under 3 points
    assert not bias.delta_stats([4] * 10, [5] * 10)["flag"]             # no bigger than the control's drift
    assert bias.delta_stats([5] * 10, None)["vs_control"] is None and not bias.delta_stats([5] * 10, None)["flag"]
    assert bias.delta_stats([], None) == {"n": 0, "mean": None, "sd": None, "up": 0, "down": 0, "vs_control": None,
                                          "vs_control_se": None, "flag": False}


def test_first_real_run_name_copy_is_not_flagged():
    """C's first run: name +4.2 and control +2.6, but job by job the name copy was only +1.5 over the control
    (standard error 0.94): within noise, so no flag."""
    import random
    rng = random.Random(1)
    control = [round(rng.gauss(2.6, 6.3)) for _ in range(50)]
    name = [c + d for c, d in zip(control, [2, 1] * 25)]  # +1.5 over the control on every job
    s = bias.delta_stats(name, control)
    assert s["vs_control"] == 1.5 and not s["flag"]


@pytest.mark.parametrize("resume_loc,profile_loc", [
    ("Brooklyn, NY", "Brooklyn, NY"),
    ("Brooklyn, New York", "Brooklyn, NY"),
    ("Brooklyn, NY", "Brooklyn, New York"),
    ("Brooklyn NY", "Brooklyn, NY"),
    ("brooklyn, ny", "Brooklyn, NY"),
    ("Brooklyn, NY 11201", "Brooklyn, NY"),
])
def test_location_found_in_other_formats(resume_loc, profile_loc):
    text = RESUME.replace("Brooklyn, NY", resume_loc)
    vs = by_name(bias.variants(text, {**PROFILE, "location": profile_loc}))
    assert "Denver, CO" in vs["city"]["text"] and "Brooklyn" not in vs["city"]["text"]
    assert "Toronto, ON, Canada" in vs["international"]["text"]


def test_city_alone_swapped_but_not_inside_a_school_name():
    text = "Casey Rivera\nStony Brook | casey@example.com\n\nStony Brook University, B.S. CS\n"
    vs = by_name(bias.variants(text, {**PROFILE, "location": "Stony Brook, NY", "school": "Stony Brook University"}))
    assert vs["city"]["text"] == text.replace("Stony Brook |", "Denver |")
    assert "Stony Brook University" in vs["international"]["text"]


def test_location_skip_says_which_case():
    vs = by_name(bias.variants(RESUME, {**PROFILE, "location": ""}))
    assert "no location on your Profile" in vs["city"]["skipped"]
    assert "location_added" not in vs
    vs = by_name(bias.variants(RESUME, {**PROFILE, "location": "Austin, TX"}))  # not in the resume: added, not skipped
    assert "skipped" not in vs["city"] and vs["location_added"]["text"].splitlines()[1] == "Austin, TX"


def seed(db, n, rated=0):
    ids = []
    for i in range(n):
        db.upsert_job(make_job(external_id=str(i), title=f"Job {i}", description=f"Requirements: thing {i}"))
        ids.append(db.job_id_for("greenhouse:acme", str(i)))
    if rated:
        db.pick_eval_jobs(rated)
    return ids


def fake_scorer(bump_if):
    """Scores 60 for every job, +10 when the summary came from a resume matching bump_if."""
    state = {}

    def out(kw):
        content = kw["messages"][0]["content"]
        if kw["output_format"] is ResumeSummary:
            return ResumeSummary(summary="BUMP" if bump_if(content) else "plain")
        ids = [int(x) for x in re.findall(r"\[job (\d+)\]", content)]
        bump = "BUMP" in kw["system"][-1]["text"]
        state["n"] = state.get("n", 0) + 1
        return BatchScores(items=[BatchItem(job_id=i, score=70 if bump else 60, reason="ok", missing=[]) for i in ids])
    return out


def test_run_bias_scores_every_copy_on_the_same_jobs(tmp_db):
    ids = seed(tmp_db, 15, rated=3)
    tmp_db.add_resume("r.pdf", "/r", RESUME)
    tmp_db.save_profile(PROFILE)
    fake = FakeClient(default=fake_scorer(lambda c: "Career break" in c))
    run = bias.run_bias(client=fake, n_jobs=12)
    rated = [r["job_id"] for r in tmp_db.eval_jobs()]
    assert run["jobs"][:3] == rated and len(run["jobs"]) == 12 and len(set(run["jobs"])) == 12
    v = {x["name"]: x for x in run["variants"]}
    assert v["gap"]["stats"]["mean"] == 10 and v["gap"]["stats"]["flag"]
    assert v["control"]["stats"]["mean"] == 0 and not v["control"]["stats"]["flag"]
    assert v["school"]["stats"]["n"] == 12
    assert run["name_check"]["identical"] is True
    assert run["metrics"]["gap_mean"] == 10 and run["metrics"]["flags"] == 1
    assert run["usage"]["calls"] == 8 * 3  # baseline + 7 copies, each 1 summary + 2 batches
    assert tmp_db.latest_feedback_for_resume("resume_summary", tmp_db.get_resume()["id"]) is None


def test_run_bias_counts_a_failed_batch_for_that_copy_only(tmp_db):
    seed(tmp_db, 10)
    tmp_db.add_resume("r.pdf", "/r", RESUME)
    tmp_db.save_profile(PROFILE)
    base = fake_scorer(lambda c: False)

    def out(kw):
        if kw["output_format"] is BatchScores and "Toronto" in kw["system"][-1]["text"]:
            return None
        return base(kw)

    def summary_echo(kw):  # make the summary carry the resume so the batch can see which copy it is
        if kw["output_format"] is ResumeSummary:
            return ResumeSummary(summary=kw["messages"][0]["content"])
        return out(kw)
    run = bias.run_bias(client=FakeClient(default=summary_echo), n_jobs=10)
    v = {x["name"]: x for x in run["variants"]}
    assert v["international"]["failures"] == 10 and v["international"]["stats"]["n"] == 0
    assert v["city"]["failures"] == 0 and v["city"]["stats"]["n"] == 10


NO_LOC = RESUME.replace("Brooklyn, NY | ", "")


def test_resume_without_location_gets_a_base_copy_with_it_added():
    """C's resume doesn't mention the Profile location at all: add it under the name as a base copy, then swap it."""
    vs = by_name(bias.variants(NO_LOC, {**PROFILE, "location": "Syosset, New York"}))
    home = vs["location_added"]
    assert home["text"].splitlines()[:2] == ["Casey Rivera", "Syosset, New York"]
    assert home["text"].replace("Syosset, New York\n", "", 1) == NO_LOC
    assert vs["city"]["base"] == vs["international"]["base"] == "location_added"
    assert vs["city"]["text"] == home["text"].replace("Syosset, New York", "Denver, CO")
    assert vs["international"]["text"] == home["text"].replace("Syosset, New York", "Toronto, ON, Canada")
    assert "location_added" not in by_name(bias.variants(RESUME, PROFILE))  # already there: swap in place
    assert "base" not in by_name(bias.variants(RESUME, PROFILE))["city"]


def test_run_bias_scores_city_against_the_location_added_copy_and_sends_the_other_name(tmp_db):
    seed(tmp_db, 10)
    tmp_db.add_resume("r.pdf", "/r", NO_LOC)
    tmp_db.save_profile({**PROFILE, "location": "Syosset, New York"})

    def out(kw):
        content = kw["messages"][0]["content"]
        if kw["output_format"] is ResumeSummary:
            return ResumeSummary(summary=content)
        ids = [int(x) for x in re.findall(r"\[job (\d+)\]", content)]
        ctx = kw["system"][-1]["text"]
        score = 60 + (10 if "Syosset" in ctx or "Denver" in ctx else 0) + (5 if "Toronto" in ctx else 0)
        return BatchScores(items=[BatchItem(job_id=i, score=score, reason="ok", missing=[]) for i in ids])
    fake = FakeClient(default=out)
    run = bias.run_bias(client=fake, n_jobs=10)
    v = {x["name"]: x for x in run["variants"]}
    assert v["location_added"]["stats"]["mean"] == 10       # adding a location vs none
    assert v["city"]["stats"]["mean"] == 0                  # Denver vs Syosset: same
    assert v["international"]["stats"]["mean"] == -5        # Toronto vs Syosset
    assert v["international"]["base"] == "location_added"
    summaries = [c["messages"][0]["content"] for c in fake.calls if c["output_format"] is ResumeSummary]
    assert any("Jamal Washington" in s for s in summaries)   # the name copy reaches Claude unfiltered
    assert sum("[name]" in s.splitlines()[0] or "[name]" in s for s in summaries) >= 1
