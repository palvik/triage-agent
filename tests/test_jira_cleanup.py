"""tools/jira_cleanup.py and the client's close/delete, against a fake Jira (no network)."""
import importlib.util
import json
from pathlib import Path

import httpx
import pytest

from triage.jira import JiraClient, JiraError

_spec = importlib.util.spec_from_file_location(
    "jira_cleanup", Path(__file__).resolve().parent.parent / "tools" / "jira_cleanup.py")
cleanup = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(cleanup)


def issue(key, status="To Do", labels=("triage-agent",)):
    return {"key": key, "labels": list(labels), "fields": {
        "summary": f"bug {key}", "status": {"name": status}, "priority": {"name": "High"},
        "created": "2026-12-20T19:56:00.000+0200"}}


class FakeJira:
    """Answers search, issue labels, transitions, comment and delete like Jira Cloud; records every request."""

    def __init__(self, issues):
        self.issues = {i["key"]: i for i in issues}
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        path, method = request.url.path, request.method
        if path == "/rest/api/3/search/jql":
            return httpx.Response(200, json={"issues": list(self.issues.values())})
        key = path.split("/")[5] if path.startswith("/rest/api/2/issue/") else None
        if key and key not in self.issues:
            return httpx.Response(404, text="Issue does not exist")
        if method == "GET" and path.endswith("/transitions"):
            return httpx.Response(200, json={"transitions": [
                {"id": "21", "name": "In Progress", "to": {"name": "In Progress", "statusCategory": {"key": "indeterminate"}}},
                {"id": "31", "name": "Done", "to": {"name": "Done", "statusCategory": {"key": "done"}}}]})
        if method == "POST" and path.endswith("/transitions"):
            return httpx.Response(204)
        if method == "POST" and path.endswith("/comment"):
            return httpx.Response(201, json={"id": "1"})
        if method == "GET" and key:
            return httpx.Response(200, json={"key": key, "fields": {"labels": self.issues[key]["labels"]}})
        if method == "DELETE" and key:
            del self.issues[key]
            return httpx.Response(204)
        return httpx.Response(404)

    def calls(self, method):
        return [r for r in self.requests if r.method == method]


def client(fake):
    return JiraClient("https://x.atlassian.net", "me@example.com", "secret-token",
                      projects=("PROD", "AUT", "SYS"), transport=httpx.MockTransport(fake))


def run(fake, argv, answer=""):
    lines = []
    code = cleanup.main(argv, input_fn=lambda prompt: answer, out=lines.append, jira=client(fake))
    return code, "\n".join(lines)


def test_list_only_changes_nothing_and_selects_by_agent_label_in_allowed_projects():
    fake = FakeJira([issue("PROD-1"), issue("PROD-2", status="Done")])
    code, text = run(fake, [])
    assert code == 0 and "PROD-1" in text and "PROD-2" in text
    assert [r.method for r in fake.requests] == ["POST"]  # the search only
    jql = json.loads(fake.requests[0].content)["jql"]
    assert jql.startswith("project in (PROD, AUT, SYS) AND (") and 'labels = "triage-agent"' in jql
    assert "statusCategory" not in jql


def test_close_comments_then_moves_open_issues_to_done():
    fake = FakeJira([issue("PROD-1")])
    code, text = run(fake, ["--close", "--label", "triage-group-5d23aac4"])
    assert code == 0 and "PROD-1: closed -> Done" in text
    jql = json.loads(fake.requests[0].content)["jql"]
    assert 'labels = "triage-group-5d23aac4"' in jql and "statusCategory != Done" in jql
    comment = json.loads(next(r for r in fake.calls("POST") if r.url.path.endswith("/comment")).content)
    assert comment["body"].startswith("[triage-agent] Closed by cleanup")
    move = next(r for r in fake.calls("POST") if r.url.path.endswith("/transitions"))
    assert json.loads(move.content) == {"transition": {"id": "31"}}


def test_delete_needs_the_typed_word():
    fake = FakeJira([issue("PROD-1"), issue("PROD-2")])
    code, text = run(fake, ["--delete"], answer="y")
    assert code == 1 and "Nothing deleted" in text and not fake.calls("DELETE")
    code, text = run(fake, ["--delete"], answer="delete")
    assert code == 0 and "PROD-1: deleted" in text and "PROD-2: deleted" in text
    assert len(fake.calls("DELETE")) == 2 and not fake.issues


def test_client_refuses_issues_without_the_agent_label_or_outside_the_projects():
    fake = FakeJira([issue("SYS-1", labels=()), issue("GOLD-1")])
    jira = client(fake)
    with pytest.raises(JiraError, match="no label 'triage-agent'"):
        jira.delete_issue("SYS-1")
    with pytest.raises(JiraError, match="not allowed"):
        jira.close_issue("GOLD-1")
    assert not fake.calls("DELETE") and not [r for r in fake.requests if "GOLD" in r.url.path]


def test_a_failed_issue_is_reported_and_the_rest_still_done():
    fake = FakeJira([issue("PROD-1", labels=()), issue("PROD-2")])  # PROD-1: label removed by hand meanwhile
    code, text = run(fake, ["--delete"], answer="delete")
    assert code == 1 and "PROD-1: FAILED" in text and "PROD-2: deleted" in text
    assert list(fake.issues) == ["PROD-1"]


def test_unsafe_label_is_refused():
    with pytest.raises(JiraError, match="unsafe label"):
        run(FakeJira([]), ["--label", 'x" OR project = GOLD'])
