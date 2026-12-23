"""Tests for triage/validate.py: cited facts must exist in the failure group and the diff."""
import pytest

from fakes import make_verdict
from test_classify import by_size, load
from triage import validate
from triage.verdict import Evidence

HUNK_ID = "wiremock-core/src/main/java/com/github/tomakehurst/wiremock/common/StreamSources.java@@-112,12+109,7"
TEST_ID = ("com.github.tomakehurst.wiremock.common.entity.EntityTest"
           "#decompressesEmptyDataLabelledGzipToEmptyData()")


def exists(kind, ref, size=2):
    groups, hunks = load("8939df930")
    item = Evidence(kind=kind, ref=ref, why="")
    return validate.evidence_exists(item, by_size(groups, size), {h.id for h in hunks})


@pytest.mark.parametrize("kind, ref", [
    ("test", TEST_ID),
    ("hunk", HUNK_ID),
    ("frame", "StreamSources.java:112"),
    ("frame", "at com.github.tomakehurst.wiremock.common.StreamSources$X.getStream(StreamSources.java:112)"),
])
def test_real_facts_are_found(kind, ref):
    assert exists(kind, ref)


@pytest.mark.parametrize("kind, ref", [
    ("test", TEST_ID.replace("Empty", "Full")),
    ("hunk", "Foo.java@@-1,1+1,1"),
    ("frame", "StreamSources.java:11"),  # a prefix of the real line number
    ("frame", "StreamSources.java:1125"),
    ("frame", "getStream"),
    ("message", "no such text"),
])
def test_invented_facts_are_rejected(kind, ref):
    assert not exists(kind, ref)


@pytest.mark.parametrize("kind", ["test", "hunk", "frame", "message"])
def test_an_empty_ref_is_rejected(kind):
    assert not exists(kind, "  ")


def test_a_quote_matches_despite_different_line_breaks():
    groups, _ = load("8939df930")
    message = by_size(groups, 1).failures[0].message
    quote = "\n  ".join(message.split()[:6])
    assert exists("message", quote, size=1)


def test_a_test_of_another_group_is_rejected():
    assert not exists("test", TEST_ID, size=1)


# --- check_verdict: all problems of one verdict -------------------------------------------------


def check(**overrides):
    groups, hunks = load("8939df930")
    data = {"suspected_hunk": HUNK_ID, "evidence": [{"kind": "test", "ref": TEST_ID, "why": ""}]}
    return validate.check_verdict(make_verdict(**(data | overrides)), by_size(groups, 2), hunks)


def test_a_valid_verdict_has_no_errors():
    assert check() == []


def test_an_invented_hunk_is_named_in_the_error():
    errors = check(suspected_hunk="Foo.java@@-1,1+1,1")
    assert len(errors) == 1 and "Foo.java@@-1,1+1,1" in errors[0]


@pytest.mark.parametrize("category, count", [("PRODUCT", 1), ("TEST", 0), ("SYSTEM", 0), ("UNKNOWN", 0)])
def test_only_product_needs_a_hunk(category, count):
    assert len(check(category=category, suspected_hunk=None)) == count


def test_a_verdict_without_evidence_is_rejected():
    assert check(evidence=[]) == ["evidence is empty"]


def test_all_problems_are_reported_at_once():
    invented = [{"kind": "frame", "ref": "Foo.java:1", "why": ""}, {"kind": "test", "ref": TEST_ID, "why": ""},
                {"kind": "message", "ref": "no such text", "why": ""}]
    errors = check(suspected_hunk=None, evidence=invented)
    assert len(errors) == 3
    assert "Foo.java:1" in errors[1] and "no such text" in errors[2]
