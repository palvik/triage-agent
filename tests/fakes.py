"""Test doubles: an LLM that answers without the network."""
from triage.verdict import FailureVerdict


def make_verdict(**overrides) -> FailureVerdict:
    data = {
        "category": "PRODUCT",
        "confidence": 0.9,
        "severity": "High",
        "show_stopper": False,
        "summary": "Something broke",
        "root_cause": "Because of the change.",
        "suspected_hunk": None,
        "evidence": [{"kind": "message", "ref": "boom", "why": "it says so"}],
    }
    data.update(overrides)
    return FailureVerdict.model_validate(data)


class FakeLLM:
    """Stands in for `ChatOpenAI(...).with_structured_output(FailureVerdict)`: records calls, returns verdicts."""

    def __init__(self, *verdicts: FailureVerdict):
        self.verdicts = list(verdicts) or [make_verdict()]
        self.calls: list[list] = []  # one list of messages per invoke

    def invoke(self, messages):
        self.calls.append(messages)
        return self.verdicts[min(len(self.calls), len(self.verdicts)) - 1]
