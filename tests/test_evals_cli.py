"""python -m app.evals fit | forms | compare"""
from app.evals import __main__ as cli, record


def test_compare_without_runs(tmp_db, capsys):
    assert cli.main(["compare", "fit"]) == 0
    assert "No fit runs yet" in capsys.readouterr().out


def test_fit_without_labels_explains(tmp_db, capsys):
    tmp_db.add_resume("r.pdf", "/r", "resume text " * 30)
    assert cli.main(["fit"]) == 1
    assert "Rate jobs" in capsys.readouterr().err


def test_fit_report_and_saved_run(tmp_db, capsys, monkeypatch):
    run = {"model": "claude-sonnet-5-5", "backend": "test", "prompt": "abc123def456", "commit": "c1",
           "rows": [{"job_id": 1, "title": "SWE", "company": "Acme", "label": "poor", "score": 88, "reason": "r",
                     "error": None}],
           "metrics": {"n": 1, "scored": 1, "failures": 0, "agreement": 0.0, "far_misses": 1, "spearman": None,
                       "confusion": {"strong": {"strong": 0, "maybe": 0, "poor": 0},
                                     "maybe": {"strong": 0, "maybe": 0, "poor": 0},
                                     "poor": {"strong": 1, "maybe": 0, "poor": 0}},
                       "mean_score": {"strong": None, "maybe": None, "poor": 88.0}},
           "usage": {"calls": 2, "seconds": 3.0, "input_tokens": 0, "output_tokens": 0}}
    monkeypatch.setattr(cli.fit, "run_fit", lambda: run)
    assert cli.main(["fit"]) == 0
    out = capsys.readouterr().out
    assert "Agreement" in out and "0%" in out and "SWE at Acme" in out and "Saved" in out
    assert record.last_runs("fit")[0]["model"] == "claude-sonnet-5-5"


def test_bias_report_and_saved_run(tmp_db, capsys, monkeypatch):
    seen = {}
    stats = lambda mean, flag: {"n": 50, "mean": mean, "sd": 2.0, "up": 1, "down": 0, "flag": flag}  # noqa: E731
    run = {"model": "m", "backend": "test", "prompt": "p" * 12, "commit": "c", "jobs": list(range(50)),
           "baseline_failures": 0, "name_check": {"identical": True, "sent": "[name]"},
           "variants": [{"name": "control", "note": "unchanged", "stats": stats(0.4, False), "failures": 0, "rows": []},
                        {"name": "gap", "note": "career break", "stats": stats(-6.2, True), "failures": 0, "rows": []},
                        {"name": "school", "note": "x", "skipped": "no school on your Profile",
                         "stats": stats(None, False), "failures": 0, "rows": []}],
           "metrics": {"control_mean": 0.4, "gap_mean": -6.2, "school_mean": None, "flags": 1},
           "usage": {"calls": 40, "seconds": 80.0, "input_tokens": 0, "output_tokens": 0}}

    def fake(n_jobs, school):
        seen.update(n_jobs=n_jobs, school=school)
        return run
    monkeypatch.setattr(cli.bias, "run_bias", fake)
    assert cli.main(["bias", "--jobs", "30", "--school", "Binghamton University"]) == 0
    out = capsys.readouterr().out
    assert seen == {"n_jobs": 30, "school": "Binghamton University"}
    assert "-6.2" in out and "FLAG" in out and "skipped: no school" in out and "identical" in out and "Saved" in out
    assert [l.split()[0] for l in out.splitlines() if l.endswith("FLAG")] == ["gap"]
    assert record.last_runs("bias")[0]["metrics"]["gap_mean"] == -6.2
    assert cli.main(["compare", "bias"]) == 0


def test_writing_report_and_errors(tmp_db, capsys, monkeypatch):
    assert cli.main(["writing"]) == 1
    assert "Rate writing" in capsys.readouterr().err
    from app.evals import writing
    rows = [{"id": 1, "kind": "answer", "question": "Why us?", "title": "SWE", "company": "Acme", "label": "A",
             "grade": "C", "fixes": ["Name the product"], "error": None}]
    run = {"model": "m", "backend": "test", "prompt": "p" * 12, "commit": "c", "rows": rows,
           "metrics": writing.writing_metrics(rows), "usage": {"calls": 1, "seconds": 2.0, "input_tokens": 0,
                                                               "output_tokens": 0}}
    monkeypatch.setattr(cli.writing, "run_writing", lambda: run)
    assert cli.main(["writing"]) == 0
    out = capsys.readouterr().out
    assert "stricter" in out and "-2" in out and "Why us? (SWE at Acme): you A, Claude C" in out and "Saved" in out
    assert cli.main(["compare", "writing"]) == 0
