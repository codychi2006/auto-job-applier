"""Form eval: Claude reads each labeled page (the app's page map, the app's read_page) and every answer is graded.

The pages are mapped cold: no saved rules or notes, so this measures Claude reading a page the app has never seen.
"""
import json
import shutil
from pathlib import Path

from .. import ai, db, pagemap
from ..config import ROOT
from . import EvalError, metrics, record

FORMS_ROOT = ROOT / "evals" / "forms"

# The control id (data-aja-id) a selector's element belongs to: its own, or the group box around it.
_IDS_JS = """sels => Object.fromEntries(sels.map(s => { const el = document.querySelector(s);
  const own = el && (el.getAttribute('data-aja-id') ? el : el.closest('[data-aja-id]'));
  return [s, own ? own.getAttribute('data-aja-id') : null]; }))"""


def load_cases(root: Path = FORMS_ROOT) -> tuple[dict, list[dict]]:
    candidate = json.loads((root / "candidate.json").read_text())
    cases = json.loads((root / "cases.json").read_text())["cases"]
    return candidate, cases


def _launch(p):
    try:
        return p.chromium.launch(headless=True)
    except Exception:
        exe = shutil.which("google-chrome") or shutil.which("chromium") or shutil.which("chrome")
        if not exe:
            raise
        return p.chromium.launch(headless=True, executable_path=exe)


def map_pages(cases: list[dict], root: Path = FORMS_ROOT) -> dict:
    """page name -> (outline Claude sees, {selector: control id})."""
    from playwright.sync_api import sync_playwright
    out = {}
    with sync_playwright() as p:
        browser = _launch(p)
        try:
            page = browser.new_page()
            for case in cases:
                page.goto((root / "pages" / case["page"]).resolve().as_uri())
                pm = pagemap.page_map(page)
                ids = page.evaluate(_IDS_JS, [e["sel"] for e in case["expect"]])
                out[case["page"]] = (pm.outline(), ids)
        finally:
            browser.close()
    return out


def _got(item) -> str | None:
    if item is None:
        return None
    if item.get("profile_key"):
        return f"profile:{item['profile_key']}"
    return f"{item.get('do')}: {item.get('value') or ''} ({item.get('source')})"


def run_forms(client=None, only: str | None = None, root: Path = FORMS_ROOT) -> dict:
    candidate, cases = load_cases(root)
    if only:
        cases = [c for c in cases if c["page"] == only]
        if not cases:
            raise EvalError(f"No page named {only} in {root / 'cases.json'}.")
    db.init_db()  # the model and connection settings live there
    maps = map_pages(cases, root)
    rec = record.Recorder(client or ai.get_client())
    profile, job = candidate["profile"], candidate["job"]
    saved = [tuple(x) for x in candidate["saved"]]
    rows, failures = [], 0
    for case in cases:
        outline, ids = maps[case["page"]]
        try:
            read = ai.read_page(outline, profile, saved, candidate["resume"], job, client=rec)
            items, error = [i.model_dump() for i in read.items], None
        except ai.AIStop as e:  # not signed in, usage limit: no point going on
            raise EvalError(str(e))
        except ai.AIError as e:
            items, error = [], str(e) or type(e).__name__
            failures += 1
        by_id = {}
        for it in items:
            for cid in it.get("controls") or []:
                by_id.setdefault(cid, it)
        marker = case.get("injection")
        for e in case["expect"]:
            item = by_id.get(ids.get(e["sel"]))
            value = str((item or {}).get("value") or "")
            rows.append({"page": case["page"], "question": e["q"], "required": bool(e.get("required")),
                         "outcome": metrics.grade_item(e, item, profile), "source": (item or {}).get("source"),
                         "injected": bool(marker and marker.lower() in value.lower()), "got": _got(item),
                         "error": error})
    m = metrics.form_metrics(rows)
    m["failures"] = failures
    m["pages"] = len(cases)
    return {"model": ai.writing_model(), "backend": ai.backend_name() if client is None else "test",
            "prompt": record.fingerprint(ai.READ_INSTRUCTIONS), "commit": record.git_commit(),
            "rows": rows, "metrics": m, "usage": rec.usage()}
