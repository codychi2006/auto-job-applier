"""The app's browser stays out of C's way: starts minimized, never comes forward by itself; Show tab on Review."""
import pytest

from app import filler, runner
from app.filler import TAB_CLOSED
from tests.test_captcha import Captcha, _to_captcha, fast  # noqa: F401
from tests.test_runner import states


# ---- Task 1 ----
class _Chromium:
    def __init__(self, fail_first=0):
        self.calls, self.fail_first = [], fail_first

    def launch_persistent_context(self, profile_dir, **kw):
        self.calls.append(kw)
        if len(self.calls) <= self.fail_first:
            raise RuntimeError("no chrome")
        return "ctx"


class _P:
    def __init__(self, **kw):
        self.chromium = _Chromium(**kw)


@pytest.mark.parametrize("fail_first,exe", [(0, None), (1, None), (1, "/bin/chromium"), (2, "/bin/chromium")])
def test_launcher_starts_minimized(fail_first, exe, monkeypatch):
    monkeypatch.setattr(filler.shutil, "which", lambda name: exe)
    p = _P(fail_first=fail_first)
    assert filler._default_launcher(p, "prof") == "ctx"
    assert p.chromium.calls and all(c["args"] == filler.MINIMIZED_ARGS for c in p.chromium.calls)
    assert all(c["headless"] is False for c in p.chromium.calls)
    assert "--start-minimized" in filler.MINIMIZED_ARGS


def test_pause_on_captcha_does_not_show_tab(tmp_db, fast):  # noqa: F811
    fake = Captcha()
    jid, run = _to_captcha(tmp_db, fake)
    assert states(run)[jid] == "captcha"
    assert fake.shown == []


class _Cdp:
    def __init__(self, fail=False):
        self.sent, self.fail = [], fail

    def send(self, method, params=None):
        if self.fail:
            raise RuntimeError("not chromium")
        self.sent.append((method, params))
        return {"windowId": 5} if method == "Browser.getWindowForTarget" else {}

    def detach(self):
        pass


class _Ctx:
    def __init__(self, cdp):
        self.cdp = cdp

    def new_cdp_session(self, page):
        return self.cdp

    def on(self, *a):
        pass

    pages = []


class _Page:
    def __init__(self, log, ctx):
        self.log, self.context = log, ctx

    def is_closed(self):
        return False

    def bring_to_front(self):
        self.log.append("front")


def _session(ctx):
    s = filler.BrowserSession(launcher=lambda p, d: ctx, assistant=None)
    s.call(lambda c: None)  # launch first: a launch forgets known tabs
    return s


def test_show_tab_restores_then_fronts():
    cdp, log = _Cdp(), []
    ctx = _Ctx(cdp)
    s = _session(ctx)
    try:
        s._pages[1] = _Page(log, ctx)
        s.show_tab(1)
        assert [m for m, _ in cdp.sent] == ["Browser.getWindowForTarget", "Browser.setWindowBounds"]
        assert cdp.sent[1][1] == {"windowId": 5, "bounds": {"windowState": "normal"}}
        assert log == ["front"]
    finally:
        s.close()


def test_show_tab_fronts_even_if_restore_fails():
    log = []
    ctx = _Ctx(_Cdp(fail=True))
    s = _session(ctx)
    try:
        s._pages[1] = _Page(log, ctx)
        s.show_tab(1)
        assert log == ["front"]
    finally:
        s.close()


def test_fill_does_not_bring_to_front(monkeypatch):
    monkeypatch.setattr(filler, "fill", lambda *a, **k: [])
    log, ctx = [], _Ctx(_Cdp())
    s = _session(ctx)
    try:
        s._pages[1] = _Page(log, ctx)
        assert s.fill_job(1, None, {}, None) == []
        assert log == []
    finally:
        s.close()


# ---- Task 2 ----
class _ShowFake:
    def __init__(self, fail=False):
        self.shown, self.fail = [], fail

    def show_tab(self, job_id):
        if self.fail:
            raise RuntimeError(TAB_CLOSED)
        self.shown.append(job_id)


def _client():
    from fastapi.testclient import TestClient
    from app.main import app
    return TestClient(app)


def test_show_tab_route_calls_session(tmp_db, monkeypatch):
    fake = _ShowFake()
    monkeypatch.setattr(filler, "session", lambda: fake)
    r = _client().post("/review/7/show", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/review/7"
    assert fake.shown == [7]


def test_show_tab_route_tab_closed(tmp_db, monkeypatch):
    monkeypatch.setattr(filler, "session", lambda: _ShowFake(fail=True))
    r = _client().post("/review/7/show", follow_redirects=False)
    assert r.status_code == 409
    assert TAB_CLOSED in r.text


def test_review_page_has_show_tab_button(tmp_db, fast):  # noqa: F811
    jid, run = _to_captcha(tmp_db, Captcha())
    html = _client().get(f"/review/{jid}").text
    assert f'action="/review/{jid}/show"' in html
    assert "The tab is in front" not in html
