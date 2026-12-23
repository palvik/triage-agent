"""Run the triage graph on one case and (optionally) act in Jira.

    python -m triage.run cases/8939df930                 # dry run: groups, verdicts, bug drafts
    python -m triage.run cases/8939df930 --jira          # + Jira: comment on duplicates, ask before new bugs
    python -m triage.run cases/8939df930 --jira --approval-mode none
    python -m triage.run cases/8939df930 --allure        # + Allure results in out/allure-results/<case>

Bug-opening policy, stage 1 (CLAUDE.md): a comment on an open duplicate is automatic; a new bug waits for
the engineer's Approve (approval_mode=new_bugs, the default); a proposed show stopper is always asked.
The approval here is a console prompt - a stand-in for the LangGraph interrupt + FastAPI endpoint.
"""
import argparse
import sys
from pathlib import Path

from dotenv import load_dotenv

APPROVAL_MODES = ("none", "new_bugs", "all")
SHOW_STOPPER_PRIORITY = "Highest"


def case_inputs(case_dir: Path, results: str = "results", source_root: str | None = None) -> dict:
    """Graph input for a case folder: results/, change.diff and the case worktree as source root."""
    diff = case_dir / "change.diff"
    if source_root is None:
        worktree = case_dir.parent / "_worktrees" / case_dir.name
        source_root = str(worktree) if worktree.is_dir() else None
    return {
        "results_dir": str(case_dir / results),
        "diff_path": str(diff) if diff.is_file() else None,
        "source_root": source_root,
    }


def print_result(result: dict, out=sys.stdout) -> None:
    """Print groups, verdicts and bug drafts of a graph result to the console."""
    run = result["run"]
    groups = result["groups"]
    print(f"Run: {len(run.failed)} failed tests -> {len(groups)} groups", file=out)
    for g in groups:
        v = result["verdicts"][g.id]
        print(f"\n[{g.id}] {g.size} test(s): {v.category}  confidence {v.confidence:.2f}  "
              f"severity {v.severity}  show stopper proposed: {'YES' if v.show_stopper else 'no'}", file=out)
        print(f"  {v.summary}", file=out)
        print(f"  suspected hunk: {v.suspected_hunk or '-'}", file=out)
        for f in g.failures:
            print(f"    - {f.test_id}  ({f.type})", file=out)
    drafts = result.get("drafts", [])
    print(f"\nBug drafts: {len(drafts)}", file=out)
    for d in drafts:
        print(f"  {d.project}  {d.priority:<7}  {d.summary}", file=out)


def ask(prompt: str, choices: str, default: str, input_fn=input) -> str:
    """Ask until the answer is one of `choices`; Enter gives `default`."""
    while True:
        answer = input_fn(prompt).strip().lower() or default
        if answer in choices:
            return answer


def act(drafts, jira, approval_mode: str = "new_bugs", run_name: str = "", input_fn=input, out=sys.stdout) -> list[dict]:
    """Apply the bug-opening policy to the drafts; returns one record per draft (what was done)."""
    log = []
    for d in drafts:
        record = {"group": d.group_id, "groups": d.groups, "project": d.project, "summary": d.summary}
        duplicate = next(filter(None, (jira.find_open_by_label(label) for label in d.duplicate_labels)), None)
        if duplicate:
            if approval_mode == "all" and ask(f"\nComment on {duplicate} ({d.summary})? [y/N] ", "yn", "n", input_fn) != "y":
                record["action"] = "rejected"
            else:
                text = f"Seen again in run {run_name or '?'}: {d.summary} (confidence {d.confidence:.2f})."
                jira.add_comment(duplicate, text)
                record.update(action="commented", key=duplicate)
                print(f"  commented on {duplicate}: {jira.browse_url(duplicate)}", file=out)
            log.append(record)
            continue

        if d.show_stopper_proposed:
            print(f"\nSHOW STOPPER proposed for {d.project}: {d.summary} (confidence {d.confidence:.2f})", file=out)
            choice = ask("  [s] show stopper (Highest)  [a] normal bug  [r] reject  (default r): ", "sar", "r", input_fn)
        elif approval_mode == "none":
            choice = "a"
        else:
            print(f"\nNew bug for {d.project} [{d.priority}]: {d.summary} (confidence {d.confidence:.2f})", file=out)
            choice = ask("  [a] approve  [r] reject  (default r): ", "ar", "r", input_fn)

        if choice == "r":
            record["action"] = "rejected"
        else:
            show_stopper = choice == "s"
            key = jira.create_issue(
                d,
                priority=SHOW_STOPPER_PRIORITY if show_stopper else None,
                extra_labels=["show-stopper"] if show_stopper else [],
            )
            record.update(action="created", key=key, show_stopper=show_stopper)
            print(f"  created {key}: {jira.browse_url(key)}", file=out)
        log.append(record)
    return log


def main(argv=None) -> int:
    """Run the graph on one case, print the result, then act in Jira (--jira) and write Allure results (--allure)."""
    p = argparse.ArgumentParser(prog="python -m triage.run", description=__doc__.split("\n")[0])
    p.add_argument("case", type=Path, help="case folder, e.g. cases/8939df930")
    p.add_argument("--results", default="results", help="results folder inside the case (results | results-full)")
    p.add_argument("--source-root", help="WireMock checkout for test sources (default: cases/_worktrees/<id>)")
    p.add_argument("--jira", action="store_true", help="act in Jira (default: dry run)")
    p.add_argument("--approval-mode", choices=APPROVAL_MODES, default="new_bugs")
    p.add_argument("--allure", nargs="?", const="", metavar="DIR",
                   help="write Allure results with the verdicts (default dir: out/allure-results/<case>)")
    args = p.parse_args(argv)

    load_dotenv()
    from triage.graph import build_graph  # imports langgraph: keep --help fast and Windows-friendly

    result = build_graph().invoke(case_inputs(args.case, args.results, args.source_root))
    print_result(result)

    log, jira_url = [], ""
    if not args.jira:
        print("\nDry run: nothing sent to Jira (add --jira to act).")
    else:
        from triage.jira import JiraClient

        jira = JiraClient.from_env()
        jira_url = jira.base_url
        try:
            log = act(result.get("drafts", []), jira, args.approval_mode, run_name=args.case.name)
        finally:
            jira.close()

    if args.allure is not None:
        from triage.allure import write_allure_results
        from triage.classify import model_name

        out = Path(args.allure) if args.allure else Path("out") / "allure-results" / args.case.name
        issues = {g: r["key"] for r in log if r.get("key") for g in r.get("groups", [r["group"]])}
        write_allure_results(result, out, issues, jira_url, run_name=args.case.name,
                             extra_env={"Model": model_name()})
        print(f"\nAllure results: {out}  ->  allure generate --single-file {out} -o out/allure-report/"
              f"{args.case.name} --clean")
    return 0


if __name__ == "__main__":
    sys.exit(main())
