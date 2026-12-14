"""Practice pieces for the Rate writing page: cover letters and answers that Claude writes on purpose at A to F, so
there is enough to grade before many real pieces are saved. The intended level is kept and never shown while grading."""
import random

from .. import ai, db
from . import EvalError
from .bias import pick_jobs

QUESTIONS = ("Why do you want to work here?", "Tell us about a project you're proud of.",
             "Describe a challenge you faced and how you handled it.", "Why are you a good fit for this role?")
LEVELS = ("A", "B", "C", "D", "F")


def plan(n: int, job_ids: list[int], taken: set, rng: random.Random) -> list[tuple]:
    """(kind, job_id, question, level) for n new pieces: levels spread evenly over A-F, in shuffled order."""
    slots = [(jid, q) for jid in job_ids for q in ("Cover letter",) + QUESTIONS if (jid, q) not in taken]
    rng.shuffle(slots)
    levels = [LEVELS[i % len(LEVELS)] for i in range(min(n, len(slots)))]
    rng.shuffle(levels)
    return [("cover_letter" if q == "Cover letter" else "answer", jid, q, lvl) for (jid, q), lvl in zip(slots, levels)]


def generate_writing(n: int = 20, client=None) -> int:
    resume = db.get_resume()
    if not resume:
        raise EvalError("No resume yet: upload your resume on the Resumes page first.")
    job_ids = pick_jobs(max(n, 10))
    if not job_ids:
        raise EvalError("No jobs with a description yet: find some jobs first.")
    taken = {(r["job_id"], r["question"]) for r in db.eval_writing_rows()}
    profile = db.get_profile()
    made = 0
    for kind, jid, question, level in plan(n, job_ids, taken, random.Random()):
        try:
            out = ai.writing_sample(kind, question, db.get_job(jid), resume["text"], level, profile, client=client)
        except ai.AIStop as e:
            raise EvalError(f"Wrote {made} pieces, then stopped: {e}")
        except ai.AIError:
            continue
        made += db.add_eval_writing(kind, jid, question, out.text.strip(), target=level)
    return made
