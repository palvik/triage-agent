"""Tests for triage/evaluate.py: scoring a graph result against a case's metadata (fake LLM)."""
import io
from pathlib import Path

from fakes import HonestLLM, make_verdict
from triage.evaluate import load_cases, print_table, score_case, summarize
from triage.graph import build_graph
from triage.run import case_inputs

CASES = Path(__file__).resolve().parent.parent / "cases"
HUNK = "wiremock-core/src/main/java/com/github/tomakehurst/wiremock/common/StreamSources.java@@-112,12+109,7"


def result_for(case_id, *verdicts):
    return build_graph(HonestLLM(*verdicts)).invoke(case_inputs(CASES / case_id))


def meta(case_id):
    return load_cases([case_id])[0]


def test_load_cases_reads_usable_cases_in_name_order():
    ids = [m["case_id"] for m in load_cases()]
    assert ids == sorted(ids) and {"ca32b117f", "8939df930", "fec249424"} <= set(ids)
    assert [m["case_id"] for m in load_cases(["fec249424"])] == ["fec249424"]


def test_score_counts_correct_groups_hunks_extra_bugs_and_false_show_stoppers():
    result = result_for("8939df930",
                        make_verdict(suspected_hunk=HUNK, show_stopper=True),
                        make_verdict(category="TEST"))
    s = score_case(meta("8939df930"), result)
    assert s["failed_tests"] == 3 and len(s["groups"]) == 2
    assert [g["correct"] for g in s["groups"]] == [True, False]
    assert [g["hunk_in_buggy_file"] for g in s["groups"]] == [True, False]
    assert (s["bug_drafts"], s["expected_bugs"], s["extra_bugs"]) == (2, 1, 1)
    assert s["show_stopper_false_alarms"] == 1


def test_unknown_gives_no_bug_and_no_extra():
    s = score_case(meta("ca32b117f"), result_for("ca32b117f", make_verdict(category="UNKNOWN")))
    assert (s["bug_drafts"], s["extra_bugs"]) == (0, 0)


def test_summary_and_table():
    scores = [
        score_case(meta("ca32b117f"), result_for("ca32b117f", make_verdict())),
        score_case(meta("8939df930"), result_for("8939df930", make_verdict(), make_verdict(category="SYSTEM"))),
    ]
    summary = summarize(scores)
    assert summary["groups"] == 3 and abs(summary["group_accuracy"] - 2 / 3) < 1e-9
    assert summary["cases_all_correct"] == 1 and summary["extra_bugs"] == 1
    out = io.StringIO()
    print_table(scores, summary, out)
    assert out.getvalue().count("\n| ") == 2 and "Group accuracy 67%" in out.getvalue()
