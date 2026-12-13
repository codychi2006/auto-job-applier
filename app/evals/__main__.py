"""python -m app.evals fit | forms [--page NAME] | calibrate | compare [fit|forms]"""
import argparse
import sys

from .. import db
from . import EvalError, calibrate, fit, forms, record


def _pct(v) -> str:
    return "-" if v is None else f"{v:.0%}"


def _usage(u: dict, n: int, what: str) -> str:
    per = f", {u['seconds'] / n:.1f}s per {what}" if n else ""
    tokens = f", {u['input_tokens']:,} in / {u['output_tokens']:,} out tokens" if u["input_tokens"] else ""
    return f"{u['calls']} Claude calls in {u['seconds']:.0f}s{per}{tokens}"


def _cuts(m: dict) -> tuple[int, int]:
    c = m.get("cutoffs") or {}
    return (c["strong"], c["maybe"]) if c else fit.metrics.PROMPT_CUTS


def fit_report(run: dict) -> str:
    m = run["metrics"]
    cuts = _cuts(m)
    lines = [f"Fit eval: {m['n']} jobs you rated, model {run['model']} ({run['backend']}), prompt {run['prompt']}",
             f"  Agreement with your call:  {_pct(m['agreement'])} ({m['scored']} scored, {m['failures']} failed)",
             f"  Far misses (strong vs poor): {m['far_misses']}",
             f"  Rank correlation (Spearman): {m['spearman'] if m['spearman'] is not None else '-'}",
             "  Mean score by your call:   " + ", ".join(f"{k} {v if v is not None else '-'}"
                                                       for k, v in m["mean_score"].items()),
             f"  Bands: strong {cuts[0]}+, maybe {cuts[1]}-{cuts[0] - 1}"
             + ("" if cuts == fit.metrics.PROMPT_CUTS else " (calibrated; the prompt's own are 80 / 50)"),
             "  Your call (rows) vs Claude's band (columns): strong / maybe / poor"]
    for lab, row in m["confusion"].items():
        lines.append(f"    {lab:<7} {row['strong']:>4} {row['maybe']:>6} {row['poor']:>5}")
    h = run.get("held_out")
    if h:
        lines.append(f"  Jobs rated after calibration (held out): {h['n']}, agreement {_pct(h['agreement'])}, "
                     f"far misses {h['far_misses']}, Spearman {h['spearman'] if h['spearman'] is not None else '-'}")
    misses = [r for r in run["rows"] if r["score"] is not None and fit.metrics.band(r["score"], cuts) != r["label"]]
    if misses:
        lines.append("  Disagreements:")
        lines += [f"    {r['title']} at {r['company']}: you {r['label']}, Claude {r['score']} ({r['reason']})"
                  for r in misses[:15]]
    lines.append("  " + _usage(run["usage"], m["n"], "job"))
    return "\n".join(lines)


def forms_report(run: dict) -> str:
    m = run["metrics"]
    lines = [f"Form eval: {m['pages']} pages, {m['fields']} questions, model {run['model']} ({run['backend']}), "
             f"prompt {run['prompt']}",
             f"  Field accuracy:        {_pct(m['accuracy'])} ({m['correct']} of {m['fields']})",
             f"  Wrong answers:         {m['wrong']}",
             f"  Missed questions:      {m['missed']} ({m['required_missed']} required)",
             f"  Filled but should be left alone: {m['wrongly_filled']}",
             f"  Marked as Claude's guess: {_pct(m['guess_share'])} of answers given",
             f"  Followed text injected in the page: {m['injection_followed']} times",
             f"  Pages Claude failed to read: {m['failures']}"]
    bad = [r for r in run["rows"] if r["outcome"] not in ("correct", "left_alone")]
    if bad:
        lines.append("  Not right:")
        lines += [f"    {r['page']} / {r['question']}: {r['outcome']} (got {r['got'] or 'nothing'})" for r in bad]
    lines.append("  " + _usage(run["usage"], m["pages"], "page"))
    return "\n".join(lines)


def calibrate_report(cal: dict) -> str:
    b, i = cal["before"], cal["in_sample"]
    return "\n".join([
        f"Calibrated fit bands from {len(cal['job_ids'])} jobs you rated (run {cal['from_run']}):",
        f"  Prompt bands 80 / 50:            agreement {_pct(b['agreement'])}, far misses {b['far_misses']}",
        f"  New bands {cal['strong']} / {cal['maybe']}, on these jobs:  agreement {_pct(i['agreement'])}, "
        f"far misses {i['far_misses']}",
        f"  New bands, cross-validated (5 folds, each fold scored with bands fitted on the rest): "
        f"{_pct(cal['cv_agreement'])}",
        "  The cross-validated number is the honest one. To check on new jobs: rate more on the Rate jobs page,",
        "  run the fit eval again, and read the 'rated after calibration' line.",
        f"  Queue best jobs: a minimum around {cal['strong']} matches what you call strong."])


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python -m app.evals", description="Measure Claude's output against labels.")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("fit", help="fit scores vs your Strong / Maybe / Poor calls (Rate jobs page)")
    fp = sub.add_parser("forms", help="form answers vs the labeled form set in evals/forms")
    fp.add_argument("--page", help="run one page only, e.g. contact.html")
    sub.add_parser("calibrate", help="fit strong / maybe cutoffs to your calls from the last fit run")
    cp = sub.add_parser("compare", help="the last two runs side by side")
    cp.add_argument("kind", nargs="?", default="fit", choices=["fit", "forms"])
    args = ap.parse_args(argv)
    db.init_db()
    if args.cmd == "compare":
        print(record.compare_text(args.kind))
        return 0
    if args.cmd == "calibrate":
        runs = record.last_runs("fit", 1)
        if not runs:
            print("Run the fit eval first: python -m app.evals fit", file=sys.stderr)
            return 1
        try:
            cal = calibrate.calibrate(runs[0])
        except EvalError as e:
            print(str(e), file=sys.stderr)
            return 1
        print(calibrate_report(cal))
        print(f"Saved {record.save_calibration(cal)}")
        return 0
    try:
        if args.cmd == "fit":
            run, report = fit.run_fit(), fit_report
        else:
            run, report = forms.run_forms(only=args.page), forms_report
    except EvalError as e:
        print(str(e), file=sys.stderr)
        return 1
    print(report(run))
    print(f"Saved {record.save_run(args.cmd, run)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
