import email.utils
import imaplib
from email.message import EmailMessage

import pytest

from app import mailcodes

T0 = 1_800_000_000.0  # "now" in these tests


def _mail(sender, subject, text, html=None, at=T0):
    m = EmailMessage()
    m["From"], m["Subject"] = sender, subject
    m["Date"] = email.utils.formatdate(at)
    m.set_content(text)
    if html:
        m.add_alternative(html, subtype="html")
    return m.as_bytes(), at


class FakeImap:
    """Stands in for imaplib.IMAP4_SSL: a mailbox of (raw bytes, received time); records every command."""
    def __init__(self, mails, fail_login=None):
        self.mails, self.fail_login, self.cmds = list(mails), fail_login, []

    def login(self, user, pw):
        self.cmds.append(("login", user))
        if self.fail_login:
            raise imaplib.IMAP4.error(self.fail_login)
        return "OK", [b""]

    def select(self, box, readonly=False):
        self.cmds.append(("select", box, readonly))
        return "OK", [str(len(self.mails)).encode()]

    def search(self, charset, *criteria):
        self.cmds.append(("search",) + criteria)
        return "OK", [" ".join(str(i + 1) for i in range(len(self.mails))).encode()]

    def fetch(self, num, spec):
        self.cmds.append(("fetch", num, spec))
        raw, at = self.mails[int(num) - 1]
        date = imaplib.Time2Internaldate(at).encode()
        return "OK", [(b"%s (INTERNALDATE %s BODY[] {%d}" % (num if isinstance(num, bytes) else num.encode(), date,
                                                               len(raw)), raw), b")"]

    def logout(self):
        self.cmds.append(("logout",))

    def __getattr__(self, name):  # anything else (store, expunge, copy...) is a change: record and refuse
        def bad(*a):
            self.cmds.append((name,) + a)
            raise AssertionError(f"{name} called")
        return bad


@pytest.fixture
def gmail(tmp_db):
    tmp_db.set_setting("gmail_address", "me@gmail.com")
    tmp_db.set_setting("gmail_app_password", "abcd efgh ijkl mnop")
    return tmp_db


# ---- codes ----
def test_code_next_to_word():
    assert mailcodes.extract_code("Hi,\nYour verification code is 482913. It expires in 10 minutes.") == "482913"


def test_code_alnum():
    assert mailcodes.extract_code("Use this one-time passcode: K7Q2XZ to continue") == "K7Q2XZ"


def test_code_on_its_own_line_after_word():
    assert mailcodes.extract_code("Enter the code below to verify your email:\n\n  730 114\n\nThanks") == "730114"


def test_code_ignores_years_and_phones():
    assert mailcodes.extract_code("Thanks for applying! © 2026 Acme. Call 631-555-0100 with questions.") is None


def test_code_ignores_plain_words():
    assert mailcodes.extract_code("Your verification code is below. Verification required.") is None


# ---- links ----
HTML = ('<p>Hi</p><a href="https://acme.wd1.myworkdayjobs.com/unsubscribe?u=1">Unsubscribe</a>'
        '<a href="https://acme.wd1.myworkdayjobs.com/en-US/careers/activate/abc123">Verify Account</a>'
        '<a href="https://evil.example.com/verify?x=1">Verify elsewhere</a>')


def test_link_picks_verify_over_unsubscribe():
    got = mailcodes.extract_link(HTML, "", {"myworkdayjobs.com"})
    assert got == "https://acme.wd1.myworkdayjobs.com/en-US/careers/activate/abc123"


def test_link_ignores_other_domains():
    html = '<a href="https://evil.example.com/verify?x=1">Verify your email</a>'
    assert mailcodes.extract_link(html, "", {"myworkdayjobs.com"}) is None


def test_link_from_plain_text():
    text = "Confirm your email: https://jobs.lever.co/confirm-email?token=zz9 \nIgnore if not you."
    assert mailcodes.extract_link("", text, {"lever.co"}) == "https://jobs.lever.co/confirm-email?token=zz9"


def test_link_never_not_you():
    html = '<a href="https://acme.com/not-me?verify=1">Not you? Verify here it was not you</a>'
    assert mailcodes.extract_link(html, "", {"acme.com"}) is None


# ---- which site ----
def test_site_matches_workday_by_company():
    host = "oclc.wd1.myworkdayjobs.com"
    assert mailcodes.site_matches(host, "myworkday.com", "Welcome to OCLC careers. Your code is 1234")
    assert not mailcodes.site_matches(host, "myworkday.com", "Welcome to Acme careers. Your code is 1234")


def test_site_matches_same_domain():
    assert mailcodes.site_matches("careers.acme.com", "mail.acme.com", "anything")


# ---- fetching ----
def _imap(fake):
    return lambda: fake


def test_fetch_newest_matching_after_since(gmail):
    fake = FakeImap([
        _mail("Acme <noreply@acme.com>", "Code", "Your verification code is 111111", at=T0 - 600),
        _mail("Acme <noreply@acme.com>", "Code", "Your verification code is 222222", at=T0 + 5),
        _mail("Other <no@other.com>", "Code", "Your verification code is 333333", at=T0 + 9),
    ])
    got = mailcodes.fetch("careers.acme.com", T0, imap=_imap(fake), sleep=lambda s: None, clock=lambda: T0 + 10)
    assert got.code == "222222" and got.sender == "acme.com"


def test_fetch_only_peeks(gmail):
    fake = FakeImap([_mail("Acme <noreply@acme.com>", "Code", "Your verification code is 222222", at=T0)])
    mailcodes.fetch("careers.acme.com", T0, imap=_imap(fake), sleep=lambda s: None, clock=lambda: T0)
    names = {c[0] for c in fake.cmds}
    assert names <= {"login", "select", "search", "fetch", "logout"}
    assert all("BODY.PEEK[]" in c[2] for c in fake.cmds if c[0] == "fetch")
    assert ("select", '"[Gmail]/All Mail"', True) in fake.cmds


def test_fetch_single_unmatched_verification_mail_is_used(gmail):
    fake = FakeImap([_mail("Careers <no-reply@hiring-platform.io>", "Verify", "Your security code: 9F3K2M", at=T0)])
    got = mailcodes.fetch("jobs.acme.com", T0, imap=_imap(fake), sleep=lambda s: None, clock=lambda: T0)
    assert got.code == "9F3K2M"


def test_fetch_link(gmail):
    fake = FakeImap([_mail("Acme <noreply@acme.com>", "Verify", "Hi", html=HTML.replace(
        "myworkdayjobs.com", "acme.com"), at=T0)])
    got = mailcodes.fetch("acme.wd1.acme.com", T0, want="link", imap=_imap(fake), sleep=lambda s: None,
                          clock=lambda: T0)
    assert got.link == "https://acme.wd1.acme.com/en-US/careers/activate/abc123"


def test_fetch_times_out_none(gmail):
    now = [T0]
    fake = FakeImap([])

    def sleep(s):
        now[0] += s
    got = mailcodes.fetch("careers.acme.com", T0, imap=_imap(fake), sleep=sleep, clock=lambda: now[0])
    assert got is None and now[0] >= T0 + 120


def test_not_configured_does_nothing(tmp_db):
    assert not mailcodes.configured()
    assert mailcodes.fetch("acme.com", T0, imap=lambda: (_ for _ in ()).throw(AssertionError("connected"))) is None


def test_login_error_masks_password(gmail):
    fake = FakeImap([], fail_login="Invalid credentials for me@gmail.com abcd efgh ijkl mnop")
    msg = mailcodes.test_connection(imap=_imap(fake))
    assert msg and "abcd" not in msg and "Invalid credentials" in msg
    with pytest.raises(mailcodes.MailError) as e:
        mailcodes.fetch("acme.com", T0, imap=_imap(fake), sleep=lambda s: None, clock=lambda: T0)
    assert "abcdefghijklmnop" not in str(e.value) and "abcd" not in str(e.value)


def test_connection_ok(gmail):
    assert mailcodes.test_connection(imap=_imap(FakeImap([]))) is None
