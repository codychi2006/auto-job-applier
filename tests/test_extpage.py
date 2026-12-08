"""RemotePage: the Playwright Page subset the Fill path uses, worked through the Chrome extension."""
import pytest

from app.extpage import ExtSession, PageError, RemoteElement, RemotePage


class FakeBridge:
    """Records what would go to the extension; answers with scripted replies (default: a value of None)."""

    def __init__(self, *replies):
        self.sent = []
        self.replies = list(replies)

    def request(self, msg, timeout=60):
        self.sent.append(msg)
        return self.replies.pop(0) if self.replies else {"ok": True, "result": {"v": None}}


def ok(v):
    return {"ok": True, "result": {"v": v}}


def test_evaluate_wraps_function_with_arg():
    b = FakeBridge(ok(3))
    assert RemotePage(b, 5).evaluate("x => x + 1", 2) == 3
    (msg,) = b.sent
    assert msg["op"] == "eval" and msg["tab"] == 5
    assert "x => x + 1" in msg["code"] and "(2)" in msg["code"]


def test_evaluate_expression_without_arg():
    b = FakeBridge(ok("t"))
    assert RemotePage(b, 1).evaluate("document.title") == "t"


def test_error_reply_raises_page_error():
    with pytest.raises(PageError, match="boom"):
        RemotePage(FakeBridge({"ok": False, "error": "boom"}), 1).evaluate("1")


def test_in_page_exception_raises():
    with pytest.raises(PageError, match="nope"):
        RemotePage(FakeBridge({"ok": True, "result": {"__err": "nope"}}), 1).evaluate("1")


def test_missing_selector_raises_so_fill_records_a_problem():
    b = FakeBridge({"ok": True, "result": {"__err": "No element matches #gone"}})
    with pytest.raises(PageError, match="#gone"):
        RemotePage(b, 1).fill("#gone", "x")
    assert "#gone" in b.sent[0]["code"]


def test_nth_selector_goes_to_the_query_helper():
    b = FakeBridge()
    RemotePage(b, 1).click("input >> nth=3")
    code = b.sent[0]["code"]
    assert "__ajaQ(" in code and '"input >> nth=3"' in code


def test_closed_tab_is_remembered():
    b = FakeBridge({"ok": False, "error": "No tab with id: 9."})
    p = RemotePage(b, 9)
    assert not p.is_closed()
    with pytest.raises(PageError):
        p.evaluate("1")
    assert p.is_closed()
    assert len(b.sent) == 1


def test_query_selector_all_gives_indexed_elements():
    b = FakeBridge(ok(2), ok("b"))
    els = RemotePage(b, 1).query_selector_all("input[name=r]")
    assert len(els) == 2 and all(isinstance(e, RemoteElement) for e in els)
    assert els[1].get_attribute("value") == "b"
    code = b.sent[1]["code"]
    assert '"input[name=r]"' in code and "[1]" in code


def test_set_input_files_sends_the_file_itself(tmp_path):
    f = tmp_path / "Ada Resume.pdf"
    f.write_bytes(b"%PDF-1.4 hi")
    b = FakeBridge()
    RemotePage(b, 4).set_input_files("#resume", str(f))
    (msg,) = b.sent
    assert msg["op"] == "eval" and msg["tab"] == 4
    for part in ('"#resume"', '"Ada Resume.pdf"', '"application/pdf"', '"JVBERi0xLjQgaGk="', "DataTransfer"):
        assert part in msg["code"]


def test_select_option_by_label_then_value():
    b = FakeBridge()
    p = RemotePage(b, 1)
    p.select_option("#s", label="Yes")
    p.select_option("#s", value="y")
    assert '"label"' in b.sent[0]["code"] and '"Yes"' in b.sent[0]["code"]
    assert '"value"' in b.sent[1]["code"] and '"y"' in b.sent[1]["code"]


def test_keyboard_and_mouse_send_one_call_each():
    b = FakeBridge()
    p = RemotePage(b, 1)
    p.keyboard.type("Ada", delay=30)
    p.keyboard.press("ControlOrMeta+A")
    p.mouse.click(10, 20)
    assert len(b.sent) == 3
    assert '"Ada"' in b.sent[0]["code"] and '"ControlOrMeta+A"' in b.sent[1]["code"]
    assert "elementFromPoint" in b.sent[2]["code"]


def test_page_basics():
    b = FakeBridge(ok("https://x.example/a"), ok("<html></html>"))
    p = RemotePage(b, 1)
    assert p.url == "https://x.example/a"
    assert p.content() == "<html></html>"
    assert p.frames == [p] and p.context.pages == [p]
    p.wait_for_timeout(1)
    p.bring_to_front()
    assert len(b.sent) == 2


def test_session_call_runs_inline():
    assert ExtSession().call(lambda ctx: ctx is None) is True
