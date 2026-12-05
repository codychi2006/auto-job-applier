"""All Claude calls. Each returns a validated Pydantic object or raises AIRefused/AIError."""
import re

from . import db
from .ai_models import (CoverLetter, DraftAnswer, ExtractedLibrary, FitScore, QuestionKind,
                        QuestionMatch, ResumeFeedback)
from .config import MODEL


class AIError(Exception):
    pass


class AIRefused(AIError):
    pass


HONESTY = ("Only state facts that appear in the candidate's resume or experience library. "
           "Never invent employers, titles, dates, numbers, skills or achievements. "
           "If something would help but the candidate hasn't done it, it is not a fact about them.")

_client = None


def get_client():
    global _client
    if _client is None:
        import anthropic
        _client = anthropic.Anthropic()
    return _client


def _call(output_format, instructions: str, user: str, context: str = "", client=None, max_tokens=16000):
    client = client or get_client()
    system = [{"type": "text", "text": instructions}]
    if context:
        system.append({"type": "text", "text": context, "cache_control": {"type": "ephemeral"}})
    resp = client.beta.messages.parse(
        model=MODEL, max_tokens=max_tokens,
        thinking={"type": "adaptive"},
        betas=["server-side-fallback-2026-07-01"], fallbacks="default",
        system=system, messages=[{"role": "user", "content": user}],
        output_format=output_format,
    )
    if resp.stop_reason == "refusal":
        d = getattr(resp, "stop_details", None)
        raise AIRefused(f"Claude declined this request ({getattr(d, 'category', None) or 'policy'}).")
    if resp.stop_reason == "max_tokens" or resp.parsed_output is None:
        raise AIError("Claude's answer was cut off or unreadable; try again.")
    return resp.parsed_output


def _job_text(job) -> str:
    return (f"Title: {job['title']}\nCompany: {job['company']}\nLocation: {job['location']}\n\n"
            f"Description:\n{job['description'] or '(no description available)'}")


def _library_text(library) -> str:
    if not library:
        return "(experience library is empty)"
    lines = []
    for e in library:
        flag = "on resume" if e["on_resume"] else "NOT on current resume"
        lines.append(f"[id {e['id']}] {e['kind']}: {e['title']} — {e['org'] or ''} ({e['start'] or ''}–{e['end'] or ''}) "
                     f"[{flag}]\n  bullets: {e['bullets'] or ''}\n  skills: {e['skills'] or ''}")
    return "\n".join(lines)


# ---- fit scoring ----
SCORE_INSTRUCTIONS = ("You score how well a candidate fits a job, 0-100. 80+ = strong match on most requirements; "
                      "50-79 = plausible with gaps; below 50 = poor fit. Give a one-sentence reason and list the "
                      "most important requirements the resume does not show (max 5).")


def score_fit(job, resume_text: str, client=None) -> FitScore:
    return _call(FitScore, SCORE_INSTRUCTIONS, _job_text(job), f"Candidate resume:\n{resume_text}",
                 client=client, max_tokens=4000)


def score_new_jobs(job_ids: list[int], client=None) -> int:
    resume = db.get_resume()
    if not resume:
        return 0
    cap = int(db.get_setting("score_cap", "50") or 50)
    done, failures_in_a_row = 0, 0
    for jid in job_ids:
        if done >= cap:
            break
        job = db.get_job(jid)
        if not job or job["scored_resume_id"] == resume["id"]:
            continue
        try:
            fit = score_fit(job, resume["text"], client=client)
        except AIRefused:
            db.update_job(jid, fit_summary="Scoring declined by Claude", scored_resume_id=resume["id"])
            continue
        except Exception as e:  # rate limit, overload, network: skip this job, keep going
            failures_in_a_row += 1
            if failures_in_a_row >= 3:
                raise AIError(f"Scoring stopped after repeated errors ({e.__class__.__name__}: {e}). "
                              f"{done} jobs scored.") from e
            continue
        failures_in_a_row = 0
        summary = fit.reason + (f" Missing: {', '.join(fit.missing)}." if fit.missing else "")
        db.update_job(jid, fit_score=fit.score, fit_summary=summary, scored_resume_id=resume["id"])
        done += 1
    return done


# ---- resume feedback ----
FEEDBACK_INSTRUCTIONS = (
    "You are a blunt, practical resume coach. Compare the resume to the target job (or, with no job, to strong "
    "resumes in the candidate's field) and return:\n"
    "- cut: bullets to remove, quoted exactly, with why.\n"
    "- replace: weak bullets (quoted exactly) and a stronger rewrite of the same facts.\n"
    "- add: items from the experience library that belong on this resume; set experience_id to the library id and "
    "say which section.\n"
    "- grow: concrete things the candidate could go do to close real gaps for this job (a project to build, a "
    "certification, a course, a tool to learn), with effort.\n"
    "- summary: two sentences on the biggest change to make.\n" + HONESTY +
    " Anything the candidate hasn't done belongs only in grow.")


def resume_feedback(job, resume_text: str, library, client=None) -> ResumeFeedback:
    target = _job_text(job) if job else "No specific job: give general feedback."
    user = f"Target:\n{target}\n\nExperience library:\n{_library_text(library)}"
    return _call(ResumeFeedback, FEEDBACK_INSTRUCTIONS, user, f"Current resume:\n{resume_text}", client=client)


# ---- cover letter ----
def cover_letter(job, resume_text: str, library, profile: dict, client=None) -> CoverLetter:
    name = f"{profile.get('first_name', '')} {profile.get('last_name', '')}".strip()
    instr = ("Write a concise cover letter (250-350 words) in a warm, specific, non-generic voice. Connect 2-3 of the "
             "candidate's real experiences to the job's needs. No placeholders except the date line. " + HONESTY)
    user = f"Job:\n{_job_text(job)}\n\nCandidate name: {name}\n\nExperience library:\n{_library_text(library)}"
    return _call(CoverLetter, instr, user, f"Resume:\n{resume_text}", client=client)


# ---- experience library extraction ----
def extract_library(resume_text: str, client=None) -> ExtractedLibrary:
    instr = ("Split this resume into separate experience entries (each job, project, education entry, leadership role; "
             "group skills into one 'skill' entry). Copy bullets verbatim. Use '' for unknown fields.")
    return _call(ExtractedLibrary, instr, resume_text, client=client)


# ---- application questions ----
_WRITING = re.compile(r"\b(why|describe|explain|tell us|tell me|share|what makes|how would you|how have you|"
                      r"cover letter|essay|in your own words|anything else)\b", re.I)


def classify_question(text: str, field_type: str, client=None) -> str:
    if field_type in ("select", "radio", "checkbox", "number", "date", "email", "tel", "url", "file"):
        return "short"
    if _WRITING.search(text):
        return "writing"
    if field_type != "textarea":
        return "short"
    out = _call(QuestionKind, "Classify a job-application question: 'short' if it has a factual one-line answer "
                "(a name, number, yes/no, link, list), 'writing' if it needs a written paragraph.",
                text, client=client, max_tokens=2000)
    return out.kind


def match_question(text: str, candidates, client=None) -> int | None:
    if not candidates:
        return None
    listing = "\n".join(f"[{c['id']}] {c['text']}" for c in candidates)
    out = _call(QuestionMatch, "Decide whether a new job-application question asks the same thing as one of the saved "
                "questions, so the same answer would be correct. Return its id, or null if none is the same.",
                f"New question: {text}\n\nSaved questions:\n{listing}", client=client, max_tokens=2000)
    ids = {c["id"] for c in candidates}
    return out.match_id if out.match_id in ids else None


def draft_answer(question: str, job, resume_text: str, library, client=None) -> DraftAnswer:
    instr = ("Draft an answer to a job-application question in the candidate's voice, 80-200 words unless the "
             "question implies otherwise. List the library ids you drew on. " + HONESTY)
    user = f"Question: {question}\n\nJob:\n{_job_text(job)}\n\nExperience library:\n{_library_text(library)}"
    return _call(DraftAnswer, instr, user, f"Resume:\n{resume_text}", client=client)
