"""The rolling run: keeps n applications opened, looked up and prefilled, while C reviews them one at a time.

One worker thread drives the browser (open, prefill). Question lookups run in a thread pool; every Claude call
also passes the app-wide gate in ai._call. Saving a review happens on the request thread.
"""
import dataclasses
import functools
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field as dfield

from . import (ai, answers, coverpdf, db, failures, fieldfix, filler, limits, mailcodes, metrics, privacy, readpage,
               rules, trace, untrusted)
from .pagemap import field_for
from .ai_models import MissedQuestion
from .sections import entries_for, skills_for, websites_for

classify_page = ai.classify_page  # module attribute so tests can stand in for Claude
follow_instruction = ai.follow_instruction
read_page = ai.read_page
SAVED_FOR_CLAUDE = 50  # most recent saved short answers Claude sees when it reads a page
# Saved answers Claude never sees: contact and address details (the app types those itself).
_PRIVATE_Q = re.compile(r"address|street|zip|postal|post code|apartment|\bapt\b|\bcity\b|"
                        r"phone|mobile|extension|e-?mail|\bname\b|birth|social security|\bssn\b", re.I)
draft_answer = ai.draft_answer
cover_letter = ai.cover_letter
resume_summary = ai.resume_summary
CAPTCHA_WAIT_S = 900  # how long a form waits for C to solve a CAPTCHA before it pauses with Continue
CAPTCHA_POLL_S = 2
YOU_WAIT_S = 1800  # how long a paused unexpected page is watched for C to handle it
SUBMIT_WAIT_S = 4 * 3600  # how long the last page is watched for C's Submit (or for the site to confirm the app's)
SUBMIT_POLL_S = 5
CAPTCHA_WAIT = "Solve the CAPTCHA in the browser window (press Show tab); the app carries on by itself once it's gone."
CAPTCHA_TIMEOUT = ("The CAPTCHA in the browser window wasn't solved within 15 minutes. Solve it there, then press "
                   "Continue.")
MAX_ASSISTS = 3  # assisted steps (remembered or Claude's) on unrecognized pages, per Next
_PAUSED: dict[int, dict] = {}  # job id -> summary of the unexpected page it paused on, to learn from C's Continue
_FAILED_AT: dict[int, tuple] = {}  # job id -> (host, layout fingerprint) of the page it last stopped on


def forget_failed_page(job_id: int) -> None:
    """Try again with Claude: forget Claude's own rule for the page this job last stopped on, so Claude looks at it
    fresh. What C told Claude or what the app learned from C is kept."""
    at = _FAILED_AT.pop(job_id, None)
    if not at:
        return
    rule = db.page_pattern(*at)
    if rule and rule.get("source", "claude") == "claude":
        db.forget_page_pattern(*at)
        trace.log("retry.forgot_rule", job=job_id, fp=at[1])


def learn_from(snap: dict, events: list[dict], profile: dict) -> dict | None:
    """Turn what C did on a paused page into a remembered step: the first button they pressed that was on that page
    (never a Submit-like one), after typing Profile details (matched by value; anything else, and passwords, are
    left out). A page with a password box becomes "sign in". None when there's nothing safe to repeat."""
    buttons = snap.get("buttons") or []
    types = {label: t for label, t in snap.get("inputs") or []}
    by_value = {}
    for key, _ in db.PROFILE_FIELDS:
        v = _norm(profile.get(key)).lower()
        if v and v not in by_value:
            by_value[v] = key
    typed, ticked, click = {}, {}, None
    for e in events:
        if e.get("type") == "input" and types.get(e.get("label")) == "checkbox":
            ticked[e["label"]] = bool(e.get("checked"))
        elif e.get("type") == "input" and e.get("input_type") != "password" and types.get(e.get("label")) not in (
                None, "password"):
            typed[e["label"]] = _norm(e.get("value")).lower()
        elif e.get("type") == "click" and e.get("text") in buttons and not filler.is_final_text(e["text"]):
            click = e["text"]
            break
    if click is None:
        return None
    if "password" in types.values():
        return {"kind": "sign_in", "action": "sign_in", "button": None, "fills": [], "note": "Sign-in page"}
    fills = [[label, filler.TICK] for label, on in ticked.items() if on]
    fills += [[label, by_value[v]] for label, v in typed.items() if v in by_value]
    return {"kind": "continue", "action": "click", "button": click, "fills": fills,
            "note": f"Learned from you: press “{click}”"}

def check_steps(steps, snap: dict, questions: dict, profile: dict, has_resume: bool) -> tuple[list[dict], str | None]:
    """Check Claude's steps for C's instruction against the page before anything runs. Returns (steps as stored
    rules, None), or ([], why) when any step can't be done safely: a button not on the page or Submit-like, a
    password box, a Profile detail that's empty, a choice the question doesn't offer, no resume to upload.
    A typed value that is one of C's Profile details is stored as that detail, so it stays current."""
    buttons = snap.get("buttons") or []
    types = {label: t for label, t in snap.get("inputs") or []}
    by_value = {}
    for key, v in (profile or {}).items():
        v = _norm(v).lower()
        if v and v not in by_value:
            by_value[v] = key
    out, later = [], False  # later: after a click, targets may be on the page it brings (checked when run)
    if not steps:
        return [], "Claude found nothing on this page to do for that."
    for st in steps:
        do, target = st.do, (st.target or "").strip()
        if later:
            types = {label: t for label, t in types.items() if t == "password"}
            buttons = None
        value, key = (st.value if st.value is None else _norm(st.value)), st.profile_key
        if do == "click":
            if filler.is_final_text(target):
                return [], f"Won't press “{target}”: only you submit applications."
            if buttons is not None and target not in buttons:
                return [], f"There's no “{target}” button on this page."
            later = True
        elif do == "type":
            if types.get(target) == "password" or later and "password" in target.lower():
                return [], "Won't type into a password box."
            if not later and (target not in types and target not in questions
                              or types.get(target) in ("checkbox", "file", "radio")):
                return [], f"There's no “{target}” box to type in on this page."
            if key:
                if not _norm((profile or {}).get(key)):
                    return [], f"Your Profile has no {key.replace('_', ' ')} to type into “{target}”."
                value = None
            elif not value:
                return [], f"Nothing to type into “{target}”."
            elif value.lower() in by_value:
                key, value = by_value[value.lower()], None
        elif do == "tick":
            if not later and types.get(target) != "checkbox":
                return [], f"There's no “{target}” checkbox on this page."
            value = key = None
        elif do == "choose":
            if not later and target not in questions:
                return [], f"There's no question “{target}” on this page."
            options = questions.get(target) or []
            match = next((o for o in options if o.strip().lower() == (value or "").lower()), None)
            if options and match is None or not value:
                return [], f"“{value}” isn't one of the choices for “{target}”."
            value, key = (match or value), None
        elif do == "upload_resume":
            if not has_resume:
                return [], "There's no resume to upload: add one on the Resumes page."
            if not later and "file" not in types.values():
                return [], "There's no file box on this page for the resume."
            value = key = None
        out.append({"do": do, "target": target, "value": value, "profile_key": key})
    return out, None


NO_FORM = ("Couldn't find the application form on the job page. Its tab is still open in the app's browser: "
           "get to the form there (or fill it in by hand), then press Continue.")
SITE_BLOCKED = ("This site refused the app's browser (it showed an \"Access Denied\" page), though it opens in your own "
                "browser. The app doesn't try to get around that: apply in your own browser, then mark the job applied. "
                "It's moved to the apply-yourself list so runs skip it.")
POSTING_CLOSED = "This posting is no longer accepting applications, so the app marked it closed."
SIGN_IN = ("This site needs an account before the application. Enter the sign-in you use there in the box below "
           "and press Save and continue (or add your email on the Profile page and press Continue: the app signs in, "
           "or creates the account and shows you its password).")
SIGN_IN_FAILED = ("Couldn't get past this site's sign-in. If it asked you to verify your email, do that, then press "
                  "Continue: the app signs in with the account it made (passwords are on the Profile page). "
                  "If you already have an account here, enter its sign-in in the box below and press Save and "
                  "continue. Otherwise finish signing in in the app's browser tab and press Continue.")
NO_PASSWORD = ("This site wants you to sign in, and the app has no password that works for it (you may already have "
               "an account here). Enter the site's sign-in in the box below and press Save and continue: the app "
               "saves it, signs in and carries on, and uses it next time. Or sign in in the app's browser tab "
               "(press Show tab), then press Continue.")
SIGN_IN_MSGS = (SIGN_IN, SIGN_IN_FAILED, NO_PASSWORD)  # stops that ask C for the site's sign-in
NEXT_STUCK = ("The site didn't move to the next page, so it probably flagged something on this page. Fix it in the "
              "app's browser tab, click the site's Next / Save and Continue button yourself, then press Continue.")
SIGNED_OUT = ("The site signed you out while this page waited, and the app couldn't sign back in. Sign in in the "
              "app's browser tab (press Show tab), then press Continue.")
SIGNED_BACK_IN = "The site signed you out while this page waited; the app signed back in and filled the page again."
SIGNED_BACK_IN_ELSEWHERE = ("The site signed you out while the last page waited; the app signed back in and the site "
                            "came back on this step. Answer it here (anything the site didn't keep from before is "
                            "asked again).")
UNEXPECTED_PAGE = ("Needs you: the app reached a page it doesn't recognize (for example a sign-in or an email step), "
                   "so it stopped instead of marking this done. Do that step in the app's browser tab: the app "
                   "notices, learns it for next time and carries on by itself (or press Continue).")
SUBMITTED = "Submitted: every page went on by itself and nothing was new this time, so the app pressed Submit."
SUBMIT_UNCONFIRMED = ("The app pressed Submit, but the site didn't show that it went through. Check the tab before "
                      "trying again; the app never presses Submit twice. It keeps watching the tab and marks the job "
                      "Applied once the site confirms.")
VERIFY_ACCOUNT = ("The site asked to verify your email (a code or a link it emailed you) before the application. "
                  "Do that in the app's browser tab, then press Continue. Set up Email codes on the Profile page and "
                  "the app does this by itself.")
SUBMITTED_VERIFIED = ("Submitted: every page went on by itself and nothing was new this time, so the app pressed "
                      "Submit, then verified your email with what the site sent you.")
VERIFY_AFTER_SUBMIT = ("The app pressed Submit, and the site now asks you to verify your email (a code or a link it "
                       "emailed you) before the application counts. Do that in the app's browser tab. Set up Email "
                       "codes on the Profile page and the app does this by itself.")
NO_EMAIL_CODE_AFTER_SUBMIT = ("The app pressed Submit and the site asked for a code it emailed you, but the app "
                              "couldn't find it in your email within 2 minutes. Type it in the app's browser tab to "
                              "finish the application.")
NO_EMAIL_LINK_AFTER_SUBMIT = ("The app pressed Submit and the site asked you to confirm with a link it emailed you, "
                              "but the app couldn't find that email within 2 minutes. Open the link yourself to finish "
                              "the application.")
VERIFY_EMAIL_TROUBLE = ("The app pressed Submit and the site asked you to verify your email, but the app couldn't "
                        "read your email ({}). Do that step in the app's browser tab to finish the application.")
VERIFY_UNCONFIRMED = ("The app pressed Submit and used the code or link the site emailed you, but the site didn't "
                      "show that it went through. Check the tab; the app doesn't try again.")
NOT_SUBMITTED = "Not submitted by the app because this was new this time: "
CAP_REACHED = ("Not submitted by the app: today's limit of applications (Profile > Responsible use) is reached. "
               "Submit it yourself if you still want to.")
FINAL_PAGE = ("That was the last page before Submit. Check every page in the tab and press the site's Submit "
              "button yourself. The app watches the tab and marks the job Applied once the site shows it went "
              "through.")
SUBMITTED_BY_YOU = "Submitted: the site showed that the application went through, so the app marked it Applied."
MISSED_NOTE = "Before you press Submit, answer these in the tab (the app couldn't find them): "
NO_EMAIL_CODE = ("Couldn't find the code in your email within 2 minutes. Type it in the browser tab and press "
                 "Continue.")
NO_EMAIL_LINK = ("Couldn't find the verification email within 2 minutes. Open its link yourself (in the app's "
                 "browser), then press Continue.")
EMAIL_TROUBLE = "Couldn't read your email for this step ({}). Do it in the browser tab and press Continue."
IN_PROGRESS = ("opening", "looking up", "prefilling", "ready", "filling", "next page", "captcha",
               "following your instruction", "checking email")
PREPARING = ("opening", "looking up", "prefilling", "next page", "checking email")
FINISHED = ("done", "manual", "error", "dropped")
FAILED = ("manual", "error")


class RunBusy(Exception):
    pass


class NotReady(Exception):
    pass


def _norm(v) -> str:
    return (v or "").replace("\r\n", "\n").strip()


_EXTRAS: dict[int, set] = {}  # job id -> ticked extras, for as long as the app runs


@dataclass
class Slot:
    job_id: int
    title: str
    company: str
    state: str = "opening"
    plan: object = None
    prefilled: dict = dfield(default_factory=dict)
    error: str | None = None
    page: int = 1             # which page of a multi-page application is being filled
    note: str | None = None   # shown when done, e.g. "last page before Submit"
    problems: list = dfield(default_factory=list)  # fields the app couldn't fill on this page
    auto_pages: list = dfield(default_factory=list)  # pages saved and continued without a Review stop
    typed: dict = dfield(default_factory=dict)  # selector -> what the app typed on this page (prefill + review)
    error_retry: bool = False  # this page's site errors were already tried once
    novel: list = dfield(default_factory=list)  # what Claude worked out new for this job this run (no auto-Submit)
    capped: bool = False  # trusted, but today's application limit held Submit back
    sections: object = None   # SectionReport for this page's Education / Work Experience, or None
    extras: set = dfield(default_factory=set)  # library project/leadership ids C ticked to add as jobs
    missed: list = dfield(default_factory=list)      # questions Claude saw on this page that the scan didn't find
    fields: list = dfield(default_factory=list)      # what the last scan of this page found
    recheck_note: str | None = None                  # what "Check this page again" did, for Review
    missed_all: list = dfield(default_factory=list)  # the same, for every page of this application
    told: str | None = None                          # what Claude / a saved rule did on this page, for Review
    submitted: bool = False                          # Submit was pressed (by the app or C) and the site confirmed it
    submit_seen: tuple | None = None                 # what the last page said before Submit (see submit_baseline)
    pending_tell: str = ""                           # Try again with Claude: C's note, used where the job stops
    fp: tuple | None = None                          # (host, layout fingerprint) of this page when it came up
    fp_page: int = 0                                 # which page fp belongs to
    replayed: set = dfield(default_factory=set)      # (page, fingerprint) of rules already run, never twice
    host: str = ""                                   # this page's site, for rule exceptions and read pages
    read: object = None                              # readpage.Merge of Claude's last read of this page
    read_pm: object = None                           # the page map that read was made from
    base_pm: object = None                           # the page map before anything was typed (two-stage fill)
    stage1: dict = dfield(default_factory=dict)      # what the first, rules-only prefill typed
    saved_map: set | None = None                     # map control ids just before Save typed C's answers
    waiting: int = 0                                 # two-stage fill: steps still running (lookups, prefill)
    read_force: bool = False                         # two-stage fill: Claude reads the page even if known
    read_cut: bool = False                           # Claude couldn't read the whole page (or follow-ups kept coming)
    seen_at: dict = dfield(default_factory=dict)     # page fingerprint -> when this job first reached it (email codes)
    mail_note: str | None = None                     # why reading the emailed code / link didn't work, for the pause
    mail_trouble: str | None = None                  # Gmail's refusal when reading it failed (password masked)
    cover_drafting: bool = False                     # Claude is drafting this job's cover letter for Review

    def __post_init__(self):
        self.extras = _EXTRAS.setdefault(self.job_id, self.extras)  # kept across Continue / Try again

    def __setattr__(self, name, value):
        old = self.__dict__.get(name) if name == "state" else None
        object.__setattr__(self, name, value)
        if name == "state" and value != old:
            metrics.on_state(self, old, value)  # time per application and how it ended (Stats page)


class _Moved(Exception):
    """Saved steps took the tab off the page being prepared: (outcome, fields) of where it is now."""
    def __init__(self, outcome, fields):
        super().__init__(outcome)
        self.outcome, self.fields = outcome, fields


def _takes(fn, param: str) -> bool:
    import inspect
    try:
        return param in inspect.signature(fn).parameters
    except (TypeError, ValueError):
        return False


def _call(fn, *args, sections=None):
    """Call a session's prefill_job/fill_job, passing sections when it takes them. -> (problems, report|None)."""
    if sections is not None and _takes(fn, "sections"):
        out = fn(*args, sections=sections)
    else:
        out = fn(*args)
    if isinstance(out, tuple) and len(out) == 2:
        problems, report = out
        return list(problems or []), report
    return list(out or []), None


def _page_keys(fields) -> list:
    """(label, type, n-th of that label and type) of each field: how a page's questions are told apart."""
    seen, out = {}, []
    for f in fields:
        k = (f.label, f.field_type)
        seen[k] = seen.get(k, 0) + 1
        out.append((f.label, f.field_type, seen[k]))
    return out


def _same_page(before, now) -> bool:
    """Do two scans show the same page of questions (after the site signed in again)?"""
    a, b = set(_page_keys(before)), set(_page_keys(now))
    return bool(a) and len(a & b) >= 0.8 * max(len(a), len(b))


def _adopt_selectors(slot, fields) -> None:
    """The page came back after signing in: point the plan at its boxes (their selectors can change)."""
    new = dict(zip(_page_keys(fields), [f.selector for f in fields]))
    moved = {}
    for f, key in zip(slot.fields, _page_keys(slot.fields)):
        if new.get(key) and new[key] != f.selector:
            moved[f.selector] = new[key]
    if not moved:
        return
    plan = slot.plan
    for f in ([q.field for q in plan.questions] + list(plan.known_fields) + list(plan.already) + list(slot.fields)):
        f.selector = moved.get(f.selector, f.selector)
    plan.known = {moved.get(k, k): v for k, v in plan.known.items()}
    plan.resume_selector = moved.get(plan.resume_selector, plan.resume_selector)
    plan.cover_selector = moved.get(plan.cover_selector, plan.cover_selector)
    slot.prefilled = {moved.get(k, k): v for k, v in slot.prefilled.items()}
    slot.typed = {moved.get(k, k): v for k, v in slot.typed.items()}


def _clamp(size) -> int:
    return max(1, min(int(size), 10))


def _covered(questions) -> bool:
    """The rules answer every question Claude would be needed for: each required or writing question has an answer.
    An optional question C leaves empty doesn't bring Claude back to a page it has read."""
    for q in questions:
        if q.not_question or (q.lookup is not None and q.lookup.answer):
            continue
        writing = (q.lookup is not None and q.lookup.kind == "writing") or q.answer_type == "writing"
        if q.field.required or writing:
            return False
    return True


def no_ai_lookup(label, ftype):
    return answers.lookup(label, ftype, matcher=lambda t, c: None, classifier=answers.rule_kind, learn=False)


def _tag_job(method):
    """Claude calls the method makes are counted for its job (Stats page)."""
    @functools.wraps(method)
    def run(self, job_id, *args, **kw):
        with metrics.for_job(job_id):
            return method(self, job_id, *args, **kw)
    return run


class Run:
    def __init__(self, size, next_job, lookup, profile, resume_path, session=None, queue=None,
                 interpret=None, picker=None):
        self.size = _clamp(size)
        self._interpret = interpret  # ai.interpret_field: plain question for an odd field (None: no Claude)
        if picker is not None:  # asked once per answer and choice list, then a saved rule
            picker = rules.remembering(picker, on_ask=lambda: self._novel("matched an answer to a form's choices"))
        self._picker = picker        # ai.pick_choice: the form choice meaning the same as an answer
        if picker is not None:
            filler.set_choice_picker(picker)  # the same fallback while filling dropdowns and search boxes
        fieldfix.set_fixer(self._fix_field if interpret is not None else None)
        self._ctx = threading.local()        # the slot a lookup thread is working for (see _novel)
        self._browser_slot = None            # the slot whose prefill / fill is in the browser now
        self._browser_lock = threading.RLock()  # a field that didn't take its value
        self._next_job = next_job
        self._lookup = lookup
        self._profile = profile
        self._resume_path = resume_path
        self._session = session or (lambda: filler.session())
        self._slots: list[Slot] = []
        self._extra: list = list(queue or [])  # jobs C picked; taken before next_job
        self._to_prefill: list[int] = []
        self._to_next: list[int] = []
        self._captchas: dict[int, list] = {}  # job id -> [give up at, next check, "open" | "next"]
        self._cond = threading.Condition()
        self._pool = ThreadPoolExecutor(max_workers=ai.parallel_limit())
        self._no_ai = False
        self.notice: str | None = None
        self.stopped = False
        self.exhausted = False
        self._closed = False
        self._thread = threading.Thread(target=self._work, daemon=True)

    # ---- public ----
    def start(self):
        self._thread.start()
        return self

    def stop(self):
        with self._cond:
            self.stopped = True
            self._cond.notify_all()

    def _spawn(self, slot, fn, *args):
        """Run fn in the lookup pool; Claude calls it makes are counted for slot's job (Stats page)."""
        return self._pool.submit(metrics.with_job(slot.job_id, fn), *args)

    def close(self):
        with self._cond:
            self._closed = True
            self._cond.notify_all()
        self._pool.shutdown(wait=False, cancel_futures=True)

    def add_job(self, job) -> None:
        with self._cond:
            if job["id"] in self.job_ids():
                return
            self._slots = [s for s in self._slots if not (s.job_id == job["id"] and s.state in FAILED)]
            self._extra.append(job)
            self.exhausted = False
            self._cond.notify_all()

    def resize(self, size) -> None:
        with self._cond:
            self.size = _clamp(size)
            self._cond.notify_all()

    def job_ids(self) -> set[int]:
        """Jobs the run owns. Manual and failed jobs are released: they live in For later."""
        return {s.job_id for s in self._slots if s.state not in FAILED} | {j["id"] for j in self._extra}

    def slot(self, job_id) -> Slot | None:
        with self._cond:
            found = next((s for s in self._slots if s.job_id == job_id), None)
            if found is None:
                job = next((j for j in self._extra if j["id"] == job_id), None)
                if job is not None:
                    found = Slot(job["id"], job["title"], job["company"], state="queued")
            return found

    def recheck(self, job_id) -> None:
        """Review's "Check this page again". First the normal retry: scan the tab again and plan it like a fresh page
        (saved readings and answers; Claude only for wordings never seen). Only when that finds the page unchanged
        does Claude re-read every field, replacing the saved readings so the fix is used on its own next time."""
        with self._cond:
            slot = next((s for s in self._slots if s.job_id == job_id), None)
            if slot is None or slot.state != "ready":
                raise NotReady("This form isn't waiting for review.")
            slot.state = "looking up"
        try:
            fields = self._session().rescan(job_id)
        except Exception as e:
            with self._cond:
                slot.state = "ready"
            raise NotReady(f"Couldn't read the tab again: {e}")
        sig = lambda fs: sorted((f.selector, f.field_type, f.label, tuple(f.options or ())) for f in fs)
        before = {f.selector for f in slot.fields}
        if sig(fields) != sig(slot.fields):
            new = len([f for f in fields if f.selector not in before])
            slot.recheck_note = (f"Found {new} new question{'s' if new != 1 else ''} on a normal retry." if new
                                 else "The page changed since the last scan; it was read again the normal way.")
            return self._plan(slot, fields)
        if self._no_ai or self._interpret is None:
            slot.recheck_note = "Nothing new on a normal retry, and Claude isn't available to re-read the page."
            with self._cond:
                slot.state = "ready"
                self._cond.notify_all()
            return
        slot.recheck_note = "Nothing new on a normal retry, so Claude re-read the page."
        self._plan(slot, fields, force=True)

    @_tag_job
    def tell(self, job_id: int, text: str) -> str:
        """C told Claude what to do on a form waiting for review, or on a page the app paused on. Claude turns it
        into steps, the app checks and runs them in the tab, saves them as a rule for this site and page layout
        (replayed without Claude next time), then carries on from what the tab shows. Returns what was done;
        raises NotReady with the reason when nothing was done."""
        text = (text or "").strip()
        with self._cond:
            slot = next((s for s in self._slots if s.job_id == job_id), None)
            if slot is None or slot.state not in ("ready", "error"):
                raise NotReady("This form isn't waiting for you.")
            if not text:
                raise NotReady("Type what Claude should do on this page.")
            session = self._session()
            if not hasattr(session, "do_steps"):
                raise NotReady("The browser can't do that here.")
            if self._no_ai:
                raise NotReady("Claude isn't available right now, so it can't follow instructions.")
            prev, slot.state = slot.state, "following your instruction"
            self._captchas.pop(job_id, None)  # C is handling the paused page through Claude, not by hand
            self._cond.notify_all()

        def back(msg):
            with self._cond:
                slot.state = prev
                self._cond.notify_all()
            return NotReady(msg)
        try:
            snap = session.snapshot_page(job_id)
        except Exception as e:
            raise back(f"Couldn't read the tab: {e}")
        host = snap.get("host", "")
        fp = filler.page_fingerprint(snap)
        if prev == "ready" and slot.fp and slot.fp_page == slot.page and slot.fp[0] == host:
            fp = slot.fp[1]  # the page as it first came up, before the app filled it: what replay will see
        questions = {}
        if prev == "ready" and slot.plan is not None:
            for f in [q.field for q in slot.plan.questions] + list(slot.plan.known_fields) + list(slot.plan.already):
                questions.setdefault(f.label, list(f.options or []))
        profile = {k: _norm(v) for k, v in (self._profile() or {}).items() if _norm(v)}
        try:
            got = follow_instruction(snap, text, questions, [k for k, _ in db.PROFILE_FIELDS if k in profile])
        except ai.AIStop as e:
            self._stop_ai(e)
            raise back(str(e))
        except Exception as e:
            raise back(f"Claude couldn't work that out: {e}")
        steps, why = check_steps(got.steps, snap, questions, profile, bool(self._resume_path()))
        if why:
            raise back(f"Nothing done. {why}" + (f" (Claude: {got.note})" if got.note else ""))
        try:
            outcome, fields = session.do_steps(job_id, self._steps_to_run(steps, profile), self._resume_path())
        except Exception as e:
            raise back(f"Couldn't do that in the tab: {e}")
        db.save_page_pattern(host, fp, "told", "steps", None, text[:300], steps=steps, source="told")
        _PAUSED.pop(job_id, None)  # learned from what C told Claude, not from recorded clicks
        msg = (f"Claude did: {got.note}. Saved for {host or 'this site'}: the app does this by itself the next "
               f"time it sees this page.")
        with self._cond:
            slot.told, slot.error = msg, None
            slot.replayed.update({(slot.page, fp), ("assist", fp)})  # if the page comes back, don't loop on it
            slot.state = "next page"
            self._cond.notify_all()
        if prev == "error":
            db.update_job(job_id, prep_error=None)
        self._after(slot, *self._resolve(job_id, outcome, fields), resume="next", new_page=prev != "ready")
        return msg

    @staticmethod
    def _steps_to_run(steps, profile) -> list[tuple]:
        """Saved steps as (do, target, value) with Profile details looked up now. ValueError for an empty one."""
        out = []
        for st in steps:
            value = st.get("value")
            if st.get("profile_key"):
                value = _norm((profile or {}).get(st["profile_key"]))
                if not value:
                    raise ValueError(f"Your Profile has no {st['profile_key'].replace('_', ' ')}.")
            out.append((st["do"], st.get("target") or "", value))
        return out

    def _replay(self, slot: Slot, fields):
        """A page that just came up: if C told Claude what to do on this site and layout before, do it again (no
        Claude), once per page. A rule that no longer works is forgotten. Returns the fields to prepare."""
        session = self._session()
        if not (hasattr(session, "do_steps") and hasattr(session, "snapshot_page")):
            return fields
        try:
            snap = session.snapshot_page(slot.job_id)
        except Exception:
            return fields
        host, fp = snap.get("host", ""), filler.page_fingerprint(snap)
        if slot.fp_page != slot.page:
            slot.fp, slot.fp_page = (host, fp), slot.page
        rule = db.page_pattern(host, fp)
        trace.log("replay.page", job=slot.job_id, page_no=slot.page, fp=fp, page=trace.page(snap),
                  rule=rule["action"] if rule else None, done_before=(slot.page, fp) in slot.replayed)
        if not rule or rule["action"] != "steps" or (slot.page, fp) in slot.replayed:
            return fields
        slot.replayed.add((slot.page, fp))
        profile = {k: _norm(v) for k, v in (self._profile() or {}).items() if _norm(v)}
        try:
            outcome, new = session.do_steps(slot.job_id, self._steps_to_run(rule["steps"], profile),
                                            self._resume_path())
        except Exception as e:
            trace.log("replay.failed_forgotten", job=slot.job_id, fp=fp, error=str(e))
            db.forget_page_pattern(host, fp)
            return fields
        moved = outcome != "unknown" or self._moved(slot.job_id, fp)
        trace.log("replay.steps", job=slot.job_id, fp=fp, outcome=outcome, fields=trace.fields(new), moved=moved)
        if not moved:
            return fields  # the steps changed nothing: prepare the page as it is (they won't run here again)
        db.use_page_pattern(host, fp)
        slot.told = f"Did what you told Claude on this page before: “{rule['note']}”."
        if outcome == "next" and new:
            return new
        raise _Moved(outcome, new)  # e.g. a sign-in page: not this page's questions any more

    def check_again(self, job_id) -> dict | None:
        """C says a job marked done isn't really at Submit (e.g. it stopped on the posting page): count that run as
        failed on the Stats page and let go of the job. Returns the job to start again from its tab, like Continue
        (the caller adds it to this run, or starts one)."""
        with self._cond:
            s = next((s for s in self._slots if s.job_id == job_id), None)
            if s is None or s.state != "done" or s.submitted:
                raise NotReady("Only an application marked done (and not submitted) can be checked again.")
            self._captchas.pop(job_id, None)
            s.state, s.error = "error", None  # released like a failed job, so add_job takes it again
        metrics.mark_failed(job_id)
        job = db.get_job(job_id)
        trace.log("check_again", job=job_id)
        return None if job is None else {**dict(job), "_continue": True}

    def drop(self, job_id) -> None:
        """Let go of a ready form without recording anything; its tab stays open."""
        with self._cond:
            s = next((s for s in self._slots if s.job_id == job_id), None)
            if s is None or s.state not in ("ready", "captcha"):
                raise NotReady("This form isn't waiting for review.")
            s.state = "dropped"
            self._cond.notify_all()

    @property
    def active(self) -> bool:
        with self._cond:
            if any(s.state not in FINISHED for s in self._slots):
                return True
            return not (self.stopped or self.exhausted) or bool(self._extra and not self.stopped)

    def snapshot(self) -> dict:
        with self._cond:
            slots = [{"job_id": s.job_id, "title": s.title, "company": s.company, "state": s.state,
                      "error": s.error, "page": s.page, "auto_pages": list(s.auto_pages), "submitted": s.submitted}
                     for s in self._slots]
            slots += [{"job_id": j["id"], "title": j["title"], "company": j["company"], "state": "queued",
                       "error": None, "page": 1} for j in self._extra]
        return {"slots": slots, "active": self.active, "notice": self.notice, "stopped": self.stopped,
                "size": self.size}

    def next_ready(self, after: int | None = None) -> int | None:
        with self._cond:
            ready = [s.job_id for s in self._slots if s.state == "ready" and s.job_id != after]
        return ready[0] if ready else None

    # ---- worker ----
    def _in_progress(self) -> int:
        return sum(1 for s in self._slots if s.state in IN_PROGRESS)

    def _take_next(self):
        if self._extra:
            return self._extra.pop(0)
        return self._next_job(self.job_ids() | {s.job_id for s in self._slots if s.state in FAILED})

    def _work(self):
        while True:
            with self._cond:
                while True:
                    if self._closed:
                        return
                    if self._to_prefill:
                        action, arg = "prefill", self._to_prefill.pop(0)
                        break
                    if self._to_next:
                        action, arg = "next", self._to_next.pop(0)
                        break
                    due = next((j for j, c in self._captchas.items() if c[1] <= time.monotonic()), None)
                    if due is not None:
                        action, arg = "captcha", due
                        break
                    if not self.stopped and not self.exhausted and self._in_progress() < self.size:
                        try:
                            job = self._take_next()
                        except Exception as e:  # e.g. database busy: end the queue, keep ready forms
                            self.notice = self.notice or f"Couldn't pick the next job ({e}). Start the run again."
                            self.exhausted = True
                            continue
                        if job is not None:
                            slot = Slot(job["id"], job["title"], job["company"])
                            self._slots = [s for s in self._slots if s.job_id != job["id"]] + [slot]
                            action, arg = "open", (slot, job)
                            break
                        self.exhausted = True
                        continue
                    self._cond.wait(0.5)
            try:
                with metrics.for_job(arg[0].job_id if action == "open" else arg):
                    self._dispatch(action, arg)
            except Exception as e:  # never let one job kill the worker
                trace.log("worker.error", action=action, error=str(e))
                self._fail(arg[0] if action == "open" else self.slot(arg), str(e))

    def _dispatch(self, action, arg):
        if action == "open":
            self._open(*arg)
        elif action == "next":
            self._next(arg)
        elif action == "captcha":
            self._check_captcha(arg)
        else:
            self._prefill(arg)

    def _fail(self, slot, msg):
        if slot is None:
            return
        trace.log("fail", job=slot.job_id, msg=(msg or "")[:200])
        self._remember_failed_page(slot.job_id)
        self._capture_failure(slot.job_id, msg)
        with self._cond:
            slot.state, slot.error = "error", msg
            text, slot.pending_tell = slot.pending_tell, ""
            self._cond.notify_all()
        db.update_job(slot.job_id, prep_error=msg,
                      signin_host=self._sign_in_host(slot.job_id) if msg in SIGN_IN_MSGS else None)
        if text:  # Try again with Claude came with a note: Claude does it here, as if C typed it on Review
            trace.log("retry.tell", job=slot.job_id)
            try:
                self.tell(slot.job_id, text)
            except NotReady as e:
                msg = f"{msg} Your note for Claude wasn't done: {e}"
                with self._cond:
                    slot.error = msg
                    self._cond.notify_all()
                db.update_job(slot.job_id, prep_error=msg)

    def _capture_failure(self, job_id, msg) -> None:
        """Keep the failure for Diagnose and fix (failures.capture never raises)."""
        host, fp = _FAILED_AT.get(job_id, ("", ""))
        html = None
        session = self._session()
        if hasattr(session, "page_html"):
            try:
                html = session.page_html(job_id)
            except Exception:  # e.g. the tab closed
                html = None
        failures.capture(job_id, msg or "", host=host, fingerprint=fp, html=html, auto=True)

    def _remember_failed_page(self, job_id) -> None:
        session = self._session()
        if not hasattr(session, "snapshot_page"):
            return
        try:
            snap = session.snapshot_page(job_id)
        except Exception:  # e.g. the tab closed
            return
        _FAILED_AT[job_id] = (snap.get("host", ""), filler.page_fingerprint(snap))

    def _open(self, slot: Slot, job):
        if dict(job).get("_continue"):
            with self._cond:
                self._captchas.pop(job["id"], None)
            self._learn(job["id"])
        slot.pending_tell = dict(job).get("_tell") or ""
        claude = bool(dict(job).get("_claude"))
        trace.log("open", job=slot.job_id, cont=bool(dict(job).get("_continue")), claude=claude)
        opened_at = time.time()  # a code or link the site emails while the app opens it (making an account) is newer
        try:
            opener = self._session().open_job
            if self._resume_path() and _takes(opener, "prefer_autofill"):  # Workday: let the resume fill the form
                fields = opener(job, prefer_autofill=True)
            else:
                fields = opener(job)
        except Exception as e:
            return self._fail(slot, f"Couldn't open the application: {e}")
        trace.log("open.result", job=slot.job_id, cont=bool(dict(job).get("_continue")),
                  fields=None if fields is None else trace.fields(fields),
                  gate=bool(fields) and filler.is_gate(fields), sign_in=bool(fields) and filler.needs_sign_in(fields))
        if fields is None:
            with self._cond:
                slot.state = "manual"
                self._cond.notify_all()
            db.update_job(slot.job_id, apply_mode="manual")
            return
        if not filler.looks_like_application(fields) and not filler.needs_sign_in(fields):
            got = self._email_step(slot, job, opened_at)
            if isinstance(got, str):
                return self._pause(slot, got, "open")
            if got is not None:
                fields = got
        if not fields:
            if self._site_blocked(slot.job_id):
                db.update_job(slot.job_id, apply_mode="manual")
                return self._fail(slot, SITE_BLOCKED)
            if self._posting_closed(slot.job_id):
                db.close_job(slot.job_id)
                return self._fail(slot, POSTING_CLOSED)
            if claude:  # Try again with Claude: Claude looks at the page (e.g. clicks Apply) before C does
                outcome, fields, note = self._resolve(slot.job_id, "unknown", [])
                if outcome != "unknown":
                    return self._after(slot, outcome, fields, note, resume="open", new_page=False)
                return self._pause(slot, NO_FORM + (f" Claude thinks this is: {note}" if note else ""), "open")
            return self._pause(slot, NO_FORM, "open")
        if filler.needs_sign_in(fields):
            got = self._verify_email(slot) if filler.account_email() else None
            if got is not None:
                return self._after(slot, *got, None, resume="open", new_page=False)
            return self._pause(slot, self._sign_in_msg(slot.job_id), "open")
        if filler.is_gate(fields):  # e.g. a sign-in choice page with a privacy box: not questions
            return self._after(slot, *self._resolve(slot.job_id, "unknown", []), resume="open", new_page=False)
        self._plan(slot, fields)

    def _email_step(self, slot, job, since):
        """Before the form (often right after the app made an account) the site asks to verify your email: read the
        code or link from Gmail and use it. Returns the fields that then show, None when the page asks nothing of
        the kind, or the message for C when the app can't do it."""
        session = self._session()
        check, finish = getattr(session, "email_step", None), getattr(session, "finish_email_step", None)
        if check is None or finish is None:
            return None
        try:
            step = check(slot.job_id)
        except Exception:
            return None
        host = self._page_host(slot.job_id)
        # "check your email" alone is only trusted on a site where the app made an account; a code box is specific
        if step not in ("code", "link") or (step == "link" and not (host and filler.has_account(host))):
            return None
        trace.log("open.email_step", job=slot.job_id, want=step, email_setup=mailcodes.configured())
        if not mailcodes.configured():
            return VERIFY_ACCOUNT
        got = self._from_email(slot, host, since, step)
        note, slot.mail_note = slot.mail_note, None
        if not got:
            return note or VERIFY_ACCOUNT
        try:
            fields = finish(job, code=got) if step == "code" else finish(job, link=got)
        except Exception as e:
            trace.log("open.email_step_failed", job=slot.job_id, error=type(e).__name__)
            return VERIFY_ACCOUNT
        trace.log("open.email_step_done", job=slot.job_id, want=step, fields=trace.fields(fields or []))
        return fields if fields else VERIFY_ACCOUNT

    def _site_blocked(self, job_id) -> bool:
        """Did the site show the app's browser an "Access Denied" page instead of the job?"""
        check = getattr(self._session(), "site_blocked", None)
        try:
            blocked = bool(check and check(job_id))
        except Exception:
            blocked = False
        if blocked:
            trace.log("site_blocked", job=job_id)
        return blocked

    def _posting_closed(self, job_id) -> bool:
        """Does the job's tab say the posting no longer takes applications?"""
        check = getattr(self._session(), "posting_closed", None)
        try:
            closed = bool(check and check(job_id))
        except Exception:  # e.g. the tab closed: treat it like any page without a form
            closed = False
        trace.log("posting_closed", job=job_id, closed=closed)
        return closed

    def _next(self, job_id):
        """After a page was filled: move to the application's next page and prepare it, or finish."""
        slot = self.slot(job_id)
        step = getattr(self._session(), "next_page", None)
        try:
            outcome, fields = step(job_id) if step else ("none", [])
        except Exception as e:
            trace.log("next.failed", job=job_id, error=str(e))
            return self._fail(slot, f"Couldn't move to the next page: {e}")
        trace.log("next", job=job_id, outcome=outcome, fields=trace.fields(fields))
        self._after(slot, *self._resolve(job_id, outcome, fields), resume="next")

    def _site_errors(self, slot):
        """Next was refused: fix what the site flagged next to the fields the app typed into (saved field fixes,
        else Claude's pick), press Next once more, and save the fixes once it moves. Returns (outcome, fields) when
        it moved, else the message for C naming what the site said."""
        session = self._session()
        plan = slot.plan
        if plan is None or not hasattr(session, "fix_site_errors") or slot.error_retry:
            return NEXT_STUCK
        slot.error_retry = True
        typed = dict(slot.typed or slot.prefilled or {})
        fields = list(plan.known_fields) + [q.field for q in plan.questions if not q.not_question]
        items = [(f, str(typed.get(f.selector, "") or "")) for f in fields if f.field_type != "file"]
        fixer = None if (self._no_ai or self._interpret is None) else self._fix_field
        try:
            pending, flagged, alerts = session.fix_site_errors(slot.job_id, items, fixer)
        except Exception:
            return NEXT_STUCK
        if pending:
            try:
                outcome, new = self._session().next_page(slot.job_id)
            except Exception:
                outcome, new = "stuck", []
            if outcome != "stuck":
                for host, f, fix in pending:
                    fieldfix.save_fix(host, f.label, f.field_type, fix)
                self._novel("fixed what the site flagged", slot)
                return outcome, new
            flagged += [(f.label, "the site still refused it after a fix") for _, f, _ in pending]
        said = "; ".join(f"{label}: {err}" for label, err in flagged) or "; ".join(alerts)
        trace.log("next.refused", job=slot.job_id, flagged=said[:1000])  # what the site said, for the log
        return NEXT_STUCK + (f" The site flagged: {said}." if said else "")

    def _resolve(self, job_id, outcome, fields):
        """While the page is one the app doesn't recognize: take up to MAX_ASSISTS remembered / Claude steps.
        Returns (outcome, fields, note)."""
        note = None
        for _ in range(MAX_ASSISTS if hasattr(self._session(), "act_on_page") else 0):
            if outcome == "next" and filler.needs_sign_in(fields):
                got = self._sign_in_again(job_id)  # signed out after a while (or a sign-in step): saved password
                if got is not None:
                    outcome, fields = got
                    continue
                outcome, fields = "unknown", []  # a step opened a sign-in form (e.g. "Sign in with email"): sign in
            if outcome != "unknown":
                break
            try:
                outcome, fields, note, acted = self._assist(job_id)
            except Exception:  # e.g. the tab closed: pause like any unknown page
                break
            if not acted:
                break  # handed to C (Claude's note says why), or no answer to act on
        return outcome, fields, note

    def _sign_in_msg(self, job_id) -> str:
        """Why a sign-in page stopped the job: no email to sign in with, no password the app could use (an account
        it didn't make), or a sign-in with the account it made that didn't get through (often an unverified email)."""
        if not filler.account_email():
            return SIGN_IN
        host = self._page_host(job_id)
        if not filler.known_passwords(host) and not filler.has_account(host):
            return NO_PASSWORD
        return SIGN_IN_FAILED

    def _sign_in_again(self, job_id):
        """The tab shows a sign-in form: sign in with the account the app saved for the site (never a new one).
        (outcome, fields) when that got past it, else None."""
        host = self._page_host(job_id)
        if not (filler.account_email() and filler.known_passwords(host)):
            return None
        try:
            outcome, fields = self._session().act_on_page(job_id, "sign_in")
        except Exception:
            return None
        trace.log("signin.again", job=job_id, outcome=outcome, fields=trace.fields(fields))
        if outcome == "stuck" or (outcome == "next" and filler.needs_sign_in(fields)):
            return None
        return outcome, fields

    def _after(self, slot, outcome, fields, note, resume, new_page=True):
        """Act on where the application is now: prepare its questions, finish, or stop for C."""
        job_id = slot.job_id
        trace.log("after", job=job_id, outcome=outcome, fields=trace.fields(fields), note=note, resume=resume,
                  new_page=new_page, page_no=slot.page)
        if outcome == "stuck":
            got = self._site_errors(slot)
            if isinstance(got, tuple):  # fixed what the site flagged, and Next moved
                return self._after(slot, *self._resolve(job_id, *got), resume=resume, new_page=new_page)
            return self._pause(slot, got, resume)
        if outcome == "unknown":
            msg = note if note == NO_PASSWORD else UNEXPECTED_PAGE + (f" Claude thinks this is: {note}" if note else "")
            if slot.mail_note:
                msg, slot.mail_note = slot.mail_note, None
            if self._pause(slot, msg, resume, fail=False):
                return
            self._watch(job_id)
            self._fail(slot, msg)
            if job_id in _PAUSED:  # notice when C has handled it, then carry on without Continue
                now = time.monotonic()
                with self._cond:
                    self._captchas[job_id] = [now + YOU_WAIT_S, now + CAPTCHA_POLL_S, "you"]
                    self._cond.notify_all()
            return
        if outcome == "next":
            if filler.needs_sign_in(fields):
                got = self._verify_email(slot)
                if got is not None:
                    return self._after(slot, *got, None, resume=resume, new_page=new_page)
                return self._fail(slot, self._sign_in_msg(job_id))
            with self._cond:
                if new_page:
                    slot.page += 1
                slot.prefilled, slot.typed, slot.error_retry = {}, {}, False
            return self._plan(slot, fields)
        if outcome == "final" and self._submit(slot):
            return
        if outcome == "final":
            self._watch_submit(slot)
        with self._cond:
            slot.note = FINAL_PAGE if outcome == "final" else None
            if outcome == "final" and slot.novel and self._submits():
                slot.note += " " + NOT_SUBMITTED + "; ".join(slot.novel) + "."
            if outcome == "final" and slot.capped:
                slot.note += " " + CAP_REACHED
            if slot.missed_all:
                slot.note = " ".join(filter(None, [slot.note, MISSED_NOTE + "; ".join(
                    m.question for m in slot.missed_all) + "."]))
            slot.state = "done"
            self._cond.notify_all()

    @staticmethod
    def _submits() -> bool:
        return db.get_setting("auto_submit", "1") != "0"

    def _trusted(self, slot) -> bool:
        """Every page went on by itself, nothing was new this time, nothing was missed."""
        return (self._submits() and not slot.novel and not slot.missed_all and slot.page >= 1
                and set(slot.auto_pages) >= set(range(1, slot.page + 1)))

    def _submit(self, slot) -> bool:
        """At the Submit-only page of a trusted job: press Submit once. True when the job is finished here."""
        session = self._session()
        if not hasattr(session, "submit") or not self._trusted(slot):
            return False
        if limits.cap_reached():
            slot.capped = True
            return False
        pressed_at = time.time()  # an emailed code or link from before this press is never used
        seen = self._submit_baseline(slot)
        try:
            result = session.submit(slot.job_id)
        except Exception:
            result = "unconfirmed"
        if result == "no_button":
            return False
        if result == "unconfirmed":
            self._watch_submit(slot, baseline=seen)
        note = SUBMITTED if result == "submitted" else SUBMIT_UNCONFIRMED
        if result in ("verify_code", "verify_link"):
            result, note = self._verify_after_submit(slot, result, pressed_at)
        with self._cond:
            slot.note = note
            if result == "submitted":
                slot.submitted = True
            slot.state = "done"
            self._cond.notify_all()
        if result == "submitted":
            db.update_job(slot.job_id, status="applied", applied_at=db.now())
        return True

    def _submit_baseline(self, slot):
        """What the last page says before Submit, so a confirmation that shows up later can be told apart."""
        look = getattr(self._session(), "submit_baseline", None)
        try:
            return look(slot.job_id) if look else None
        except Exception:
            return None

    def _watch_submit(self, slot, baseline=None) -> None:
        """The last page waits for Submit (C's, or the site's answer to the app's): look at the tab now and then and
        mark the job Applied only once the site shows it went through."""
        if not hasattr(self._session(), "submit_state"):
            return
        seen = baseline if baseline is not None else self._submit_baseline(slot)
        if seen is None:
            return
        now = time.monotonic()
        with self._cond:
            slot.submit_seen = seen
            self._captchas[slot.job_id] = [now + SUBMIT_WAIT_S, now + SUBMIT_POLL_S, "submit", time.time()]
            self._cond.notify_all()
        trace.log("submit.watch", job=slot.job_id)

    def _check_submit(self, job_id, wait) -> None:
        slot = self.slot(job_id)
        if slot is None or slot.submitted or slot.state != "done":  # e.g. C pressed Continue, or the job restarted
            with self._cond:
                self._captchas.pop(job_id, None)
            return
        try:
            state = self._session().submit_state(job_id, slot.submit_seen)
        except Exception:  # the tab closed: nothing more to see
            state = "gone"
        now = time.monotonic()
        if state == "waiting" and now < wait[0]:
            with self._cond:
                wait[1] = now + SUBMIT_POLL_S
            return
        with self._cond:
            self._captchas.pop(job_id, None)
        trace.log("submit.seen", job=job_id, state=state)
        if state in ("verify_code", "verify_link"):  # C pressed Submit and the site wants the emailed code or link
            result, note = self._verify_after_submit(slot, state, wait[3])  # only what was emailed since
        elif state == "submitted":
            result, note = "submitted", SUBMITTED_BY_YOU
        else:
            return
        with self._cond:
            slot.note = note
            if result == "submitted":
                slot.submitted = True
            self._cond.notify_all()
        if result == "submitted":
            db.update_job(job_id, status="applied", applied_at=db.now())

    def _verify_after_submit(self, slot, asked, since):
        """Submit led to "verify your email": read the code or link from Gmail and finish with it.
        Returns (result, note): result "submitted" when the site then showed that it went through."""
        session = self._session()
        want = "code" if asked == "verify_code" else "link"
        use = getattr(session, "submit_code" if want == "code" else "confirm_link", None)
        trace.log("submit.verify", job=slot.job_id, want=want, email_setup=mailcodes.configured())
        if use is None or not mailcodes.configured():
            return "verify", VERIFY_AFTER_SUBMIT
        got = self._from_email(slot, self._page_host(slot.job_id), since, want)
        slot.mail_note = None
        if not got:
            if slot.mail_trouble:
                return "verify", VERIFY_EMAIL_TROUBLE.format(slot.mail_trouble)
            return "verify", NO_EMAIL_CODE_AFTER_SUBMIT if want == "code" else NO_EMAIL_LINK_AFTER_SUBMIT
        try:
            result = use(slot.job_id, got)
        except Exception as e:
            trace.log("submit.verify_failed", job=slot.job_id, error=type(e).__name__)
            result = "unconfirmed"
        trace.log("submit.verified", job=slot.job_id, want=want, result=result)
        return (result, SUBMITTED_VERIFIED) if result == "submitted" else (result, VERIFY_UNCONFIRMED)

    def _pause(self, slot, msg, resume, fail=True) -> bool:
        """About to stop for C. With a CAPTCHA in the tab: wait for C to solve it, then carry on
        (resume "open": pick up from the tab like Continue; "next": try Next again). Returns True when waiting."""
        session = self._session()
        try:
            captcha = hasattr(session, "captcha_shown") and session.captcha_shown(slot.job_id)
        except Exception:
            captcha = False
        trace.log("pause", job=slot.job_id, msg=msg[:120], resume=resume, captcha=captcha)
        if not captcha:
            if fail:
                self._fail(slot, msg)
            return False
        now = time.monotonic()  # the tab stays where it is: Review offers Show tab, so C isn't interrupted
        with self._cond:
            slot.state, slot.error = "captcha", CAPTCHA_WAIT
            self._captchas[slot.job_id] = [now + CAPTCHA_WAIT_S, now + CAPTCHA_POLL_S, resume]
            self._cond.notify_all()
        return True

    def _check_you(self, job_id, wait):
        """A paused unexpected page: has C handled it (the page changed)? Then learn it and carry on."""
        snap = _PAUSED.get(job_id)
        try:
            now_fp = filler.page_fingerprint(self._session().snapshot_page(job_id))
        except Exception:  # tab closed: stop watching
            with self._cond:
                self._captchas.pop(job_id, None)
            return
        now = time.monotonic()
        if snap is None or now_fp == filler.page_fingerprint(snap):
            with self._cond:
                if snap is None or now >= wait[0]:
                    self._captchas.pop(job_id, None)
                else:
                    wait[1] = now + CAPTCHA_POLL_S
            return
        trace.log("watch.page_changed", job=job_id, was=filler.page_fingerprint(snap), now=now_fp)
        with self._cond:
            self._captchas.pop(job_id, None)
            slot = next((s for s in self._slots if s.job_id == job_id), None)
            if slot is None or slot.state != "error":
                return
            slot.state, slot.error = "next page", None
            self._cond.notify_all()
        db.update_job(job_id, prep_error=None)
        self._learn(job_id)
        try:
            outcome, fields = self._session().read_tab(job_id)
        except Exception as e:
            return self._fail(slot, f"Couldn't read the page: {e}")
        self._after(slot, *self._resolve(job_id, outcome, fields), resume="next")

    def _check_captcha(self, job_id):
        with self._cond:
            wait = self._captchas.get(job_id)
        if wait is not None and wait[2] == "you":
            return self._check_you(job_id, wait)
        if wait is not None and wait[2] == "submit":
            return self._check_submit(job_id, wait)
        with self._cond:
            wait = self._captchas.get(job_id)
            slot = self.slot(job_id)
            if wait is None or slot is None or slot.state != "captcha":  # dropped meanwhile
                self._captchas.pop(job_id, None)
                return
        try:
            still = self._session().captcha_shown(job_id)
        except Exception:
            still = False
        now = time.monotonic()
        if still and now < wait[0]:
            wait[1] = now + CAPTCHA_POLL_S
            return
        with self._cond:
            self._captchas.pop(job_id, None)
        if still:
            return self._fail(slot, CAPTCHA_TIMEOUT)
        slot.error = None
        trace.log("captcha.gone", job=job_id, resume=wait[2])
        if wait[2] == "next":
            slot.state = "next page"
            return self._next(job_id)
        job = dict(db.get_job(job_id))
        job["_continue"] = True
        slot.state = "opening"
        return self._open(slot, job)

    def _watch(self, job_id):
        """Pausing on an unexpected page: remember it and record what C does there, to learn from on Continue."""
        session = self._session()
        if not hasattr(session, "watch_page"):
            return
        try:
            _PAUSED[job_id] = session.snapshot_page(job_id)
            session.watch_page(job_id)
        except Exception:
            _PAUSED.pop(job_id, None)

    def _learn(self, job_id):
        """Continue after an unexpected page: save what C did there for that site and page layout."""
        snap = _PAUSED.pop(job_id, None)
        session = self._session()
        if snap is None or not hasattr(session, "recorded"):
            return
        try:
            step = learn_from(snap, session.recorded(job_id), self._profile() or {})
        except Exception:
            return
        if step:
            db.save_page_pattern(snap.get("host", ""), filler.page_fingerprint(snap), step["kind"], step["action"],
                                 step["button"], step["note"], fills=step["fills"], source="you")

    def _assist(self, job_id):
        """On a page the app doesn't recognize: use what was decided for this site and layout before (by Claude or
        learned from C), else ask Claude. Acts when it can check the step is safe: boxes on the page (never a
        password box) filled from the Profile, a button really on the page (never Submit-like), a sign-in with a
        saved password, or creating an account with the account email. Returns (outcome, fields, note, acted); note
        is Claude's line for C when it didn't act. "Ask" answers aren't remembered, so Claude gets another look."""
        session = self._session()
        snap = session.snapshot_page(job_id)
        host, fp = snap.get("host", ""), filler.page_fingerprint(snap)
        profile = {k: _norm(v) for k, v in (self._profile() or {}).items() if _norm(v)}
        known = db.page_pattern(host, fp)
        told = bool(known and known["action"] == "steps")
        slot_ = self.slot(job_id)
        if slot_ is not None:
            slot_.seen_at.setdefault(fp, time.time())
        trace.log("assist.page", job=job_id, fp=fp, page=trace.page(snap), rule=known["action"] if known else None,
                  done_before=bool(slot_ and ("assist", fp) in slot_.replayed))
        if told:  # C told Claude what to do here before: do it again, once per job and page
            slot = self.slot(job_id)
            done = slot.replayed if slot is not None else set()
            if ("assist", fp) in done:  # already ran here and the page came back: don't loop, let Claude look
                known = None
            else:
                done.add(("assist", fp))
                try:
                    outcome, fields = session.do_steps(job_id, self._steps_to_run(known["steps"], profile),
                                                       self._resume_path())
                except Exception as e:
                    trace.log("assist.told_failed_forgotten", job=job_id, fp=fp, error=str(e))
                    db.forget_page_pattern(host, fp)
                    return "unknown", [], None, False
                moved = outcome != "unknown" or self._moved(job_id, fp)
                trace.log("assist.told_steps", job=job_id, fp=fp, outcome=outcome, fields=trace.fields(fields),
                          moved=moved)
                if moved:
                    db.use_page_pattern(host, fp)
                    return outcome, fields, None, True  # an unknown page after the steps gets its own look
                known = None  # the steps didn't get past the page: Claude gets a look, then C
                snap = session.snapshot_page(job_id)
        if known:
            kind, action, button, note = known["kind"], known["action"], known["button"], known["note"]
            fills = [tuple(f) for f in known["fills"]]
        else:
            if self._no_ai:
                return "unknown", [], None, False
            hit = untrusted.looks_injected(snap.get("title"), " ".join(snap.get("headings") or []),
                                           " ".join(snap.get("buttons") or []), snap.get("text"))
            if hit:  # the page tries to instruct AI tools: Claude's verdict on it can't be trusted, so C does it
                trace.log("assist.suspicious", job=job_id, fp=fp, phrase=hit)
                return "unknown", [], (f"a page with text aimed at AI tools (“{hit}”), so the app left this step "
                                       f"to you"), False
            try:
                v = classify_page(snap, [k for k, _ in db.PROFILE_FIELDS if k in profile])
            except ai.AIStop as e:
                self._no_ai = True
                if not self.notice:
                    self.notice = f"{e} Continuing without Claude."
                return "unknown", [], None, False
            except Exception:
                return "unknown", [], None, False
            kind, action, button, note = v.kind, v.action, v.button, v.note
            self._novel("handled a page it hadn't seen", self.slot(job_id))
            trace.log("assist.claude", job=job_id, fp=fp, kind=kind, action=action, button=button, note=note)
            fills = [(f.input, filler.TICK if f.profile_key == "check" else f.profile_key) for f in v.fills]
            if action == "enter_code" and v.code_input:
                fills = [f for f in fills if f[1] != mailcodes.CODE_KEY] + [(v.code_input, mailcodes.CODE_KEY)]
        if action == "create_account" and filler.has_account(host):
            action = "sign_in"  # never a second account: it would lose the first password
        types = {label: t for label, t in snap.get("inputs") or []}
        code_box = next((label for label, key in fills if key == mailcodes.CODE_KEY), None)
        values = [(label, filler.TICK if key == filler.TICK else profile.get(key, "")) for label, key in fills
                  if key != mailcodes.CODE_KEY]
        fills_ok = all(label in types and value and ((value == filler.TICK) == (types[label] == "checkbox"))
                       and types[label] != "password" for label, value in values)
        email = filler.account_email()
        safe = fills_ok and (
            (action == "click" and button in (snap.get("buttons") or []) and not filler.is_final_text(button))
            # signing in needs a password box on the page: on a sign-in choice page ("Sign in with email") it
            # does nothing, and the page would be prepared again and again
            or (action == "sign_in" and "password" in types.values() and bool(filler.known_passwords(host)))
            or (action == "create_account" and bool(email))
            or (action == "enter_code" and bool(code_box) and types.get(code_box) not in (None, "password")
                and button in (snap.get("buttons") or []) and not filler.is_final_text(button))
            or (action == "open_link" and hasattr(session, "open_link")))
        if safe and action in ("enter_code", "open_link") and not mailcodes.configured():
            trace.log("assist.no_email_setup", job=job_id, fp=fp, action=action)
            return "unknown", [], note, False  # set up on the Profile page; until then C does it
        if not safe:
            trace.log("assist.unsafe", job=job_id, fp=fp, action=action, button=button, remembered=bool(known))
            if known:
                db.forget_page_pattern(host, fp)
            if (action == "sign_in" and "password" in types.values() and not filler.known_passwords(host)
                    and not filler.has_account(host)):
                return "unknown", [], NO_PASSWORD, False  # e.g. Amazon: an account C has, a password the app hasn't
            return "unknown", [], note, False
        if action in ("enter_code", "open_link"):
            since = slot_.seen_at.get(fp, time.time()) if slot_ is not None else time.time()
            got = self._from_email(slot_, host, since, "code" if action == "enter_code" else "link")
            if got is None:
                return "unknown", [], note, False
            if action == "enter_code":
                outcome, fields = session.act_on_page(job_id, "click", button, fills=values + [(code_box, got)])
            else:
                outcome, fields = session.open_link(job_id, got)
        elif action == "click":
            outcome, fields = session.act_on_page(job_id, "click", button, fills=values) if values else \
                session.act_on_page(job_id, "click", button)
        elif action == "create_account":
            outcome, fields = session.act_on_page(
                job_id, "create_account", on_create=lambda pw: filler.remember_account(host, email, pw, job_id))
        else:
            outcome, fields = session.act_on_page(job_id, "sign_in")
        moved = outcome != "stuck" and self._moved(job_id, fp)
        trace.log("assist.acted", job=job_id, fp=fp, action=action, button=button, outcome=outcome,
                  fields=trace.fields(fields), remembered=bool(known), moved=moved)
        if outcome != "stuck" and not moved:  # "worked" but the tab still shows this page: not a new page
            outcome = "stuck"
        if outcome == "stuck" and action in ("sign_in", "create_account") and slot_ is not None:
            got = self._verify_email(slot_)  # e.g. Workday won't sign in until the new account's email is verified
            if got is not None:
                outcome, fields = got
        if outcome == "stuck":  # it didn't move the page: don't trust this answer again
            if known:
                db.forget_page_pattern(host, fp)
            return "unknown", [], note, False
        if known:
            db.use_page_pattern(host, fp)
        elif not told:  # never write over what C told Claude for this page
            db.save_page_pattern(host, fp, kind, action, button, note, fills=[list(f) for f in fills])
        return outcome, fields, None, True

    def _from_email(self, slot, host, since, want) -> str | None:
        """The code or link the site emailed (read from Gmail, waiting up to 2 minutes), or None with slot.mail_note
        saying why. Never logs the code or the link."""
        prev = slot.state if slot is not None else None
        if slot is not None:
            with self._cond:
                slot.state = "checking email"
                self._cond.notify_all()
        try:
            found = mailcodes.fetch(host, since, want=want)
            trouble = None
        except mailcodes.MailError as e:
            found, trouble = None, str(e)
        except Exception as e:
            found, trouble = None, type(e).__name__
        finally:
            if slot is not None:
                with self._cond:
                    if slot.state == "checking email":
                        slot.state = prev
                    self._cond.notify_all()
        value = found and (found.code if want == "code" else found.link)
        trace.log("mail.fetch", job=slot.job_id if slot else None, want=want, found=bool(value),
                  sender=found.sender if found else None, trouble=trouble)
        if slot is not None:
            slot.mail_trouble = trouble
        if not value and slot is not None:
            slot.mail_note = EMAIL_TROUBLE.format(trouble) if trouble else (
                NO_EMAIL_CODE if want == "code" else NO_EMAIL_LINK)
        return value or None

    def _verify_email(self, slot):
        """Sign-in didn't let the app in, which often means the new account's email isn't verified yet: open the
        site's verification link from Gmail, then sign in again. (outcome, fields) when that got past the sign-in,
        else None (C is asked, as before)."""
        session = self._session()
        host = self._page_host(slot.job_id)
        if not (mailcodes.configured() and host and filler.has_account(host) and hasattr(session, "open_link")):
            return None
        acct = db.site_account(host) or {}
        try:
            from datetime import datetime
            since = datetime.fromisoformat(acct.get("created_at") or "").timestamp()
        except ValueError:
            since = time.time() - 600
        link = self._from_email(slot, host, since, "link")
        slot.mail_note = None  # a missing link falls back to the usual sign-in message
        if not link:
            return None
        try:
            session.open_link(slot.job_id, link)
            outcome, fields = session.act_on_page(slot.job_id, "sign_in")
        except Exception as e:
            trace.log("mail.verify_failed", job=slot.job_id, error=type(e).__name__)
            return None
        trace.log("mail.verify", job=slot.job_id, outcome=outcome)
        if outcome == "stuck" or (outcome == "next" and filler.needs_sign_in(fields)):
            return None
        return outcome, fields

    def _moved(self, job_id, fp) -> bool:
        """Whether the tab shows a different page than the one with fingerprint fp."""
        try:
            return filler.page_fingerprint(self._session().snapshot_page(job_id)) != fp
        except Exception:
            return True  # can't read it (e.g. a new tab or navigating): treat as moved; the next look decides

    def _plan(self, slot: Slot, fields, force: bool = False):
        try:
            fields = self._replay(slot, fields)
        except _Moved as m:  # carry on from where the steps went, as right after telling Claude
            trace.log("plan.moved_by_steps", job=slot.job_id, outcome=m.outcome)
            with self._cond:
                slot.state = "next page"
                self._cond.notify_all()
            return self._after(slot, *self._resolve(slot.job_id, m.outcome, m.fields), resume="next",
                               new_page=False)
        plan = filler.plan_fill(fields, self._profile(), lambda label, ftype: None)
        trace.log("plan", job=slot.job_id, page_no=slot.page, fields=trace.fields(fields))
        slot.plan, slot.fields = plan, list(fields)
        self._maybe_draft_cover(slot)
        reads = self._reads_page()
        slot.host = self._page_host(slot.job_id) if (reads or rules.exceptions()) else ""
        slot.read, slot.read_pm, slot.read_cut, slot.base_pm = None, None, False, None
        self._known_exceptions(slot, plan)
        pending = [q for q in plan.questions if not q.no_memory]
        staged = reads and hasattr(self._session(), "fill_more")
        if staged:  # type what the rules know now; Claude's lookups and page read fill in after
            slot.base_pm = self._base_map(slot)
            pending = [q for q in pending if force or not self._answer_by_rules(slot, q)]
        with self._cond:
            slot.state = "looking up"
            slot.missed = []
            slot.waiting, slot.stage1, slot.read_force = (2 if staged else 0), {}, force
        if staged:
            self._queue_prefill(slot)

        def finish():
            if staged:
                self._stage_done(slot)
            elif reads:
                self._spawn(slot, self._read_then_prefill, slot, force)
            else:
                self._queue_prefill(slot)
        if not pending:
            return finish()
        left = [len(pending)]
        lock = threading.Lock()

        def done_one():
            with lock:
                left[0] -= 1
                last = left[0] == 0
            if last:
                finish()

        def run_one(q):
            self._ctx.slot = slot
            try:
                reading = self._read(q.field, force)
                q.ask = reading.question if reading.question and reading.question != q.field.label else ""
                q.answer_type = reading.answer_type
                if not reading.is_question:  # placeholder/helper text: never asked, saved or filled
                    q.not_question = q.no_memory = True
                    q.lookup = answers.Lookup(None, "short", None, False)
                    return
                if self._use_exception(slot, q):
                    return
                q.lookup = self._lookup_one(q.text, q.field.field_type)
                self._guard_essay(slot, q)
                self._fit(q)
            finally:
                done_one()

        for q in pending:
            self._spawn(slot, run_one, q)

    # ---- two-stage fill: the rules' answers are typed at once, Claude's work after ----
    def _base_map(self, slot):
        try:
            pm, _ = self._session().page_map(slot.job_id, [])
            return pm
        except Exception:
            return None

    def _answer_by_rules(self, slot, q) -> bool:
        """Answer q from remembered readings, site exceptions, saved answers and saved choice matches only (no
        Claude). True when that settles it; otherwise q is left for the Claude lookups."""
        try:
            r = answers.read_field(q.field.label if q.field.labelled else "", q.field.field_type, q.field.options,
                                   q.field.context)  # a remembered reading, or the label itself
            if not r.is_question:
                q.not_question = q.no_memory = True
                q.lookup = answers.Lookup(None, "short", None, False)
                return True
            q.ask = r.question if r.question and r.question != q.field.label else ""
            q.answer_type = r.answer_type
            if self._use_exception(slot, q):
                return True
            q.lookup = no_ai_lookup(q.text, q.field.field_type)
            self._guard_essay(slot, q)
            filler.fit_lookup(q, rules.saved_pick)
            if q.lookup is not None and q.lookup.answer:
                return True
        except Exception:
            pass
        q.ask, q.answer_type, q.lookup = "", "", None
        return False

    def _stage_done(self, slot) -> None:
        """One of the two stages (Claude's lookups, the first prefill) finished; after both, finish the page."""
        with self._cond:
            slot.waiting -= 1
            last = slot.waiting == 0
        if last:
            self._spawn(slot, self._finish_page, slot)

    def _finish_page(self, slot) -> None:
        """After the first prefill and the lookups: Claude reads the page, what it and the lookups added is typed,
        follow-ups are handled, and the page is ready."""
        if self.slot(slot.job_id) is not slot or slot.state != "prefilling":
            return  # dropped, or the first prefill failed
        session, job_id = self._session(), slot.job_id
        self._ctx.slot = slot
        try:
            self._read_page(slot, slot.read_force)
            self._refresh(slot.plan)
            now = filler.prefill_values(slot.plan)
            extra = {k: v for k, v in now.items() if slot.stage1.get(k) != v}
            if extra:
                slot.problems += list(session.fill_more(job_id, dataclasses.replace(slot.plan, known={}), extra) or [])
                slot.prefilled.update(extra)
            trace.log("prefill.more", job=job_id, added=len(extra))
            if self._has_followups(slot):
                slot.problems += self._followups(slot)
        except Exception as e:
            trace.log("prefill.failed", job=job_id, error=str(e))
            return self._fail(slot, str(e))
        self._prefill_done(slot, slot.stage1)

    def _reads_page(self) -> bool:
        """Claude reads the whole page after the rules (needs Claude and a session that can map the page)."""
        return not self._no_ai and self._interpret is not None and hasattr(self._session(), "page_map")

    # ---- rule exceptions: Claude's narrower rules for one question on one site ----
    def _exception_value(self, ex):
        if ex["better_kind"] == "profile_key":
            return (self._profile() or {}).get(ex["better"]) or None
        return ex["better"] or None

    def _use_exception(self, slot, q) -> bool:
        """Apply a site exception to a question; True when it answers it (no lookup needed)."""
        if not slot.host:
            return False
        try:
            ex = rules.exception_for(slot.host, q.text)
        except Exception:
            return False
        if ex is None:
            return False
        q.refs = [readpage.RuleRef("exception", ex["rule_kind"], "claude")]
        if ex["better_kind"] == "skip":
            q.not_question = q.no_memory = True
            q.lookup = answers.Lookup(None, "short", None, False)
            return True
        if ex["better_kind"] == "reading":
            q.ask = ex["better"]
            return False
        q.lookup = answers.Lookup(None, answers.rule_kind(q.text, q.field.field_type), self._exception_value(ex), True)
        filler.fit_lookup(q)
        return True

    def _known_exceptions(self, slot, plan) -> None:
        """A Profile-filled field with a site exception is answered by the exception instead."""
        if not slot.host:
            return
        for f in list(plan.known_fields):
            try:
                ex = rules.exception_for(slot.host, f.label)
            except Exception:
                ex = None
            if ex is None:
                continue
            plan.known.pop(f.selector, None)
            plan.known_fields.remove(f)
            q = filler.PlanQuestion(f, answers.Lookup(None, "short", None, False),
                                    refs=[readpage.RuleRef("exception", ex["rule_kind"], "claude")])
            if ex["better_kind"] == "skip":
                q.not_question = q.no_memory = True
            else:
                q.lookup = answers.Lookup(None, "short", self._exception_value(ex), True)
            plan.questions.append(q)

    def _forget_exceptions(self, slot, qs) -> None:
        for q in qs:
            if slot.host and (any(r.kind == "exception" for r in q.refs) or q.changed_rule):
                try:
                    rules.forget_exceptions_for(slot.host, q.text)
                except Exception:
                    pass

    # ---- Claude reads the page ----
    def _read_then_prefill(self, slot, force=False):
        try:
            self._read_page(slot, force)
        finally:
            self._queue_prefill(slot)

    def _read_context(self, job_id):
        keys = {k for k, _ in db.PROFILE_FIELDS}  # never the search filters
        profile = {k: v for k, v in (self._profile() or {}).items() if v and k in keys}
        try:
            saved = [(r["text"], r["answer"]) for r in answers.list_short()
                     if r["answer"] and not _PRIVATE_Q.search(r["text"] or "")
                     and not privacy.sensitive(r["text"])][:SAVED_FOR_CLAUDE]
        except Exception:
            saved = []
        job = dict(db.get_job(job_id) or {})
        summary = ""
        try:
            r = db.get_resume()
            summary = resume_summary(r) if r else ""
        except ai.AIStop:
            raise
        except Exception:
            summary = ""
        return profile, saved, summary, job

    def _read_page(self, slot, force: bool = False, new_only: set | None = None):
        """Claude reads the page map after the rules and fills what they don't cover. Any failure: no read, the
        rules' plan stands. Returns the Merge, or None."""
        session, plan, job_id = self._session(), slot.plan, slot.job_id
        try:
            fields = [q.field for q in plan.questions] + list(plan.known_fields) + list(plan.already)
            pm, links = session.page_map(job_id, fields)
        except Exception:
            return None
        for q in plan.questions:
            if not q.refs:
                try:
                    q.refs = readpage.refs_for(q)
                except Exception:
                    q.refs = []
        base = slot.base_pm if (new_only is None and slot.base_pm is not None) else pm
        if not force and new_only is None and _covered(plan.questions) and rules.read_page_known(slot.host, base.sig):
            slot.read_pm = base  # follow-ups the first prefill revealed are found against it
            trace.log("page.read", job=job_id, skipped="known page")
            return None
        notes = readpage.notes_for(plan, links)
        for cid in new_only or ():
            notes[cid] = (notes.get(cid, "") + " (new)").strip()
        outline = pm.outline(notes)
        try:
            profile, saved, summary, job = self._read_context(job_id)
            got = read_page(outline, profile, saved, summary, job)
        except ai.AIStop as e:
            self._stop_ai(e)
            return None
        except Exception as e:
            trace.log("page.read", job=job_id, error=str(e)[:200])
            return None
        try:
            hit = untrusted.looks_injected(outline, (job or {}).get("description"))
            if hit:
                trace.log("read.suspicious", job=job_id, phrase=hit)
            merge = readpage.merge(plan, got, pm, links, profile, slot.host, saved=[a for _, a in saved],
                                   suspicious=bool(hit))
        except Exception as e:  # a bad read never leaves the page half-planned: the rules' plan stands
            trace.log("page.read", job=job_id, error=f"merge: {e}"[:200])
            return None
        self._draft_essays(slot, plan, job)
        for q in merge.new:
            if q.no_memory or q.not_question or not hasattr(session, "locate_question"):
                continue
            try:
                host = session.locate_question(job_id, q.text)
            except Exception:
                host = None
            if host is not None and host == slot.host and host:
                db.save_question_rule(host, q.text, q.field.required)
        refused = [MissedQuestion(question=t, required=False) for t in merge.refused]
        with self._cond:
            slot.missed = (slot.missed if new_only else []) + refused
            slot.missed_all.extend(m for m in refused if m.question not in {x.question for x in slot.missed_all})
            slot.read, slot.read_pm = merge, pm
            slot.read_cut = slot.read_cut or pm.cut
        if not (merge.refused or pm.cut) and slot.host:  # guesses and notes show on Review; what C keeps is saved
            rules.mark_read(slot.host, pm.sig)
            if base.sig != pm.sig:  # the page as it came up, before the first prefill revealed follow-ups
                rules.mark_read(slot.host, base.sig)
        trace.log("page.read", job=job_id, controls=len(pm.controls),
                  labels=[f"{c.kind}: {c.label}"[:80] for c in pm.controls.values()][:60], new=[q.text for q in merge.new][:10],
                  guesses=merge.guesses, notes=merge.notes, changes=len(merge.changes), refused=merge.refused[:10],
                  cut=pm.cut)
        return merge

    def _has_followups(self, slot) -> bool:
        return slot.read_pm is not None and self._reads_page() and hasattr(self._session(), "fill_more")

    def _followups(self, slot) -> list:
        """Questions that appeared after filling ("If yes, explain"): read and filled, up to MAX_ROUNDS rounds.
        If they keep coming after that, the page waits for C. Returns what couldn't be filled."""
        session, plan = self._session(), slot.plan
        if not self._has_followups(slot):
            return []
        seen, problems = set(slot.read_pm.controls), []
        for rnd in range(1, readpage.MAX_ROUNDS + 2):
            try:
                pm, _ = session.page_map(slot.job_id, [])
            except Exception:
                return problems
            new = set(pm.controls) - seen
            if not new:
                return problems
            if rnd > readpage.MAX_ROUNDS:  # still growing: C looks at it
                slot.read_cut = True
                trace.log("page.followup", job=slot.job_id, round=rnd, new=len(new), stopped=True)
                return problems
            before = {q.field.selector for q in plan.questions} | set(plan.known)
            if self._followups_by_rules(slot, pm, new):  # saved answers cover them: no Claude
                seen |= set(pm.controls)
                values = {k: v for k, v in filler.prefill_values(plan).items() if k not in before}
                if values:
                    try:
                        problems += list(session.fill_more(slot.job_id, dataclasses.replace(plan, known={}), values) or [])
                        slot.prefilled.update(values)
                    except Exception as e:
                        problems.append(f"Couldn't fill the questions that appeared after filling: {e}")
                        return problems
                continue
            merge = self._read_page(slot, force=True, new_only=new)
            seen |= set(pm.controls)
            trace.log("page.followup", job=slot.job_id, round=rnd, new=len(new))
            if merge is None:
                return problems
            values = {k: v for k, v in filler.prefill_values(plan).items() if k not in before}
            if values:
                try:
                    problems += list(session.fill_more(slot.job_id, dataclasses.replace(plan, known={}), values) or [])
                    slot.prefilled.update(values)
                except Exception as e:
                    problems.append(f"Couldn't fill the questions that appeared after filling: {e}")
                    return problems
        return problems

    def _followups_by_rules(self, slot, pm, new) -> bool:
        """Plan the follow-ups in new (map control ids) from the rules alone: Profile, saved answers, saved choice
        matches and site exceptions, never Claude. Adds them to the slot's plan and returns True when that is
        enough: every one is answered, or Claude already read this page and the rules cover what it needs."""
        try:
            fields = [field_for(pm.controls[c]) for c in pm.controls if c in new]
            sub = filler.plan_fill(fields, self._profile() or {}, no_ai_lookup)
            for q in sub.questions:
                r = answers.read_field(q.field.label if q.field.labelled else "", q.field.field_type, q.field.options,
                                       q.field.context)  # a remembered reading only
                if not r.is_question:
                    q.not_question = q.no_memory = True
                    q.lookup = answers.Lookup(None, "short", None, False)
                    continue
                q.ask = r.question if r.question and r.question != q.field.label else ""
                q.answer_type = r.answer_type
                if self._use_exception(slot, q):
                    continue
                if q.ask and not (q.lookup and q.lookup.answer):
                    q.lookup = no_ai_lookup(q.text, q.field.field_type)
                filler.fit_lookup(q, rules.saved_pick)
                q.refs = readpage.refs_for(q)
            every = all(q.not_question or (q.lookup is not None and q.lookup.answer) for q in sub.questions)
            if not every and not (_covered(sub.questions) and slot.host and rules.read_page_known(slot.host, pm.sig)):
                return False
        except Exception:
            return False
        plan = slot.plan
        plan.known.update(sub.known)
        plan.known_fields.extend(sub.known_fields)
        plan.questions.extend(sub.questions)
        plan.already.extend(sub.already)
        with self._cond:
            slot.read_pm = pm
        trace.log("page.followup", job=slot.job_id, new=len(new), by_rules=True)
        return True

    def _draft_essays(self, slot, plan, job) -> None:
        r = None
        for q in plan.questions:
            if not q.draft or (q.lookup is not None and q.lookup.answer):
                continue
            try:
                r = r or db.get_resume()
                if not r:
                    return
                out = draft_answer(q.text, job, r["text"], db.active_experiences())
            except ai.AIStop as e:
                self._stop_ai(e)
                return
            except Exception:
                continue
            q.lookup = answers.Lookup(None, "writing", out.text, False)
            q.guess_note = "Claude's draft: read it before you submit."

    def _maybe_draft_cover(self, slot) -> None:
        """A page with a cover letter upload and no letter saved for the job: Claude drafts one in the background,
        for the box on the review form."""
        if (not slot.plan.cover_selector or self._no_ai or self._interpret is None or slot.cover_drafting
                or db.latest_feedback("cover_letter", slot.job_id)):
            return
        slot.cover_drafting = True
        self._spawn(slot, self._draft_cover, slot)

    def _draft_cover(self, slot) -> None:
        try:
            r = db.get_resume()
            if not r:
                return
            out = cover_letter(db.get_job(slot.job_id), r["text"], db.active_experiences(), self._profile())
            if not db.latest_feedback("cover_letter", slot.job_id):  # C may have saved one meanwhile
                db.save_feedback("cover_letter", {"text": out.text}, job_id=slot.job_id, resume_id=r["id"])
        except ai.AIStop as e:
            self._stop_ai(e)
        except Exception as e:
            trace.log("cover.draft_failed", job=slot.job_id, error=str(e)[:200])
        finally:
            slot.cover_drafting = False

    def _sign_in_host(self, job_id) -> str:
        """The site whose sign-in stopped the job: the tab's host, else the host of the job's link."""
        host = self._page_host(job_id)
        if host:
            return host
        job = db.get_job(job_id)
        return filler.site_host((job["apply_url"] or job["url"] or "") if job else "")

    def _page_host(self, job_id) -> str:
        try:
            return self._session().snapshot_page(job_id).get("host", "") or ""
        except Exception:
            return ""

    def _stop_ai(self, e) -> None:
        self._no_ai = True
        filler.set_choice_picker(rules.saved_pick)  # what Claude already decided still counts
        fieldfix.set_fixer(None)  # saved field fixes still apply
        if not self.notice:
            self.notice = f"{e} Continuing without Claude: only exact matches from your saved answers are used."

    def _read(self, f, force: bool = False) -> "answers.Reading":
        """What the field asks (remembered per wording): plain question, whether it's a question, answer type."""
        def interpret(*a):
            self._novel("read an odd field label")
            try:
                return self._interpret(*a)
            except ai.AIStop as e:
                self._stop_ai(e)
                raise
        use = None if (self._no_ai or self._interpret is None) else interpret
        try:
            return answers.read_field(f.label if f.labelled else "", f.field_type, f.options, f.context,
                                      interpreter=use, force=force)
        except Exception:
            return answers.Reading(f.label, True, "")

    def _ask(self, f) -> str:
        """The plain question for an odd field, or "" when its label already says it."""
        plain = self._read(f).question
        return plain if plain and plain != f.label else ""

    def _novel(self, why: str, slot=None) -> None:
        """Note that Claude worked something out new for this job (it won't be submitted by the app)."""
        slot = slot or getattr(self._ctx, "slot", None) or self._browser_slot
        if slot is not None and why not in slot.novel:
            slot.novel.append(why)

    def _in_browser(self, slot, fn, *a, **kw):
        """Run a prefill / fill for slot, so Claude hooks called from the browser know which job they serve."""
        with self._browser_lock:
            self._browser_slot = slot
            try:
                return fn(*a, **kw)
            finally:
                self._browser_slot = None

    def _fix_field(self, info):
        """Claude's pick of a safe fix for a field that didn't take its value (see fieldfix)."""
        self._novel("worked out how to fill a field")
        try:
            return ai.fix_field(info)
        except ai.AIStop as e:
            self._stop_ai(e)
            raise

    def _pick(self, question, answer, options):
        if self._no_ai or self._picker is None or privacy.sensitive(question):  # demographic answers stay local
            return rules.saved_pick(question, answer, options)
        try:
            return self._picker(question, answer, options)
        except ai.AIStop as e:
            self._stop_ai(e)
        except Exception:
            pass
        return None

    @staticmethod
    def _guard_essay(slot, q) -> None:
        """A saved essay that names the company it was written for isn't reused for another company."""
        lk = q.lookup
        if lk is None or lk.kind != "writing" or not lk.auto or not lk.question_id:
            return
        try:
            was = answers.essay_written_for(lk.question_id).strip()
        except Exception:
            was = ""
        if was and was.lower() != (slot.company or "").strip().lower() and was.lower() in (lk.answer or "").lower():
            q.lookup = dataclasses.replace(lk, auto=False)

    def _fit(self, q) -> None:
        """Map the saved answer onto the form's choices (Claude when the words differ); with no saved answer, try
        the profile's value the same way. A profile pick waits for C's confirmation."""
        filler.fit_lookup(q, self._pick)
        f, lk = q.field, q.lookup
        if lk is None or lk.answer or f.field_type not in filler.CHOICE_TYPES or not f.options:
            return
        for cand in filler._profile_candidates(f.label, self._profile() or {})[:1]:
            got = self._pick(q.text, cand, f.options)
            if got in f.options:  # the Profile's value, in this form's words (a saved rule): trusted like the Profile
                q.lookup, q.from_profile = dataclasses.replace(lk, answer=got, auto=True), True

    def _lookup_one(self, label, ftype):
        if self._no_ai:
            return no_ai_lookup(label, ftype)
        try:
            before = answers.match_link(label)
            got = self._lookup(label, ftype)
            if before is None and got.question_id and (answers.match_link(label) or {}).get("question_id"):
                self._novel("matched a question to one of your saved answers")
            return got
        except ai.AIStop as e:
            self._stop_ai(e)
            return no_ai_lookup(label, ftype)
        except Exception:
            try:
                return no_ai_lookup(label, ftype)
            except Exception:
                return answers.Lookup(None, answers.rule_kind(label, ftype), None, False)

    def _queue_prefill(self, slot):
        with self._cond:
            slot.state = "prefilling"
            self._to_prefill.append(slot.job_id)
            self._cond.notify_all()

    def _refresh(self, plan) -> bool:
        """Adopt saved answers that appeared since a question was looked up (no Claude)."""
        changed = False
        for q in plan.questions:
            if q.no_memory:
                continue
            if q.lookup is None or q.lookup.question_id is None:
                fresh = no_ai_lookup(q.text, q.field.field_type)
                if fresh.question_id:
                    q.lookup, changed = fresh, True
            filler.fit_lookup(q)  # the form's own choices win over how the answer was saved
        return changed

    def _prefill(self, job_id):
        slot = self.slot(job_id)
        self._refresh(slot.plan)
        values = filler.prefill_values(slot.plan)
        try:
            exps = db.active_experiences()
            edu, work, _ = entries_for(exps, slot.extras)
            problems, report = self._in_browser(slot, _call, self._session().prefill_job, job_id, slot.plan, values,
                                                self._resume_path(),
                                                sections=(edu, work, skills_for(exps), websites_for(self._profile())))
            slot.sections = report if report is not None and report.any() else None
            if slot.sections is not None:  # counts only (no values): which entries matched, were added or left
                trace.log("sections", job=job_id, kinds=report.kinds, library=[len(edu), len(work)],
                          filled=len(report.filled), fixed=len(report.fixed), unmatched=len(report.unmatched),
                          problems=len(report.problems))
            slot.problems = problems + (report.problems if report is not None else [])
            self._forget_exceptions(slot, [q for q in slot.plan.questions
                                           if any(f"“{q.field.label}”" in p for p in slot.problems)])
            slot.prefilled = {}  # follow-up rounds add what they type; this page's prefill joins it below
        except Exception as e:
            trace.log("prefill.failed", job=job_id, error=str(e))
            return self._fail(slot, str(e))
        if slot.waiting > 0:  # two-stage: the rules' answers are in; Claude's work fills in after
            slot.stage1 = values
            trace.log("prefill.first", job=job_id, typed=len(values))
            return self._stage_done(slot)
        if self._has_followups(slot):  # Claude reads again off the browser worker, so other jobs keep moving
            self._spawn(slot, self._followups_then_ready, slot, values)
            return
        self._prefill_done(slot, values)

    def _followups_then_ready(self, slot, values):
        try:
            slot.problems += self._followups(slot)
        except Exception as e:
            trace.log("prefill.failed", job=slot.job_id, error=str(e))
            return self._fail(slot, str(e))
        self._prefill_done(slot, values)

    def _prefill_done(self, slot, values):
        job_id = slot.job_id
        trace.log("prefill", job=job_id, problems=slot.problems[:5], auto_continue=self._can_continue(slot))
        plan = slot.plan
        resume_only = (plan.resume_selector and not plan.questions and not plan.known and not slot.problems
                       and slot.sections is None)
        with self._cond:
            slot.prefilled = {**values, **slot.prefilled}
            if resume_only:  # Workday's "Autofill with Resume" upload page: nothing to review, go on
                slot.state = "next page"
                self._to_next.append(job_id)
            else:
                slot.state = "ready"
                slot.pending_tell = ""  # got to a form for Review: the note was for a stop that didn't come
            self._cond.notify_all()
        if not resume_only and self._can_continue(slot):
            slot.auto_pages.append(slot.page)
            try:
                cover = coverpdf.for_job(job_id, profile=self._profile()) if plan.cover_selector else None
                self.save_review(job_id, {}, cover)  # clears unconfirmed guesses, fills, then clicks Next
            except NotReady:  # C pressed Save first
                slot.auto_pages.remove(slot.page)

    @staticmethod
    def _can_continue(slot) -> bool:
        """Move on without a Review stop only when every required question has a trusted answer (profile, a saved
        answer C gave and didn't skip since, or C's saved essay) and nothing failed to fill."""
        plan = slot.plan
        if plan is None or plan.manual or slot.problems or slot.missed or slot.read_cut:
            return False  # an Education / Work Experience entry that didn't fill is in slot.problems
        if plan.cover_required and not db.latest_feedback("cover_letter", slot.job_id):
            return False  # the site needs a cover letter and there's none yet: C writes it on Review
        if any(q.guess_note or q.claude_note or q.changed_rule or q.draft or (q.ask_you and not (q.lookup and q.lookup.answer))
               for q in plan.questions if not q.not_question):
            return False  # Claude guessed, drafted, doubts your answer, or changed a rule: you look first
        return all(not q.no_memory and q.lookup is not None and q.lookup.auto and q.lookup.answer
                   for q in plan.questions if q.field.required and not q.not_question)

    # ---- review ----
    @_tag_job
    def save_review(self, job_id: int, form: dict, cover_path=None) -> None:
        """Type in what changed, clear skipped prefills C didn't touch, then record answers under C's rules."""
        with self._cond:
            slot = next((s for s in self._slots if s.job_id == job_id), None)
            if slot is None or slot.state != "ready" or slot.plan is None:
                raise NotReady("This form isn't waiting for review.")
            slot.state = "filling"
        back = self._back_in(slot)  # C was away a while: the site may have signed them out
        if back is not True:
            return self._signed_out_elsewhere(slot, back)
        try:
            problems = self._save(slot, form, cover_path)
        except Exception as e:
            problems, error = None, e
        else:
            error = None
        if (error is not None or problems) and self._signed_out(slot):  # it signed out while the answers went in
            back = self._back_in(slot)
            if back is not True:
                return self._signed_out_elsewhere(slot, back)
            try:
                problems, error = self._save(slot, form, cover_path), None
            except Exception as e:
                error = e
        if error is not None:
            self._fail(slot, str(error))
            raise error
        if not problems:
            revealed = self._revealed_after_save(slot)
            if revealed:  # answering showed questions the rules can't answer: C answers them before the page moves on
                with self._cond:
                    slot.problems = revealed
                    slot.state = "ready"
                    self._cond.notify_all()
                self._carry_forward(exclude=job_id)
                return
        if problems:  # don't move on with a dropdown left empty: C picks it, clicks Next, then Continue
            self._fail(slot, " ".join(problems) + " Then click the site's Next / Save and Continue button "
                                                   "yourself (or Submit on the last page) and press Continue.")
            self._carry_forward(exclude=job_id)
            return
        with self._cond:
            slot.state = "next page"  # the worker clicks Next and prepares the next page, or finishes
            self._to_next.append(job_id)
            self._cond.notify_all()
        self._carry_forward(exclude=job_id)

    def _signed_out(self, slot) -> bool:
        """Does the job's tab show the site's sign-in page (a password box) instead of the application?"""
        check = getattr(self._session(), "signed_out", None)
        try:
            return bool(check and check(slot.job_id))
        except Exception:
            return False

    def _back_in(self, slot):
        """Signed out while the page waited (sites do that after a while without activity): sign back in with the
        account the app knows for the site and get back to the application. True when the tab wasn't signed out, or
        is back on the same page with what was prefilled typed in again; else the fields of the step the site came
        back on, or None when signing in didn't work."""
        if not self._signed_out(slot):
            return True
        session = self._session()
        job = dict(db.get_job(slot.job_id))
        try:
            fields = session.sign_back_in(job)
        except Exception as e:
            trace.log("signin.again_failed", job=slot.job_id, error=str(e)[:200])
            return None
        fields = list(fields or [])
        same = bool(fields) and not filler.needs_sign_in(fields) and _same_page(slot.fields, fields)
        trace.log("signin.again", job=slot.job_id, fields=trace.fields(fields), same=same)
        if not fields or filler.needs_sign_in(fields):
            return None
        if not same:
            return fields
        _adopt_selectors(slot, fields)
        exps = db.active_experiences()
        edu, work, _ = entries_for(exps, slot.extras)
        sections = ((edu, work, skills_for(exps), websites_for(self._profile()))
                    if any(f.section for f in slot.fields) else None)
        try:
            problems, _ = self._in_browser(slot, _call, session.prefill_job, slot.job_id, slot.plan,
                                           dict(slot.prefilled), self._resume_path(), sections=sections)
        except Exception as e:
            trace.log("signin.refill_failed", job=slot.job_id, error=str(e)[:200])
            return None
        with self._cond:
            slot.told = SIGNED_BACK_IN
            slot.problems = list(problems)
        return True

    def _signed_out_elsewhere(self, slot, fields) -> None:
        """Couldn't get back to the page C saved: ask C to sign in (None), or prepare the step the site showed."""
        if fields is None:
            self._fail(slot, SIGNED_OUT)
            return
        with self._cond:
            slot.state = "next page"
            slot.prefilled, slot.typed, slot.error_retry = {}, {}, False
            self._cond.notify_all()
        self._plan(slot, fields)
        slot.told = SIGNED_BACK_IN_ELSEWHERE

    def _save(self, slot, form, cover_path):
        job_id, plan = slot.job_id, slot.plan
        self._refresh(plan)
        filled, drafted, maybe_clear, records = {}, set(), [], []
        for i, q in enumerate(plan.questions):
            key = f"{job_id}_{i}"
            lk = q.lookup
            sel = q.field.selector
            if q.no_memory:
                value = _norm(form.get(f"a_{key}"))
                if value and not form.get(f"skip_{key}"):
                    filled[sel] = value
                continue
            if lk.auto and q.from_profile:  # the Profile keeps it; nothing to save
                filled[sel] = lk.answer
                continue
            if lk.auto:
                filled[sel] = lk.answer
                records.append((q.text, q.field.field_type, q.fitted_from or lk.answer, "auto", job_id, lk.question_id, None))
                continue
            if form.get(f"skip_{key}"):
                if lk.question_id:
                    records.append((q.text, q.field.field_type, lk.answer or "", "cancelled", job_id,
                                    lk.question_id, None))
                if sel in slot.prefilled:
                    maybe_clear.append(q.field)
                continue
            value = _norm(form.get(f"a_{key}"))
            if not value:
                if sel in slot.prefilled:
                    maybe_clear.append(q.field)
                continue
            if value != _norm(lk.answer):
                self._forget_exceptions(slot, [q])
            action = "new" if lk.question_id is None else ("confirmed" if value == _norm(lk.answer) else "changed")
            saved = q.fitted_from if (action == "confirmed" and q.fitted_from) else value  # took the fit: confirms the saved answer
            records.append((q.text, q.field.field_type, saved, action, job_id, lk.question_id, lk.kind))
            filled[sel] = value
            if form.get(f"drafted_{key}"):
                drafted.add(sel)
        session = self._session()
        slot.saved_map = self._map_ids(slot)  # the page before C's answers are typed: what they reveal is new after
        if maybe_clear:
            now = session.read_job(job_id, maybe_clear)
            untouched = [f for f in maybe_clear if _norm(now.get(f.selector)) == _norm(slot.prefilled.get(f.selector))]
            if untouched:
                session.clear_job(job_id, untouched)
        to_fill = {s: v for s, v in filled.items() if _norm(slot.prefilled.get(s)) != _norm(v)}
        slot.typed = {**slot.prefilled, **filled}
        ticked = {int(k[6:]) for k, v in form.items() if k.startswith("extra_") and k[6:].isdigit() and v}
        new = ticked - slot.extras
        sections = None
        if new:  # only the newly ticked extras: the resume's own entries were filled at prefill
            _, work, _ = entries_for(db.active_experiences(), new)
            sections = ([], [e for e in work if e.id in new])
        problems, report = self._in_browser(slot, _call, session.fill_job, job_id,
                                            dataclasses.replace(plan, known={}, known_fields=list(plan.known_fields)),
                                            to_fill, None, cover_path, drafted, sections=sections)
        slot.extras |= new
        if report is not None:
            problems += report.problems
            if report.any():
                slot.sections = report
        for label, ftype, value, action, jid, qid, kind in records:  # only once the form really got filled
            answers.record(label, ftype, value, action, jid, qid, kind=kind)
        db.update_job(job_id, status="ready", prep_error=None)
        return problems

    def _map_ids(self, slot) -> set | None:
        """The ids of the job tab's map controls, or None when the session can't map the page."""
        session = self._session()
        if not (hasattr(session, "page_map") and hasattr(session, "fill_more")):
            return None
        try:
            pm, _ = session.page_map(slot.job_id, [])
            return set(pm.controls)
        except Exception:
            return None

    def _revealed_after_save(self, slot) -> list:
        """Questions that showed up while C's answers were typed (Greenhouse asks "Please identify your race" once
        "Are you Hispanic/Latino?" is answered; some sites open a whole Work Experience block). The rules go first;
        what they leave, Claude reads and fills, up to MAX_ROUNDS rounds. Claude's answers are guesses, so they bring
        the page back to Review like the questions nobody could answer. Returns what to tell C (empty: nothing new
        that C needs to look at)."""
        before, slot.saved_map = slot.saved_map, None
        if before is None:
            return []
        session, plan, seen, waiting = self._session(), slot.plan, set(before), []
        for rnd in range(1, readpage.MAX_ROUNDS + 2):
            try:
                pm, _ = session.page_map(slot.job_id, [])
            except Exception:
                return waiting
            new = set(pm.controls) - seen
            if not new:
                break
            if rnd > readpage.MAX_ROUNDS:  # still growing: C looks at the rest
                slot.read_cut = True
                trace.log("save.revealed", job=slot.job_id, round=rnd, new=len(new), stopped=True)
                waiting.append("More questions kept appearing after your answers. Check the page, then Save again.")
                break
            seen |= set(pm.controls)
            had = {q.field.selector for q in plan.questions} | set(plan.known)
            fields = [field_for(pm.controls[c]) for c in pm.controls if c in new]
            fields = [f for f in fields if f.selector not in had and not f.value]
            sub = filler.plan_fill(fields, self._profile() or {}, no_ai_lookup)
            for q in sub.questions:
                filler.fit_lookup(q, rules.saved_pick)
            plan.known.update(sub.known)
            plan.known_fields.extend(sub.known_fields)
            plan.questions.extend(sub.questions)
            claude = (any(not (q.lookup is not None and q.lookup.answer) for q in sub.questions)
                      and self._reads_page() and self._read_page(slot, force=True, new_only=new) is not None)
            waiting += self._fill_revealed(slot, had, claude)
        return waiting

    def _fill_revealed(self, slot, had: set, claude: bool) -> list:
        """Type the answers the plan now holds for the questions revealed after Save (those not in had). Returns
        what to tell C: what didn't fill, each question nobody answered and, from Claude, each guess to check."""
        session, plan = self._session(), slot.plan
        fresh = [q for q in plan.questions if q.field.selector not in had and not q.not_question]
        values = {**{k: v for k, v in plan.known.items() if k not in had},
                  **{q.field.selector: q.lookup.answer for q in fresh if q.lookup is not None and q.lookup.answer}}
        trace.log("save.revealed", job=slot.job_id, new=[q.field.label for q in fresh][:10], filled=len(values),
                  claude=claude)
        waiting = []
        if values:
            try:
                waiting += list(session.fill_more(slot.job_id, dataclasses.replace(plan, known={}), values) or [])
            except Exception as e:
                waiting.append(f"Couldn't fill the questions that appeared after your answers: {e}")
            slot.prefilled.update(values)
            slot.typed = {**slot.typed, **values}
        for q in fresh:
            if q.field.selector not in values:
                waiting.append(f"“{q.field.label}” appeared after your answers. Answer it here, then Save again.")
            elif claude and not (q.lookup is not None and q.lookup.auto):
                waiting.append(f"Claude filled “{q.field.label}”, which appeared after your answers. "
                               "Check it, then Save again.")
        return waiting

    def _carry_forward(self, exclude: int) -> None:
        """Re-check other ready forms against answer memory (no Claude) and type in what is now known."""
        with self._cond:
            others = [s for s in self._slots if s.state == "ready" and s.job_id != exclude]
        for s in others:
            changed = False
            for q in s.plan.questions:
                if q.no_memory:
                    continue
                fresh = no_ai_lookup(q.text, q.field.field_type)
                held = q.fitted_from or (q.lookup.answer if q.lookup else None)
                if fresh.question_id and (q.lookup is None or fresh.answer != held
                                          or fresh.question_id != q.lookup.question_id):
                    q.lookup, q.fitted_from = fresh, None
                    filler.fit_lookup(q, self._pick)
                    changed = True
            if not changed:
                continue
            values = filler.prefill_values(s.plan)
            diff = {k: v for k, v in values.items() if s.prefilled.get(k) != v and k not in s.plan.known}
            if not diff:
                continue
            try:
                fields = [q.field for q in s.plan.questions if q.field.selector in diff]
                now = self._session().read_job(s.job_id, fields)
                diff = {k: v for k, v in diff.items()  # never type over what C typed in that tab
                        if _norm(now.get(k)) in ("", _norm(s.prefilled.get(k)))}
                if diff:
                    self._session().prefill_job(s.job_id, dataclasses.replace(s.plan, known={}), diff, None)
                    s.prefilled.update(diff)
            except Exception as e:
                self._fail(s, str(e))


_lock = threading.Lock()
_current: Run | None = None


def current() -> Run | None:
    return _current


def start_run(size, next_job, lookup, profile, resume_path, session=None, queue=None, interpret=None,
              picker=None) -> Run:
    global _current
    with _lock:
        if _current is not None and _current.active:
            raise RunBusy("A run is already going. Finish or stop it on the Review page first.")
        if _current is not None:
            _current.close()
        _current = Run(size, next_job, lookup, profile, resume_path, session, queue, interpret, picker).start()
        return _current


def close() -> None:
    global _current
    with _lock:
        if _current is not None:
            _current.close()
        _current = None
