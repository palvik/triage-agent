"""Classify one failure group with an LLM (no tools): group -> FailureVerdict."""

import os

from dotenv import load_dotenv
from langchain_core.messages import HumanMessage, SystemMessage
from langchain_openai import ChatOpenAI

from triage.diff import Hunk
from triage.grouping import FailureGroup
from triage.source import failing_test_source
from triage.verdict import FailureVerdict

DEFAULT_MODEL = "gpt-6-luna"

MAX_MESSAGE = 1000
MAX_FRAMES = 12

SYSTEM_PROMPT = """You are a test failure triage engineer for WireMock, an HTTP mock server written in Java.
You get one group of failed tests from a regression run: test ids, exception types, messages, stack frames,
and the git diff of the change under test. The failures in the group are believed to share one cause.
When the source of a failed test is given, use it to see what the test expects.

Decide the category:
- PRODUCT: the change broke WireMock main code. Typical signs: a stack frame points into a changed hunk;
  the test checks behaviour that the change touched.
- TEST: the test is wrong or outdated: it asserts old behaviour that the change altered on purpose,
  or the test code itself is broken. Compare what the test expects with what the change does: an intended
  behaviour change means TEST.
- SYSTEM: the environment, not the code: port already in use, OutOfMemoryError, time zone or locale,
  missing file or keystore, no network, file permissions.
- UNKNOWN: the input is not enough to decide. Prefer UNKNOWN over a guess.

Rules:
- Use only facts from the input. Copy every evidence ref exactly as it appears in the input.
- suspected_hunk must be one of the hunk ids from the input, or null.
- For PRODUCT, always name the hunk that causes the failure.
- show_stopper is true only if core WireMock functionality is broken for most users
  (the server does not start, stubs do not match, responses are not served); otherwise false.
- confidence is your probability that the category is right.
"""


def render_group(group: FailureGroup, hunks: list[Hunk], source_root: str | None = None) -> str:
    """The user message for the LLM: each failed test (message, frames, test source) and the diff hunks."""
    lines = [f"## Failed tests ({group.size})"]
    for f in group.failures:
        lines.append(f"### {f.test_id}")
        lines.append(f"{f.kind}: {f.type}")
        lines.append(f"message: {(f.message or '')[:MAX_MESSAGE]}")
        frames = [fr for i, fr in enumerate(f.frames) if i == 0 or fr.is_wiremock()]
        if source_root:
            source = failing_test_source(f, source_root)
            if source:
                lines.append("test source:")
                lines.append(source)
        for fr in frames[:MAX_FRAMES]:
            lines.append(f"  at {fr.short()}")
    lines.append("")
    lines.append("## Diff hunks")
    shown = [h for h in hunks if h.id in group.hunks] or hunks
    if not shown:
        lines.append("(no diff given)")
    for h in shown:
        lines.append(f"### hunk id: {h.id}")
        lines.append(h.text())

    lines.append("")
    lines.append("## Changed files")
    for path in sorted({h.file for h in hunks}):
        lines.append(f"- {path}")
    return "\n".join(lines)


def model_name() -> str:
    """The model to use: OPENAI_MODEL from .env, else DEFAULT_MODEL."""
    load_dotenv()
    return os.getenv("OPENAI_MODEL") or DEFAULT_MODEL


def make_llm():
    """The model answering as FailureVerdict. No temperature: gpt-6-luna accepts only its default."""
    llm = ChatOpenAI(model=model_name())
    return llm.with_structured_output(FailureVerdict)


def render_problems(problems: list[str]) -> str:
    """The retry hint for the LLM: what was wrong in its previous answer."""
    lines = ["## Your previous answer was rejected"]
    for problem in problems:
        lines.append(f"- {problem}")
    lines.append("Answer again. Cite only facts that appear in the input above, copied exactly.")
    return "\n".join(lines)


def classify_group(llm, group: FailureGroup, hunks: list[Hunk], source_root: str | None = None,
                   problems: list[str] | None = None) -> FailureVerdict:
    """Ask the LLM for the verdict of one failure group; problems = why its previous answer was rejected."""
    text = render_group(group, hunks, source_root)
    if problems:
        text += "\n\n" + render_problems(problems)
    messages = [
        SystemMessage(content=SYSTEM_PROMPT),
        HumanMessage(content=text),
    ]
    return llm.invoke(messages)
