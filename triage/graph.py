"""Triage graph (LangGraph): load_run -> group."""
from pathlib import Path
from typing import TypedDict
from langgraph.graph import END, START, StateGraph

from triage.diff import Hunk, parse_diff
from triage.grouping import FailureGroup, group_failures
from triage.junit import TestRun, parse_reports


class TriageState(TypedDict):
    # input:
    results_dir: str
    diff_path: str | None
    # filled by load_run:
    run: TestRun
    hunks: list[Hunk]
    # filled by group:
    groups: list[FailureGroup]


def load_run(state: TriageState) -> dict:
    results_dir = Path(state["results_dir"])
    if not results_dir.is_dir():
        raise FileNotFoundError(f"results folder not found: {results_dir}")
    run = parse_reports(results_dir)

    diff_path = state.get("diff_path")
    if diff_path:
        hunks = parse_diff(Path(diff_path).read_text(encoding="utf-8"))
    else:
        hunks = []

    return {"run": run, "hunks": hunks}


def group(state: TriageState) -> dict:
    groups = group_failures(state["run"].failed, state["hunks"])
    return {"groups": groups}


def build_graph():
    builder = StateGraph(TriageState)
    builder.add_node("load_run", load_run)
    builder.add_node("group", group)
    builder.add_edge(START, "load_run")
    builder.add_edge("load_run", "group")
    builder.add_edge("group", END)
    return builder.compile()
