"""Repeatable Education and Work Experience sections, filled from the experience library.

Pure helpers first (dates, degree titles, matching, which entries), then the browser part (find the sections,
press Add, fill each entry block).
"""
import re
from dataclasses import dataclass, field

MONTHS = {m: i + 1 for i, m in enumerate(
    ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"])}


def parse_month_year(text: str) -> tuple[int | None, int | None, bool]:
    """(month, year, present) from resume dates: "May 2026", "05/2026", "2026-05", "2026", "Present"."""
    t = (text or "").strip().lower()
    if not t:
        return None, None, False
    if re.search(r"\b(present|current|now|ongoing)\b", t):
        return None, None, True
    m = re.search(r"\b(\d{4})-(\d{1,2})\b", t)
    if m:
        return int(m.group(2)), int(m.group(1)), False
    m = re.search(r"\b(\d{1,2})/(\d{4})\b", t)
    if m:
        return int(m.group(1)), int(m.group(2)), False
    year = re.search(r"\b(19|20)\d{2}\b", t)
    month = next((n for name, n in MONTHS.items() if re.search(rf"\b{name}[a-z]*\.?", t)), None)
    return (month if year else None), (int(year.group(0)) if year else None), False


_DEGREE = re.compile(
    r"^\s*((?:bachelor|master|doctor|associate)(?:'?s)?(?: of [a-z]+(?: (?!in\b|of\b)[a-z]+(?=\s+in\b))?)?|"
    r"ph\.?\s?d\.?|m\.?\s?b\.?\s?a\.?|[bma]\.?\s?[sa]\.?(?:\s?e\.?)?|b\.?\s?eng\.?|m\.?\s?eng\.?)(?=[\s,]|$)", re.I)


def split_degree(title: str) -> tuple[str, str]:
    """("B.S.", "Computer Science") from "B.S. Computer Science"; ("", title) when no degree word leads."""
    t = (title or "").strip()
    m = _DEGREE.match(t)
    if not m:
        return "", t
    degree = m.group(1).strip()
    rest = re.sub(r"^[\s,:-]*(?:in|of)?\s+", "", t[m.end():]).strip(" ,")
    return degree, rest


_ABBR = {"eng": "engineering", "engr": "engineering", "sw": "software", "univ": "university", "dev": "developer",
         "mgr": "manager", "intl": "international", "corp": "", "inc": "", "llc": "", "co": "", "the": "",
         "of": "", "at": "", "and": ""}


def _words(s: str) -> set[str]:
    out = set()
    for w in re.findall(r"[a-z0-9]+", (s or "").lower().replace(".", "")):
        w = _ABBR.get(w, w)
        if w:
            out.add(w)
    return out


def similarity(a: str, b: str) -> float:
    """Shared words over the larger word set, with common abbreviations expanded (0..1)."""
    A, B = _words(a), _words(b)
    if not A or not B:
        return 0.0
    return len(A & B) / max(len(A), len(B))


MATCH = 0.6


@dataclass
class Entry:
    kind: str                 # "education" or "work"
    values: dict              # education: school, degree, field, gpa, start, end; work: title, company, location,
    present: bool = False     #   start, end, description
    label: str = ""           # shown on the Review page
    note: str | None = None   # e.g. Company was set to "Personal Project"
    id: int | None = None


def _bullets(b) -> str:
    if isinstance(b, (list, tuple)):
        return "\n".join(x for x in b if x)
    return (b or "").strip()


def _education(e) -> Entry:
    degree, fld = (e["degree"] or "").strip(), (e["field_of_study"] or "").strip()
    if not degree and not fld:
        degree, fld = split_degree(e["title"])
    v = {"school": e["org"] or "", "degree": degree, "field": fld, "gpa": (e["gpa"] or "").strip(),
         "start": e["start"] or "", "end": e["end"] or ""}
    when = "–".join(x for x in (e["start"], e["end"]) if x)
    return Entry("education", v, False, ", ".join(x for x in (e["title"], e["org"], when) if x), id=e["id"])


def _work(e) -> Entry:
    note = None
    company = e["org"] or ""
    if not company and e["kind"] in ("project", "leadership"):
        company = "Personal Project" if e["kind"] == "project" else e["title"]
        note = f"Company set to “{company}” for “{e['title']}” (it has no organization)."
    v = {"title": e["title"] or "", "company": company, "location": (e["location"] or "").strip(),
         "start": e["start"] or "", "end": e["end"] or "", "description": _bullets(e["bullets"])}
    present = parse_month_year(e["end"] or "")[2]
    when = "–".join(x for x in (e["start"], e["end"]) if x)
    return Entry("work", v, present, ", ".join(x for x in (e["title"], company, when) if x), note, e["id"])


def entries_for(exps, extras: set) -> tuple[list[Entry], list[Entry], list[dict]]:
    """(education, work, offerable extras) from library rows on the resume. Work = jobs + ticked extras."""
    rows = [dict(e) for e in exps if e["on_resume"]]
    for r in rows:
        for k in ("degree", "field_of_study", "gpa", "location"):
            r.setdefault(k, "")
    edu = [_education(e) for e in rows if e["kind"] == "education"]
    work = [_work(e) for e in rows if e["kind"] == "work"]
    offer = [e for e in rows if e["kind"] in ("project", "leadership")]
    work += [_work(e) for e in offer if e["id"] in extras]
    return edu, work, offer
