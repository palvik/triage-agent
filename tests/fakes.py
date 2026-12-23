"""Test doubles: an LLM that answers without the network."""
import re

from triage.verdict import Evidence, FailureVerdict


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


class HonestLLM(FakeLLM):
    """A FakeLLM that passes `validate`: it cites the first failed test of its prompt, and for PRODUCT without a
    suspected hunk the first diff hunk of its prompt."""

    def invoke(self, messages):
        verdict = super().invoke(messages)
        prompt = messages[-1].content
        test_id = re.search(r"^### (\S+#.+)$", prompt, re.MULTILINE).group(1)
        hunk = re.search(r"^### hunk id: (.+)$", prompt, re.MULTILINE)
        update = {"evidence": [Evidence(kind="test", ref=test_id, why="it failed")]}
        if verdict.category == "PRODUCT" and verdict.suspected_hunk is None and hunk:
            update["suspected_hunk"] = hunk.group(1)
        return verdict.model_copy(update=update)
