"""Local dashboard: http://localhost:8000"""
import json
import threading
from contextlib import asynccontextmanager
import traceback
from datetime import datetime
from pathlib import Path
from urllib.parse import urlencode

from starlette.concurrency import run_in_threadpool
from fastapi import FastAPI, File, Form, HTTPException, Query, Request, UploadFile, WebSocket
from fastapi.responses import HTMLResponse, JSONResponse, PlainTextResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from . import ai, answers, autofix, bigco, metrics, classify, coverpdf, db, extbridge, failures, fieldfix, filler, finder, limits, onsite, prescore, rulefix, rules, runner, trace
from . import selfupdate
from .resume import ResumeError, extract_text
from .sources import ats, careers_page
from .sources.base import PoliteClient, is_blocked, make_job

HERE = Path(__file__).parent


@asynccontextmanager
async def lifespan(_app):
    db.init_db()
    autofix.start()
    yield


app = FastAPI(title="Auto Job Applier", lifespan=lifespan)
app.mount("/static", StaticFiles(directory=HERE / "static"), name="static")
templates = Jinja2Templates(directory=HERE / "templates")


def _when(iso: str | None) -> str:
    """Stored UTC timestamp -> this computer's local time, e.g. 'Dec 5, 12:09 AM'."""
    if not iso:
        return ""
    try:
        t = datetime.fromisoformat(iso).astimezone()
    except ValueError:
        return iso
    return f"{t:%b} {t.day}, {t.hour % 12 or 12}:{t:%M %p}"


templates.env.filters["when"] = _when


def _iso_date(answer, month_only=False, parts=""):
    """A saved date answer as the review page's date box wants it ("2027-05-15", or "2027-05" for month boxes)."""
    from .filler import parse_date
    day, month, year = parse_date(answer or "", parts or "MDY")
    if not year:
        return ""
    return f"{year:04d}-{month or 1:02d}" if month_only else f"{year:04d}-{month or 1:02d}-{day or 1:02d}"


templates.env.filters["iso_date"] = _iso_date


def _own_chrome(job) -> bool:
    """An apply-yourself job (e.g. the site refused the app's browser) that the extension's box can fill in C's
    own Chrome. LinkedIn and the like have their own box in the app's browser."""
    return filler.is_manual(job) and not is_blocked(job["apply_url"] or job["url"])


templates.env.globals["own_chrome"] = _own_chrome


def _fixes_waiting() -> int:
    try:
        return autofix.fixes_waiting()
    except Exception:
        return 0


templates.env.globals["fixes_waiting"] = _fixes_waiting


# ---- background work ----
TASKS: dict[str, dict] = {}
LIBRARY_DRAFTS: dict[int, list] = {}


def run_bg(name: str, fn, *args):
    if TASKS.get(name, {}).get("running"):
        return
    TASKS[name] = {"running": True, "message": "Working…", "started": datetime.now().strftime("%H:%M")}

    def wrap():
        try:
            TASKS[name] = {"running": False, "message": fn(*args) or "Done", "ok": True}
        except Exception as e:  # surfaced in the UI
            traceback.print_exc()
            TASKS[name] = {"running": False, "message": f"{e.__class__.__name__}: {e}", "ok": False}
    threading.Thread(target=wrap, daemon=True).start()


@app.get("/stats", response_class=HTMLResponse)
def stats(request: Request, days: str = "30"):
    period = days if days in ("7", "30", "all") else "30"
    return page(request, "stats.html", s=metrics.summary(None if period == "all" else int(period)), period=period)


@app.get("/status")
def status():
    return JSONResponse(TASKS)


def page(request: Request, name: str, status_code: int = 200, **ctx):
    ctx.setdefault("tasks", TASKS)
    return templates.TemplateResponse(request, name, ctx, status_code=status_code)


def back(url: str):
    return RedirectResponse(url, status_code=303)


def _error(request, message, code=400):
    return page(request, "error.html", status_code=code, message=message)


# ---- jobs ----
def _last_filter() -> dict:
    try:
        f = json.loads(db.get_setting("last_filter", "{}") or "{}")
    except ValueError:
        f = {}
    return {"terms": list(f.get("terms") or []), "categories": list(f.get("categories") or []),
            "big": bool(f.get("big"))}


PAGE_SIZE = 200  # jobs per Jobs-page page


def _page_number(raw: str) -> int:
    try:
        return max(1, int(raw))
    except ValueError:
        return 1


@app.get("/", response_class=HTMLResponse)
def jobs_list(request: Request, status: str = "", q: str = "", min_score: str = "", sort: str = "fit",
              show_closed: str = "", show_applied: str = "", page_no: str = Query("1", alias="page")):
    ms = int(min_score) if min_score.isdigit() else None
    params = request.query_params
    if not [k for k in params.keys() if k != "page"]:  # plain visit (or only a page): reuse the last filter
        flt = _last_filter()
    else:
        flt = {"terms": [t for t in params.getlist("term") if t],
               "categories": [r for r in params.getlist("role") if r in classify.CATEGORIES],
               "big": bool(params.get("big"))}
        db.set_setting("last_filter", json.dumps(flt))
    sort = sort if sort in ("fit", "interest") else "fit"
    query = dict(status=status or None, q=q or None, min_score=ms, terms=flt["terms"] or None,
                 categories=flt["categories"] or None, show_closed=bool(show_closed), big_only=flt["big"],
                 hide_applied=not (show_applied or status in db.APPLIED_STATUSES))
    total = db.count_jobs(**query)
    pages = max(1, -(-total // PAGE_SIZE))
    current = min(_page_number(page_no), pages)
    jobs = db.list_jobs(**query, sort=sort, limit=PAGE_SIZE, offset=(current - 1) * PAGE_SIZE)
    keep = [(k, v) for k, v in params.multi_items() if k != "page"]

    def page_url(n: int) -> str:
        return "/?" + urlencode([*keep, ("page", n)])
    pager = {"total": total, "page": current, "pages": pages, "url": page_url,
             "first": (current - 1) * PAGE_SIZE + 1 if total else 0, "last": (current - 1) * PAGE_SIZE + len(jobs)}
    return page(request, "jobs.html", jobs=jobs, pager=pager, show_applied=bool(show_applied), counts=db.status_counts(),
                statuses=db.STATUSES, status=status, q=q, min_score=min_score, sources=db.list_source_status(),
                has_resume=db.get_resume() is not None, term_options=db.term_options(),
                categories=classify.CATEGORIES, flt=flt, sort=sort, show_closed=bool(show_closed),
                remaining=ai.allowance(flt["terms"], flt["categories"])[0], cap=ai.score_cap(),
                onsite=onsite.seen_counts(), site_names=SITE_NAMES, queue_batch=queue_batch(),
                best_min=best_min(), best_count=len(best_queue(best_min())), fit_floor=limits.fit_floor(),
                applied_today=limits.applied_today(), daily_cap=limits.daily_cap(),
                manual_ids={j["id"] for j in jobs if filler.is_manual(j)})


SITE_NAMES = {"linkedin": "LinkedIn", "handshake": "Handshake", "indeed": "Indeed", "glassdoor": "Glassdoor"}
OPEN_SITES = {"linkedin": "https://www.linkedin.com/jobs/", "handshake": "https://app.joinhandshake.com/stu/postings"}


@app.post("/browser/open")
def browser_open(request: Request, site: str = ""):
    """Open LinkedIn or Handshake in the app's Chrome window, where C signs in and uses the toolbar."""
    url = OPEN_SITES.get(site)
    if not url:
        return _error(request, "Unknown site.")
    try:
        filler.session().open_site(url)
    except Exception as e:
        return _error(request, f"Couldn't open the browser: {e}", 502)
    return back("/")


# ---- the Chrome extension: the app's box in C's own Chrome (see app/extbridge.py) ----
_EXT_SHIMS = """window.ajaFill = () => chrome.runtime.sendMessage({type: 'fill'});
window.ajaAdd = () => chrome.runtime.sendMessage({type: 'add'});
window.ajaSave = () => chrome.runtime.sendMessage({type: 'save'});
window.ajaNext = (values) => chrome.runtime.sendMessage({type: 'next', values});
"""


@app.websocket("/ext")
async def ext_socket(websocket: WebSocket):
    await extbridge.BRIDGE.serve(websocket)


@app.get("/ext/status")
def ext_status():
    return JSONResponse({"connected": extbridge.BRIDGE.connected()})


@app.get("/ext/toolbar.js")
def ext_toolbar():
    """The box's script. Holds nothing private (Chrome sends no Origin on the extension's GETs to check)."""
    return PlainTextResponse(_EXT_SHIMS + filler.toolbar_script(None), media_type="text/javascript")


@app.get("/ext/open/{job_id}")
def ext_open(request: Request, job_id: int):
    """Open in my Chrome: a plain link to the job's application. The extension notices the tab passing through
    here, remembers which job it is, and shows the box there."""
    job = db.get_job(job_id)
    if not job or not (job["apply_url"] or job["url"]):
        return _error(request, "No such job.", 404)
    return RedirectResponse(job["apply_url"] or job["url"], status_code=303)


def _do_update():
    notes = []

    def scorer(ids):
        flt = _last_filter()
        try:
            notes.append(ai.score_filtered(flt["terms"], flt["categories"], ids=ids))
        except Exception as e:
            notes.append(f"Scoring problem: {e}")
    rep = finder.run_update(scorer=scorer)
    failed = [k for k, v in rep["per_source"].items() if isinstance(v, str)]
    msg = f"Updated {rep['updated']}, closed {rep['closed']}, reopened {rep['reopened']}, new {rep['new']}."
    return " ".join([msg, *notes] + ([f"Failed: {', '.join(failed)}."] if failed else []))


@app.post("/update")
def update_postings():
    run_bg("update", _do_update)
    return back("/")


@app.post("/score-all")
async def score_all(request: Request):
    form = await request.form()
    terms = [t for t in form.getlist("term") if t]
    cats = [r for r in form.getlist("role") if r in classify.CATEGORIES]
    run_bg("score", lambda: ai.score_filtered(terms, cats))
    return back("/")


@app.post("/score-more")
async def score_more(request: Request):
    form = await request.form()
    terms = [t for t in form.getlist("term") if t]
    cats = [r for r in form.getlist("role") if r in classify.CATEGORIES]
    run_bg("score", lambda: ai.score_filtered(terms, cats, extra=True))
    return back("/")


@app.get("/jobs/{job_id}", response_class=HTMLResponse)
def job_page(request: Request, job_id: int):
    job = db.get_job(job_id)
    if not job:
        raise HTTPException(404)
    return page(request, "job.html", job=job, statuses=db.STATUSES, manual=filler.is_manual(job),
                feedback=db.latest_feedback("resume_feedback", job_id),
                cover=db.latest_feedback("cover_letter", job_id), library={e["id"]: e for e in db.list_experiences()},
                has_resume=db.get_resume() is not None, last_run=metrics.last_outcome(job_id),
                failure=failures.latest_for_job(job_id))


@app.post("/jobs/{job_id}/status")
def job_status(job_id: int, status: str = Form(...), next: str = Form("")):
    if status not in db.STATUSES:
        raise HTTPException(400, "Unknown status")
    fields = {"status": status}
    if status == "applied":
        fields["applied_at"] = db.now()
    db.update_job(job_id, **fields)
    return back(next if next.startswith("/review") else f"/jobs/{job_id}")


@app.post("/jobs/{job_id}/notes")
def job_notes(job_id: int, notes: str = Form("")):
    db.update_job(job_id, notes=notes)
    return back(f"/jobs/{job_id}")


def _require_resume():
    r = db.get_resume()
    if not r:
        raise HTTPException(400, "Upload a resume first (Resumes page).")
    return r


@app.post("/jobs/{job_id}/score")
def job_score(job_id: int):
    r = _require_resume()
    db.update_job(job_id, scored_resume_id=None)
    run_bg(f"job{job_id}", lambda: f"Scored {ai.score_new_jobs([job_id])} job." if r else "")
    return back(f"/jobs/{job_id}")


@app.post("/jobs/{job_id}/feedback")
def job_feedback(job_id: int):
    r = _require_resume()

    def go():
        with metrics.for_job(job_id):
            fb = ai.resume_feedback(db.get_job(job_id), r["text"], db.active_experiences())
        db.save_feedback("resume_feedback", fb.model_dump(), job_id=job_id, resume_id=r["id"])
        return "Resume feedback ready."
    run_bg(f"job{job_id}", go)
    return back(f"/jobs/{job_id}")


@app.post("/jobs/{job_id}/cover-letter")
def job_cover(job_id: int):
    r = _require_resume()

    def go():
        with metrics.for_job(job_id):
            cl = ai.cover_letter(db.get_job(job_id), r["text"], db.active_experiences(), db.get_profile())
        db.save_feedback("cover_letter", cl.model_dump(), job_id=job_id, resume_id=r["id"])
        return "Cover letter ready."
    run_bg(f"job{job_id}", go)
    return back(f"/jobs/{job_id}")


@app.post("/jobs/{job_id}/cover-letter/edit")
def job_cover_edit(job_id: int, text: str = Form(...)):
    db.save_feedback("cover_letter", {"text": text}, job_id=job_id)
    return back(f"/jobs/{job_id}")


# ---- paste-in ----
@app.post("/paste")
def paste(request: Request, url: str = Form(""), title: str = Form(""), company: str = Form(""),
          location: str = Form(""), description: str = Form(""), apply_url: str = Form("")):
    url, apply_url = url.strip(), apply_url.strip()
    job = None
    if url and not is_blocked(url):
        try:
            job = careers_page.fetch_one(url, PoliteClient())
        except Exception:
            job = None
    if job is None:
        if not description.strip() or not title.strip():
            return _error(request, "For LinkedIn, Indeed, Handshake or Glassdoor links (or pages we can't read), "
                                   "paste the job title and description too.")
        job = make_job(source="pasted", external_id=url or f"{company}:{title}:{db.now()}", title=title,
                       company=company, location=location, url=url, description=description)
    if apply_url:
        job["apply_url"] = apply_url
    target = job.get("apply_url") or job["url"]
    job["apply_mode"] = "manual" if (not target or is_blocked(target)) else "auto"
    db.upsert_job(job)
    jid = db.job_id_for(job["source"], job["external_id"])
    return back(f"/jobs/{jid}" if jid else "/")


# ---- applying ----
def _lookup(label, ftype):
    try:
        return answers.lookup(label, ftype)
    except Exception:  # no API key, network down, refusal: fall back to exact matching and rules
        return answers.lookup(label, ftype, matcher=lambda t, c: None, classifier=answers.rule_kind, learn=False)


def _start_or_join(job) -> str | None:
    """Add the job to the active run, or start a run of one for it. Returns an error message or None."""
    run = runner.current()
    if run is not None and run.active:
        run.add_job(job)  # no-op if already in the run; re-queues a failed one
        return None
    try:
        runner.start_run(1, lambda exclude, j=job: None if j["id"] in exclude else j, answers.lookup,
                         profile=db.get_profile, resume_path=lambda: (db.get_resume() or {"path": None})["path"],
                         interpret=ai.interpret_field, picker=ai.pick_choice)
    except runner.RunBusy as e:
        return str(e)
    return None


def queue_batch() -> int:
    v = db.get_setting("queue_batch", "3")
    return max(1, min(int(v) if v.isdigit() else 3, 10))


@app.post("/queue", response_class=HTMLResponse)
def queue_selected(request: Request, job_id: list[int] = Form([]), batch: str = Form("")):
    """Queue the jobs C ticked on the Jobs list. The run prepares them `batch` at a time; C still submits each."""
    n = max(1, min(int(batch), 10)) if batch.isdigit() else queue_batch()
    db.set_setting("queue_batch", str(n))
    run = runner.current()
    owned = run.job_ids() if run is not None and run.active else set()
    picked, seen = [], set()
    for jid in job_id:
        job = db.get_job(jid)
        if job is None or jid in seen or jid in owned or filler.is_manual(job):
            continue
        seen.add(jid)
        picked.append(job)
    if not picked:
        return _error(request, "None of the ticked jobs can be queued. Jobs from LinkedIn, Indeed, Handshake or "
                               "Glassdoor have to be filled by hand, and jobs already being prepared are skipped.")
    if run is not None and run.active:
        run.resize(n)
        for job in picked:
            run.add_job(job)
        return back("/review")
    try:
        runner.start_run(n, lambda exclude: None, answers.lookup, profile=db.get_profile,
                         resume_path=lambda: (db.get_resume() or {"path": None})["path"], queue=picked,
                         interpret=ai.interpret_field, picker=ai.pick_choice)
    except runner.RunBusy as e:
        return _error(request, str(e), 409)
    return back("/review")


@app.post("/jobs/{job_id}/prepare", response_class=HTMLResponse)
def prepare(request: Request, job_id: int):
    job = db.get_job(job_id)
    if not job:
        raise HTTPException(404)
    if filler.is_manual(job):
        try:
            filler.session().open_job(job)  # opened for C; nothing is read or filled
        except Exception as e:
            return _error(request, f"Couldn't open the application: {e}", 502)
        return page(request, "manual.html", job=job, short=answers.list_short(), writing=answers.writing_history(),
                    cover=db.latest_feedback("cover_letter", job_id))
    if job["prep_error"]:
        db.update_job(job_id, prep_error=None)
    err = _start_or_join(job)
    if err:
        return _error(request, err, 409)
    return back(f"/review/{job_id}")


@app.post("/jobs/{job_id}/sign-in", response_class=HTMLResponse)
async def sign_in_job(request: Request, job_id: int):
    """The job stopped at a site's sign-in: save the sign-in C typed for that site (replacing a password the app made
    up there) and continue from the tab, where the app signs in with it. The password is never logged or shown here."""
    job = db.get_job(job_id)
    if not job:
        raise HTTPException(404)
    form = await request.form()
    email, password = str(form.get("email", "")).strip(), str(form.get("password", ""))
    host = job["signin_host"]
    if not host or job["prep_error"] not in runner.SIGN_IN_MSGS:
        return _error(request, "This job isn't waiting for a sign-in.", 409)
    if not (email and password):
        return _error(request, "Enter both the email (or username) and the password for this site.", 400)
    db.save_site_account(host, email, password, job_id, made_by="you")
    return await run_in_threadpool(continue_job, request, job_id)


@app.get("/sign-ins.txt")
def sign_ins_export():
    """Every saved sign-in as text, made on request and never written to disk: per site its name, email, password."""
    return PlainTextResponse(sign_ins_text(), headers={
        "Content-Disposition": 'attachment; filename="sign-ins.txt"', "Cache-Control": "no-store"})


def sign_ins_text() -> str:
    blocks = []
    email, pw = db.get_setting("site_login_email", "") or db.get_profile().get("email", ""), \
        db.get_setting("site_login_password", "")
    if pw:
        blocks.append(("Default sign-in (sites without their own)", email, pw))
    for a in db.site_accounts():
        job = db.get_job(a["job_id"]) if a.get("job_id") else None
        name = f"{job['company']} ({a['host']})" if job and job["company"] else a["host"]
        blocks.append((name, a["email"] or "", a["password"] or ""))
    if not blocks:
        return "No saved sign-ins.\n"
    return "\n".join("\n".join(b) + "\n" for b in blocks)


@app.post("/jobs/{job_id}/continue", response_class=HTMLResponse)
def continue_job(request: Request, job_id: int):
    """After C fixed something in the tab (an error, email verification): pick up from the tab as it is now."""
    job = db.get_job(job_id)
    if not job:
        raise HTTPException(404)
    if job["prep_error"]:
        db.update_job(job_id, prep_error=None)
    job = dict(db.get_job(job_id))
    job["_continue"] = True
    err = _start_or_join(job)
    if err:
        return _error(request, err, 409)
    return back(f"/review/{job_id}")


# ---- review ----
def _later_jobs():
    return [j for j in db.list_jobs(limit=5000)
            if j["prep_error"] or (j["apply_mode"] == "manual" and j["status"] in ("new", "saved"))]


@app.get("/trace.log")
def trace_log():
    """The page-decision log, to send in when a run gets stuck (no typed values, no query strings)."""
    p = trace.path()
    text = p.read_text(encoding="utf-8") if p.exists() else ""
    return PlainTextResponse(text, headers={"Content-Disposition": 'attachment; filename="trace.log"'})


@app.get("/run/state")
def run_state():
    run = runner.current()
    return JSONResponse(run.snapshot() if run else {"slots": [], "active": False, "notice": None})


@app.get("/review", response_class=HTMLResponse)
def review_page(request: Request):
    run = runner.current()
    return page(request, "review.html", run=run.snapshot() if run else None, later=_later_jobs(),
                sign_in_msgs=runner.SIGN_IN_MSGS, sign_in_email=filler.account_email())


@app.post("/review/{job_id}/recheck")
def review_recheck(request: Request, job_id: int):
    """Scan the form again and have Claude re-read every field; the new readings are saved for next time."""
    run = runner.current()
    try:
        if run is None:
            raise runner.NotReady("This form isn't waiting for review.")
        run.recheck(job_id)
    except runner.NotReady as e:
        return _error(request, str(e), 409)
    return back("/review")


@app.post("/review/{job_id}/tell")
async def review_tell(request: Request, job_id: int):
    """C tells Claude what to do on the page (a form waiting for review, or a page the app paused on). What Claude
    does is saved as a rule for that site and page, repeated by the app itself next time."""
    form = await request.form()
    run = runner.current()
    try:
        if run is None:
            raise runner.NotReady("This form isn't waiting for you.")
        await run_in_threadpool(run.tell, job_id, str(form.get("text", "")))
    except runner.NotReady as e:
        return _error(request, str(e), 409)
    return back(f"/review/{job_id}")


@app.post("/review/{job_id}/show")
def review_show(request: Request, job_id: int):
    """C pressed Show tab: bring the app's browser window forward with this job's tab."""
    try:
        filler.session().show_tab(job_id)
    except Exception as e:
        return _error(request, f"Couldn't show the tab: {e}", 409)
    return back(f"/review/{job_id}")


@app.post("/review/{job_id}/drop")
def review_drop(request: Request, job_id: int):
    run = runner.current()
    try:
        if run is None:
            raise runner.NotReady("This form isn't waiting for review.")
        run.drop(job_id)
    except runner.NotReady as e:
        return _error(request, str(e), 409)
    return back("/review")


@app.post("/review/{job_id}/check-again")
def review_check_again(request: Request, job_id: int):
    """A job marked done that isn't really at Submit: count that run as failed on Stats and pick it up again."""
    run = runner.current()
    try:
        if run is None:
            raise runner.NotReady("This application isn't in the current run.")
        job = run.check_again(job_id)
    except runner.NotReady as e:
        return _error(request, str(e), 409)
    failures.capture(job_id, SAID_NOT_DONE)
    if job is not None:
        err = _start_or_join(job)
        if err:
            return _error(request, err, 409)
    return back("/review")


@app.post("/jobs/{job_id}/mark-failed")
def mark_run_failed(request: Request, job_id: int, note: str = Form("")):
    """C says the job's last run went wrong: Stats counts it as stopped instead of reaching Submit, and the run is
    kept as a failure C can send to Diagnose and fix."""
    if not db.get_job(job_id):
        raise HTTPException(404)
    metrics.mark_failed(job_id)
    failures.capture(job_id, MARKED_FAILED, note=note.strip())
    return back(f"/jobs/{job_id}")


MARKED_FAILED = "C marked this run as failed: it stopped early or was marked done by mistake."
SAID_NOT_DONE = "C said this job wasn't really done (Check again): it wasn't at Submit."


# ---- Diagnose and fix ----
def _failure_rows():
    rows = failures.list_all()
    live = {r["signature"] for r in rows if r["status"] == "live"}
    retry = {}
    for r in rows:
        if r["signature"] in live and r["job_status"] not in (
                "applied", "interviewing", "offer", "rejected"):
            retry.setdefault(r["signature"], {})[r["job_id"]] = r
    return rows, retry


@app.get("/fixes", response_class=HTMLResponse)
def fixes_page(request: Request, msg: str = ""):
    try:
        selfupdate.refresh_merged()
    except Exception:
        pass
    rows, retry = _failure_rows()
    try:
        upd = selfupdate.status()
    except Exception:
        upd = {"behind": 0, "dirty": False}
    return page(request, "fixes.html", rows=rows, retry=retry, problems=autofix.setup_problems_cached(),
                auto=autofix.auto_on(), cap=autofix.daily_cap(), paused=autofix.paused_today(), update=upd, msg=msg)


@app.post("/failures/{fid}/diagnose")
def failure_diagnose(request: Request, fid: int, next: str = Form("")):
    if not failures.get(fid):
        raise HTTPException(404)
    err = autofix.request(fid)
    if err:
        return _error(request, err, 409)
    return back(next if next.startswith("/") else "/fixes")


@app.post("/jobs/{job_id}/diagnose")
def job_diagnose(request: Request, job_id: int, note: str = Form("")):
    """Diagnose and fix from the job page or For later: the job's latest failure, or one made from its stop."""
    job = db.get_job(job_id)
    if not job:
        raise HTTPException(404)
    f = failures.latest_for_job(job_id)
    note = note.strip()
    if f is None or f["status"] not in ("new",) or (note and note != (f.get("note") or "")):
        base = f or {}
        fid = failures.capture(job_id, job["prep_error"] or base.get("message") or MARKED_FAILED,
                               host=base.get("host", ""), fingerprint=base.get("fingerprint", ""), note=note)
        if f is not None and fid is not None:  # keep the page the run stopped on
            old, new = failures.evidence_dir(f["id"]) / "page.html", failures.evidence_dir(fid) / "page.html"
            if old.exists() and not new.exists():
                new.write_bytes(old.read_bytes())
    else:
        fid = f["id"]
    if fid is None:
        return _error(request, "Couldn't keep this failure.", 500)
    err = autofix.request(fid)
    if err:
        return _error(request, err, 409)
    return back(f"/jobs/{job_id}")


@app.post("/fixes/{fid}/retry", response_class=HTMLResponse)
def fix_retry(request: Request, fid: int, job_id: int = Form(...)):
    """Try again once a fix is live: the job opens again from its link."""
    if not db.get_job(job_id):
        raise HTTPException(404)
    runner.forget_failed_page(job_id)
    db.update_job(job_id, prep_error=None)
    err = _start_or_join(dict(db.get_job(job_id)))
    if err:
        return _error(request, err, 409)
    return back(f"/review/{job_id}")


@app.post("/app/update", response_class=HTMLResponse)
def app_update(request: Request):
    run = runner.current()
    busy = (run is not None and any(sl["state"] not in ("done", "manual", "error") for sl in run.snapshot()["slots"])) \
        or autofix.busy()
    err = selfupdate.update(busy=busy)
    if err:
        return back("/fixes?" + urlencode({"msg": err}))
    selfupdate.restart_soon()
    return page(request, "restarting.html")


@app.post("/run/stop")
def run_stop():
    run = runner.current()
    if run:
        run.stop()
    return back("/review")


@app.post("/later/{job_id}/retry", response_class=HTMLResponse)
async def later_retry(request: Request, job_id: int):
    """Try again with Claude. With a note and the job's tab still stopped in this run: Claude does the note there.
    Otherwise start over from the link: Claude's own rule for the page it stopped on is forgotten, Claude looks at a
    page with no form, and the note (if any) is done where the job stops."""
    job = db.get_job(job_id)
    if not job:
        raise HTTPException(404)
    text = str((await request.form()).get("text", "") or "").strip()
    run = runner.current()
    slot = run.slot(job_id) if run is not None else None
    if text and slot is not None and slot.state == "error":
        try:
            await run_in_threadpool(run.tell, job_id, text)
        except runner.NotReady as e:
            return _error(request, str(e), 409)
        return back(f"/review/{job_id}")
    runner.forget_failed_page(job_id)
    db.update_job(job_id, prep_error=None)
    again = dict(db.get_job(job_id))
    again["_claude"], again["_tell"] = True, text
    err = _start_or_join(again)
    if err:
        return _error(request, err, 409)
    return back(f"/review/{job_id}")


@app.get("/review/{job_id}", response_class=HTMLResponse)
def review_form(request: Request, job_id: int):
    job = db.get_job(job_id)
    run = runner.current()
    slot = run.slot(job_id) if run else None
    if not job or slot is None:
        return _error(request, "This application isn't being prepared. Press Prepare on its job page.", 404)
    extras_offer = []
    if slot.sections is not None and "work" in slot.sections.kinds:
        from .sections import entries_for
        extras_offer = entries_for(db.active_experiences(), set())[2]
    return page(request, "review_form.html", job=job, slot=slot, plan=slot.plan, prefilled=slot.prefilled,
                cover=db.latest_feedback("cover_letter", job_id), cover_drafting=slot.cover_drafting, notice=run.notice,
                account=db.site_account_for_job(job_id), extras_offer=extras_offer)


@app.post("/review/{job_id}")
async def review_save(request: Request, job_id: int):
    raw = await request.form()
    form = {k: "; ".join(str(v) for v in raw.getlist(k)) if k.startswith("a_") else raw[k] for k in raw.keys()}  # ticked boxes of a group
    run = runner.current()
    slot = run.slot(job_id) if run else None
    if slot is None or slot.state != "ready":
        return _error(request, "This form isn't waiting for review.", 409)
    cover = None
    key = f"cover_text_{job_id}"
    if key in form:  # the cover letter box: C's text is the job's letter, attached as a PDF
        text = str(form.pop(key)).replace("\r\n", "\n").strip()
        if text and text != ((db.latest_feedback("cover_letter", job_id) or {}).get("text") or "").strip():
            db.save_feedback("cover_letter", {"text": text}, job_id=job_id)
        cover = coverpdf.for_job(job_id, text) if text else None
    try:  # off the event loop: the browser may be busy opening another job
        await run_in_threadpool(run.save_review, job_id, form, cover)
    except runner.NotReady as e:
        return _error(request, str(e), 409)
    except Exception as e:
        return _error(request, f"Couldn't fill the form: {e}", 502)
    nxt = run.next_ready(after=job_id)
    return back(f"/review/{nxt}" if nxt else "/review")


@app.post("/jobs/{job_id}/cover-letter/draft")
def cover_draft(job_id: int):
    """Draft with Claude for the review form's cover letter box: the text, not saved until Save and fill."""
    r = _require_resume()
    try:
        with metrics.for_job(job_id):
            out = ai.cover_letter(db.get_job(job_id), r["text"], db.active_experiences(), db.get_profile())
    except ai.AIError as e:
        return JSONResponse({"error": str(e)}, status_code=502)
    return JSONResponse({"text": out.text})


@app.get("/jobs/{job_id}/cover-letter/text")
def cover_text(job_id: int):
    """The saved letter, and whether the run is still drafting one (the review form waits for it)."""
    run = runner.current()
    slot = run.slot(job_id) if run else None
    return JSONResponse({"text": (db.latest_feedback("cover_letter", job_id) or {}).get("text") or "",
                         "drafting": bool(slot and slot.cover_drafting)})


@app.post("/jobs/{job_id}/grade")
def grade(job_id: int, question: str = Form(""), text: str = Form("")):
    if not text.strip():
        return JSONResponse({"error": "Write something first."}, status_code=400)
    try:
        with metrics.for_job(job_id):
            out = ai.grade_answer(question, text, db.get_job(job_id))
    except ai.AIError as e:
        return JSONResponse({"error": str(e)}, status_code=502)
    return JSONResponse(out.model_dump())


@app.post("/jobs/{job_id}/draft")
def draft(job_id: int, question: str = Form(...)):
    r = _require_resume()
    try:
        with metrics.for_job(job_id):
            out = ai.draft_answer(question, db.get_job(job_id), r["text"], db.active_experiences())
    except ai.AIError as e:
        return JSONResponse({"error": str(e)}, status_code=502)
    return JSONResponse({"text": out.text})


# ---- profile ----
# ---- Rate jobs: C's own fit calls, for `python -m app.evals fit` ----
@app.get("/eval/rate", response_class=HTMLResponse)
def eval_rate_page(request: Request, edit: int | None = None):
    rows = db.eval_jobs()
    current = next((r for r in rows if r["job_id"] == edit), None) if edit else None
    current = current or next((r for r in rows if not r["label"]), None)
    req = ai.requirements_excerpt(current["description"], 3000) if current else ""
    return page(request, "eval_rate.html", rows=rows, current=current, requirements=req,
                rated=sum(1 for r in rows if r["label"]))


@app.post("/eval/pick")
def eval_pick(n: int = Form(50)):
    db.pick_eval_jobs(max(1, min(n, 200)))
    return back("/eval/rate")


@app.post("/eval/rate/{job_id}")
def eval_rate(job_id: int, label: str = Form(...)):
    try:
        db.set_eval_label(job_id, label)
    except ValueError:
        raise HTTPException(400, "Label must be strong, maybe or poor.")
    return back("/eval/rate")


# ---- Rate writing: C's own A-F grades, for `python -m app.evals writing` ----
@app.get("/eval/writing", response_class=HTMLResponse)
def eval_writing_page(request: Request, edit: int | None = None):
    rows = db.eval_writing_rows()
    current = next((r for r in rows if r["id"] == edit), None) if edit else None
    current = current or next((r for r in rows if not r["label"]), None)
    return page(request, "eval_writing.html", rows=rows, current=current, grades=db.EVAL_GRADES,
                rated=sum(1 for r in rows if r["label"]))


@app.post("/eval/writing/pick")
def eval_writing_pick(n: int = Form(20)):
    db.pick_eval_writing(max(1, min(n, 200)))
    return back("/eval/writing")


@app.post("/eval/writing/generate")
def eval_writing_generate(n: int = Form(20)):
    from .evals import generate
    n = max(1, min(n, 50))
    run_bg("practice writing", lambda: f"Wrote {generate.generate_writing(n)} practice pieces.")
    return back("/eval/writing")


@app.post("/eval/writing/{piece_id}")
def eval_writing_rate(piece_id: int, grade: str = Form(...)):
    try:
        db.set_writing_label(piece_id, grade)
    except ValueError:
        raise HTTPException(400, "Grade must be A, B, C, D or F.")
    return back("/eval/writing")


@app.get("/profile", response_class=HTMLResponse)
def profile_page(request: Request):
    return _profile(request)


def _profile(request: Request, **extra):
    return page(request, "profile.html", **extra, profile=db.get_profile(), fields=db.PROFILE_FIELDS,
                filters=db.FILTER_FIELDS, score_cap=db.get_setting("score_cap", "50"), big_companies="\n".join(bigco.names()), interest=db.get_setting("interest", ""),
                parallel_lookups=ai.parallel_limit(),
                connection=db.get_setting("claude_connection", "auto"), connections=ai.CONNECTIONS,
                models=ai.ALLOWED_MODELS, score_model=ai.score_model(), writing_model=ai.writing_model(),
                backend=ai.backend_name(), site_login_email=db.get_setting("site_login_email", ""),
                site_login_saved=bool(db.get_setting("site_login_password", "")), site_accounts=db.site_accounts(),
                gmail_address=db.get_setting("gmail_address", ""),
                gmail_saved=bool(db.get_setting("gmail_app_password", "")),
                page_patterns=db.page_patterns(), question_rules=db.question_rules(),
                auto_submit=db.get_setting("auto_submit", "1") != "0",
                autofix_auto=autofix.auto_on(), autofix_cap=autofix.daily_cap(),
                autofix_problems=autofix.setup_problems_cached(),
                fit_floor=limits.fit_floor(), daily_cap=limits.daily_cap(),
                readings=answers.readings(), question_matches=answers.question_matches(),
                choice_matches=rules.choice_matches(), read_pages=rules.read_pages(), exceptions=rules.exceptions(),
                field_fixes=fieldfix.field_fixes(), ext_connected=extbridge.BRIDGE.connected())


@app.post("/page-patterns/forget")
async def forget_page_pattern(request: Request):
    form = await request.form()
    db.forget_page_pattern(str(form.get("host", "")), str(form.get("fingerprint", "")))
    return back("/profile")


@app.post("/question-rules/forget")
async def forget_question_rule(request: Request):
    form = await request.form()
    db.forget_question_rule(str(form.get("host", "")), str(form.get("question", "")))
    return back("/profile")


@app.post("/learned/forget-choice")
async def forget_choice_match(request: Request):
    form = await request.form()
    try:
        strict = int(str(form.get("strict", "0")))
    except ValueError:
        strict = 0
    rules.forget_choice_match(str(form.get("norm_answer", "")), str(form.get("options_sig", "")), strict)
    return back("/profile")


@app.post("/learned/forget-match")
async def forget_question_match(request: Request):
    form = await request.form()
    answers.forget_question_match(str(form.get("norm_text", "")))
    return back("/profile")


@app.post("/learned/forget-reading")
async def forget_reading(request: Request):
    form = await request.form()
    answers.forget_reading(str(form.get("norm_raw", "")))
    return back("/profile")


@app.post("/learned/forget-exception")
async def forget_exception(request: Request):
    form = await request.form()
    rules.forget_exception(str(form.get("host", "")), str(form.get("question_norm", "")), str(form.get("rule_kind", "")))
    return back("/profile")


@app.post("/learned/forget-read")
async def forget_read(request: Request):
    form = await request.form()
    rules.forget_read(str(form.get("host", "")))
    return back("/profile")


@app.post("/learned/fix", response_class=HTMLResponse)
async def fix_rule(request: Request):
    """Fix with Claude: C says what's wrong with one learned rule; Claude rewrites it (see rulefix)."""
    form = {k: str(v) for k, v in (await request.form()).items()}
    kind = form.get("kind", "")
    try:
        msg = await run_in_threadpool(rulefix.fix_rule, kind, form, form.get("note", ""),
                                      lambda model, rule, note, context="": ai.fix_rule(model, rule, note, context))
        return _profile(request, rule_msg=msg)
    except rulefix.CantFix as e:
        return _profile(request, rule_error=str(e))
    except Exception as e:  # Claude unavailable (no credit, network) or an unreadable answer
        return _profile(request, rule_error=f"Claude couldn't fix it: {e} Nothing changed.")


@app.post("/learned/forget-fix")
async def forget_field_fix(request: Request):
    form = await request.form()
    fieldfix.forget_fix(str(form.get("host", "")), str(form.get("label_norm", "")), str(form.get("field_type", "")))
    return back("/profile")


@app.post("/test-connection")
def test_connection():
    run_bg("connection", ai.test_connection)
    return back("/profile")


@app.post("/profile/test-email", response_class=HTMLResponse)
def profile_test_email(request: Request):
    from . import mailcodes
    problem = mailcodes.test_connection()
    return _profile(request, email_msg=None if problem else "Connected to Gmail: the app can read verification codes.",
                    email_error=problem)


@app.post("/profile")
async def profile_save(request: Request):
    form = dict(await request.form())
    for key, allowed in (("claude_connection", ai.CONNECTIONS), ("score_model", ai.ALLOWED_MODELS),
                         ("writing_model", ai.ALLOWED_MODELS)):
        val = str(form.pop(key, "")).strip()
        if val:
            if val not in allowed:
                return _error(request, f"Unknown choice for {key.replace('_', ' ')}: {val}")
            db.set_setting(key, val)
    cap = str(form.pop("score_cap", "")).strip()
    if cap:
        if not cap.isdigit() or not (0 <= int(cap) <= 1000):
            return _error(request, "Scoring cap must be a whole number from 0 to 1000.")
        db.set_setting("score_cap", cap)
    if "big_companies" in form:
        lines = [l.strip() for l in str(form.pop("big_companies")).splitlines() if l.strip()]
        db.set_setting("big_companies", "" if lines == bigco.DEFAULT else "\n".join(lines))
    if "interest" in form:
        new = str(form.pop("interest")).strip()
        if new != (db.get_setting("interest", "") or ""):
            db.set_setting("interest", new)
            db.clear_scored_marks(interest_too=True)  # interest scores were judged against the old text
    par = str(form.pop("parallel_lookups", "")).strip()
    if par:
        if not par.isdigit() or not (1 <= int(par) <= 5):
            return _error(request, "Parallel Claude lookups must be a whole number from 1 to 5.")
        db.set_setting("parallel_lookups", par)
    for key, top, what in (("fit_floor", 100, "Lowest fit score for Queue best jobs"),
                           ("daily_cap", 500, "Most applications per day")):
        val = str(form.pop(key, "")).strip()
        if val:
            if not val.isdigit() or int(val) > top:
                return _error(request, f"{what} must be a whole number from 0 to {top}.")
            db.set_setting(key, val)
    if form.pop("autofix_auto_shown", ""):
        db.set_setting("autofix_auto", "1" if form.pop("autofix_auto", "") else "0")
    fcap = str(form.pop("autofix_cap", "")).strip()
    if fcap:
        if not fcap.isdigit() or int(fcap) > 20:
            return _error(request, "Automatic diagnoses per day must be a whole number from 0 to 20.")
        db.set_setting("autofix_cap", fcap)
    if form.pop("auto_submit_shown", ""):
        db.set_setting("auto_submit", "1" if form.pop("auto_submit", "") else "0")
    if form.pop("site_login_clear", ""):
        db.set_setting("site_login_password", "")
        form.pop("site_login_password", None)
    if "site_login_email" in form:
        db.set_setting("site_login_email", str(form.pop("site_login_email")).strip())
    if form.pop("gmail_forget", ""):
        db.set_setting("gmail_app_password", "")
        form.pop("gmail_app_password", None)
    if "gmail_address" in form:
        db.set_setting("gmail_address", str(form.pop("gmail_address")).strip())
    gpw = str(form.pop("gmail_app_password", "")).strip()
    if gpw:
        db.set_setting("gmail_app_password", gpw)
    pw = str(form.pop("site_login_password", ""))
    if pw:
        db.set_setting("site_login_password", pw)
    keys = {k for k, _ in db.PROFILE_FIELDS + db.FILTER_FIELDS}
    db.save_profile({k: str(v).strip() for k, v in form.items() if k in keys})
    return back("/profile")


# ---- experience library ----
@app.get("/library", response_class=HTMLResponse)
def library_page(request: Request, edit: int = 0):
    exps = db.list_experiences()
    return page(request, "library.html", exps=exps, editing=next((e for e in exps if e["id"] == edit), None),
                drafts=LIBRARY_DRAFTS, resumes={r["id"]: r for r in db.list_resumes()})


@app.post("/library")
def library_save(kind: str = Form("work"), title: str = Form(...), org: str = Form(""), start: str = Form(""),
                 end: str = Form(""), bullets: str = Form(""), skills: str = Form(""), on_resume: str = Form(""),
                 exp_id: int = Form(0), degree: str = Form(""), field_of_study: str = Form(""), gpa: str = Form(""),
                 location: str = Form("")):
    db.save_experience({"kind": kind, "title": title, "org": org, "start": start, "end": end, "bullets": bullets,
                        "skills": skills, "on_resume": 1 if on_resume else 0, "degree": degree.strip(),
                        "field_of_study": field_of_study.strip(), "gpa": gpa.strip(), "location": location.strip()},
                       exp_id or None)
    prescore.rescore_all()
    return back("/library")


@app.post("/library/{exp_id}/delete")
def library_delete(exp_id: int):
    db.delete_experience(exp_id)
    return back("/library")


@app.post("/library/import")
async def library_import(request: Request):
    """Save reviewed drafts as this resume's entries, replacing whatever was linked to it before."""
    form = await request.form()
    rid = int(form.get("resume_id", 0))
    if rid not in LIBRARY_DRAFTS:  # already saved (double-click, re-POST) or lost on restart: never wipe entries
        return back("/library")
    drafts = LIBRARY_DRAFTS.pop(rid)
    kept = [{"kind": form.get(f"kind_{i}", d["kind"]), "title": form.get(f"title_{i}", d["title"]),
             "org": form.get(f"org_{i}", d["org"]), "start": form.get(f"start_{i}", d["start"]),
             "end": form.get(f"end_{i}", d["end"]), "bullets": form.get(f"bullets_{i}", ""),
             "skills": form.get(f"skills_{i}", ""), "on_resume": 1,
             **{k: form.get(f"{k}_{i}", d.get(k, "")) for k in ("degree", "field_of_study", "gpa", "location")}}
            for i, d in enumerate(drafts) if form.get(f"keep_{i}")]
    if rid and db.get_resume(rid):
        db.replace_resume_experiences(rid, kept)
    prescore.rescore_all()
    return back("/library")


# ---- resumes ----
@app.get("/resumes", response_class=HTMLResponse)
def resumes_page(request: Request, replaced: int = 0):
    return page(request, "resumes.html", resumes=db.list_resumes(), drafts=LIBRARY_DRAFTS,
                just_replaced=db.get_resume(replaced) if replaced else None,
                general=db.latest_feedback("resume_feedback"), library={e["id"]: e for e in db.list_experiences()},
                tone=_default_tone())


def _default_tone():
    r = db.get_resume()
    return db.latest_feedback_for_resume("ai_tone", r["id"]) if r else None


async def _store_upload(file: UploadFile) -> tuple[str, Path, str]:
    """Save an uploaded resume and read its text. Raises ResumeError (file removed) if unreadable."""
    from .config import upload_dir
    name = Path(file.filename or "resume").name
    dest = upload_dir() / f"{datetime.now():%Y%m%d%H%M%S%f}_{name}"
    dest.write_bytes(await file.read())
    try:
        return name, dest, extract_text(dest)
    except ResumeError:
        dest.unlink(missing_ok=True)
        raise


def _start_extract(rid: int, text: str, filename: str):
    def drafts():
        nonlocal text, filename
        while True:
            items = [d.model_dump() for d in ai.extract_library(text).items]
            current = db.get_resume(rid)
            if not current:
                return "Resume was removed; drafts discarded."
            if current["text"] == text:
                break
            text, filename = current["text"], current["filename"]  # file replaced mid-run: read the new one
        # Saved straight into the library (linked to this resume), so it survives restarts; edit or delete entries
        # on the Library page. Re-extracting or replacing the resume rewrites only this resume's entries.
        LIBRARY_DRAFTS.pop(rid, None)
        db.replace_resume_experiences(rid, [_entry_row(d) for d in items])
        prescore.rescore_all()
        return f"{len(items)} experience entries from {filename} saved to your Library."
    run_bg(f"library #{rid}", drafts)  # per resume, so a second resume isn't silently skipped


def _entry_row(d: dict) -> dict:
    """An extracted draft as a library row (bullets one per line, skills comma separated)."""
    join = lambda v, sep: sep.join(x for x in v if x) if isinstance(v, (list, tuple)) else (v or "")
    return {**{k: d.get(k, "") for k in ("kind", "title", "org", "start", "end", "degree", "field_of_study", "gpa",
                                          "location")},
            "bullets": join(d.get("bullets"), "\n"), "skills": join(d.get("skills"), ", "), "on_resume": 1}


def _resume_or_404(rid: int):
    r = db.get_resume(rid)
    if not r:
        raise HTTPException(404, "No such resume.")
    return r


@app.post("/resumes")
async def resume_upload(request: Request, file: UploadFile = File(...)):
    try:
        name, dest, text = await _store_upload(file)
    except ResumeError as e:
        return _error(request, str(e))
    rid = db.add_resume(name, str(dest), text)
    prescore.rescore_all()
    _start_extract(rid, text, name)
    return back("/resumes")


@app.post("/resumes/{rid}/extract")
def resume_extract(rid: int):
    r = _resume_or_404(rid)
    _start_extract(rid, r["text"], r["filename"])
    return back("/resumes")


@app.post("/resumes/{rid}/replace")
async def resume_replace(request: Request, rid: int, file: UploadFile = File(...)):
    _resume_or_404(rid)
    try:
        name, dest, text = await _store_upload(file)
    except ResumeError as e:
        return _error(request, str(e))
    old = db.replace_resume_file(rid, name, str(dest), text)
    LIBRARY_DRAFTS.pop(rid, None)  # drafts from the old file must not be saved over the new one
    prescore.rescore_all()
    _start_extract(rid, text, name)
    if old and Path(old) != dest:
        try:
            Path(old).unlink(missing_ok=True)
        except OSError:  # e.g. still open in Word on Windows; the old copy is just left behind
            pass
    return back(f"/resumes?replaced={rid}")


@app.post("/resumes/{rid}/default")
def resume_default(rid: int):
    db.set_default_resume(rid)
    prescore.rescore_all()
    return back("/resumes")


@app.post("/resumes/feedback")
def resume_general_feedback():
    r = _require_resume()

    def go():
        fb = ai.resume_feedback(None, r["text"], db.active_experiences())
        db.save_feedback("resume_feedback", fb.model_dump(), resume_id=r["id"])
        return "General resume feedback ready."
    run_bg("feedback", go)
    return back("/resumes")


@app.post("/resumes/ai-tone")
def resume_ai_tone():
    r = _require_resume()

    def go():
        tone = ai.ai_tone(r["text"])
        cur = db.get_resume(r["id"])
        if not cur or cur["text"] != r["text"]:
            return "Your resume changed during the AI tone check; run it again."
        db.save_feedback("ai_tone", tone.model_dump(), resume_id=r["id"])
        return f"AI tone check ready: {tone.level}."
    run_bg("ai_tone", go)
    return back("/resumes")


# ---- companies ----
@app.get("/companies", response_class=HTMLResponse)
def companies_page(request: Request):
    return page(request, "companies.html", companies=db.list_companies())


@app.post("/companies")
def companies_add(request: Request, url: str = Form(...), name: str = Form("")):
    url = url.strip()
    if is_blocked(url):
        return _error(request, "That site can't be watched automatically. Add the company's own careers page instead.")
    hit = ats.detect(url)
    kind, token = hit if hit else ("careers_page", None)
    db.add_company(name.strip() or token or url.split("//")[-1].split("/")[0], url, kind, token)
    return back("/companies")


@app.post("/companies/{cid}/delete")
def companies_delete(cid: int):
    db.delete_company(cid)
    return back("/companies")


# ---- answers ----
@app.get("/questions", response_class=HTMLResponse)
def questions_page(request: Request):
    return page(request, "questions.html", short=answers.list_short(), writing=answers.writing_history(),
                auto_after=answers.AUTO_AFTER)


@app.post("/questions/{qid}")
def questions_edit(qid: int, answer: str = Form(...)):
    answers.set_answer(qid, answer)
    return back("/questions")


@app.post("/questions/{qid}/delete")
def questions_delete(qid: int):
    answers.delete(qid)
    return back("/questions")


# ---- queue best jobs (was the Quick lane) ----
def best_min() -> int:
    v = db.get_setting("quick_min_score", "70")
    return max(int(v) if v.isdigit() else 70, limits.fit_floor())


def best_queue(min_score: int) -> list:
    """Jobs at min_score or higher, best first, that can be filled and aren't already in the run or For later."""
    jobs = db.list_jobs(min_score=min_score, limit=5000)
    run = runner.current()
    in_run = run.job_ids() if run else set()
    return [j for j in jobs if j["status"] in ("new", "saved") and not filler.is_manual(j)
            and not j["prep_error"] and j["id"] not in in_run]


@app.post("/queue/best", response_class=HTMLResponse)
def queue_best(request: Request, min_score: str = Form("70"), batch: str = Form("")):
    """Queue every job at min_score or higher, best first, prepared `batch` at a time (joins a running run)."""
    ms = max(int(min_score) if min_score.isdigit() else 70, limits.fit_floor())
    n = max(1, min(int(batch), 10)) if batch.isdigit() else queue_batch()
    db.set_setting("quick_min_score", str(ms))
    if limits.cap_reached():
        return _error(request, f"Today's limit of {limits.daily_cap()} applications is reached, so Queue best jobs "
                               "is off until tomorrow. Change it under Profile > Responsible use.", 409)
    db.set_setting("queue_batch", str(n))
    run = runner.current()
    if run is not None and run.active:
        run.resize(n)
        for job in best_queue(ms):
            run.add_job(job)
        return back("/review")

    def next_job(exclude):
        if limits.cap_reached():
            return None
        return next((j for j in best_queue(ms) if j["id"] not in exclude), None)
    try:
        runner.start_run(n, next_job, answers.lookup, profile=db.get_profile,
                         resume_path=lambda: (db.get_resume() or {"path": None})["path"],
                         interpret=ai.interpret_field, picker=ai.pick_choice)
    except runner.RunBusy as e:
        return _error(request, str(e), 409)
    return back("/review")
