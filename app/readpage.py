"""Claude's page read merged into the fill plan: rules first, Claude fills the rest.

Pure (no browser): which rules stand behind each planned answer (refs_for), how they show in the page outline
(notes_for), and merge(), which checks each of Claude's items, adds the questions the scan missed, flags guesses,
and turns Claude's disagreements with rules it made into a site exception or an in-place replacement.
"""
import dataclasses
import re
from dataclasses import dataclass, field as dfield
from typing import Literal

from . import answers, db, filler, privacy, rules
from .answers import Lookup
from .pagemap import field_for

MAX_ROUNDS = 3
SHARED_KEYS = ("school", "degree", "major", "grad_date", "gpa")  # Profile values Claude may see; others: key only


@dataclass
class RuleRef:
    kind: str    # profile | profile_map | saved_answer | question_match | choice_match | reading | exception
    key: str
    owner: Literal["you", "claude"]


@dataclass
class Merge:
    new: list = dfield(default_factory=list)       # PlanQuestion added for controls the scan missed
    refused: list = dfield(default_factory=list)   # question texts whose item failed a safety check
    changes: list = dfield(default_factory=list)   # "question: reason" for each rule Claude changed
    notes: int = 0                                  # disagreements with your answers (note only)
    guesses: int = 0


def profile_key(label: str) -> str | None:
    """Which Profile detail the app's label map fills this label with."""
    for key, pats in filler.PROFILE_MAP.items():
        if any(re.search(p, label or "", re.I) for p in pats):
            return key.lstrip("_")
    return None


def refs_for(q) -> list:
    """The rules behind a planned question's answer."""
    out, lk = [], q.lookup
    if lk is not None and lk.question_id:
        out.append(RuleRef("saved_answer", str(lk.question_id), "you"))
        row = answers.get(lk.question_id)
        if row is not None and row["norm_text"] != answers.normalize(q.text):
            out.append(RuleRef("question_match", answers.normalize(q.text), "claude"))
    if q.fitted_from and q.field.options:
        na, sig = rules._norm(q.fitted_from), rules.options_sig(q.field.options)
        with db.db() as c:  # the same-meaning match, or the closest choice on a "How did you hear" list
            hit = c.execute("SELECT strict FROM choice_matches WHERE norm_answer=? AND options_sig=? AND strict IN (0, ?) "
                            "ORDER BY choice IS ? DESC, strict", (na, sig, rules.CLOSEST, lk.answer if lk else None)).fetchone()
        if hit:
            out.append(RuleRef("choice_match", f"{na}|{sig}|{hit['strict']}", "claude"))
    if q.from_profile:
        k = profile_key(q.field.label) or ""
        out += [RuleRef("profile", k, "you"), RuleRef("profile_map", k, "claude")]
    if q.ask:
        out.append(RuleRef("reading", answers.normalize(q.field.label if q.field.labelled else (q.field.context or "")[:200]
                                                          or q.field.label), "claude"))
    return out


def _known_refs(f) -> list:
    k = profile_key(f.label) or ""
    return [RuleRef("profile", k, "you"), RuleRef("profile_map", k, "claude")]


def notes_for(plan, links: dict) -> dict:
    """Map control id -> what the rules already put there, for the outline. Contact details show no value."""
    notes = {}
    for f in plan.known_fields:
        cid = links.get(f.selector)
        if not cid:
            continue
        k = profile_key(f.label) or "detail"
        val = plan.known.get(f.selector, "")
        notes[cid] = f"rule: your Profile {k}" + (f' "{val}"' if k in SHARED_KEYS else "")
    for q in plan.questions:
        cid = links.get(q.field.selector)
        if not cid:
            continue
        if q.not_question:
            notes[cid] = "rule: not a question (skipped)"
            continue
        lk = q.lookup
        if lk is None or not lk.answer:
            continue
        if privacy.sensitive(q.text) or privacy.sensitive(q.field.label):
            notes[cid] = "rule: your saved answer (private: the app fills it, never shown to Claude)"
            continue
        kinds = {r.kind for r in (q.refs or refs_for(q))}
        if "exception" in kinds:
            notes[cid] = f'rule: Claude-made rule for this site "{lk.answer}"'
        elif "choice_match" in kinds:
            notes[cid] = f'rule: your saved answer "{q.fitted_from}", matched by Claude to the choice "{lk.answer}"'
        elif "question_match" in kinds:
            row = answers.get(lk.question_id)
            notes[cid] = f'rule: your saved answer to "{row["text"] if row else "a similar question"}": "{lk.answer}"'
        elif q.from_profile:
            notes[cid] = f'rule: your Profile, matched by Claude to the choice "{lk.answer}"'
        else:
            notes[cid] = f'rule: your saved answer "{lk.answer}"'
    return notes


def _value(it, c, profile) -> str | None:
    """The item's answer, or None when it fails a check."""
    if it.profile_key:
        v = (profile or {}).get(it.profile_key)
        return v.strip() if isinstance(v, str) and v.strip() else None
    v = (it.value or "").strip()
    if not v:
        return None
    if it.do in ("choose", "press") and c.options and v not in c.options:
        return None
    if it.do == "tick" and c.options and any(x.strip() not in c.options for x in v.split(filler.MULTI_SEP.strip()) if x.strip()):
        return None
    if it.do == "press" and filler.is_final_text(v):
        return None
    return v


def _apply(q, value, source, note, trusted: bool) -> None:
    lk = q.lookup or Lookup(None, "short", None, False)
    guess = not trusted
    q.lookup = dataclasses.replace(lk, answer=value, auto=not guess)
    if guess:
        q.guess_note = note or "Claude's guess"


def merge(plan, read, pm, links: dict, profile: dict, host: str, saved=(), suspicious: bool = False) -> Merge:
    """Merge Claude's read into plan (in place). links: scanned field selector -> map control id. saved: your saved
    short answers. Only a Profile detail named by key, or one of your saved answers, is trusted; anything else
    Claude answers is its guess. suspicious: the page or posting tried to instruct AI tools, so Claude's
    disagreements only become notes and never change a rule."""
    saved = {(a or "").strip().lower() for a in saved or ()}
    out = Merge()
    by_id = {}
    for q in plan.questions:
        if q.field.selector in links:
            by_id.setdefault(links[q.field.selector], ("q", q))
    for f in plan.known_fields:
        if f.selector in links:
            by_id.setdefault(links[f.selector], ("known", f))
    for f in plan.already:
        if f.selector in links:
            by_id.setdefault(links[f.selector], ("already", f))
    done = set()
    for it in read.items:
        if not it.controls:
            continue
        cid = it.controls[0]
        c = pm.controls.get(cid)
        if c is None:
            out.refused.append(it.question)
            continue
        if cid in done:
            continue
        done.add(cid)
        where, obj = by_id.get(cid, (None, None))
        if where == "known":
            continue  # a rule answers it
        if where == "q" and obj.lookup is not None and obj.lookup.answer:
            continue  # the rule's answer wins unless Claude says why (a disagree entry)
        if it.do == "ask":  # optional, but yours to answer: shown on Review and the page waits
            if where == "q":
                obj.ask_you = True
            elif where is None and not c.filled and c.kind != "file":
                nq = filler.PlanQuestion(field_for(c), Lookup(None, "short", None, False), from_read=True, ask_you=True)
                nq.ask = it.question if it.question != c.label else ""
                plan.questions.append(nq)
                out.new.append(nq)
            continue
        if it.do == "skip":
            if where == "q":
                obj.not_question = obj.no_memory = True
            elif where is None:
                nq = filler.PlanQuestion(field_for(c), Lookup(None, "short", None, False), no_memory=True,
                                         not_question=True, from_read=True)
                plan.questions.append(nq)
            continue
        if where == "already" or (where is None and c.filled) or c.kind == "file":
            continue  # never type over what the site filled, never upload: left as it is, quietly
        if it.source == "essay":
            if where == "q":
                obj.draft = True
                obj.lookup = dataclasses.replace(obj.lookup or Lookup(None, "writing", None, False), kind="writing")
            else:
                nq = filler.PlanQuestion(field_for(c), Lookup(None, "writing", None, False), from_read=True, draft=True)
                nq.ask = it.question if it.question != c.label else ""
                plan.questions.append(nq)
                out.new.append(nq)
            continue
        value = _value(it, c, profile)
        if value is None:
            out.refused.append(it.question)
            continue
        if where == "q":
            q = obj
        else:
            q = filler.PlanQuestion(field_for(c), Lookup(None, "short", None, False), from_read=True,
                                    no_memory=not c.label)
            q.ask = it.question if it.question != c.label else ""
            plan.questions.append(q)
            out.new.append(q)
        trusted = (it.source == "profile" and bool(it.profile_key)) or \
            (it.source == "saved" and value.strip().lower() in saved)
        _apply(q, value, it.source, it.note, trusted)
        if q.guess_note:
            out.guesses += 1
    for d in read.disagree:
        _disagree(plan, d, by_id, profile, host, out, suspicious)
    return out


def _claude_ref(refs, d):
    owned = [r for r in refs if r.owner == "claude"]
    if d.better_kind == "reading":
        return next((r for r in owned if r.kind == "reading"), None)
    for kind in ("choice_match", "question_match", "profile_map", "reading", "exception"):
        r = next((r for r in owned if r.kind == kind), None)
        if r and not (kind == "reading" and d.better_kind not in ("skip", "reading")):
            return r
    return None


def _disagree(plan, d, by_id, profile, host, out, suspicious: bool = False) -> None:
    where, obj = by_id.get(d.control, (None, None))
    if where not in ("q", "known"):
        return
    if where == "known":
        f = obj
        refs, text, current = _known_refs(f), f.label, plan.known.get(f.selector, "")
    else:
        if obj.lookup is None:
            obj.lookup = Lookup(None, "short", None, False)
        refs, text, current = obj.refs or refs_for(obj), obj.text, obj.lookup.answer
    better = d.better
    if d.better_kind == "profile_key":
        better = (profile or {}).get(d.better, "") or ""
    ref = _claude_ref(refs, d) if d.about == "match" and not suspicious else None
    if ref is None:  # your answer, or Claude doubts the value itself: a note, nothing changes
        q = obj if where == "q" else _promote(plan, f, current)
        q.claude_note = f"Claude thinks: {better or 'this needs no answer'} — {d.reason}"
        q.claude_better = better
        q.lookup = dataclasses.replace(q.lookup, auto=False)
        out.notes += 1
        return
    replaced = d.scope == "this_question_everywhere" and ref.kind != "exception" and \
        rules.replace_rule(ref.kind, ref.key, d.better, d.better_kind, d.reason)
    if not replaced:
        rules.save_exception(host, text, ref.kind, d.better, d.better_kind, d.reason)
    q = obj if where == "q" else _promote(plan, f, current)
    if d.better_kind == "skip":
        q.not_question = q.no_memory = True
    elif d.better_kind == "reading":
        q.ask = d.better
    else:
        q.lookup = dataclasses.replace(q.lookup, answer=better or None)
    q.lookup = dataclasses.replace(q.lookup, auto=False)
    q.changed_rule = d.reason
    out.changes.append(f"{text}: {d.reason}")


def _promote(plan, f, value):
    """A Profile-filled field Claude questioned becomes a Review question holding the Profile value."""
    plan.known.pop(f.selector, None)
    if f in plan.known_fields:
        plan.known_fields.remove(f)
    q = filler.PlanQuestion(f, Lookup(None, "short", value or None, False), refs=_known_refs(f), from_profile=True)
    plan.questions.append(q)
    return q
