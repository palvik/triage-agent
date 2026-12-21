"""Clean the agent's issues out of Jira, e.g. before a demo.

Only issues labelled `triage-agent` in PROD/AUT/SYS (JIRA_PROJECT_*) are touched: GOLD and issues made by hand
are never selected, and the client refuses any issue without the label.

Usage (from triage-agent; Windows .venv or WSL, reads .env):
    python tools/jira_cleanup.py                    # list the agent's issues, change nothing
    python tools/jira_cleanup.py --close            # close the open ones (comment + move to Done)
    python tools/jira_cleanup.py --delete           # delete all of them for good; asks you to type "delete"
    python tools/jira_cleanup.py --close --label triage-group-5d23aac4   # only one failure group
"""
import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))  # run as a script: make `triage` importable

from dotenv import load_dotenv  # noqa: E402

from triage.bugs import AGENT_LABEL  # noqa: E402
from triage.jira import JiraClient, JiraError, _SAFE_LABEL_RE  # noqa: E402

MAX_ISSUES = 100
CLOSE_COMMENT = "Closed by cleanup: an issue from a test run of the agent."
CONFIRM_WORD = "delete"


def select(jira: JiraClient, labels: list[str], open_only: bool) -> list[dict]:
    """The agent's issues (with every extra label given), newest first."""
    for label in labels:
        if not _SAFE_LABEL_RE.match(label):
            raise JiraError(f"unsafe label: {label!r}")
    condition = " AND ".join(f'labels = "{label}"' for label in [AGENT_LABEL, *labels])
    if open_only:
        condition += " AND statusCategory != Done"
    return jira.search(condition, fields=["summary", "status", "priority", "created"], max_results=MAX_ISSUES)


def show(issues: list[dict], out=print) -> None:
    """Print one line per issue: key, status, priority, created date, summary."""
    for i in issues:
        f = i["fields"]
        priority = (f.get("priority") or {}).get("name", "-")
        out(f"  {i['key']:<9} {f['status']['name']:<12} {priority:<8} {f['created'][:10]}  {f['summary'][:80]}")


def main(argv=None, input_fn=input, out=print, jira: JiraClient | None = None) -> int:
    """List, close or delete the agent's issues; returns 1 when something failed or was not confirmed."""
    p = argparse.ArgumentParser(prog="python tools/jira_cleanup.py", description=__doc__.split("\n")[0])
    action = p.add_mutually_exclusive_group()
    action.add_argument("--close", action="store_true", help="close the open issues (comment + Done)")
    action.add_argument("--delete", action="store_true", help="delete the issues for good (asks to confirm)")
    p.add_argument("--label", action="append", default=[], help="only issues with this label too (repeatable)")
    args = p.parse_args(argv)

    if jira is None:
        load_dotenv()
        jira = JiraClient.from_env()
    issues = select(jira, args.label, open_only=args.close)
    what = "open issues" if args.close else "issues"
    out(f"{len(issues)} {what} of the agent in {', '.join(jira.projects)}"
        + (f" with {', '.join(args.label)}" if args.label else "") + ":")
    show(issues, out)
    if len(issues) == MAX_ISSUES:
        out(f"(first {MAX_ISSUES} only: run again for the rest)")
    if not issues or not (args.close or args.delete):
        return 0

    if args.delete:
        answer = input_fn(f'Delete these {len(issues)} issues for good? Jira has no undo. Type "{CONFIRM_WORD}": ')
        if answer.strip() != CONFIRM_WORD:
            out("Nothing deleted.")
            return 1

    failed = 0
    for i in issues:
        key = i["key"]
        try:
            if args.close:
                out(f"  {key}: closed -> {jira.close_issue(key, CLOSE_COMMENT)}")
            else:
                jira.delete_issue(key)
                out(f"  {key}: deleted")
        except JiraError as e:
            failed += 1
            out(f"  {key}: FAILED {e}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
