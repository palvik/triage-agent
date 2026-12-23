"""Triage graph (LangGraph): load_run -> group -> classify <-> validate -> propose_bugs."""
from functools import partial
from pathlib import Path
from typing import TypedDict

from langgraph.graph import END, START, StateGraph

from triage.bugs import BugDraft, draft_bugs
from triage.classify import classify_group, make_llm
from triage.diff import Hunk, parse_diff
from triage.grouping import FailureGroup, group_failures
from triage.junit import TestRun, parse_reports
from triage.validate import check_verdict
from triage.verdict import FailureVerdict

MAX_ATTEMPTS = 2  # the first answer + one retry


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
    # filled by classify: how many times it ran
    attempts: int
    # filled by validate: {group id: problems of its verdict}
    errors: dict[str, list[str]]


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
    """Node: one LLM call per group -> verdicts; on a retry only the groups with errors are asked again."""
    verdicts = dict(state.get("verdicts", {}))
    errors = state.get("errors", {})
    for g in state["groups"]:
        if g.id in verdicts and g.id not in errors:
            continue
        verdicts[g.id] = classify_group(llm, g, state["hunks"], state.get("source_root"), errors.get(g.id))
    return {"verdicts": verdicts, "attempts": state.get("attempts", 0) + 1}


def validate(state: TriageState) -> dict:
    """Node: check every verdict against the facts -> errors; out of attempts: a bad verdict becomes UNKNOWN."""
    verdicts = dict(state["verdicts"])
    errors = {}
    for g in state["groups"]:
        problems = check_verdict(verdicts[g.id], g, state["hunks"])
        if not problems:
            continue
        errors[g.id] = problems
        if state["attempts"] >= MAX_ATTEMPTS:
            verdicts[g.id] = verdicts[g.id].model_copy(
                update={"category": "UNKNOWN", "show_stopper": False}
            )
    return {"verdicts": verdicts, "errors": errors}


def route_after_validate(state: TriageState) -> str:
    """Router: back to classify while there are errors and attempts left, otherwise on to propose_bugs."""
    if state["errors"] and state["attempts"] < MAX_ATTEMPTS:
        return "classify"
    return "propose_bugs"


def propose_bugs(state: TriageState) -> dict:
    """Node: one bug draft per cause (groups with the same suspected hunk merged, none for UNKNOWN) -> drafts."""
    run_name = Path(state["results_dir"]).parent.name
    drafts = draft_bugs(state["groups"], state["verdicts"], state["hunks"], run_name)
    return {"drafts": drafts}


def build_graph(llm=None):
    """Compile the graph START -> load_run -> group -> classify -> validate -> propose_bugs -> END.

    validate sends bad verdicts back to classify once (MAX_ATTEMPTS).

    llm: the model to use; tests pass a fake, None means make_llm().
    """
    if llm is None:
        llm = make_llm()
    builder = StateGraph(TriageState)
    builder.add_node("load_run", load_run)
    builder.add_node("group", group)
    builder.add_node("classify", partial(classify, llm=llm))
    builder.add_node("validate", validate)
    builder.add_node("propose_bugs", propose_bugs)
    builder.add_edge(START, "load_run")
    builder.add_edge("load_run", "group")
    builder.add_edge("group", "classify")
    builder.add_edge("classify", "validate")
    builder.add_conditional_edges("validate", route_after_validate, ["classify", "propose_bugs"])
    builder.add_edge("propose_bugs", END)
    return builder.compile()
