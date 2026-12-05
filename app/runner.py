"""The rolling run: keeps n applications opened, looked up and prefilled, while C reviews them one at a time.

One worker thread drives the browser (open, prefill). Question lookups run in a thread pool; every Claude call
also passes the app-wide gate in ai._call. Saving a review happens on the request thread.
"""
import dataclasses
import threading
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field as dfield

from . import ai, answers, db, filler

IN_PROGRESS = ("opening", "looking up", "prefilling", "ready", "filling")
PREPARING = ("opening", "looking up", "prefilling")
FINISHED = ("done", "manual", "error")


class RunBusy(Exception):
    pass


@dataclass
class Slot:
    job_id: int
    title: str
    company: str
    state: str = "opening"
    plan: object = None
    prefilled: dict = dfield(default_factory=dict)
    error: str | None = None


def no_ai_lookup(label, ftype):
    return answers.lookup(label, ftype, matcher=lambda t, c: None, classifier=answers.rule_kind)


class Run:
    def __init__(self, size, next_job, lookup, profile, resume_path, session=None):
        self.size = max(1, min(int(size), 10))
        self._next_job = next_job
        self._lookup = lookup
        self._profile = profile
        self._resume_path = resume_path
        self._session = session or (lambda: filler.session())
        self._slots: list[Slot] = []
        self._extra: list = []
        self._to_prefill: list[int] = []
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

    def close(self):
        with self._cond:
            self._closed = True
            self._cond.notify_all()
        self._pool.shutdown(wait=False, cancel_futures=True)

    def add_job(self, job) -> None:
        with self._cond:
            if job["id"] in self.job_ids():
                return
            self._extra.append(job)
            self.exhausted = False
            self._cond.notify_all()

    def job_ids(self) -> set[int]:
        return {s.job_id for s in self._slots} | {j["id"] for j in self._extra}

    def slot(self, job_id) -> Slot | None:
        return next((s for s in self._slots if s.job_id == job_id), None)

    @property
    def active(self) -> bool:
        with self._cond:
            if any(s.state not in FINISHED for s in self._slots):
                return True
            return not (self.stopped or self.exhausted) or bool(self._extra and not self.stopped)

    def snapshot(self) -> dict:
        with self._cond:
            slots = [{"job_id": s.job_id, "title": s.title, "company": s.company, "state": s.state,
                      "error": s.error} for s in self._slots]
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
        return self._next_job(self.job_ids())

    def _work(self):
        while True:
            with self._cond:
                while True:
                    if self._closed:
                        return
                    if self._to_prefill:
                        action, arg = "prefill", self._to_prefill.pop(0)
                        break
                    if not self.stopped and not self.exhausted and self._in_progress() < self.size:
                        job = self._take_next()
                        if job is not None:
                            slot = Slot(job["id"], job["title"], job["company"])
                            self._slots.append(slot)
                            action, arg = "open", (slot, job)
                            break
                        self.exhausted = True
                        continue
                    self._cond.wait(0.5)
            try:
                if action == "open":
                    self._open(*arg)
                else:
                    self._prefill(arg)
            except Exception as e:  # never let one job kill the worker
                self._fail(arg[0] if action == "open" else self.slot(arg), str(e))

    def _fail(self, slot, msg):
        if slot is None:
            return
        with self._cond:
            slot.state, slot.error = "error", msg
            self._cond.notify_all()
        db.update_job(slot.job_id, prep_error=msg)

    def _open(self, slot: Slot, job):
        try:
            fields = self._session().open_job(job)
        except Exception as e:
            return self._fail(slot, f"Couldn't open the application: {e}")
        if fields is None:
            with self._cond:
                slot.state = "manual"
                self._cond.notify_all()
            db.update_job(slot.job_id, apply_mode="manual")
            return
        plan = filler.plan_fill(fields, self._profile(), lambda label, ftype: None)
        slot.plan = plan
        pending = [q for q in plan.questions if not q.no_memory]
        with self._cond:
            slot.state = "looking up"
        if not pending:
            return self._queue_prefill(slot)
        left = [len(pending)]
        lock = threading.Lock()

        def run_one(q):
            try:
                q.lookup = self._lookup_one(q.field.label, q.field.field_type)
            finally:
                with lock:
                    left[0] -= 1
                    last = left[0] == 0
                if last:
                    self._queue_prefill(slot)
        for q in pending:
            self._pool.submit(run_one, q)

    def _lookup_one(self, label, ftype):
        if self._no_ai:
            return no_ai_lookup(label, ftype)
        try:
            return self._lookup(label, ftype)
        except ai.AIStop as e:
            self._no_ai = True
            if not self.notice:
                self.notice = f"{e} Continuing without Claude: only exact matches from your saved answers are used."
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

    def _prefill(self, job_id):
        slot = self.slot(job_id)
        values = filler.prefill_values(slot.plan)
        try:
            self._session().prefill_job(job_id, slot.plan, values, self._resume_path())
        except Exception as e:
            return self._fail(slot, str(e))
        with self._cond:
            slot.prefilled = values
            slot.state = "ready"
            self._cond.notify_all()

    # ---- review ----
    def save_review(self, job_id: int, form: dict, cover_path=None) -> None:
        """Record answers under C's rules, type in what changed, clear skipped prefills C didn't touch."""
        slot = self.slot(job_id)
        if slot is None or slot.plan is None:
            raise KeyError(job_id)
        with self._cond:
            slot.state = "filling"
        plan = slot.plan
        filled, drafted, maybe_clear = {}, set(), []
        for i, q in enumerate(plan.questions):
            key = f"{job_id}_{i}"
            lk = q.lookup
            sel = q.field.selector
            if q.no_memory:
                value = (form.get(f"a_{key}") or "").strip()
                if value and not form.get(f"skip_{key}"):
                    filled[sel] = value
                continue
            if lk.auto:
                filled[sel] = lk.answer
                answers.record(q.field.label, q.field.field_type, lk.answer, "auto", job_id, lk.question_id)
                continue
            if form.get(f"skip_{key}"):
                if lk.question_id:
                    answers.record(q.field.label, q.field.field_type, lk.answer or "", "cancelled", job_id,
                                   lk.question_id)
                if sel in slot.prefilled:
                    maybe_clear.append(q.field)
                continue
            value = (form.get(f"a_{key}") or "").strip()
            if not value:
                if sel in slot.prefilled:
                    maybe_clear.append(q.field)
                continue
            action = "new" if lk.question_id is None else ("confirmed" if value == (lk.answer or "") else "changed")
            answers.record(q.field.label, q.field.field_type, value, action, job_id, lk.question_id, kind=lk.kind)
            filled[sel] = value
            if form.get(f"drafted_{key}"):
                drafted.add(sel)
        session = self._session()
        try:
            if maybe_clear:
                now = session.read_job(job_id, maybe_clear)
                untouched = [f for f in maybe_clear if now.get(f.selector) == slot.prefilled.get(f.selector)]
                if untouched:
                    session.clear_job(job_id, untouched)
            to_fill = {s: v for s, v in filled.items() if slot.prefilled.get(s) != v}
            session.fill_job(job_id, dataclasses.replace(plan, known={}, known_fields=list(plan.known_fields)),
                             to_fill, None, cover_path, drafted)
        except Exception as e:
            self._fail(slot, str(e))
            raise
        db.update_job(job_id, status="ready", prep_error=None)
        with self._cond:
            slot.state = "done"
            self._cond.notify_all()
        self._carry_forward(exclude=job_id)

    def _carry_forward(self, exclude: int) -> None:
        """Re-check other ready forms against answer memory (no Claude) and type in what is now known."""
        with self._cond:
            others = [s for s in self._slots if s.state == "ready" and s.job_id != exclude]
        for s in others:
            changed = False
            for q in s.plan.questions:
                if q.no_memory:
                    continue
                fresh = no_ai_lookup(q.field.label, q.field.field_type)
                if fresh.question_id and (q.lookup is None or fresh.answer != q.lookup.answer
                                          or fresh.question_id != q.lookup.question_id):
                    q.lookup = fresh
                    changed = True
            if not changed:
                continue
            values = filler.prefill_values(s.plan)
            diff = {k: v for k, v in values.items() if s.prefilled.get(k) != v and k not in s.plan.known}
            if diff:
                try:
                    self._session().prefill_job(s.job_id, dataclasses.replace(s.plan, known={}), diff, None)
                    s.prefilled.update(diff)
                except Exception as e:
                    self._fail(s, str(e))


_lock = threading.Lock()
_current: Run | None = None


def current() -> Run | None:
    return _current


def start_run(size, next_job, lookup, profile, resume_path, session=None) -> Run:
    global _current
    with _lock:
        if _current is not None and _current.active:
            raise RunBusy("A run is already going. Finish or stop it on the Review page first.")
        if _current is not None:
            _current.close()
        _current = Run(size, next_job, lookup, profile, resume_path, session).start()
        return _current


def close() -> None:
    global _current
    with _lock:
        if _current is not None:
            _current.close()
        _current = None
