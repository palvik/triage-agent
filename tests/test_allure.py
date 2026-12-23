"""Tests for triage/allure.py: Allure result files with the agent's verdicts (fake LLM, no Allure binary)."""
import json
import re
from pathlib import Path

from fakes import HonestLLM, make_verdict
from triage.allure import CATEGORIES, write_allure_results
from triage.graph import build_graph
from triage.run import case_inputs

CASES = Path(__file__).resolve().parent.parent / "cases"
HUNK = "wiremock-core/src/main/java/com/github/tomakehurst/wiremock/common/StreamSources.java@@-112,12+109,7"


def run_case(case_id, *verdicts):
    return build_graph(HonestLLM(*verdicts)).invoke(case_inputs(CASES / case_id))


def results(out: Path) -> list[dict]:
    return [json.loads(p.read_text(encoding="utf-8")) for p in out.glob("*-result.json")]


def labels(test, name):
    return [l["value"] for l in test["labels"] if l["name"] == name]


def test_one_result_per_test_case_with_passed_and_failed(tmp_path):
    result = run_case("8939df930")
    tests = results(write_allure_results(result, tmp_path))
    assert len(tests) == 19  # metadata totals.tests
    assert sum(t["status"] == "passed" for t in tests) == 16
    assert all(t["stage"] == "finished" and t["stop"] >= t["start"] for t in tests)
    assert len({t["uuid"] for t in tests}) == 19


def test_assertion_is_failed_exception_is_broken(tmp_path):
    tests = {t["name"]: t for t in results(write_allure_results(run_case("8939df930"), tmp_path))}
    assert tests["acceptsAndLogsRequestLabelledGzipWhoseBodyIsNotGzipped()"]["status"] == "failed"
    assert tests["leavesDataUnchangedWhenLabelledGzipButNotGzipped()"]["status"] == "broken"


def test_failed_tests_carry_the_verdict_issue_and_hunk(tmp_path):
    verdict = make_verdict(category="PRODUCT", severity="Highest", show_stopper=True, suspected_hunk=HUNK,
                           summary="Gzip check removed")
    result = run_case("8939df930", verdict)
    issues = {result["groups"][0].id: "PROD-7"}
    out = write_allure_results(result, tmp_path, issues, jira_url="https://x.atlassian.net/")
    failed = [t for t in results(out) if t["status"] != "passed"]
    assert len(failed) == 3
    for t in failed:
        assert re.fullmatch(CATEGORIES[0]["messageRegex"], t["statusDetails"]["message"])
        assert labels(t, "epic") == ["PRODUCT"] and labels(t, "feature") == ["Gzip check removed"]
        assert labels(t, "story") == []  # Behaviors: category -> bug -> tests, no extra level
        assert labels(t, "severity") == ["blocker"]
        assert "show-stopper-proposed" in labels(t, "tag")
        html = t["descriptionHtml"]
        assert "./gradlew :test --tests" in html and "Gzip check removed" in html
        assert "Expected:" in html and "Actual:" in html
        assert "<p>■ HOW TO REPRODUCE</p>" in html and "<p>&nbsp;</p>" in html
        assert "<hr>" not in html and "style=" not in html and "class=" not in html
        assert "PROD-7" in html or "Same cause as" in html
        attachments = {a["name"]: (out / a["source"]).read_text(encoding="utf-8") for a in t["attachments"]}
        assert set(attachments) == {"Triage analysis", "Bug draft (PROD)", "Suspected change"}
        page = attachments["Triage analysis"]
        assert page.startswith("<!DOCTYPE html>") and "<style>" in page
        assert page.count("<hr>") >= 4 and '<p class="h">HOW TO REPRODUCE</p>' in page and "Gzip check removed" in page
        assert next(a for a in t["attachments"] if a["name"] == "Triage analysis")["type"] == "text/html"
        assert attachments["Suspected change"].startswith("@@")
        draft = attachments["Bug draft (PROD)"]
        assert draft.startswith("Project:  PROD\nType:     Bug\nPriority: Highest\n")
        assert "Summary:  Gzip check removed" in draft and "h3. How to reproduce" in draft
    linked = [t for t in failed if t["links"]]
    assert [l["url"] for t in linked for l in t["links"]] == ["https://x.atlassian.net/browse/PROD-7"]


def test_messages_match_their_category_only(tmp_path):
    result = run_case("fec249424", make_verdict(category="TEST"), make_verdict(category="SYSTEM"),
                      make_verdict(category="UNKNOWN"))
    failed = [t for t in results(write_allure_results(result, tmp_path)) if t["status"] != "passed"]
    by_category = {}
    for t in failed:
        matched = [c["name"] for c in CATEGORIES[:4] if re.fullmatch(c["messageRegex"], t["statusDetails"]["message"])]
        assert len(matched) == 1
        by_category[labels(t, "epic")[0]] = matched[0]
    assert set(by_category) == {"TEST", "SYSTEM", "UNKNOWN"}


def test_nested_class_suites_and_html_is_escaped(tmp_path):
    result = run_case("8939df930", make_verdict(root_cause="<script>x</script>"))
    tests = results(write_allure_results(result, tmp_path))
    nested = next(t for t in tests if "$ChunkedTransferEncoding" in t["fullName"])
    assert labels(nested, "suite") == ["GzipAcceptanceTest"] and labels(nested, "subSuite") == ["ChunkedTransferEncoding"]
    assert all("<script>" not in t.get("descriptionHtml", "") for t in tests)


def test_side_files_and_old_results_removed(tmp_path):
    (tmp_path / "stale-result.json").write_text("{}")
    out = write_allure_results(run_case("ca32b117f"), tmp_path, run_name="ca32b117f", extra_env={"Model": "m"})
    assert not (out / "stale-result.json").exists()
    assert json.loads((out / "categories.json").read_text())[-1]["name"] == "Not triaged"
    env = (out / "environment.properties").read_text()
    assert "Run=ca32b117f\n" in env and "Failed.tests=1\n" in env and "Model=m\n" in env
    assert json.loads((out / "executor.json").read_text())["reportName"] == "Triage · ca32b117f"


def test_expected_actual_is_per_test(tmp_path):
    failed = [t for t in results(write_allure_results(run_case("8939df930"), tmp_path)) if t["status"] != "passed"]
    by_name = {t["name"]: t["descriptionHtml"] for t in failed}
    assert "Expected:</span> is &quot;response body&quot;" in by_name[
        "acceptsAndLogsRequestLabelledGzipWhoseBodyIsNotGzipped()"]
    assert "Actual:</span> java.io.EOFException" in by_name["decompressesEmptyDataLabelledGzipToEmptyData()"]


def test_unknown_verdict_has_no_bug_draft_attachment(tmp_path):
    failed = [t for t in results(write_allure_results(run_case("ca32b117f", make_verdict(category="UNKNOWN")),
                                                      tmp_path)) if t["status"] != "passed"]
    assert failed and all(not any(a["name"].startswith("Bug draft") for a in t["attachments"]) for t in failed)
