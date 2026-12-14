"""What leaves the computer: personal details are swapped for placeholders before any text goes to Claude.

redact() runs on every Claude call (see ai._call). Demographic / self-identification questions (sensitive()) are
answered only from saved answers on this computer, never shown to Claude with a value."""
import re

_EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
_PHONE = re.compile(r"(?<![\w.])(?:\+?1[\s.-]?)?\(?\d{3}\)?[\s.-]?\d{3}[\s.-]\d{4}(?![\w])")
_LINKS = (("linkedin", "[linkedin]"), ("github", "[github]"), ("website", "[website]"))

_SENSITIVE = re.compile(
    r"\b(gender|sex|pronouns?|race|racial|ethnicity|ethnic|hispanic|latin[oax]|veterans?|military status|"
    r"protected veteran|disabilit(y|ies)|disabled|sexual orientation|lgbt\w*|transgender|gender identity|"
    r"date of birth|birth ?date|age|religion|religious|marital|self[- ]identif\w*)\b", re.I)


MARKERS_NOTE = ("[name], [email], [phone], [linkedin], [github] and [website] in the text are not a placeholder or "
                "a blank: the candidate wrote their real details there, which this app hides before sending. Treat "
                "them as filled in; never flag them or ask the candidate to replace them.")


def sensitive(text: str) -> bool:
    """True for a demographic or voluntary self-identification question (gender, race, veteran, disability...)."""
    return bool(_SENSITIVE.search(text or ""))


def _phone_pattern(phone: str):
    digits = re.sub(r"\D", "", phone or "")[-10:]
    if len(digits) < 7:
        return None
    sep = r"[\s.()\-]*"
    return re.compile(r"(?:\+?1" + sep + r")?\(?" + sep.join(digits) + r"(?!\d)")


def _link_pattern(url: str):
    core = re.sub(r"^(https?://)?(www\.)?", "", (url or "").strip(), flags=re.I).rstrip("/")
    if len(core) < 4:
        return None
    return re.compile(r"(?:https?://)?(?:www\.)?" + re.escape(core) + r"/?", re.I)


def redact(text: str, profile: dict | None) -> str:
    """text with the Profile's name, email, phone and links (and any other email or phone number) replaced."""
    if not text:
        return text
    p = profile or {}
    for key, mark in _LINKS:
        pat = _link_pattern(p.get(key, ""))
        if pat:
            text = pat.sub(mark, text)
    email = (p.get("email") or "").strip()
    if email:
        text = re.sub(re.escape(email), "[email]", text, flags=re.I)
    text = _EMAIL.sub("[email]", text)
    pat = _phone_pattern(p.get("phone", ""))
    if pat:
        text = pat.sub("[phone]", text)
    text = _PHONE.sub("[phone]", text)
    first, last = (p.get("first_name") or "").strip(), (p.get("last_name") or "").strip()
    if first and last:
        text = re.sub(re.escape(first) + r"\s+" + re.escape(last), "[name]", text, flags=re.I)
    for part in (first, last):
        if len(part) >= 2:
            text = re.sub(r"\b" + re.escape(part) + r"\b", "[name]", text)
    return text


def restore(text: str, profile: dict | None) -> str:
    """Put the candidate's real name back where Claude wrote [name] (cover letters sign off with it)."""
    p = profile or {}
    name = f"{p.get('first_name') or ''} {p.get('last_name') or ''}".strip()
    return text.replace("[name]", name) if name and text else text
