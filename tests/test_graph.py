"""Tests for triage/graph.py (load_run -> group -> classify <-> validate -> propose_bugs). The LLM is a fake: no network, no cost."""
from pathlib import Path

import pytest

from fakes import FakeLLM, HonestLLM, make_verdict
from triage.diff import Hunk
from triage.bugs import BugDraft
from triage.graph import build_graph, classify, group, load_run, propose_bugs, validate
from triage.grouping import FailureGroup
from triage.junit import TestRun
from triage.verdict import FailureVerdict

CASES = Path(__file__).resolve().parent.parent / "cases"


def case_input(case_id: str, with_source: bool = False) -> dict:
    case = CASES / case_id
    inp = {"results_dir": str(case / "results"), "diff_path": str(case / "change.diff")}
    if with_source:
        inp["source_root"] = str(CASES / "_worktrees" / case_id)
    return inp


# --- nodes, called directly -------------------------------------------------------------------


def test_load_run_returns_only_its_fields():
    out = load_run(case_input("8939df930"))
    assert set(out) == {"run", "hunks"}
    assert isinstance(out["run"], TestRun) and len(out["run"].failed) == 3
    assert len(out["hunks"]) == 3 and all(isinstance(h, Hunk) for h in out["hunks"])


@pytest.mark.parametrize("diff_path", [None, ""])
def test_load_run_without_diff_gives_no_hunks(diff_path):
    out = load_run({"results_dir": str(CASES / "8939df930" / "results"), "diff_path": diff_path})
    assert out["hunks"] == []


def test_load_run_diff_path_key_may_be_absent():
    out = load_run({"results_dir": str(CASES / "8939df930" / "results")})
    assert out["hunks"] == []


def test_load_run_fails_loudly_on_missing_results_folder(tmp_path):
    with pytest.raises(FileNotFoundError):
        load_run({"results_dir": str(tmp_path / "nope"), "diff_path": None})


def test_group_returns_a_list_of_groups():
    state = case_input("8939df930")
    state.update(load_run(state))
    out = group(state)
    assert set(out) == {"groups"}
    assert isinstance(out["groups"], list)  # regression: once returned the node function itself
    assert all(isinstance(g, FailureGroup) for g in out["groups"])


def test_classify_calls_the_llm_once_per_group_and_keys_by_group_id():
    state = case_input("8939df930")
    state.update(load_run(state))
    state.update(group(state))
    first, second = make_verdict(summary="first"), make_verdict(summary="second")
    llm = FakeLLM(first, second)
    out = classify(state, llm)
    assert set(out) == {"verdicts", "attempts"} and out["attempts"] == 1
    assert len(llm.calls) == len(state["groups"]) == 2
    assert list(out["verdicts"]) == [g.id for g in state["groups"]]
    assert [v.summary for v in out["verdicts"].values()] == ["first", "second"]


def classified_state(case_id, *verdicts):
    state = case_input(case_id)
    state.update(load_run(state))
    state.update(group(state))
    state.update(classify(state, FakeLLM(*verdicts)))
    return state


def test_propose_bugs_makes_one_draft_per_group_in_group_order():
    state = classified_state("8939df930", make_verdict(category="PRODUCT"), make_verdict(category="TEST"))
    out = propose_bugs(state)
    assert set(out) == {"drafts"}
    assert all(isinstance(d, BugDraft) for d in out["drafts"])
    assert [d.group_id for d in out["drafts"]] == [g.id for g in state["groups"]]
    assert [d.project for d in out["drafts"]] == ["PROD", "AUT"]
    assert all("run 8939df930" in d.description for d in out["drafts"])  # run name = case folder


def test_propose_bugs_skips_unknown_verdicts():
    state = classified_state("8939df930", make_verdict(category="UNKNOWN"), make_verdict(category="SYSTEM"))
    assert [d.project for d in propose_bugs(state)["drafts"]] == ["SYS"]


def valid_verdict(state, index, **overrides):
    """A verdict whose facts exist: the first diff hunk and the group's first failed test."""
    test_id = state["groups"][index].failures[0].test_id
    data = {"suspected_hunk": state["hunks"][0].id, "evidence": [{"kind": "test", "ref": test_id, "why": ""}]}
    return make_verdict(**(data | overrides))


def state_with_one_bad_verdict(attempts):
    state = classified_state("8939df930")
    good, bad = (g.id for g in state["groups"])
    state["verdicts"] = {good: valid_verdict(state, 0),
                         bad: valid_verdict(state, 1, suspected_hunk="Foo.java@@-1,1+1,1", show_stopper=True)}
    state["attempts"] = attempts
    return state, good, bad


def test_validate_reports_only_the_bad_group_and_keeps_verdicts_for_the_retry():
    state, good, bad = state_with_one_bad_verdict(attempts=1)
    out = validate(state)
    assert set(out) == {"verdicts", "errors"}
    assert list(out["errors"]) == [bad] and "Foo.java" in out["errors"][bad][0]
    assert out["verdicts"] == state["verdicts"]


def test_validate_turns_a_bad_verdict_into_unknown_when_attempts_run_out():
    state, good, bad = state_with_one_bad_verdict(attempts=2)
    out = validate(state)
    assert out["verdicts"][good] == state["verdicts"][good]
    assert (out["verdicts"][bad].category, out["verdicts"][bad].show_stopper) == ("UNKNOWN", False)
    assert list(out["errors"]) == [bad]  # kept: tells the human why it is UNKNOWN
    assert state["verdicts"][bad].category == "PRODUCT"  # the node does not change the state in place


# --- the compiled graph -----------------------------------------------------------------------


def test_graph_shape():
    edges = {(e.source, e.target) for e in build_graph(FakeLLM()).get_graph().edges}
    assert edges == {
        ("__start__", "load_run"), ("load_run", "group"), ("group", "classify"),
        ("classify", "validate"), ("validate", "classify"), ("validate", "propose_bugs"),
        ("propose_bugs", "__end__"),
    }


@pytest.mark.parametrize("case_id, failed, groups", [("ca32b117f", 1, 1), ("8939df930", 3, 2), ("fec249424", 3, 3)])
def test_graph_on_golden_cases(case_id, failed, groups):
    llm = HonestLLM()
    state = build_graph(llm).invoke(case_input(case_id))
    assert len(state["run"].failed) == failed
    assert len(state["groups"]) == groups
    assert sum(g.size for g in state["groups"]) == failed  # every failure lands in exactly one group
    assert len(llm.calls) == groups
    assert set(state["verdicts"]) == {g.id for g in state["groups"]}
    assert all(isinstance(v, FailureVerdict) for v in state["verdicts"].values())
    assert state["errors"] == {} and state["attempts"] == 1
    assert {i for d in state["drafts"] for i in d.groups} == {g.id for g in state["groups"]}


def run_with_answers(*answers):
    """Run 8939df930 (2 groups); each answer is "good" or "bad", in the order of the LLM calls."""
    state = classified_state("8939df930")
    verdicts = []
    for call, answer in enumerate(answers):
        index = min(call, 1)  # call 0 = first group; later calls = second group (the only one retried)
        hunk = {} if answer == "good" else {"suspected_hunk": "Foo.java@@-1,1+1,1"}
        verdicts.append(valid_verdict(state, index, **hunk))
    llm = FakeLLM(*verdicts)
    return build_graph(llm).invoke(case_input("8939df930")), llm


def test_graph_retries_only_the_bad_group_and_tells_the_llm_why():
    state, llm = run_with_answers("good", "bad", "good")
    assert len(llm.calls) == 3
    first, second, retry = (messages[1].content for messages in llm.calls)
    assert "previous answer was rejected" not in first + second
    assert retry.startswith(second) and "suspected_hunk is not in the diff: Foo.java@@-1,1+1,1" in retry
    assert [v.category for v in state["verdicts"].values()] == ["PRODUCT", "PRODUCT"]
    assert state["errors"] == {} and state["attempts"] == 2


def test_graph_stops_after_one_retry_and_opens_no_bug_for_the_bad_group():
    state, llm = run_with_answers("good", "bad", "bad", "good")
    assert len(llm.calls) == 3  # the 4th answer is never asked for
    assert [v.category for v in state["verdicts"].values()] == ["PRODUCT", "UNKNOWN"]
    good, bad = (g.id for g in state["groups"])
    assert list(state["errors"]) == [bad]
    assert [d.groups for d in state["drafts"]] == [[good]]


def test_graph_passes_source_root_to_the_prompt():
    if not (CASES / "_worktrees" / "8939df930").is_dir():
        pytest.skip("case worktree not present")
    llm = FakeLLM()
    build_graph(llm).invoke(case_input("8939df930", with_source=True))
    human_texts = [messages[1].content for messages in llm.calls]
    assert all("test source:" in text for text in human_texts)


def test_graph_without_source_root_has_no_test_source():
    llm = FakeLLM()
    build_graph(llm).invoke(case_input("8939df930"))
    assert not any("test source:" in messages[1].content for messages in llm.calls)


def test_graph_keeps_input_fields():
    inp = case_input("ca32b117f")
    state = build_graph(FakeLLM()).invoke(inp)
    assert state["results_dir"] == inp["results_dir"] and state["diff_path"] == inp["diff_path"]


def test_graph_without_diff_does_signature_grouping_only():
    state = build_graph(FakeLLM()).invoke({"results_dir": str(CASES / "8939df930" / "results"), "diff_path": None})
    assert len(state["groups"]) == 3
    assert all(g.hunks == [] for g in state["groups"])


def test_graph_propagates_missing_folder_error(tmp_path):
    llm = FakeLLM()
    with pytest.raises(FileNotFoundError):
        build_graph(llm).invoke({"results_dir": str(tmp_path / "nope"), "diff_path": None})
    assert llm.calls == []


def test_graph_propagates_llm_errors():
    class BrokenLLM:
        def invoke(self, messages):
            raise RuntimeError("model unavailable")

    with pytest.raises(RuntimeError, match="model unavailable"):
        build_graph(BrokenLLM()).invoke(case_input("ca32b117f"))
