"""Mini evaluation: run the graph on every usable case and compare with the case's metadata (the answer key).

    python -m triage.evaluate                    # all usable cases in cases/
    python -m triage.evaluate ca32b117f 8939df930

Never touches Jira. Per case: category per group, suspected hunk inside a buggy file, proposed show stoppers
(false alarms when the case is not a show stopper) and bug drafts vs. real causes (extra bugs).
Writes a JSON next to the printed table: eval/runs/<timestamp>.json.
"""
import argparse
import json
import sys
from datetime import datetime
from pathlib import Path

from dotenv import load_dotenv

from triage.run import case_inputs

ROOT = Path(__file__).resolve().parent.parent
CASES = ROOT / "cases"
RUNS = ROOT / "eval" / "runs"


def load_cases(ids: list[str] | None = None) -> list[dict]:
    """metadata.json of the usable golden cases (all, or only the given ids), sorted by id."""
    cases = []
    for meta_path in sorted(CASES.glob("*/metadata.json"), key=lambda p: p.parent.name):
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        if meta.get("usable") and (not ids or meta["case_id"] in ids):
            cases.append(meta)
    return cases


def score_case(meta: dict, result: dict) -> dict:
    """Compare one graph result with the case's answer key."""
    expected = meta["expected_category"]
    buggy = set(meta.get("buggy_files", []))
    expected_bugs = meta.get("expected_bugs", 1)
    show_stopper_expected = meta.get("show_stopper", False)
    groups = []
    for g in result["groups"]:
        v = result["verdicts"][g.id]
        hunk_file = v.suspected_hunk.split("@@", 1)[0] if v.suspected_hunk else None
        groups.append({
            "group": g.id,
            "tests": g.size,
            "category": v.category,
            "confidence": v.confidence,
            "correct": v.category == expected,
            "hunk_in_buggy_file": hunk_file in buggy if hunk_file else False,
            "show_stopper_proposed": v.show_stopper,
            "suspected_hunk": v.suspected_hunk,
            "summary": v.summary,
        })
    drafts = len(result.get("drafts", []))
    return {
        "case": meta["case_id"],
        "expected": expected,
        "failed_tests": len(result["run"].failed),
        "groups": groups,
        "bug_drafts": drafts,
        "expected_bugs": expected_bugs,
        "extra_bugs": max(0, drafts - expected_bugs),
        "show_stopper_false_alarms": 0 if show_stopper_expected else sum(g["show_stopper_proposed"] for g in groups),
    }


def summarize(scores: list[dict]) -> dict:
    """Totals over all cases: group accuracy, hunk hits, bug drafts vs real bugs, false show stoppers."""
    groups = [g for s in scores for g in s["groups"]]
    product = [g for s in scores if s["expected"] == "PRODUCT" for g in s["groups"]]
    return {
        "cases": len(scores),
        "groups": len(groups),
        "group_accuracy": sum(g["correct"] for g in groups) / len(groups) if groups else 0.0,
        "cases_all_correct": sum(all(g["correct"] for g in s["groups"]) for s in scores),
        "product_hunk_hits": f"{sum(g['hunk_in_buggy_file'] for g in product)}/{len(product)}",
        "bug_drafts": sum(s["bug_drafts"] for s in scores),
        "expected_bugs": sum(s["expected_bugs"] for s in scores),
        "extra_bugs": sum(s["extra_bugs"] for s in scores),
        "show_stopper_false_alarms": sum(s["show_stopper_false_alarms"] for s in scores),
    }


def print_table(scores: list[dict], summary: dict, out=sys.stdout) -> None:
    """Print the per-case scores as a Markdown table, then the summary line."""
    print("| case | expected | failed | groups | verdicts (category confidence) | hunk ok | bugs / real | "
          "false show stoppers |", file=out)
    print("|---|---|---|---|---|---|---|---|", file=out)
    for s in scores:
        verdicts = ", ".join(f"{'✓' if g['correct'] else '✗'} {g['category']} {g['confidence']:.2f}" for g in s["groups"])
        hunks = f"{sum(g['hunk_in_buggy_file'] for g in s['groups'])}/{len(s['groups'])}"
        if s["expected"] != "PRODUCT":
            hunks = "-"  # only PRODUCT cases have a buggy hunk to find
        print(f"| {s['case']} | {s['expected']} | {s['failed_tests']} | {len(s['groups'])} | {verdicts} | {hunks} | "
              f"{s['bug_drafts']} / {s['expected_bugs']} | {s['show_stopper_false_alarms']} |", file=out)
    print(f"\nGroup accuracy {summary['group_accuracy']:.0%} ({summary['groups']} groups), "
          f"cases fully right {summary['cases_all_correct']}/{summary['cases']}, "
          f"PRODUCT hunk hits {summary['product_hunk_hits']}, "
          f"bug drafts {summary['bug_drafts']} for {summary['expected_bugs']} real causes "
          f"(extra {summary['extra_bugs']}), false show stoppers {summary['show_stopper_false_alarms']}.", file=out)


def main(argv=None) -> int:
    """Run the graph on every golden case, score it against metadata.json and save eval/runs/<time>.json."""
    p = argparse.ArgumentParser(prog="python -m triage.evaluate", description=__doc__.split("\n")[0])
    p.add_argument("cases", nargs="*", help="case ids (default: all usable)")
    p.add_argument("--results", default="results", help="results | results-full")
    args = p.parse_args(argv)

    load_dotenv()
    from triage.classify import model_name
    from triage.graph import build_graph

    graph = build_graph()
    scores = []
    for meta in load_cases(args.cases):
        print(f"... {meta['case_id']}", file=sys.stderr)
        result = graph.invoke(case_inputs(CASES / meta["case_id"], args.results))
        scores.append(score_case(meta, result))
    summary = {"model": model_name(), **summarize(scores)}
    print_table(scores, summary)

    RUNS.mkdir(parents=True, exist_ok=True)
    out_path = RUNS / f"{datetime.now():%Y%m%d-%H%M%S}.json"
    out_path.write_text(json.dumps({"summary": summary, "cases": scores}, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"\nSaved: {out_path.relative_to(ROOT)}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
