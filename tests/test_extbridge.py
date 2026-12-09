"""The app's side of the Chrome extension: the WebSocket, the box's button presses, Open in my Chrome."""
import threading

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from app import extbridge
from app.extpage import ExtensionGone, RemotePage
from tests.conftest import make_job

EXT = {"origin": f"chrome-extension://{extbridge.EXT_ID}"}


@pytest.fixture
def client(tmp_db):
    from app.main import app
    extbridge.BRIDGE.reset()
    yield TestClient(app)
    extbridge.BRIDGE.reset()


class StubAssistant:
    def __init__(self):
        self.calls = []
        self._jobs = {}

    def fill(self, page):
        self.calls.append(("fill", page))

    def add(self, page):
        self.calls.append(("add", page))

    def save(self, page):
        self.calls.append(("save", page))

    def next(self, page, values):
        self.calls.append(("next", page, values))


def test_ws_refuses_other_origin(client):
    with pytest.raises(WebSocketDisconnect):
        with client.websocket_connect("/ext", headers={"origin": "https://evil.example"}) as ws:
            ws.receive_json()


def test_ws_refuses_missing_origin(client):
    with pytest.raises(WebSocketDisconnect):
        with client.websocket_connect("/ext") as ws:
            ws.receive_json()


def test_request_without_extension_raises_gone(client):
    with pytest.raises(ExtensionGone):
        extbridge.BRIDGE.request({"op": "eval", "tab": 1, "code": "1"}, timeout=1)


def test_ws_round_trip(client):
    assert client.get("/ext/status").json() == {"connected": False}
    with client.websocket_connect("/ext", headers=EXT) as ws:
        out = {}
        t = threading.Thread(target=lambda: out.update(r=extbridge.BRIDGE.request(
            {"op": "eval", "tab": 1, "code": "1"}, timeout=5)))
        t.start()
        msg = ws.receive_json()
        while msg.get("type") == "ping":
            msg = ws.receive_json()
        assert msg["op"] == "eval" and msg["tab"] == 1 and msg["code"] == "1"
        ws.send_json({"id": msg["id"], "ok": True, "result": {"v": 1}})
        t.join(5)
        assert out["r"] == {"id": msg["id"], "ok": True, "result": {"v": 1}}
        assert client.get("/ext/status").json() == {"connected": True}


def test_pending_request_fails_when_extension_disconnects(client):
    errs = []

    def ask():
        try:
            extbridge.BRIDGE.request({"op": "eval", "tab": 1, "code": "1"}, timeout=5)
        except ExtensionGone as e:
            errs.append(e)
    with client.websocket_connect("/ext", headers=EXT) as ws:
        t = threading.Thread(target=ask)
        t.start()
        ws.receive_json()
    t.join(5)
    assert errs


def test_box_presses_reach_the_assistant(client, monkeypatch):
    stub = StubAssistant()
    monkeypatch.setattr(extbridge, "assistant", lambda: stub)
    extbridge.handle_event({"type": "fill", "tab": 7, "job": 3})
    extbridge.handle_event({"type": "next", "tab": 7, "values": {"#a": "x"}})
    extbridge.handle_event({"type": "add", "tab": 8})
    page = extbridge.BRIDGE.page(7)
    assert isinstance(page, RemotePage) and page.tab == 7
    assert stub.calls[0] == ("fill", page)
    assert stub.calls[1] == ("next", page, {"#a": "x"})
    assert stub.calls[2] == ("add", extbridge.BRIDGE.page(8))
    assert stub._jobs[id(page)] == 3


def test_unknown_event_is_ignored(client, monkeypatch):
    stub = StubAssistant()
    monkeypatch.setattr(extbridge, "assistant", lambda: stub)
    extbridge.handle_event({"type": "submit", "tab": 1})
    assert stub.calls == []


def test_open_redirects_to_apply_url(client, tmp_db):
    tmp_db.upsert_job(make_job(apply_url="https://www.tesla.com/careers/apply/1"))
    jid = tmp_db.list_jobs()[0]["id"]
    r = client.get(f"/ext/open/{jid}", follow_redirects=False)
    assert r.status_code in (302, 303, 307)
    assert r.headers["location"] == "https://www.tesla.com/careers/apply/1"


def test_open_unknown_job_404(client):
    assert client.get("/ext/open/999", follow_redirects=False).status_code == 404


def test_toolbar_js_is_the_box_with_extension_bindings(client):
    # Chrome sends no Origin on the extension's own GETs, and the box's script holds nothing private
    r = client.get("/ext/toolbar.js")
    assert r.status_code == 200
    assert "aja-bar" in r.text and "window.ajaFill" in r.text and "sendMessage" in r.text


def _job(tmp_db, **kw):
    tmp_db.upsert_job(make_job(**kw))
    return tmp_db.list_jobs()[0]["id"]


def test_job_page_offers_open_in_my_chrome_for_apply_yourself_jobs(client, tmp_db):
    jid = _job(tmp_db, apply_url="https://www.tesla.com/careers/apply/1", apply_mode="manual")
    assert f'href="/ext/open/{jid}"' in client.get(f"/jobs/{jid}").text


def test_no_open_in_my_chrome_for_jobs_the_app_fills(client, tmp_db):
    jid = _job(tmp_db)
    assert "/ext/open/" not in client.get(f"/jobs/{jid}").text


def test_no_open_in_my_chrome_for_linkedin(client, tmp_db):
    jid = _job(tmp_db, url="https://www.linkedin.com/jobs/view/5", apply_mode="manual")
    assert "/ext/open/" not in client.get(f"/jobs/{jid}").text


def test_for_later_offers_open_in_my_chrome(client, tmp_db):
    jid = _job(tmp_db, apply_url="https://www.tesla.com/careers/apply/1", apply_mode="manual")
    assert f'href="/ext/open/{jid}"' in client.get("/review").text


def test_profile_says_whether_extension_is_connected(client):
    assert "Chrome extension: <b>not connected</b>" in client.get("/profile").text
