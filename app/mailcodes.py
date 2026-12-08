"""Read a verification code or link that a job site emailed to C, from their Gmail (IMAP with an app password).

Read-only: the mailbox is opened read-only and messages are read with BODY.PEEK, so nothing is marked read, moved or
deleted. The app password, the codes and the links' query strings are never logged or shown; errors from Gmail are
passed on with the password masked out. No Claude call: codes and links are found with rules.
"""
import email
import email.policy
import email.utils
import imaplib
import re
import time
from dataclasses import dataclass
from urllib.parse import urlsplit

from bs4 import BeautifulSoup

CODE_KEY = "email_code"  # in a remembered page's fills: "type the emailed code here"
HOST, PORT = "imap.gmail.com", 993
MAILBOX = '"[Gmail]/All Mail"'  # all mail but Spam and Trash, whichever tab or label Gmail put it in
WAIT_S, POLL_S, SLACK_S = 120, 5, 60

_GENERIC = {"www", "jobs", "job", "careers", "career", "apply", "boards", "board", "hire", "hiring", "recruiting",
            "myworkdayjobs", "myworkday", "workday", "greenhouse", "lever", "ashbyhq", "smartrecruiters", "icims",
            "taleo", "jobvite", "workable", "bamboohr", "com", "org", "net", "edu", "io", "co", "us", "en"}
_CODE_WORDS = re.compile(r"\b(code|verification|verify|one[- ]time|passcode|otp|pin)\b", re.I)
_TOKEN = re.compile(r"(?<![\w-])(\d{3}[ -]\d{3}|[A-Za-z0-9]{4,8})(?![\w-])")
_GOOD = re.compile(r"verif|confirm|activat|validat", re.I)
_BAD = re.compile(r"unsubscribe|not[- _]?(you|me)|privacy|preferences|opt[- _]?out|report|terms", re.I)
_URL = re.compile(r"https?://[^\s<>\"')\]]+")


class MailError(Exception):
    """Gmail refused or failed; the message never holds the password."""


@dataclass
class Found:
    code: str | None
    link: str | None
    sender: str  # the sender's domain


def _settings() -> tuple[str, str]:
    from . import db
    return db.get_setting("gmail_address", "").strip(), db.get_setting("gmail_app_password", "")


def configured() -> bool:
    address, pw = _settings()
    return bool(address and pw)


def _mask(text: str, pw: str) -> str:
    for part in sorted({pw, pw.replace(" ", ""), *pw.split()}, key=len, reverse=True):
        if len(part) >= 3:
            text = text.replace(part, "****")
    return text


def _default_imap():
    return imaplib.IMAP4_SSL(HOST, PORT, timeout=30)


def _connect(address, pw, imap):
    try:
        conn = (imap or _default_imap)()
        conn.login(address, pw.replace(" ", ""))
        return conn
    except Exception as e:
        msg = e.args[0] if getattr(e, "args", None) else str(e)
        if isinstance(msg, bytes):
            msg = msg.decode("utf-8", "replace")
        raise MailError("Gmail refused the sign-in: " + _mask(str(msg), pw)) from None


def test_connection(address: str | None = None, password: str | None = None, imap=None) -> str | None:
    """None when the app can sign in to Gmail and open the mailbox, else what went wrong (password masked)."""
    saved_address, saved_pw = _settings()
    address, password = address or saved_address, password or saved_pw
    if not (address and password):
        return "Enter your Gmail address and app password first."
    try:
        conn = _connect(address, password, imap)
    except MailError as e:
        return str(e)
    try:
        conn.select(MAILBOX, readonly=True)
    except Exception as e:
        return "Signed in, but couldn't open your mail: " + _mask(str(e), password)
    finally:
        try:
            conn.logout()
        except Exception:
            pass
    return None


# ---- finding the code / link in a message ----
def extract_code(text: str) -> str | None:
    """A 4 to 8 character code with a digit in it, shortly after a word like 'code' or 'verification'."""
    for m in _CODE_WORDS.finditer(text or ""):
        window = text[m.end():m.end() + 60]
        for t in _TOKEN.finditer(window):
            token = t.group(1)
            if any(c.isdigit() for c in token) and (token.isdigit() or token.isupper() or not token.isalpha()):
                code = re.sub(r"[ -]", "", token)
                if code.isdigit() and len(code) == 4 and code[:2] in ("19", "20"):
                    continue  # a year
                if not code.isdigit() and code != code.upper():
                    continue  # mixed-case words with digits are rarely codes
                return code
    return None


def _domain(host: str) -> str:
    parts = (host or "").lower().strip(".").split(".")
    return ".".join(parts[-2:]) if len(parts) >= 2 else (host or "").lower()


def extract_link(html: str, text: str, domains: set[str]) -> str | None:
    """The verify / confirm / activate link on one of the domains (never unsubscribe, 'not you' and the like)."""
    links = []
    if html:
        for a in BeautifulSoup(html, "html.parser").find_all("a", href=True):
            links.append((a["href"].strip(), a.get_text(" ", strip=True)))
    for u in _URL.findall(text or ""):
        links.append((u.rstrip(".,;"), ""))
    wanted = {_domain(d) for d in domains if d}
    for href, label in links:
        host = urlsplit(href).hostname or ""
        if not href.startswith(("http://", "https://")) or _domain(host) not in wanted:
            continue
        if _BAD.search(href) or _BAD.search(label):
            continue
        if _GOOD.search(urlsplit(href).path + " " + urlsplit(href).query) or _GOOD.search(label):
            return href
    return None


def company(host: str) -> str | None:
    for label in (host or "").lower().split("."):
        if len(label) >= 3 and label not in _GENERIC and not re.fullmatch(r"wd\d+", label):
            return label
    return None


def site_matches(host: str, sender: str, text: str) -> bool:
    """Is this email from the site the application is on (same domain, or names the company)?"""
    if sender and _domain(sender) == _domain(host):
        return True
    name = company(host)
    return bool(name and re.search(rf"\b{re.escape(name)}\b", text or "", re.I))


def _parse(raw: bytes) -> tuple[str, str, str, str]:
    """(sender domain, text for matching, plain text, html)."""
    msg = email.message_from_bytes(raw, policy=email.policy.default)
    name, addr = email.utils.parseaddr(str(msg.get("From", "")))
    plain = html = ""
    for part in msg.walk():
        if part.is_multipart() or part.get_content_disposition() == "attachment":
            continue
        try:
            body = part.get_content()
        except Exception:
            continue
        if part.get_content_type() == "text/plain" and not plain:
            plain = str(body)
        elif part.get_content_type() == "text/html" and not html:
            html = str(body)
    if not plain and html:
        plain = BeautifulSoup(html, "html.parser").get_text("\n")
    sender = addr.rsplit("@", 1)[-1].lower() if "@" in addr else ""
    return sender, f"{name}\n{msg.get('Subject', '')}\n{plain}", plain, html


def _since_date(t: float) -> str:
    g = time.gmtime(t - 86400)  # a day early: SINCE is by date in the server's time zone
    months = "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split()
    return f"{g.tm_mday:02d}-{months[g.tm_mon - 1]}-{g.tm_year}"


def _look(conn, host, since, want, seen) -> Found | None:
    conn.select(MAILBOX, readonly=True)  # again each time, so new mail shows up
    _, data = conn.search(None, "SINCE", _since_date(since))
    nums = (data[0] or b"").split() if data else []
    found = []  # (received, matches the site, Found), newest first
    for num in reversed(nums):
        if num not in seen:
            _, parts = conn.fetch(num, "(INTERNALDATE BODY.PEEK[])")
            head, raw = next(((p[0], p[1]) for p in parts if isinstance(p, tuple)), (b"", b""))
            stamp = imaplib.Internaldate2tuple(head)
            received = time.mktime(stamp) if stamp else 0.0
            if received < since - SLACK_S:
                seen[num] = None
                break  # older mail from here on
            sender, text, plain, html = _parse(raw)
            domains = {sender, _domain(host)}
            got = Found(extract_code(text) if want == "code" else None,
                        extract_link(html, plain, domains) if want == "link" else None, sender)
            seen[num] = (received, site_matches(host, sender, text), got) if (got.code or got.link) else None
        if seen[num] is not None:
            found.append(seen[num])
    found.sort(key=lambda f: f[0], reverse=True)
    for _, match, got in found:
        if match:
            return got
    return found[0][2] if len(found) == 1 else None


def fetch(host: str, since: float, want: str = "code", timeout_s=WAIT_S, poll_s=POLL_S, imap=None,
          sleep=time.sleep, clock=time.time) -> Found | None:
    """Wait up to timeout_s for an email received after `since` (minus SLACK_S) with a code (want="code") or a
    verification link (want="link") for the site at `host`. The newest email from the site wins; an email that
    doesn't name the site is used only when it is the only one with a code. None when not set up or nothing came."""
    if not configured():
        return None
    address, pw = _settings()
    conn = _connect(address, pw, imap)
    seen: dict = {}
    end = clock() + timeout_s
    try:
        while True:
            try:
                got = _look(conn, host, since, want, seen)
            except MailError:
                raise
            except Exception as e:
                raise MailError("Couldn't read your mail: " + _mask(str(e), pw)) from None
            if got is not None:
                return got
            if clock() >= end:
                return None
            sleep(poll_s)
    finally:
        try:
            conn.logout()
        except Exception:
            pass
