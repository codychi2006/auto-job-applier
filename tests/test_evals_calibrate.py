"""Calibrated fit cutoffs: fitted on C's labels, checked by cross-validation, never by AI."""
import pytest

from app.evals import EvalError, calibrate, metrics, record
from app.evals import __main__ as cli


def _rows(spec):
    rows, jid = [], 0
    for label, scores in spec.items():
        for s in scores:
            jid += 1
            rows.append({"job_id": jid, "title": f"t{jid}", "company": "c", "label": label, "score": s,
                         "reason": "", "error": None})
    return rows


# Shaped like the 2026-12-13 run: right order, but strong jobs mostly score 55-75.
LOW = _rows({"strong": [85, 72, 70, 68, 66, 65, 64, 62, 60, 58],
             "maybe": [55, 45, 42, 40, 38, 36, 35, 33],
             "poor": [52, 25, 22, 20, 18, 15, 12, 10, 8, 5]})


def test_band_takes_cutoffs():
    assert metrics.band(65, (60, 30)) == "strong" and metrics.band(59, (60, 30)) == "maybe"
    assert metrics.band(29, (60, 30)) == "poor"
    assert metrics.fit_metrics(LOW, (60, 30))["cutoffs"] == {"strong": 60, "maybe": 30}


def test_fit_cutoffs_beats_the_prompt_bands():
    strong, maybe = calibrate.fit_cutoffs(LOW)
    assert maybe < strong
    assert metrics.fit_metrics(LOW, (strong, maybe))["agreement"] > metrics.fit_metrics(LOW)["agreement"]
    assert 56 <= strong <= 58  # the middle of the tied range between maybe 55 and strong 58
    assert 26 <= maybe <= 33


def test_cross_validate_is_held_out_and_deterministic():
    a = calibrate.cross_validate(LOW)
    assert a == calibrate.cross_validate(list(reversed(LOW)))
    assert 0 <= a <= 1


def test_calibrate_reports_before_and_after():
    out = calibrate.calibrate({"rows": LOW, "at": "20261213-200000"})
    assert out["before"]["cutoffs"] == {"strong": 75, "maybe": 40}
    assert out["cv_agreement"] > out["before"]["agreement"]
    assert sorted(out["job_ids"]) == [r["job_id"] for r in LOW]
    assert out["from_run"] == "20261213-200000"


def test_calibrate_refuses_too_little_data():
    with pytest.raises(EvalError):
        calibrate.calibrate({"rows": LOW[:8], "at": "x"})
    with pytest.raises(EvalError):  # nobody labelled strong
        calibrate.calibrate({"rows": [r for r in LOW if r["label"] != "strong"], "at": "x"})


def test_failed_rows_are_ignored():
    rows = LOW + [{"job_id": 99, "title": "x", "company": "c", "label": "strong", "score": None, "error": "cut"}]
    assert calibrate.fit_cutoffs(rows) == calibrate.fit_cutoffs(LOW)


def test_saved_calibration_round_trip(tmp_db):
    assert record.load_calibration() is None
    record.save_calibration({"strong": 57, "maybe": 30, "job_ids": [1, 2]})
    assert record.load_calibration()["strong"] == 57
    assert record.cutoffs() == (57, 30)


def test_prompt_bands_without_calibration(tmp_db):
    assert record.cutoffs() == (75, 40)


def test_held_out_metrics_only_count_new_jobs():
    cal = {"strong": 57, "maybe": 30, "job_ids": [r["job_id"] for r in LOW[:20]]}
    m = calibrate.held_out(LOW, cal)
    assert m["n"] == len(LOW) - 20
    assert calibrate.held_out(LOW[:20], cal) is None


def test_cli_calibrate(tmp_db, capsys):
    assert cli.main(["calibrate"]) == 1
    assert "Run the fit eval first" in capsys.readouterr().err
    record.save_run("fit", {"rows": LOW, "metrics": metrics.fit_metrics(LOW), "model": "m", "backend": "b",
                            "prompt": "p", "commit": "c", "usage": {}}, at="20261213-200000")
    assert cli.main(["calibrate"]) == 0
    out = capsys.readouterr().out
    assert "75 / 40" in out and "cross-validated" in out and "Saved" in out
    assert record.load_calibration()["from_run"] == "20261213-200000"


def test_calibrate_keeps_the_runs_prompt():
    out = calibrate.calibrate({"rows": LOW, "at": "x", "prompt": "abc"})
    assert out["prompt"] == "abc"
