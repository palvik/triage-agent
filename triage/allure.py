"""Allure results enriched with the agent's verdicts.

Allure 2 can read plain JUnit XML, but then the report knows nothing about the triage. This module writes
Allure's own result files (one `<uuid>-result.json` per test case of the JUnit XML, passed ones included) and
adds what the agent found to every failed test:

- Categories tab: one category per verdict (PRODUCT / TEST / SYSTEM / UNKNOWN), via `categories.json`;
- Behaviors tab: epic = verdict category, feature = the group's bug summary, so one cause = one feature;
- labels: tag = category, severity from the Jira priority, the group id;
- links: the Jira issue of the group (when one was created or commented);
- description: verdict, bug title, root cause, expected vs actual, how to reproduce, suspected change, evidence;
- attachments: the bug draft exactly as it goes to Jira, and the suspected hunk.

Allure sanitises descriptionHtml (style and class attributes, <hr> are removed) and its CSS reset flattens bold,
headings, margins and bullets; only paragraphs, <pre> and text survive. So the description separates sections with
an empty line and a "■ HEADING" line, and the same analysis also goes in as an HTML attachment ("Triage analysis"),
which Allure shows in an iframe with its own styles.

Then:  allure generate --single-file <results dir> -o <report dir> --clean
"""
import hashlib
import html
import json
import uuid
import xml.etree.ElementTree as ET
from datetime import datetime
from pathlib import Path

from triage.bugs import expected_actual, gradle_command

ALLURE_SEVERITY = {"Highest": "blocker", "High": "critical", "Medium": "normal", "Low": "minor", "Lowest": "trivial"}
_ASSERTION_TYPES = ("AssertionError", "AssertionFailedError", "ComparisonFailure", "MultipleFailuresError")

CATEGORIES = [
    {"name": "Product bugs (agent: PRODUCT)", "messageRegex": r"(?s)\[PRODUCT .*",
     "matchedStatuses": ["failed", "broken"]},
    {"name": "Test bugs (agent: TEST)", "messageRegex": r"(?s)\[TEST .*", "matchedStatuses": ["failed", "broken"]},
    {"name": "Environment problems (agent: SYSTEM)", "messageRegex": r"(?s)\[SYSTEM .*",
     "matchedStatuses": ["failed", "broken"]},
    {"name": "Unclear (agent: UNKNOWN)", "messageRegex": r"(?s)\[UNKNOWN .*", "matchedStatuses": ["failed", "broken"]},
    {"name": "Not triaged", "matchedStatuses": ["failed", "broken"]},
]


def _status(element_type: str | None) -> str:
    """failed = an assertion did not hold; broken = an unexpected exception (Allure's convention)."""
    t = element_type or ""
    return "failed" if any(a in t for a in _ASSERTION_TYPES) else "broken"


def _millis(timestamp: str | None) -> int:
    """Epoch milliseconds of an ISO timestamp (JUnit `timestamp`); now when missing or unreadable."""
    if timestamp:
        try:
            return int(datetime.fromisoformat(timestamp.replace("Z", "+00:00")).timestamp() * 1000)
        except ValueError:
            pass
    return int(datetime.now().timestamp() * 1000)


def _test_cases(results_dir: Path):
    """(suite timestamp, testcase element) for every test case of the run, in report-name order."""
    for path in sorted(Path(results_dir).glob("TEST-*.xml"), key=lambda p: p.name):
        root = ET.parse(path).getroot()
        for suite in [root] if root.tag == "testsuite" else list(root.iter("testsuite")):
            for tc in suite.iter("testcase"):
                yield suite.get("timestamp"), tc


MAX_HUNK_LINES = 40

_ATTACHMENT_STYLE = """
body { font: 14px/1.45 system-ui, sans-serif; color: #172b4d; margin: 12px; }
hr { border: 0; border-top: 1px solid #dfe1e6; margin: 14px 0 10px; }
.h { font-weight: 700; font-size: 12px; letter-spacing: .06em; color: #5e6c84; margin-bottom: 4px; }
.k { font-weight: 700; }
pre { white-space: pre-wrap; word-break: break-all; background: #f4f5f7; padding: 8px; border-radius: 4px;
      font: 12px/1.4 ui-monospace, Consolas, monospace; margin: 4px 0; }
code { font: 12px ui-monospace, Consolas, monospace; background: #f4f5f7; padding: 1px 3px; border-radius: 3px; }
p { margin: 0 0 6px; }
"""


def _analysis_html(group, verdict, failure, issue: str | None, issue_url: str | None, hunk_text: str | None,
                   styled: bool = False) -> str:
    """The agent's analysis for one failed test.

    styled=False: for Allure's Description (survives its sanitiser and CSS reset);
    styled=True: for the HTML attachment (<hr> between sections, CSS classes).
    """
    e = html.escape
    k = ' class="k"' if styled else ""  # the sanitiser drops class attributes anyway: keep the description clean
    show = "yes (needs a human decision)" if verdict.show_stopper else "no"

    def section(title: str, *body: str) -> list[str]:
        if styled:
            return ["<hr>", f'<p class="h">{e(title)}</p>', *body]
        return ["<p>&nbsp;</p>", f"<p>■ {e(title)}</p>", *body]

    rows = [f'<p><span{k}>Agent verdict:</span> {e(verdict.category)}, confidence {verdict.confidence:.2f}, '
            f'severity {e(verdict.severity)}, show stopper proposed: {show}</p>']
    if issue:
        target = f'<a href="{e(issue_url)}" target="_blank">{e(issue)}</a>' if issue_url else e(issue)
        rows.append(f'<p><span{k}>Jira:</span> {target}</p>')
    rows += section("BUG", f'<p{k}>{e(verdict.summary)}</p>', f"<p>{e(verdict.root_cause)}</p>")

    expected, actual = expected_actual(failure)
    this_test = [f'<p><span{k}>Expected:</span> {e(expected)}</p>',
                 f'<p><span{k}>Actual:</span> {e(actual)}</p>']
    if group.size > 1:
        this_test.append(f"<p>Same cause as {group.size - 1} other failed test(s) of group {e(group.id)}.</p>")
    rows += section("THIS TEST", *this_test)
    rows += section("HOW TO REPRODUCE", f"<pre>{e(gradle_command(group.failures))}</pre>")

    if verdict.suspected_hunk:
        change = [f'<p><code>{e(verdict.suspected_hunk)}</code>{"" if hunk_text else " (not in the diff)"}</p>']
        if hunk_text:
            lines = hunk_text.splitlines()
            if len(lines) > MAX_HUNK_LINES:
                lines = lines[:MAX_HUNK_LINES] + ["... (cut, see the attachment)"]
            change.append(f"<pre>{e(chr(10).join(lines))}</pre>")
        rows += section("SUSPECTED CHANGE", *change)
    if verdict.evidence:
        rows += section("EVIDENCE", *(f"<p>• <i>{e(ev.kind)}</i> <code>{e(ev.ref[:200])}</code>: {e(ev.why)}</p>"
                                      for ev in verdict.evidence))
    return "\n".join(rows)


def _analysis_page(body: str, title: str) -> str:
    """Wrap the styled analysis into a full HTML page for the "Triage analysis" attachment."""
    return (f'<!DOCTYPE html><html><head><meta charset="utf-8"><title>{html.escape(title)}</title>'
            f"<style>{_ATTACHMENT_STYLE}</style></head><body>{body}</body></html>")


def _draft_text(draft, issue: str | None) -> str:
    """The bug draft as it goes to Jira: fields first, then the description (Jira wiki markup)."""
    head = [
        f"Project:  {draft.project}",
        f"Type:     Bug",
        f"Priority: {draft.priority}",
        f"Labels:   {', '.join(draft.labels)}",
        f"Summary:  {draft.summary}",
        f"Jira:     {issue or 'not sent (dry run, rejected or waiting for approval)'}",
        "",
        "--- description (Jira wiki markup) ---",
    ]
    return "\n".join(head) + "\n" + draft.description + "\n"


def write_allure_results(result: dict, out_dir: Path, issues: dict[str, str] | None = None, jira_url: str = "",
                         run_name: str = "", extra_env: dict[str, str] | None = None) -> Path:
    """Write Allure results for one graph run into `out_dir` (emptied first); returns `out_dir`.

    result: the graph's final state (results_dir, groups, verdicts, hunks).
    issues: group id -> Jira issue key, from the act step (created or commented).
    """
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    for old in out_dir.iterdir():
        if old.is_file():
            old.unlink()
    issues = issues or {}
    hunks = {h.id: h for h in result.get("hunks", [])}
    group_of = {f.test_id: g for g in result.get("groups", []) for f in g.failures}
    verdicts = result.get("verdicts", {})
    drafts = {g: d for d in result.get("drafts", []) for g in d.groups}  # a merged bug covers several groups

    count = 0
    for timestamp, tc in _test_cases(Path(result["results_dir"])):
        classname, name = tc.get("classname", ""), tc.get("name", "")
        method = name.split("(", 1)[0]
        full_name = f"{classname}.{method}"
        outer = classname.split("$", 1)[0]
        package, _, simple = outer.rpartition(".")
        start = _millis(timestamp)
        test = {
            "uuid": str(uuid.uuid4()),
            "historyId": hashlib.md5(f"{classname}#{name}".encode()).hexdigest(),
            "name": name,
            "fullName": full_name,
            "status": "passed",
            "stage": "finished",
            "start": start,
            "stop": start + int(float(tc.get("time") or 0) * 1000),
            "labels": [
                {"name": "framework", "value": "junit5"},
                {"name": "package", "value": package},
                {"name": "testClass", "value": classname},
                {"name": "testMethod", "value": method},
                {"name": "parentSuite", "value": package},
                {"name": "suite", "value": simple},
                {"name": "subSuite", "value": classname.split("$", 1)[1] if "$" in classname else simple},
            ],
            "links": [],
            "attachments": [],
        }
        problem = tc.find("failure")
        if problem is None:
            problem = tc.find("error")
        if tc.find("skipped") is not None:
            test["status"] = "skipped"
        elif problem is not None:
            test["status"] = _status(problem.get("type"))
            message = problem.get("message") or problem.get("type") or ""
            details = {"message": message, "trace": problem.text or ""}
            group = group_of.get(f"{classname}#{name}")
            verdict = verdicts.get(group.id) if group else None
            if verdict is not None:
                details["message"] = f"[{verdict.category} {verdict.confidence:.2f} · group {group.id}] {message}"
                issue = issues.get(group.id)
                issue_url = f"{jira_url.rstrip('/')}/browse/{issue}" if issue and jira_url else None
                hunk = hunks.get(verdict.suspected_hunk) if verdict.suspected_hunk else None
                test["labels"] += [
                    {"name": "epic", "value": verdict.category},
                    {"name": "feature", "value": verdict.summary},
                    {"name": "tag", "value": verdict.category},
                    {"name": "severity", "value": ALLURE_SEVERITY.get(verdict.severity, "normal")},
                ]
                if verdict.show_stopper:
                    test["labels"].append({"name": "tag", "value": "show-stopper-proposed"})
                if issue:
                    test["links"].append({"name": issue, "url": issue_url or issue, "type": "issue"})
                failure = next(f for f in group.failures if f.test_id == f"{classname}#{name}")
                hunk_text = hunk.text() if hunk else None
                test["descriptionHtml"] = _analysis_html(group, verdict, failure, issue, issue_url, hunk_text)
                styled = _analysis_html(group, verdict, failure, issue, issue_url, hunk_text, styled=True)
                source = f"{uuid.uuid4()}-attachment.html"
                (out_dir / source).write_text(_analysis_page(styled, f"Triage: {name}"), encoding="utf-8")
                test["attachments"].append({"name": "Triage analysis", "source": source, "type": "text/html"})
                draft = drafts.get(group.id)
                if draft is not None:
                    source = f"{uuid.uuid4()}-attachment.txt"
                    (out_dir / source).write_text(_draft_text(draft, issue), encoding="utf-8")
                    test["attachments"].append({"name": f"Bug draft ({draft.project})", "source": source,
                                                "type": "text/plain"})
                if hunk is not None:
                    source = f"{uuid.uuid4()}-attachment.diff"
                    (out_dir / source).write_text(hunk.text(), encoding="utf-8")
                    test["attachments"].append({"name": "Suspected change", "source": source, "type": "text/plain"})
            test["statusDetails"] = details
        (out_dir / f"{test['uuid']}-result.json").write_text(json.dumps(test, ensure_ascii=False), encoding="utf-8")
        count += 1

    (out_dir / "categories.json").write_text(json.dumps(CATEGORIES, indent=2), encoding="utf-8")
    env = {"Run": run_name or Path(result["results_dir"]).parent.name,
           "Failed tests": str(len(group_of)), "Groups": str(len(result.get("groups", []))),
           "Bugs in Jira": str(len(set(issues.values())))}
    env.update(extra_env or {})
    (out_dir / "environment.properties").write_text(
        "".join(f"{k.replace(' ', '.')}={v}\n" for k, v in env.items()), encoding="utf-8")
    (out_dir / "executor.json").write_text(json.dumps(
        {"name": "triage-agent", "type": "local", "reportName": f"Triage · {env['Run']}"}), encoding="utf-8")
    return out_dir
