"""Tests for triage/classify.py: the prompt text and the LLM call (with a fake LLM)."""
from pathlib import Path

import pytest
from langchain_core.messages import HumanMessage, SystemMessage

from fakes import FakeLLM, make_verdict
from triage.classify import DEFAULT_MODEL, MAX_MESSAGE, SYSTEM_PROMPT, classify_group, make_llm, render_group
from triage.diff import parse_diff
from triage.grouping import group_failures
from triage.junit import parse_reports
from triage.verdict import FailureVerdict

CASES = Path(__file__).resolve().parent.parent / "cases"
WORKTREES = CASES / "_worktrees"


def load(case_id):
    run = parse_reports(CASES / case_id / "results")
    hunks = parse_diff((CASES / case_id / "change.diff").read_text(encoding="utf-8"))
    return group_failures(run.failed, hunks), hunks


def by_size(groups, size):
    return next(g for g in groups if g.size == size)


def test_render_lists_every_failed_test_with_type_and_message():
    groups, hunks = load("fec249424")
    for g in groups:
        text = render_group(g, hunks)
        assert text.startswith(f"## Failed tests ({g.size})")
        for f in g.failures:
            assert f"### {f.test_id}" in text
            assert f"{f.kind}: {f.type}" in text


def test_render_shows_the_test_frame_and_jdk_origin_frame():
    groups, hunks = load("8939df930")
    text = render_group(by_size(groups, 2), hunks)
    assert "at java.util.zip.GZIPInputStream.readHeader(GZIPInputStream.java:197)" in text
    assert "EntityTest.java:58)" in text  # the test's own frame is not cut off
    assert "junit" not in text.lower()


def test_render_truncates_long_messages():
    groups, hunks = load("8939df930")
    http = by_size(groups, 1)
    long_message = "x" * (MAX_MESSAGE - 1) + "ENDY" + "z" * 500  # real messages here are shorter than the limit
    failure = http.failures[0].model_copy(update={"message": long_message})
    text = render_group(http.model_copy(update={"failures": [failure]}), hunks)
    assert f"message: {'x' * (MAX_MESSAGE - 1)}E\n" in text
    assert "ENDY" not in text and "z" not in text.split("message: ", 1)[1].split("\n", 1)[0]


def test_render_keeps_short_messages_whole():
    groups, hunks = load("8939df930")
    http = by_size(groups, 1)
    assert http.failures[0].message in render_group(http, hunks)


def test_render_shows_only_the_groups_hunks_when_it_has_some():
    groups, hunks = load("fec249424")
    npe = next(g for g in groups if g.hunks and "ResponseDefinitionBuilder" in g.hunks[0])
    text = render_group(npe, hunks)
    assert text.count("### hunk id: ") == 1
    assert f"### hunk id: {npe.hunks[0]}" in text
    assert "- wiremock-core/src/main/java/com/github/tomakehurst/wiremock/extension/Parameters.java" in text


def test_render_shows_the_whole_diff_when_the_group_has_no_hunk():
    groups, hunks = load("fec249424")
    json_group = next(g for g in groups if not g.hunks)
    assert render_group(json_group, hunks).count("### hunk id: ") == len(hunks) == 3


def test_render_without_diff():
    groups, _ = load("ca32b117f")
    text = render_group(groups[0], [])
    assert "(no diff given)" in text and text.endswith("## Changed files")


def test_render_test_source_only_with_source_root():
    if not (WORKTREES / "8939df930").is_dir():
        pytest.skip("case worktree not present")
    groups, hunks = load("8939df930")
    g = by_size(groups, 2)
    assert "test source:" not in render_group(g, hunks)
    with_source = render_group(g, hunks, str(WORKTREES / "8939df930"))
    assert with_source.count("test source:") == 2
    assert ">   58|" in with_source and ">   67|" in with_source


def test_every_ref_the_model_may_cite_is_in_the_prompt():
    # what the validator will check must be visible to the model
    groups, hunks = load("8939df930")
    for g in groups:
        text = render_group(g, hunks)
        for f in g.failures:
            assert f.test_id in text
        for hunk_id in g.hunks:
            assert hunk_id in text


def test_classify_group_sends_system_and_human_messages():
    groups, hunks = load("ca32b117f")
    expected = make_verdict(category="TEST")
    llm = FakeLLM(expected)
    assert classify_group(llm, groups[0], hunks) is expected
    (messages,) = llm.calls
    assert isinstance(messages[0], SystemMessage) and messages[0].content == SYSTEM_PROMPT
    assert isinstance(messages[1], HumanMessage) and messages[1].content == render_group(groups[0], hunks)


def test_system_prompt_names_all_categories():
    for category in ("PRODUCT", "TEST", "SYSTEM", "UNKNOWN"):
        assert f"- {category}:" in SYSTEM_PROMPT


@pytest.mark.parametrize("env, expected", [(None, DEFAULT_MODEL), ("", DEFAULT_MODEL), ("other-model", "other-model")])
def test_make_llm_takes_the_model_from_env_and_sends_no_temperature(monkeypatch, env, expected):
    created = []

    class FakeChat:
        def __init__(self, **kwargs):
            created.append(kwargs)

        def with_structured_output(self, schema):
            return schema

    monkeypatch.setattr("triage.classify.load_dotenv", lambda: None)  # do not read the real .env
    monkeypatch.setattr("triage.classify.ChatOpenAI", FakeChat)
    if env is None:
        monkeypatch.delenv("OPENAI_MODEL", raising=False)
    else:
        monkeypatch.setenv("OPENAI_MODEL", env)
    assert make_llm() is FailureVerdict
    assert created == [{"model": expected}]
