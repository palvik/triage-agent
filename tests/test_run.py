"""Tests for triage/run.py: case inputs, printing and the stage-1 bug-opening policy (fake Jira, fake input)."""
import io
from pathlib import Path

import pytest

from fakes import HonestLLM, make_verdict
from triage.bugs import BugDraft
from triage.graph import build_graph
from triage.run import act, case_inputs, print_result

CASES = Path(__file__).resolve().parent.parent / "cases"


class FakeJiraClient:
    def __init__(self, duplicates=None):
        self.duplicates = duplicates or {}  # label -> issue key
        self.created: list[tuple[BugDraft, str | None, list]] = []
        self.comments: list[tuple[str, str]] = []

    def find_open_by_label(self, label):
        return self.duplicates.get(label)

    def create_issue(self, draft, priority=None, extra_labels=()):
        self.created.append((draft, priority, list(extra_labels)))
        return f"{draft.project}-{len(self.created)}"

    def add_comment(self, key, text):
        self.comments.append((key, text))
        return "1"

    def browse_url(self, key):
        return f"https://jira/browse/{key}"


def draft(group_id="g1", show_stopper=False, **overrides):
    data = dict(group_id=group_id, project="PROD", summary=f"bug {group_id}", description="d", priority="High",
                labels=["triage-agent", f"triage-group-{group_id}"], show_stopper_proposed=show_stopper,
                confidence=0.9)
    data.update(overrides)
    return BugDraft(**data)


def answers(*replies):
    it = iter(replies)
    return lambda prompt: next(it)


def run_act(drafts, jira, mode="new_bugs", replies=()):
    return act(drafts, jira, mode, run_name="r1", input_fn=answers(*replies), out=io.StringIO())


def test_case_inputs_uses_results_diff_and_worktree():
    inp = case_inputs(CASES / "8939df930")
    assert inp["results_dir"].endswith("results") and inp["diff_path"].endswith("change.diff")
    worktree = CASES / "_worktrees" / "8939df930"
    assert inp["source_root"] == (str(worktree) if worktree.is_dir() else None)
    assert case_inputs(CASES / "8939df930", "results-full", "/src")["source_root"] == "/src"


def test_new_bug_waits_for_approval_and_reject_is_the_default():
    jira = FakeJiraClient()
    log = run_act([draft("a"), draft("b")], jira, replies=["a", ""])
    assert [r["action"] for r in log] == ["created", "rejected"]
    assert [(d.group_id, p, l) for d, p, l in jira.created] == [("a", None, [])]


def test_mode_none_creates_without_asking():
    jira = FakeJiraClient()
    log = run_act([draft("a")], jira, mode="none")  # no replies: asking would raise StopIteration
    assert log[0]["action"] == "created" and log[0]["key"] == "PROD-1"


def test_show_stopper_is_always_asked_even_in_mode_none():
    jira = FakeJiraClient()
    log = run_act([draft("a", show_stopper=True), draft("b", show_stopper=True)], jira, mode="none",
                  replies=["s", "a"])
    assert [(p, l) for _, p, l in jira.created] == [("Highest", ["show-stopper"]), (None, [])]
    assert [r["show_stopper"] for r in log] == [True, False]


def test_duplicate_gets_an_automatic_comment_not_a_new_bug():
    jira = FakeJiraClient(duplicates={"triage-group-a": "PROD-9"})
    log = run_act([draft("a", show_stopper=True)], jira)  # no question even for a proposed show stopper
    assert log == [{"group": "a", "groups": ["a"], "project": "PROD", "summary": "bug a", "action": "commented", "key": "PROD-9"}]
    assert jira.created == [] and jira.comments[0][0] == "PROD-9" and "run r1" in jira.comments[0][1]


def test_mode_all_asks_before_commenting():
    jira = FakeJiraClient(duplicates={"triage-group-a": "PROD-9"})
    assert run_act([draft("a")], jira, mode="all", replies=["n"])[0]["action"] == "rejected"
    assert jira.comments == []


def test_invalid_answer_is_asked_again():
    jira = FakeJiraClient()
    assert run_act([draft("a")], jira, replies=["maybe", "a"])[0]["action"] == "created"


def test_print_result_shows_groups_verdicts_and_drafts():
    result = build_graph(HonestLLM(make_verdict(show_stopper=True))).invoke(case_inputs(CASES / "8939df930"))
    out = io.StringIO()
    print_result(result, out)
    text = out.getvalue()
    assert text.startswith("Run: 3 failed tests -> 2 groups")
    assert text.count("show stopper proposed: YES") == 2
    assert "Bug drafts: 2" in text


def test_a_merged_bug_is_a_duplicate_when_any_of_its_groups_has_an_open_issue():
    jira = FakeJiraClient(duplicates={"triage-group-g2": "PROD-7"})
    d = draft("g1", group_ids=["g1", "g2"], labels=["triage-agent", "triage-group-g1", "triage-group-g2"])
    log = run_act([d], jira)
    assert log[0]["action"] == "commented" and log[0]["key"] == "PROD-7"
    assert log[0]["groups"] == ["g1", "g2"]
    assert jira.created == []
