"""Tests for triage/verdict.py: the schema the LLM must follow."""
import pytest
from pydantic import ValidationError

from fakes import make_verdict
from triage.verdict import FailureVerdict


def test_valid_verdict():
    v = make_verdict(suspected_hunk="a/B.java@@-1,2+1,3")
    assert v.category == "PRODUCT" and v.evidence[0].kind == "message"


@pytest.mark.parametrize(
    "field, value",
    [
        ("category", "BUG"),
        ("severity", "Critical"),  # not on the Jira Priority scale
        ("confidence", 1.3),
        ("confidence", -0.1),
        ("evidence", [{"kind": "line", "ref": "x", "why": "y"}]),
        ("evidence", [{"kind": "test", "ref": "x"}]),  # why is required
    ],
)
def test_invalid_values_are_rejected(field, value):
    with pytest.raises(ValidationError):
        make_verdict(**{field: value})


def test_all_fields_are_required_in_the_json_schema():
    # OpenAI strict structured output needs every property listed as required ("may be missing" = null)
    schema = FailureVerdict.model_json_schema()
    assert set(schema["required"]) == set(schema["properties"])
    evidence = schema["$defs"]["Evidence"]
    assert set(evidence["required"]) == set(evidence["properties"])


def test_every_field_has_a_description_for_the_model():
    schema = FailureVerdict.model_json_schema()
    fields = list(schema["properties"].values()) + list(schema["$defs"]["Evidence"]["properties"].values())
    assert all(f.get("description") for f in fields)
