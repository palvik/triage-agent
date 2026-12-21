"""Bug drafts: what the agent proposes to open in Jira for one failure group.

A draft is plain data. Nothing here talks to Jira: the bug-opening policy decides what happens to a
draft (new issue, comment on a duplicate, wait for approval), and `triage.jira` does the HTTP calls.
"""
import os
import re

from pydantic import BaseModel

from triage.diff import Hunk
from triage.grouping import FailureGroup
from triage.junit import Failure
from triage.stacktrace import shorten_trace
from triage.verdict import FailureVerdict

AGENT_LABEL = "triage-agent"
SHOW_STOPPER_LABEL = "show-stopper"

MAX_TESTS = 20
MAX_HUNK_LINES = 60
MAX_REPRO_TESTS = 5
MAX_EXPECTED_ACTUAL = 300

# All fix tests of the current cases live in the root project (checked 16.12); other modules: later.
GRADLE_TEST_TASK = ":test"

# "expected ... but was ..." in the three assertion styles WireMock tests use.
_EXPECTED_ACTUAL_RES = [
    re.compile(r"Expected:\s*(?P<expected>.*?)\s+but:\s*(?:was\s+)?(?P<actual>.*)", re.S),  # Hamcrest
    re.compile(r"expected:\s*<(?P<expected>.*?)>\s*but was:\s*<(?P<actual>.*)>", re.S),  # JUnit 5
    re.compile(r"expected:\s*(?P<expected>.*?)\s+but was:\s*(?P<actual>.*)", re.S | re.I),  # AssertJ
]

_DEFAULT_PROJECTS = {"PRODUCT": "PROD", "TEST": "AUT", "SYSTEM": "SYS"}


def project_for(category: str) -> str | None:
    """Jira project key for a verdict category; None for UNKNOWN (no ticket, the engineer gets the analysis)."""
    if category not in _DEFAULT_PROJECTS:
        return None
    return os.getenv(f"JIRA_PROJECT_{category}", _DEFAULT_PROJECTS[category])


def group_label(group_id: str) -> str:
    """Label that marks every issue of one failure group: the exact-duplicate key across runs."""
    return f"triage-group-{group_id}"


class BugDraft(BaseModel):
    """A bug the agent proposes for one failure group: plain data, the policy decides what to do with it."""
    group_id: str
    project: str
    summary: str
    description: str  # Jira wiki markup (REST API v2)
    priority: str  # Jira Priority name: Highest..Lowest
    labels: list[str]
    show_stopper_proposed: bool  # the LLM's proposal; only a human makes it a show stopper
    confidence: float

    @property
    def duplicate_label(self) -> str:
        """The label that finds this group's issue again in a later run (duplicate search)."""
        return group_label(self.group_id)


def draft_bug(group: FailureGroup, verdict: FailureVerdict, hunks: list[Hunk], run_name: str = "") -> BugDraft | None:
    """Turn one classified group into a bug draft; None when the verdict is UNKNOWN."""
    project = project_for(verdict.category)
    if project is None:
        return None
    return BugDraft(
        group_id=group.id,
        project=project,
        summary=_one_line(verdict.summary)[:250],
        description=render_description(group, verdict, hunks, run_name),
        priority=verdict.severity,
        labels=[AGENT_LABEL, group_label(group.id)],
        show_stopper_proposed=verdict.show_stopper,
        confidence=verdict.confidence,
    )


def render_description(group: FailureGroup, verdict: FailureVerdict, hunks: list[Hunk], run_name: str = "") -> str:
    """Bug description in Jira wiki markup: cause, failed tests, how to reproduce, suspected change, evidence and
    the first stack trace. Category and severity are not repeated: the project and the Priority field carry them;
    the confidence goes into the footer, for whoever reviews the agent's decisions."""
    lines = [
        "h3. Root cause",
        verdict.root_cause,
        "",
        f"h3. Failed tests ({group.size})",
    ]
    for f in group.failures[:MAX_TESTS]:
        lines.append(f"* {{{{{f.test_id}}}}} - {f.type}")
    if group.size > MAX_TESTS:
        lines.append(f"* ... and {group.size - MAX_TESTS} more")

    lines += ["", *render_reproduce(group, run_name)]

    lines += ["", "h3. Suspected change"]
    hunk = next((h for h in hunks if h.id == verdict.suspected_hunk), None)
    if hunk is not None:
        body = hunk.text().splitlines()
        if len(body) > MAX_HUNK_LINES:
            body = body[:MAX_HUNK_LINES] + ["... (cut)"]
        lines += [f"{{{{{hunk.id}}}}}", "{code:diff}", *body, "{code}"]
    elif verdict.suspected_hunk:
        lines.append(f"{{{{{verdict.suspected_hunk}}}}} (not found in the diff)")
    else:
        lines.append("none")

    lines += ["", "h3. Evidence"]
    for e in verdict.evidence:
        lines.append(f"* _{e.kind}_ {{{{{_one_line(e.ref)[:200]}}}}} - {e.why}")

    first = group.failures[0]
    trace = shorten_trace(first.stack_trace or first.message or "", first.classname)
    lines += ["", f"h3. Stack trace ({first.test_id})", "{noformat}", trace, "{noformat}"]

    footer = f"Opened by triage-agent. Group {group.id}"
    if run_name:
        footer += f", run {run_name}"
    footer += f", confidence {verdict.confidence:.2f}"
    lines += ["", f"_{footer}._"]
    return "\n".join(lines)


def gradle_filter(failure: Failure) -> str:
    """Gradle --tests filter for one test: Class$Nested.method (no parentheses, no parameters)."""
    method = failure.name.split("(", 1)[0].split("[", 1)[0].strip()
    return f"{failure.classname}.{method}"


def gradle_command(failures: list[Failure]) -> str:
    """One Gradle call that reruns the given tests (single quotes keep `$` of nested classes literal)."""
    filters = list(dict.fromkeys(gradle_filter(f) for f in failures))
    return f"./gradlew {GRADLE_TEST_TASK} " + " ".join(f"--tests '{t}'" for t in filters)


def expected_actual(failure: Failure) -> tuple[str, str]:
    """Expected and actual result of a failed test, from its assertion message or its exception."""
    message = (failure.message or "").replace("\r\n", "\n")
    for regex in _EXPECTED_ACTUAL_RES:
        m = regex.search(message)
        if m:
            return _short(m.group("expected")), _short(m.group("actual"))
    actual = message.strip()  # the whole message, one-lined and cut: a first line alone can be just "{"
    if failure.type and not actual.startswith(failure.type):
        actual = f"{failure.type}: {actual}".rstrip(": ")
    return "the test passes", _short(actual or failure.type or "the test fails")


def render_reproduce(group: FailureGroup, run_name: str = "") -> list[str]:
    """'How to reproduce' in wiki markup: the Gradle command and expected vs actual per test."""
    where = f"run {run_name}" if run_name else "the change under test"
    shown = group.failures[:MAX_REPRO_TESTS]
    lines = [
        "h3. How to reproduce",
        f"In a WireMock checkout of {where}:",
        "{code:bash}",
        gradle_command(shown),
        "{code}",
        "{noformat}",  # plain block: expected/actual may hold braces, stars, pipes
    ]
    for i, f in enumerate(shown):
        expected, actual = expected_actual(f)
        if i:
            lines.append("")
        lines += [f.test_id, f"  Expected: {expected}", f"  Actual:   {actual}"]
    if group.size > MAX_REPRO_TESTS:
        lines += ["", f"... and {group.size - MAX_REPRO_TESTS} more tests (see Failed tests)."]
    lines.append("{noformat}")
    return lines


def _short(text: str) -> str:
    """One line, literal \\n turned into spaces, cut to MAX_EXPECTED_ACTUAL chars."""
    text = _one_line(text.replace("\\n", " "))
    return text if len(text) <= MAX_EXPECTED_ACTUAL else text[:MAX_EXPECTED_ACTUAL] + " ..."


def _one_line(text: str) -> str:
    """Collapse all whitespace (newlines included) into single spaces."""
    return " ".join(text.split())
