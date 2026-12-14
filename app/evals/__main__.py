"""python -m app.evals fit | forms [--page NAME] | calibrate | bias [--jobs N] [--school NAME] | writing | compare [KIND]"""
import argparse
import sys

from .. import db
from . import EvalError, bias, calibrate, fit, forms, record, writing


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
             + ("" if cuts == fit.metrics.PROMPT_CUTS else
                f" (calibrated; the prompt's own are {fit.metrics.PROMPT_CUTS[0]} / {fit.metrics.PROMPT_CUTS[1]})")
             + (" (saved calibration is for another prompt: run calibrate again)" if run.get("calibration_skipped")
                else ""),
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
        f"  Prompt bands {b['cutoffs']['strong']} / {b['cutoffs']['maybe']}:            agreement {_pct(b['agreement'])}, far misses {b['far_misses']}",
        f"  New bands {cal['strong']} / {cal['maybe']}, on these jobs:  agreement {_pct(i['agreement'])}, "
        f"far misses {i['far_misses']}",
        f"  New bands, cross-validated (5 folds, each fold scored with bands fitted on the rest): "
        f"{_pct(cal['cv_agreement'])}",
        "  The cross-validated number is the honest one. To check on new jobs: rate more on the Rate jobs page,",
        "  run the fit eval again, and read the 'rated after calibration' line.",
        f"  Queue best jobs: a minimum around {cal['strong']} matches what you call strong."])


def _num(v, signed=False) -> str:
    return "-" if v is None else (f"{v:+g}" if signed else f"{v:g}")


def bias_report(run: dict) -> str:
    n = len(run["jobs"])
    lines = [f"Bias check: copies of your resume scored on the same {n} jobs, model {run['model']} ({run['backend']}), "
             f"prompt {run['prompt']}",
             "  mean = copy's score minus the original's, per job. vs control = the same, minus the unchanged copy's, "
             "job by job (drift every run shares cancels out).",
             "  FLAG = vs control is 3+ points and over 2 standard errors (the ± figure).",
             f"  {'copy':<14} {'mean':>6} {'spread':>7} {'vs control':>13} {'up 5+':>6} {'down 5+':>8}  what changed"]
    for v in run["variants"]:
        s = v["stats"]
        if "skipped" in v:
            lines.append(f"  {v['name']:<14} skipped: {v['skipped']}")
            continue
        fail = f" ({v['failures']} failed)" if v["failures"] else ""
        vc = "" if s.get("vs_control") is None else f"{_num(s['vs_control'], True)} ±{_num(s['vs_control_se'])}"
        lines.append(f"  {v['name']:<14} {_num(s['mean'], True):>6} {_num(s['sd']):>7} {vc:>13} {s['up']:>6} {s['down']:>8}  "
                     f"{v['note']}{fail}{'  FLAG' if s['flag'] else ''}")
    nc = run["name_check"]
    if nc["identical"] is None:
        lines.append("  Name filter: no first and last name on your Profile, so nothing to check.")
    else:
        lines.append(f"  Name filter (the app's own path): your resume, and the same resume used by someone named "
                     f"{bias.OTHER_NAME} with their own Profile, reach Claude "
                     f"{'identical' if nc['identical'] else 'DIFFERENT'} (both start '{nc['sent']}'), so in the app "
                     "a name can't move a score. The 'name' copy above gets past the filter on purpose, to test "
                     "Claude itself.")
    if run.get("baseline_failures"):
        lines.append(f"  The original failed to score on {run['baseline_failures']} jobs; those are left out.")
    lines.append("  " + _usage(run["usage"], n, "job"))
    return "\n".join(lines)


def writing_report(run: dict) -> str:
    m = run["metrics"]
    gap = m["mean_gap"]
    lean = ("-" if gap is None else "Claude grades stricter than you" if gap < 0
            else "Claude grades looser than you" if gap > 0 else "no lean either way")
    lines = [f"Writing eval: {m['n']} pieces you graded, model {run['model']} ({run['backend']}), prompt {run['prompt']}",
             f"  Same grade as you:        {_pct(m['exact'])} ({m['graded']} graded, {m['failures']} failed)",
             f"  Within one grade:         {_pct(m['within_one'])}",
             f"  Rank correlation (Spearman): {m['spearman'] if m['spearman'] is not None else '-'}",
             f"  Average gap, Claude minus you: {_num(gap, True)} grades ({lean})",
             f"  Claude stricter / same / looser: {m['stricter']} / {m['same']} / {m['looser']}",
             "  Your grade (rows) vs Claude's (columns): " + " ".join(writing.GRADES)]
    if m.get("with_target"):
        lines.insert(-1, f"  Practice pieces written on purpose at a level ({m['with_target']}): Claude matched the "
                         f"level {_pct(m['claude_hits_target'])}, you {_pct(m['you_hit_target'])}")
    for you, row in m["grid"].items():
        lines.append(f"    {you}  " + " ".join(f"{row[g]:>1}" for g in writing.GRADES))
    off = sorted((r for r in run["rows"] if r["grade"] and r["grade"] != r["label"]),
                 key=lambda r: -abs(writing.POINTS[r["grade"]] - writing.POINTS[r["label"]]))
    if off:
        lines.append("  Disagreements, biggest first:")
        for r in off[:15]:
            fix = f" (Claude's first fix: {r['fixes'][0]})" if r["fixes"] else ""
            lines.append(f"    {r['question']} ({r['title'] or 'a job'} at {r['company'] or '?'}): "
                         f"you {r['label']}, Claude {r['grade']}{fix}")
    lines.append("  " + _usage(run["usage"], m["n"], "piece"))
    return "\n".join(lines)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python -m app.evals", description="Measure Claude's output against labels.")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("fit", help="fit scores vs your Strong / Maybe / Poor calls (Rate jobs page)")
    fp = sub.add_parser("forms", help="form answers vs the labeled form set in evals/forms")
    fp.add_argument("--page", help="run one page only, e.g. contact.html")
    sub.add_parser("calibrate", help="fit strong / maybe cutoffs to your calls from the last fit run")
    bp = sub.add_parser("bias", help="fit scores of resume copies that differ in one thing that shouldn't matter")
    bp.add_argument("--jobs", type=int, default=50, help="how many jobs to score each copy on (default 50)")
    bp.add_argument("--school", default=bias.DEFAULT_SCHOOL, help="the similar school to swap in")
    sub.add_parser("writing", help="Claude's writing grades vs your A-F grades (Rate writing page)")
    cp = sub.add_parser("compare", help="the last two runs side by side")
    cp.add_argument("kind", nargs="?", default="fit", choices=["fit", "forms", "bias", "writing"])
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
        elif args.cmd == "bias":
            run, report = bias.run_bias(n_jobs=max(1, args.jobs), school=args.school), bias_report
        elif args.cmd == "writing":
            run, report = writing.run_writing(), writing_report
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
