"""What may not be pushed to the public repo from a Diagnose and fix change.

find() looks at the lines a fix adds for C's own details (name, email, phone, links from the Profile) and for any
40+ characters copied from C's private text (resume, saved answers, the failed page). Made-up test values such as
me@x.com are fine. Reasons never repeat the private value itself.
"""
import re

from . import db
from .privacy import _link_pattern, _phone_pattern

WINDOW = 40


def added_lines(diff: str) -> str:
    """The lines a unified diff adds, without its file headers."""
    return "\n".join(l[1:] for l in (diff or "").splitlines() if l.startswith("+") and not l.startswith("+++"))


def _words(text: str) -> str:
    return " ".join((text or "").split()).lower()


def _windows(text: str):
    """Every WINDOW-character slice of the normalised text that starts at a word."""
    t = _words(text)
    for m in re.finditer(r"(?:^|(?<= ))\S", t):
        s = t[m.start():m.start() + WINDOW]
        if len(s) == WINDOW:
            yield s


def find(added_text: str, profile: dict, private_texts: list) -> list[str]:
    """Reasons the added text can't be pushed; empty when it's clean. private_texts: [(label, text), ...]."""
    p = profile or {}
    text = added_text or ""
    reasons = []
    first, last = (p.get("first_name") or "").strip(), (p.get("last_name") or "").strip()
    if first and last and re.search(r"\b" + re.escape(first) + r"\s+" + re.escape(last) + r"\b", text, re.I):
        reasons.append("It contains your full name.")
    elif len(last) >= 3 and re.search(r"[\"'][^\"'\n]*\b" + re.escape(last) + r"\b[^\"'\n]*[\"']", text):
        reasons.append("It contains your last name.")  # inside a string, as written: "Field" isn't `field =`
    email = (p.get("email") or "").strip()
    if email and email.lower() in text.lower():
        reasons.append("It contains your email address.")
    pat = _phone_pattern(p.get("phone", ""))
    if pat and pat.search(text):
        reasons.append("It contains your phone number.")
    for key, name in (("linkedin", "LinkedIn"), ("github", "GitHub"), ("website", "website")):
        pat = _link_pattern(p.get(key, ""))
        if pat and pat.search(text):
            reasons.append(f"It contains your {name} link.")
    added = _words(text)
    for label, private in private_texts or []:
        if any(w in added for w in _windows(private)):
            reasons.append(f"It copies {WINDOW}+ characters from {label}.")
    return reasons


def private_texts() -> list[tuple[str, str]]:
    """C's private text a fix must not copy: the default resume and every saved answer of 40+ characters."""
    out = []
    r = db.get_resume()
    if r and dict(r).get("text"):
        out.append(("your resume", dict(r)["text"]))
    with db.db() as c:
        for q in c.execute("SELECT answer FROM questions WHERE length(answer) >= ?", (WINDOW,)):
            out.append(("one of your saved answers", q["answer"]))
    return out
