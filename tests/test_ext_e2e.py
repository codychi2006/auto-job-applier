"""The Chrome extension end to end: a Chromium with extension/ loaded stands in for C's own Chrome.

The test presses the box's buttons and Next itself, as C would. Skipped when Chromium can't load extensions
here or port 8000 (the address the extension talks to) is taken.
"""
import functools
import http.server
import shutil
import socket
import threading
import time
from pathlib import Path

import pytest

from app import extbridge, onsite
from app.answers import Lookup
from tests.conftest import make_job

ROOT = Path(__file__).resolve().parent.parent
EXT_DIR = ROOT / "extension"
FIX = Path(__file__).parent / "fixtures" / "ext"
APP_PORT = 8000
EXE = shutil.which("google-chrome") or shutil.which("chromium")


def wait(cond, timeout=20):
    end = time.time() + timeout
    while time.time() < end:
        v = cond()
        if v:
            return v
        time.sleep(0.1)
    raise AssertionError("timed out")


def _free(port) -> bool:
    with socket.socket() as s:
        return s.connect_ex(("127.0.0.1", port)) != 0


@pytest.fixture
def site():
    handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(FIX))
    handler.log_message = lambda *a: None
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_address[1]}"
    srv.shutdown()


@pytest.fixture
def app_server(tmp_db, tmp_path):
    if not _free(APP_PORT):
        pytest.skip("port 8000 is in use")
    import uvicorn
    from app.main import app
    tmp_db.save_profile({"first_name": "Ada", "email": "ada@example.com"})
    resume = tmp_path / "Ada Resume.pdf"
    resume.write_bytes(b"%PDF-1.4 test")

    def lookup(label, ftype):
        if "authorized" in label:
            return Lookup(None, "short", "Yes", True)
        return Lookup(None, "writing" if ftype == "textarea" else "short", None, False)
    extbridge.BRIDGE.reset()
    extbridge._assistant = onsite.OnsiteAssistant(lambda: extbridge._SESSION, lookup=lookup, reader=None,
                                                  resume_path=lambda: str(resume))
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=APP_PORT, log_level="warning"))
    t = threading.Thread(target=server.run, daemon=True)
    t.start()
    wait(lambda: server.started, 10)
    yield tmp_db
    server.should_exit = True
    t.join(10)
    extbridge._assistant = None
    extbridge.BRIDGE.reset()


@pytest.fixture
def chrome(app_server, tmp_path):
    sync_api = pytest.importorskip("playwright.sync_api")
    with sync_api.sync_playwright() as p:
        try:
            ctx = p.chromium.launch_persistent_context(
                str(tmp_path / "prof"), headless=True, **({"executable_path": EXE} if EXE else {"channel": "chromium"}),
                args=[f"--disable-extensions-except={EXT_DIR}", f"--load-extension={EXT_DIR}"])
        except Exception as e:
            pytest.skip(f"Chromium with extensions isn't available: {e}")
        sw = ctx.service_workers[0] if ctx.service_workers else ctx.wait_for_event("serviceworker", timeout=15000)
        assert sw.url.startswith(f"chrome-extension://{extbridge.EXT_ID}/")
        # C's one-time step: Details > Allow User Scripts
        m = ctx.new_page()
        m.goto(f"chrome://extensions/?id={extbridge.EXT_ID}")
        m.wait_for_timeout(500)
        m.evaluate("id => new Promise(r => chrome.developerPrivate.updateExtensionConfiguration("
                   "{extensionId: id, userScriptsAccess: true}, r))", extbridge.EXT_ID)
        m.close()
        wait(extbridge.BRIDGE.connected, 20)
        yield ctx, sw
        ctx.close()


def msg(page):
    return page.evaluate("() => (document.getElementById('aja-msg') || {}).textContent || ''")


def test_open_in_my_chrome_fill_and_next(chrome, site, app_server):
    ctx, sw = chrome
    app_server.upsert_job(make_job(apply_url=f"{site}/apply.html", apply_mode="manual"))
    job_id = app_server.list_jobs()[0]["id"]
    page = ctx.new_page()
    page.goto(f"http://localhost:{APP_PORT}/ext/open/{job_id}")
    assert page.url == f"{site}/apply.html"
    page.wait_for_selector("#aja-fill", state="attached", timeout=15000)
    page.click("#aja-fill")
    wait(lambda: "Filled" in msg(page))
    assert page.input_value("#fn") == "Ada"
    assert page.input_value("#em") == "ada@example.com"
    assert page.input_value("#auth") == "Yes"
    assert page.evaluate("() => document.getElementById('cv').files.length") == 1
    assert page.evaluate("() => document.getElementById('cv').files[0].name") == "Ada Resume.pdf"
    assert "255, 204, 0" in page.evaluate("() => getComputedStyle(document.getElementById('why')).outlineColor")
    assert app_server.get_job(job_id)["status"] == "ready"
    # C answers the rest and clicks Next: the app remembers the answer; Next itself is C's click
    page.fill("#why", "I like rockets")
    page.click("#next")

    def logged():
        with app_server.db() as c:
            return c.execute("SELECT q.text FROM question_log l JOIN questions q ON q.id=l.question_id").fetchall()
    rows = wait(lambda: logged())
    assert "Why do you want to work at Acme?" in {r["text"] for r in rows}
    assert page.text_content("#done") == "next clicked"


def test_icon_shows_box_on_any_page(chrome, site):
    ctx, sw = chrome
    page = ctx.new_page()
    page.goto(f"{site}/plain.html")
    assert page.query_selector("#aja-bar") is None
    sw.evaluate("url => chrome.tabs.query({}).then(ts => self.showBox(ts.find(t => t.url === url).id))",
                f"{site}/plain.html")
    page.wait_for_selector("#aja-fill", state="attached", timeout=10000)


def test_box_says_when_app_is_gone(chrome, site, app_server):
    ctx, sw = chrome
    page = ctx.new_page()
    page.goto(f"{site}/plain.html")
    sw.evaluate("url => chrome.tabs.query({}).then(ts => self.showBox(ts.find(t => t.url === url).id))",
                f"{site}/plain.html")
    page.wait_for_selector("#aja-fill", state="attached", timeout=10000)
    sw.evaluate("() => self.dropSocket()")  # as when the app stops
    page.click("#aja-fill")
    wait(lambda: "Start the job applier app" in msg(page), 10)
