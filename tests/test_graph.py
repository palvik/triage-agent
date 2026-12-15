"""Tests for triage/graph.py (load_run -> group)."""
from pathlib import Path

import pytest

from triage.diff import Hunk
from triage.graph import build_graph, group, load_run
from triage.grouping import FailureGroup
from triage.junit import TestRun

CASES = Path(__file__).resolve().parent.parent / "cases"


def case_input(case_id: str) -> dict:
    case = CASES / case_id
    return {"results_dir": str(case / "results"), "diff_path": str(case / "change.diff")}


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


# --- the compiled graph -----------------------------------------------------------------------


def test_graph_shape_is_start_load_run_group_end():
    edges = {(e.source, e.target) for e in build_graph().get_graph().edges}
    assert edges == {("__start__", "load_run"), ("load_run", "group"), ("group", "__end__")}


@pytest.mark.parametrize("case_id, failed, groups", [("ca32b117f", 1, 1), ("8939df930", 3, 2), ("fec249424", 3, 3)])
def test_graph_on_golden_cases(case_id, failed, groups):
    state = build_graph().invoke(case_input(case_id))
    assert len(state["run"].failed) == failed
    assert len(state["groups"]) == groups
    assert sum(g.size for g in state["groups"]) == failed  # every failure lands in exactly one group


def test_graph_keeps_input_fields():
    inp = case_input("ca32b117f")
    state = build_graph().invoke(inp)
    assert state["results_dir"] == inp["results_dir"] and state["diff_path"] == inp["diff_path"]


def test_graph_without_diff_does_signature_grouping_only():
    state = build_graph().invoke({"results_dir": str(CASES / "8939df930" / "results"), "diff_path": None})
    assert len(state["groups"]) == 3
    assert all(g.hunks == [] for g in state["groups"])


def test_graph_propagates_missing_folder_error(tmp_path):
    with pytest.raises(FileNotFoundError):
        build_graph().invoke({"results_dir": str(tmp_path / "nope"), "diff_path": None})
