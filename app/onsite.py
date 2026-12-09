"""LinkedIn, Handshake, Indeed and Glassdoor pages C has open in the app's browser.

Nothing here fetches or browses those sites. It reads the page C is looking at when C presses a button.
"""
import dataclasses
import re
import threading
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime
from urllib.parse import parse_qs, urlparse

from bs4 import BeautifulSoup

from . import db
from .sources.base import html_to_text, make_job, url_key

SITES = {"linkedin.com": "linkedin", "joinhandshake.com": "handshake", "indeed.com": "indeed",
         "glassdoor.com": "glassdoor"}
ONSITE_HOSTS = list(SITES)


def site_for(url: str) -> str | None:
    host = (urlparse(url or "").hostname or "").lower()
    for domain, site in SITES.items():
        if host == domain or host.endswith("." + domain):
            return site
    return None


def job_id_in_url(url: str) -> str | None:
    """The site's own job id, when the URL clearly names one (not an apply step's URL)."""
    p = urlparse(url)
    q = parse_qs(p.query)
    for key in ("currentJobId", "jk", "jobListingId", "jl"):
        if q.get(key):
            return q[key][0]
    m = re.search(r"/jobs?/(?:view/)?(\d+)", p.path)
    return m.group(1) if m else None


def external_id_for(site: str, url: str) -> str:
    found = job_id_in_url(url)
    if found:
        return found
    m = re.search(r"(\d{4,})", urlparse(url).path)
    return m.group(1) if m else (url_key(url) or url)


def _text(soup, *selectors) -> str:
    for sel in selectors:
        el = soup.select_one(sel)
        if el:
            t = re.sub(r"\s+", " ", el.get_text(" ")).strip()
            if t:
                return t
    return ""


def _meta(soup, prop) -> str:
    el = soup.find("meta", attrs={"property": prop}) or soup.find("meta", attrs={"name": prop})
    return (el.get("content") or "").strip() if el else ""


def _from_page(site: str, soup) -> dict:
    title = _text(soup, ".job-details-jobs-unified-top-card__job-title", ".top-card-layout__title",
                  ".jobsearch-JobInfoHeader-title", "h1")
    company = _text(soup, ".job-details-jobs-unified-top-card__company-name", ".topcard__org-name-link",
                    "[data-company-name]", "[data-testid=inlineHeader-companyName]", "a[href*='/employers/']",
                    "a[href^='/e/']", "a[href*='/company/']")
    loc = _text(soup, ".job-details-jobs-unified-top-card__primary-description-container",
                ".topcard__flavor--bullet", "[data-testid=job-location]", "[data-testid=inlineHeader-companyLocation]")
    loc = loc.split(" · ")[0].strip()
    desc_el = (soup.select_one("#job-details") or soup.select_one(".description__text")
               or soup.select_one("#jobDescriptionText") or soup.select_one("[class*=description]"))
    desc = html_to_text(str(desc_el)) if desc_el else _meta(soup, "og:description")
    if not title:
        og = _meta(soup, "og:title") or (soup.title.get_text() if soup.title else "")
        title = re.split(r"\s+[|\-–]\s+", og)[0].strip()
    return {"title": title, "company": company, "location": loc, "description": desc}


def extract_job(url: str, html: str, strict: bool = False) -> dict | None:
    """The job on the page C has open, as a make_job dict, or None if it can't be read.
    strict: only when the URL names a job id or the page has JobPosting data (so an apply step's page,
    such as Indeed's smartapply, isn't mistaken for a job)."""
    site = site_for(url)
    if not site:
        return None
    from .sources.careers_page import _from_jsonld
    soup = BeautifulSoup(html or "", "html.parser")
    try:
        found = _from_jsonld(html or "", url)
    except Exception:
        found = []
    data = {"title": found[0]["title"], "company": found[0]["company"], "location": found[0]["location"],
            "description": found[0]["description"], "remote": found[0]["remote"]} if found else {}
    if strict and not found and not job_id_in_url(url):
        return None
    page = _from_page(site, soup)
    for k, v in page.items():
        if not data.get(k):
            data[k] = v
    if not data.get("title"):
        return None
    return make_job(source=site, external_id=external_id_for(site, url), url=url, apply_mode="manual", **data)


@dataclass
class AddResult:
    job_id: int
    created: bool
    already_known: bool
    known_source: str | None


def _source(job_id: int) -> str | None:
    with db.db() as c:
        r = c.execute("SELECT source FROM jobs WHERE id=?", (job_id,)).fetchone()
    return r["source"] if r else None


def add_job(job: dict) -> AddResult:
    """Save a job read from an onsite page (unless the app has it) and record it for the overlap counts."""
    site = job["source"]
    existing = db.job_id_for(site, job["external_id"]) or db.find_duplicate(job)
    created = False
    if existing is None:
        db.upsert_job(job)
        existing = db.job_id_for(site, job["external_id"])
        created = True
        from . import prescore
        try:
            prescore.rescore_all()
        except Exception:
            pass
    src = _source(existing)
    known = src is not None and src not in SITES.values()
    with db.db() as c:
        c.execute("INSERT OR IGNORE INTO onsite_seen(site, external_id, job_id, already_known, seen_at) "
                  "VALUES(?,?,?,?,?)", (site, job["external_id"], existing, int(known), db.now()))
    return AddResult(existing, created, known, src if known else None)


def add_job_from_page(url: str, html: str) -> AddResult | None:
    job = extract_job(url, html)
    return add_job(job) if job else None


def seen_counts() -> dict[str, dict]:
    out: dict[str, dict] = {}
    with db.db() as c:
        for r in c.execute("SELECT site, already_known, COUNT(*) n FROM onsite_seen GROUP BY site, already_known"):
            d = out.setdefault(r["site"], {"added": 0, "known": 0})
            d["known" if r["already_known"] else "added"] += r["n"]
    return out


# ---- one form step ----
@dataclass
class StepState:
    job_id: int
    plan: object          # filler.FillPlan
    filled: dict          # selector -> value the app typed in
    recorded: dict = dataclasses.field(default_factory=dict)  # selector -> value already saved to memory
    host: str = ""        # the site's host, for its rule exceptions


def _norm(v) -> str:
    return (v or "").replace("\r\n", "\n").strip()


def step_values(plan, current: dict, prev: StepState | None) -> dict:
    """What to type into this step now: profile values and saved answers, but never over what C typed.
    A field is touched only when it's empty or still holds the value the app put there."""
    from .filler import CHOICE_TYPES
    wanted = dict(plan.known)
    for q in plan.questions:
        if not q.no_memory and q.lookup is not None and q.lookup.answer:
            wanted[q.field.selector] = q.lookup.answer
    types = {f.selector: f.field_type for f in plan.known_fields}
    types.update({q.field.selector: q.field.field_type for q in plan.questions})
    before = prev.filled if prev else {}
    out = {}
    for sel, value in wanted.items():
        now = _norm(current.get(sel))
        if not now or (sel in before and now == _norm(before[sel])):
            out[sel] = value
    return out


def flag_notes(plan) -> dict:
    """Questions Claude answered or questioned, with why: outlined orange in the tab, the note on hover."""
    out = {}
    for q in plan.questions:
        if q.not_question:
            continue
        if q.changed_rule:
            out[q.field.selector] = f"Claude changed a rule: {q.changed_rule}"
        elif q.claude_note:
            out[q.field.selector] = q.claude_note
        elif q.guess_note:
            note = q.guess_note
            out[q.field.selector] = note if note.startswith("Claude") else f"Claude's guess: {note}"
    return out


def highlight_selectors(plan) -> list[str]:
    """Fields C should look at (yellow): every question not answered automatically and not flagged by Claude
    (those are orange, see flag_notes), and the file inputs."""
    flagged = flag_notes(plan)
    out = [q.field.selector for q in plan.questions
           if not q.not_question and q.field.selector not in flagged
           and not (q.lookup is not None and q.lookup.auto and q.lookup.answer)]
    return out + [s for s in (plan.resume_selector, plan.cover_selector) if s]


def apply_exceptions(host: str, plan, profile: dict) -> None:
    """Claude's narrower rules for one question on this site (rule exceptions) go before the general rules, as in a
    run: a Profile-filled field or a question with one is answered by it (or skipped)."""
    from . import readpage, rules
    from .answers import Lookup, rule_kind
    from .filler import PlanQuestion, fit_lookup
    if not host:
        return

    def find(text):
        try:
            return rules.exception_for(host, text)
        except Exception:
            return None

    def value(ex):
        if ex["better_kind"] == "profile_key":
            return (profile or {}).get(ex["better"]) or None
        return ex["better"] or None
    for f in list(plan.known_fields):
        ex = find(f.label)
        if ex is None:
            continue
        plan.known.pop(f.selector, None)
        plan.known_fields.remove(f)
        q = PlanQuestion(f, Lookup(None, "short", None, False), refs=[readpage.RuleRef("exception", ex["rule_kind"], "claude")])
        if ex["better_kind"] == "skip":
            q.not_question = q.no_memory = True
        else:
            q.lookup = Lookup(None, "short", value(ex), True)
        plan.questions.append(q)
    for q in plan.questions:
        if q.no_memory or q.refs:
            continue
        ex = find(q.text)
        if ex is None:
            continue
        q.refs = [readpage.RuleRef("exception", ex["rule_kind"], "claude")]
        if ex["better_kind"] == "skip":
            q.not_question = q.no_memory = True
            q.lookup = Lookup(None, "short", None, False)
        elif ex["better_kind"] == "reading":
            q.ask = ex["better"]
        else:
            q.lookup = Lookup(None, rule_kind(q.text, q.field.field_type), value(ex), True)
            fit_lookup(q)


def _answered(q) -> bool:
    """Answered by a rule exception: the lookup must not replace it."""
    return any(r.kind == "exception" for r in q.refs) and (q.not_question or (q.lookup is not None and q.lookup.answer))


def safe_lookup(lookup):
    """Wrap an answer lookup so a Claude failure falls back to exact matches from answer memory."""
    from .answers import Lookup, rule_kind

    def go(label, ftype):
        try:
            return lookup(label, ftype)
        except Exception:
            try:
                from .runner import no_ai_lookup
                return no_ai_lookup(label, ftype)
            except Exception:
                return Lookup(None, rule_kind(label, ftype), None, False)
    return go


def read_questions(questions: list) -> list:
    """Apply what review runs learned about each wording (no Claude here): the plain question, and drop fields
    remembered as not questions. Returns the questions still to look up."""
    from .answers import read_field
    out = []
    for q in questions:
        r = read_field(q.field.label if q.field.labelled else "", q.field.field_type, q.field.options, q.field.context)
        q.ask = r.question if r.question != q.field.label else ""
        q.answer_type = r.answer_type
        if not r.is_question:
            q.not_question = q.no_memory = True
            continue
        out.append(q)
    return out


def learn_step(state: StepState | None, values: dict) -> int:
    """C clicked Next on a step the app filled: record what's in each field under the answer-memory rules.
    C may click Next again after the site rejects the step: only values that changed since are recorded."""
    if state is None:
        return 0
    from . import answers
    n = 0
    for q in state.plan.questions:
        sel = q.field.selector
        if q.no_memory or sel not in values:
            continue
        v, lk = _norm(values[sel]), q.lookup
        if sel in state.recorded and state.recorded[sel] == v:
            continue
        label, ftype = q.text, q.field.field_type
        if state.host and lk is not None and lk.answer and v != _norm(lk.answer) and \
                (q.changed_rule or any(r.kind == "exception" for r in q.refs)):
            try:  # C changed what Claude's narrower rule gave: it was wrong, forget it (as on Review)
                from . import rules
                rules.forget_exceptions_for(state.host, label)
            except Exception:
                pass
        if lk is not None and lk.auto and lk.answer:
            if not v and sel not in state.filled:
                continue  # the app couldn't set it; C did nothing
            action = "auto" if v == _norm(lk.answer) else ("changed" if v else "cancelled")
            answers.record(label, ftype, v or lk.answer, action, state.job_id, lk.question_id)
        elif not v:
            if lk is None or not lk.question_id or sel not in state.filled:
                continue
            answers.record(label, ftype, lk.answer or "", "cancelled", state.job_id, lk.question_id)
        elif lk is None or lk.question_id is None:
            answers.record(label, ftype, v, "new", state.job_id, None, kind=lk.kind if lk else None)
        else:
            action = "confirmed" if v == _norm(lk.answer) else "changed"
            answers.record(label, ftype, v, action, state.job_id, lk.question_id)
        state.recorded[sel] = v
        n += 1
    return n


def _host(url: str) -> str:
    from .filler import site_host
    try:
        return site_host(url) or ""
    except Exception:
        return ""


def fill_message(n: int, plan, cut: bool = False) -> str:
    guesses, need = len(flag_notes(plan)), len(highlight_selectors(plan))
    out = f"Filled {n}."
    if guesses:
        out += f" {guesses} {'are' if guesses != 1 else 'is'} Claude's {'guesses' if guesses != 1 else 'guess'}" \
               " (orange): check them."
    if need:
        out += f" {need} need{'s' if need == 1 else ''} you (yellow)."
    if cut:
        out += " More questions kept appearing: check the rest of the step."
    return out + " Click Next yourself; your answers are remembered."


_DEFAULT = object()


def _default_lookup(label, ftype):
    from . import answers
    return answers.lookup(label, ftype)


class OnsiteAssistant:
    """Handles the toolbar's buttons. Each handler is called on the browser thread, so it returns at once and
    does its work on a worker thread; page access goes back through session.call()."""

    def __init__(self, session_getter, lookup=_default_lookup, profile=None, reader=_DEFAULT, drafter=_DEFAULT,
                 resume_path=None):
        from . import ai
        self._session = session_getter
        # () -> path of the resume to put in the resume box. None (LinkedIn's box): C picks the file, so LinkedIn
        # doesn't collect copies; company sites in C's own Chrome get it like a run does.
        self._resume_path = resume_path
        self._reader = ai.read_page if reader is _DEFAULT else reader     # None: Claude never reads the step
        self._drafter = ai.draft_answer if drafter is _DEFAULT else drafter
        self._no_ai = False
        self._lookup = safe_lookup(lookup)
        self._profile = profile or db.get_profile
        self._steps: dict[int, StepState] = {}
        self._jobs: dict[int, int] = {}  # page -> job, so later apply steps don't look like new jobs
        self._lock = threading.Lock()

    @staticmethod
    def _spawn(fn, *args):
        threading.Thread(target=fn, args=args, daemon=True).start()

    def _status(self, page, text: str) -> None:
        try:
            self._session().call(lambda ctx: page.evaluate("t => window.__ajaStatus && window.__ajaStatus(t)", text))
        except Exception:
            pass

    def fill(self, page):
        self._spawn(self._fill, page)

    def add(self, page):
        self._spawn(self._add, page)

    def save(self, page):
        self._spawn(self._save, page)

    def next(self, page, values):
        self._spawn(self._learn, page, dict(values or {}))

    # ---- workers ----
    def _fill(self, page):
        from . import filler
        try:
            s = self._session()

            def scan(ctx):
                root = page.evaluate(filler.ROOT_JS)
                return root, filler.scan_form(page, root), page.url, page.content()
            root, fields, url, html = s.call(scan)
            if not fields:  # no form open (a job page): never map the site's own search boxes
                return self._status(page, "No form found on this page. Click Easy Apply (or Apply) first.")
            job = extract_job(url, html, strict=True)
            if job:
                job_id = add_job(job).job_id
                self._jobs[id(page)] = job_id
            else:
                job_id = self._jobs.get(id(page))
            host = _host(url)
            profile = self._profile()
            # rules first: Profile, Claude's site exceptions, saved answers; keeps what's typed (step_values) and
            # learns every answer on Next, so filled fields stay in
            plan = filler.plan_fill(fields, profile, lambda label, ftype: None, skip_filled=False)
            apply_exceptions(host, plan, profile)
            pending = [q for q in plan.questions if not q.no_memory and not _answered(q)]
            if pending:
                from . import ai
                pending = read_questions([q for q in pending if not q.refs]) + [q for q in pending if q.refs]
                with ThreadPoolExecutor(max_workers=ai.parallel_limit()) as pool:
                    for q, lk in zip(pending, pool.map(lambda q: self._lookup(q.text, q.field.field_type),
                                                       pending)):
                        q.lookup = lk
            # then Claude reads the whole step and fills what the rules don't cover
            _, pm = self._read(page, plan, job_id, host)
            with self._lock:
                prev = self._steps.get(id(page))
            if prev is not None and prev.plan is not None:
                same = {q.field.selector for q in prev.plan.questions} | set(prev.plan.known)
                if not same & ({q.field.selector for q in plan.questions} | set(plan.known)):
                    prev = None  # a different step
            values = s.call(lambda ctx: self._put(page, plan, prev, None))
            s.call(lambda ctx: self._upload(page, plan))
            more, cut = self._followups(page, plan, job_id, host, pm)
            values.update(more)
            if more:
                s.call(lambda ctx: self._marks(page, plan))
            with self._lock:
                filled = dict(prev.filled) if prev else {}
                filled.update(values)
                self._steps[id(page)] = StepState(job_id, plan, filled, dict(prev.recorded) if prev else {}, host)
            if job_id:
                row = db.get_job(job_id)
                if row and row["status"] in ("new", "saved"):
                    db.update_job(job_id, status="ready")
            self._status(page, fill_message(len(values), plan, cut))
        except Exception as e:
            self._status(page, f"Couldn't fill this step: {e}")

    def _put(self, page, plan, prev, only):
        """Type the step's values (only: just these selectors) and mark what C should check. Browser thread."""
        from . import filler
        fields = [q.field for q in plan.questions] + list(plan.known_fields)
        if only is not None:
            fields = [f for f in fields if f.selector in only]
        current = filler.read_current(page, fields)
        values = step_values(plan, current, prev)
        if only is not None:
            values = {k: v for k, v in values.items() if k in only}
        # fill() also types plan.known; only the chosen values may be typed here
        filler.fill(page, dataclasses.replace(plan, known={}), values)
        self._marks(page, plan)
        return values

    def _upload(self, page, plan) -> bool:
        """Put the resume in the step's resume box when this assistant has one and the box is still empty."""
        path = self._resume_path() if self._resume_path else None
        if not path or not plan.resume_selector:
            return False
        try:
            if page.eval_on_selector(plan.resume_selector, "e => !!(e.files && e.files.length)"):
                return False
            page.set_input_files(plan.resume_selector, str(path))
            return True
        except Exception:
            return False  # the box stays outlined yellow for C

    @staticmethod
    def _marks(page, plan):
        from . import filler
        filler.mark_for_review(page, highlight_selectors(plan))
        filler.mark_flagged(page, flag_notes(plan))
        ask = [{"selector": q.field.selector, "type": q.field.field_type} for q in plan.questions if not q.no_memory]
        page.evaluate("f => { window.__ajaFields = f; }", ask)

    # ---- Claude reads the step (after the rules), as in a run ----
    def _reads(self) -> bool:
        return not self._no_ai and self._reader is not None

    def _read_context(self, job_id):
        from . import ai, answers
        profile = {k: v for k, v in (self._profile() or {}).items() if v}
        try:
            saved = [(r["text"], r["answer"]) for r in answers.list_short() if r["answer"]][:200]
        except Exception:
            saved = []
        job = dict(db.get_job(job_id) or {}) if job_id else {}
        summary = ""
        try:
            r = db.get_resume()
            summary = ai.resume_summary(r) if r else ""
        except ai.AIStop:
            raise
        except Exception:
            summary = ""
        return profile, saved, summary, job

    def _read(self, page, plan, job_id, host, new_only=None):
        """Claude reads the step's page map and fills what the rules don't cover. Returns (Merge or None, the map
        or None). Any failure: no read, the rules' plan stands; out of usage: no more reads this session."""
        from . import ai, pagemap, readpage, rules, trace
        if not self._reads():
            return None, None
        for q in plan.questions:
            if not q.refs:
                try:
                    q.refs = readpage.refs_for(q)
                except Exception:
                    q.refs = []
        fields = [q.field for q in plan.questions] + list(plan.known_fields)
        try:
            pm, links = self._session().call(lambda ctx: (pagemap.page_map(page), pagemap.link_fields(page, fields)))
        except Exception:
            return None, None
        answered = all(q.not_question or (q.lookup is not None and q.lookup.answer) for q in plan.questions)
        if new_only is None and answered and host and rules.read_page_known(host, pm.sig):
            trace.log("onsite.read", job=job_id, skipped="known page")
            return None, pm
        notes = readpage.notes_for(plan, links)
        for cid in new_only or ():
            notes[cid] = (notes.get(cid, "") + " (new)").strip()
        outline = pm.outline(notes)
        try:
            profile, saved, summary, job = self._read_context(job_id)
            got = self._reader(outline, profile, saved, summary, job)
            merge = readpage.merge(plan, got, pm, links, profile, host, saved=[a for _, a in saved])
            self._draft_essays(plan, job)
        except ai.AIStop:
            self._no_ai = True
            return None, pm
        except Exception as e:
            trace.log("onsite.read", job=job_id, error=str(e)[:200])
            return None, pm
        if not (merge.guesses or merge.changes or merge.refused or merge.notes or pm.cut) and host:
            rules.mark_read(host, pm.sig)
        trace.log("onsite.read", job=job_id, controls=len(pm.controls), new=len(merge.new), guesses=merge.guesses,
                  notes=merge.notes, changes=len(merge.changes), refused=len(merge.refused), cut=pm.cut)
        return merge, pm

    def _draft_essays(self, plan, job) -> None:
        from . import answers
        r = None
        for q in plan.questions:
            if not q.draft or (q.lookup is not None and q.lookup.answer):
                continue
            r = r or db.get_resume()
            if not r:
                return
            try:
                out = self._drafter(q.text, job, r["text"], db.active_experiences())
            except Exception as e:
                from .ai import AIStop
                if isinstance(e, AIStop):
                    raise
                continue
            q.lookup = answers.Lookup(None, "writing", out.text, False)
            q.guess_note = "Claude's draft: read it before you submit."

    def _followups(self, page, plan, job_id, host, pm):
        """Questions that appeared after filling ("If yes, explain"): read and filled, up to MAX_ROUNDS rounds.
        Returns (what was typed, still growing)."""
        from . import pagemap, readpage, trace
        typed = {}
        if pm is None or not self._reads():
            return typed, False
        s, seen = self._session(), set(pm.controls)
        for rnd in range(1, readpage.MAX_ROUNDS + 2):
            try:
                now = s.call(lambda ctx: pagemap.page_map(page))
            except Exception:
                break
            new = set(now.controls) - seen
            if not new:
                break
            if rnd > readpage.MAX_ROUNDS:
                trace.log("onsite.followup", job=job_id, round=rnd, new=len(new), stopped=True)
                return typed, True
            before = {q.field.selector for q in plan.questions} | set(plan.known)
            merge, _ = self._read(page, plan, job_id, host, new_only=new)
            seen |= set(now.controls)
            trace.log("onsite.followup", job=job_id, round=rnd, new=len(new))
            if merge is None:
                break
            added = {q.field.selector for q in plan.questions} - before
            if not added:
                continue
            typed.update(s.call(lambda ctx: self._put(page, plan, None, added)))
        return typed, False

    def _add(self, page):
        try:
            url, html = self._session().call(lambda ctx: (page.url, page.content()))
            job = extract_job(url, html)
            if job is None:
                return self._status(page, "Couldn't read a job on this page.")
            r = add_job(job)
            if r.already_known:
                msg = f"Already had this job (from {r.known_source})."
            elif r.created:
                msg = f"Added: {job['title']} at {job['company'] or 'unknown company'}."
            else:
                msg = "Already saved."
            self._status(page, msg)
        except Exception as e:
            self._status(page, f"Couldn't add this job: {e}")

    def _save(self, page):
        try:
            url, html = self._session().call(lambda ctx: (page.url, page.content()))
            from .config import data_dir
            d = data_dir() / "page-samples"
            d.mkdir(parents=True, exist_ok=True)
            path = d / f"{site_for(url) or 'page'}-{datetime.now().strftime('%Y%m%d-%H%M%S')}.html"
            path.write_text(html, encoding="utf-8")
            self._status(page, f"Saved to {path}")
        except Exception as e:
            self._status(page, f"Couldn't save the page: {e}")

    def _learn(self, page, values):
        try:
            with self._lock:  # two quick Next clicks must not record the same answer twice
                n = learn_step(self._steps.get(id(page)), values)
            if n:
                self._status(page, f"Remembered {n} answer{'s' if n != 1 else ''}.")
        except Exception as e:
            self._status(page, f"Couldn't save your answers: {e}")
