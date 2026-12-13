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
