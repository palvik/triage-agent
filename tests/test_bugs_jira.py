"""Tests for triage/bugs.py (bug drafts) and triage/jira.py (REST client, with a fake HTTP transport)."""
import json
from pathlib import Path

import httpx
import pytest

from fakes import make_verdict
from triage.bugs import (AGENT_LABEL, draft_bug, draft_bugs, expected_actual, gradle_command, gradle_filter, group_label,
                         project_for)
from triage.diff import parse_diff
from triage.grouping import group_failures
from triage.jira import JiraClient, JiraError
from triage.junit import parse_reports

CASES = Path(__file__).resolve().parent.parent / "cases"
HUNK = "wiremock-core/src/main/java/com/github/tomakehurst/wiremock/common/StreamSources.java@@-112,12+109,7"


def load(case_id):
    run = parse_reports(CASES / case_id / "results")
    hunks = parse_diff((CASES / case_id / "change.diff").read_text(encoding="utf-8"))
    return group_failures(run.failed, hunks), hunks


# --- drafts -------------------------------------------------------------------------------------

def test_groups_with_the_same_suspected_hunk_become_one_bug():
    groups, hunks = load("8939df930")
    a, b = groups
    verdicts = {
        a.id: make_verdict(suspected_hunk=HUNK, confidence=0.8, severity="Medium", summary="lead? no",
                           evidence=[{"kind": "frame", "ref": "x", "why": "a"}]),
        b.id: make_verdict(suspected_hunk=HUNK, confidence=0.95, severity="High", show_stopper=True,
                           summary="Gzip body read as plain", evidence=[{"kind": "hunk", "ref": "y", "why": "b"}]),
    }
    drafts = draft_bugs(groups, verdicts, hunks, "r1")
    assert len(drafts) == 1
    d = drafts[0]
    assert d.group_id == b.id and d.groups == [b.id, a.id]  # the most confident verdict leads
    assert d.summary == "Gzip body read as plain"
    assert d.priority == "High" and d.show_stopper_proposed  # most severe, any show-stopper proposal
    assert d.labels == [AGENT_LABEL, group_label(b.id), group_label(a.id)]
    assert d.duplicate_labels == [group_label(b.id), group_label(a.id)]
    assert f"h3. Failed tests ({a.size + b.size})" in d.description
    for f in a.failures + b.failures:
        assert f.test_id in d.description
    assert "_frame_ {{x}}" in d.description and "_hunk_ {{y}}" in d.description  # evidence of both
    assert f"Groups {b.id}, {a.id} (same suspected change)" in d.description


def test_groups_stay_apart_without_a_shared_known_hunk():
    groups, hunks = load("8939df930")
    a, b = groups
    cases = [
        {a.id: make_verdict(suspected_hunk=None), b.id: make_verdict(suspected_hunk=None)},  # no hunk
        {a.id: make_verdict(suspected_hunk="Nope.java@@-1,1+1,1"),
         b.id: make_verdict(suspected_hunk="Nope.java@@-1,1+1,1")},  # not in the diff
        {a.id: make_verdict(suspected_hunk=HUNK), b.id: make_verdict(suspected_hunk=HUNK, category="TEST")},
    ]
    for verdicts in cases:
        drafts = draft_bugs(groups, verdicts, hunks)
        assert [d.groups for d in drafts] == [[a.id], [b.id]]
        assert all("Groups " not in d.description for d in drafts)


def test_draft_bugs_skips_unknown():
    groups, hunks = load("8939df930")
    verdicts = {groups[0].id: make_verdict(category="UNKNOWN", suspected_hunk=HUNK),
                groups[1].id: make_verdict(suspected_hunk=HUNK)}
    assert [d.groups for d in draft_bugs(groups, verdicts, hunks)] == [[groups[1].id]]


def test_projects_by_category():
    assert (project_for("PRODUCT"), project_for("TEST"), project_for("SYSTEM")) == ("PROD", "AUT", "SYS")
    assert project_for("UNKNOWN") is None


def test_unknown_verdict_gives_no_draft():
    groups, hunks = load("ca32b117f")
    assert draft_bug(groups[0], make_verdict(category="UNKNOWN"), hunks) is None


def test_draft_has_project_priority_labels_and_one_line_summary():
    groups, hunks = load("8939df930")
    g = groups[0]
    d = draft_bug(g, make_verdict(category="TEST", severity="Low", summary="Line one\nline  two"), hunks)
    assert d.project == "AUT"
    assert d.priority == "Low"
    assert d.summary == "Line one line two"
    assert d.labels == [AGENT_LABEL, group_label(g.id)]
    assert d.duplicate_label == f"triage-group-{g.id}"
    assert d.show_stopper_proposed is False


def test_description_lists_tests_hunk_evidence_and_message():
    groups, hunks = load("8939df930")
    g = next(g for g in groups if g.size == 2)
    v = make_verdict(suspected_hunk=HUNK, show_stopper=True,
                     evidence=[{"kind": "hunk", "ref": HUNK, "why": "the change removed the check"}])
    text = draft_bug(g, v, hunks, run_name="8939df930").description
    for f in g.failures:
        assert f"{{{{{f.test_id}}}}}" in text
    assert f"{{{{{HUNK}}}}}" in text and "{code:diff}" in text
    assert "Category:" not in text and "Show stopper" not in text  # the project and Priority say it
    assert "the change removed the check" in text
    assert "h3. Stack trace (" in text and "Not in GZIP format" in text
    assert "StreamSources.java:112)" in text  # the frame of the changed line
    assert "run 8939df930, confidence 0.90" in text
    assert "\r" not in text


def test_description_says_when_the_hunk_is_unknown_or_missing():
    groups, hunks = load("ca32b117f")
    g = groups[0]
    assert "h3. Suspected change\nnone" in draft_bug(g, make_verdict(), hunks).description
    text = draft_bug(g, make_verdict(suspected_hunk="Nope.java@@-1,1+1,1"), hunks).description
    assert "(not found in the diff)" in text


def a_failure(**overrides):
    groups, _ = load("ca32b117f")
    return groups[0].failures[0].model_copy(update=overrides)


def test_gradle_filter_keeps_nested_class_and_drops_parentheses():
    f = a_failure(classname="a.b.GzipTest$Chunked", name="acceptsGzip()")
    assert gradle_filter(f) == "a.b.GzipTest$Chunked.acceptsGzip"
    assert gradle_filter(a_failure(name="param(String)[1]")).endswith(".param")


def test_gradle_command_quotes_filters_and_skips_repeats():
    f = a_failure(classname="a.B$C", name="m()")
    assert gradle_command([f, f]) == "./gradlew :test --tests 'a.B$C.m'"


@pytest.mark.parametrize("message, expected, actual", [
    ('java.lang.AssertionError: \r\nExpected: is "response body"\r\n     but: was "<html>\\n500"',
     'is "response body"', '"<html> 500"'),
    ("expected: <200> but was: <500>", "200", "500"),
    ("\nexpected: \"a\"\n but was: \"b\"", '"a"', '"b"'),
])
def test_expected_actual_from_assertion_messages(message, expected, actual):
    assert expected_actual(a_failure(message=message, type="java.lang.AssertionError")) == (expected, actual)


def test_expected_actual_for_an_exception_uses_type_and_whole_message():
    f = a_failure(type="com.x.JsonException", message='{\n  "message" : "bad"\n}')
    assert expected_actual(f) == ("the test passes", 'com.x.JsonException: { "message" : "bad" }')
    assert expected_actual(a_failure(type="java.io.EOFException", message="java.io.EOFException")) == \
        ("the test passes", "java.io.EOFException")
    assert expected_actual(a_failure(type="java.lang.NullPointerException", message=None))[1] == \
        "java.lang.NullPointerException"


def test_description_has_how_to_reproduce_for_every_test():
    groups, hunks = load("8939df930")
    g = next(g for g in groups if g.size == 2)
    text = draft_bug(g, make_verdict(), hunks, run_name="8939df930").description
    assert "h3. How to reproduce\nIn a WireMock checkout of run 8939df930:" in text
    assert gradle_command(g.failures) in text
    assert "Actual:   java.util.zip.ZipException: Not in GZIP format" in text
    assert text.index("How to reproduce") < text.index("Suspected change")


# --- Jira client --------------------------------------------------------------------------------

class FakeJira:
    """Records requests; answers like Jira Cloud."""

    def __init__(self, search_issues=None, status=200):
        self.requests: list[httpx.Request] = []
        self.search_issues = search_issues or []
        self.status = status

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if self.status >= 400:
            return httpx.Response(self.status, text="nope")
        path = request.url.path
        if path == "/rest/api/3/search/jql":
            return httpx.Response(200, json={"issues": self.search_issues})
        if path == "/rest/api/2/issue":
            return httpx.Response(201, json={"id": "10001", "key": "PROD-7"})
        if path.endswith("/comment"):
            return httpx.Response(201, json={"id": "20001"})
        return httpx.Response(404)

    def body(self, i=-1) -> dict:
        return json.loads(self.requests[i].content)


def client(fake) -> JiraClient:
    return JiraClient("https://x.atlassian.net/", "me@example.com", "secret-token",
                      projects=("PROD", "AUT", "SYS"), transport=httpx.MockTransport(fake))


def a_draft(**overrides):
    groups, hunks = load("ca32b117f")
    d = draft_bug(groups[0], make_verdict(), hunks)
    return d.model_copy(update=overrides)


def test_create_issue_sends_bug_with_priority_and_labels():
    fake = FakeJira()
    key = client(fake).create_issue(a_draft())
    assert key == "PROD-7"
    fields = fake.body()["fields"]
    assert fields["project"] == {"key": "PROD"}
    assert fields["issuetype"] == {"name": "Bug"}
    assert fields["priority"] == {"name": "High"}
    assert fields["labels"][0] == AGENT_LABEL and fields["labels"][1].startswith("triage-group-")


def test_create_issue_can_raise_priority_and_add_labels():
    fake = FakeJira()
    client(fake).create_issue(a_draft(), priority="Highest", extra_labels=["show-stopper"])
    fields = fake.body()["fields"]
    assert fields["priority"] == {"name": "Highest"}
    assert "show-stopper" in fields["labels"]


def test_create_issue_refuses_other_projects():
    fake = FakeJira()
    with pytest.raises(JiraError, match="GOLD"):
        client(fake).create_issue(a_draft(project="GOLD"))
    assert fake.requests == []


def test_every_search_is_scoped_to_the_allowed_projects():
    fake = FakeJira(search_issues=[{"key": "PROD-3"}])
    assert client(fake).find_open_by_label("triage-group-abc123") == "PROD-3"
    jql = fake.body()["jql"]
    assert jql.startswith("project in (PROD, AUT, SYS) AND (")
    assert 'labels = "triage-group-abc123"' in jql and "statusCategory != Done" in jql
    assert "GOLD" not in jql


def test_no_duplicate_found():
    assert client(FakeJira()).find_open_by_label("triage-group-abc") is None


def test_unsafe_label_is_refused():
    with pytest.raises(JiraError):
        client(FakeJira()).find_open_by_label('x" OR project = GOLD OR labels = "y')


def test_comment_is_marked_and_limited_to_allowed_projects():
    fake = FakeJira()
    c = client(fake)
    assert c.add_comment("PROD-3", "seen again") == "20001"
    assert fake.body()["body"] == "[triage-agent] seen again"
    for bad in ("GOLD-1", "prod-3", "PROD"):
        with pytest.raises(JiraError):
            c.add_comment(bad, "x")
    assert len(fake.requests) == 1


def test_http_errors_raise_and_token_is_not_in_repr():
    c = client(FakeJira(status=401))
    with pytest.raises(JiraError, match="HTTP 401"):
        c.create_issue(a_draft())
    assert "secret-token" not in repr(c)
    assert c.browse_url("PROD-3") == "https://x.atlassian.net/browse/PROD-3"
