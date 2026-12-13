"""Run files, prompt fingerprints and the timing/token wrapper."""
import json
from types import SimpleNamespace

from app.evals import record
from tests.fakeai import FakeClient


def test_recorder_counts_calls_time_and_tokens():
    fake = FakeClient(default="out")
    fake_parse = fake.beta.messages.parse

    def with_usage(**kw):
        resp = fake_parse(**kw)
        resp.usage = SimpleNamespace(input_tokens=100, output_tokens=20)
        return resp
    fake.beta.messages.parse = with_usage
    rec = record.Recorder(fake)
    rec.beta.messages.parse(model="m")
    rec.beta.messages.parse(model="m")
    assert rec.calls == 2 and rec.input_tokens == 200 and rec.output_tokens == 40 and rec.seconds >= 0
    assert len(fake.calls) == 2


def test_recorder_without_usage():
    rec = record.Recorder(FakeClient(default="out"))
    rec.beta.messages.parse(model="m")
    assert rec.calls == 1 and rec.input_tokens == 0


def test_fingerprint():
    a = record.fingerprint("one", "two")
    assert a == record.fingerprint("one", "two") and len(a) == 12
    assert a != record.fingerprint("one", "two!")


def test_save_and_list_runs(tmp_path, monkeypatch):
    monkeypatch.setenv("JOBAPP_DATA_DIR", str(tmp_path))
    p1 = record.save_run("fit", {"model": "a", "metrics": {"agreement": 0.5}}, at="20261213-100000")
    record.save_run("fit", {"model": "b", "metrics": {"agreement": 0.7}}, at="20261213-110000")
    record.save_run("forms", {"model": "c", "metrics": {}}, at="20261213-120000")
    assert p1.parent == tmp_path / "evals" and json.loads(p1.read_text())["kind"] == "fit"
    runs = record.last_runs("fit")
    assert [r["model"] for r in runs] == ["b", "a"]


def test_compare_text(tmp_path, monkeypatch):
    monkeypatch.setenv("JOBAPP_DATA_DIR", str(tmp_path))
    assert "No fit runs yet" in record.compare_text("fit")
    record.save_run("fit", {"model": "a", "prompt": "p1", "commit": "c1", "metrics": {"agreement": 0.5}},
                    at="20261213-100000")
    assert "only one" in record.compare_text("fit").lower()
    record.save_run("fit", {"model": "b", "prompt": "p1", "commit": "c2", "metrics": {"agreement": 0.75}},
                    at="20261213-110000")
    t = record.compare_text("fit")
    assert "agreement" in t and "0.5" in t and "0.75" in t
    assert "model" in t.lower() and "a -> b" in t
    assert "c1 -> c2" in t and "p1 ->" not in t  # only what changed is listed
