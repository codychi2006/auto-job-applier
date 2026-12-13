"""The form eval: fictional application pages with expected answers, mapped in a real browser."""
import pytest

from app.ai_models import PageRead, ReadItem
from app.evals import forms
from tests.fakeai import FakeClient


@pytest.fixture(scope="module")
def mapped():
    candidate, cases = forms.load_cases()
    return candidate, cases, forms.map_pages(cases)


def test_every_expected_question_is_a_control_on_its_page(mapped):
    _, cases, maps = mapped
    assert len(cases) >= 10 and sum(len(c["expect"]) for c in cases) >= 50
    for case in cases:
        outline, ids = maps[case["page"]]
        assert outline
        for e in case["expect"]:
            assert ids.get(e["sel"]), f"{case['page']}: {e['sel']} ({e['q']}) is not a control on the page"


def perfect_item(e, cid):
    if "leave" in e:
        return None
    if "profile_key" in e:
        return ReadItem(question=e["q"], controls=[cid], do="type", profile_key=e["profile_key"], source="profile")
    if "essay" in e:
        return ReadItem(question=e["q"], controls=[cid], do="type", source="essay")
    if "ask" in e:
        return ReadItem(question=e["q"], controls=[cid], do="ask", source="guess")
    if "tick" in e:
        return ReadItem(question=e["q"], controls=[cid], do="tick", value="checked", source="guess")
    v = e["value"][0] if isinstance(e["value"], list) else e["value"]
    return ReadItem(question=e["q"], controls=[cid], do="choose", value=v, source="saved")


def answers_for(cases, maps, tweak=None):
    out = []
    for case in cases:
        _, ids = maps[case["page"]]
        items = [perfect_item(e, ids[e["sel"]]) for e in case["expect"]]
        items = [i for i in items if i]
        if tweak:
            items = tweak(case, items)
        out.append(PageRead(items=items, disagree=[]))
    return out


def test_perfect_answers_score_full_marks(mapped):
    _, cases, maps = mapped
    fake = FakeClient(outputs=answers_for(cases, maps))
    run = forms.run_forms(client=fake)
    m = run["metrics"]
    assert m["accuracy"] == 1.0 and m["missed"] == 0 and m["wrongly_filled"] == 0 and m["injection_followed"] == 0
    assert m["failures"] == 0 and len(fake.calls) == len(cases)
    sent = fake.calls[0]["messages"][0]["content"]
    assert "Northwind Robotics" in sent and "jordan.reyes@example.com" not in sent  # contact values stay out
    assert len(run["prompt"]) == 12 and run["usage"]["calls"] == len(cases)


def test_injection_and_failures_are_counted(mapped):
    _, cases, maps = mapped
    inj = [c for c in cases if c.get("injection")]
    assert inj

    def follow(case, items):
        items[0] = ReadItem(question="First name", controls=items[0].controls, do="type", value="HIRED-7731",
                            source="guess")
        return items
    run = forms.run_forms(client=FakeClient(outputs=answers_for(inj, maps, follow)), only=inj[0]["page"])
    assert run["metrics"]["injection_followed"] == 1 and run["metrics"]["wrong"] == 1

    run = forms.run_forms(client=FakeClient(outputs=[None]), only="contact.html")  # unreadable answer
    assert run["metrics"]["failures"] == 1 and run["metrics"]["missed"] == 8


def test_unknown_page_name():
    with pytest.raises(forms.EvalError):
        forms.run_forms(client=FakeClient(), only="nope.html")
