"""Triage graph (LangGraph): load_run -> group -> classify -> propose_bugs."""
from functools import partial
from pathlib import Path
from typing import TypedDict

from langgraph.graph import END, START, StateGraph

from triage.bugs import BugDraft, draft_bug
from triage.classify import classify_group, make_llm
from triage.diff import Hunk, parse_diff
from triage.grouping import FailureGroup, group_failures
from triage.junit import TestRun, parse_reports
from triage.verdict import FailureVerdict


class TriageState(TypedDict):
    """The graph state: inputs first, then what each node adds."""
    # input:
    results_dir: str
    diff_path: str | None
    source_root: str | None
    # filled by load_run:
    run: TestRun
    hunks: list[Hunk]
    # filled by group:
    groups: list[FailureGroup]
    # filled by classify:
    verdicts: dict[str, FailureVerdict]
    # filled by propose_bugs:
    drafts: list[BugDraft]


def load_run(state: TriageState) -> dict:
    """Node: read the JUnit XML reports and the diff -> run, hunks."""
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
    """Node: put failures with one cause together (signature, then shared hunk) -> groups."""
    groups = group_failures(state["run"].failed, state["hunks"])
    return {"groups": groups}


def classify(state: TriageState, llm) -> dict:
    """Node: one LLM call per group -> verdicts {group id: FailureVerdict}."""
    verdicts = {}
    for g in state["groups"]:
        verdicts[g.id] = classify_group(llm, g, state["hunks"], state.get("source_root"))
    return {"verdicts": verdicts}


def propose_bugs(state: TriageState) -> dict:
    """Node: a bug draft per classified group (none for UNKNOWN) -> drafts."""
    run_name = Path(state["results_dir"]).parent.name
    drafts = []
    for g in state["groups"]:
        verdict = state["verdicts"][g.id]
        draft = draft_bug(g, verdict, state["hunks"], run_name)
        if draft is not None:
            drafts.append(draft)
    return {"drafts": drafts}


def build_graph(llm=None):
    """Compile the graph START -> load_run -> group -> classify -> propose_bugs -> END.

    llm: the model to use; tests pass a fake, None means make_llm().
    """
    if llm is None:
        llm = make_llm()
    builder = StateGraph(TriageState)
    builder.add_node("load_run", load_run)
    builder.add_node("group", group)
    builder.add_node("classify", partial(classify, llm=llm))
    builder.add_node("propose_bugs", propose_bugs)
    builder.add_edge(START, "load_run")
    builder.add_edge("load_run", "group")
    builder.add_edge("group", "classify")
    builder.add_edge("classify", "propose_bugs")
    builder.add_edge("propose_bugs", END)
    return builder.compile()
