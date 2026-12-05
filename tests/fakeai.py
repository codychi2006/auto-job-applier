from types import SimpleNamespace


class FakeClient:
    """Stands in for anthropic.Anthropic(): records parse() calls, returns queued outputs."""

    def __init__(self, outputs=None, stop_reason="end_turn", default=None):
        self.calls = []
        self.outputs = list(outputs or [])
        self.default = default
        self.stop_reason = stop_reason
        self.beta = SimpleNamespace(messages=SimpleNamespace(parse=self._parse))

    def _parse(self, **kw):
        self.calls.append(kw)
        out = self.outputs.pop(0) if self.outputs else self.default
        if callable(out):
            out = out(kw)
        return SimpleNamespace(stop_reason=self.stop_reason, parsed_output=out,
                               stop_details=SimpleNamespace(category="cyber", explanation="x"))
