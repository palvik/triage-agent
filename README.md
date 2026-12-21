# triage-agent

Final project (Naya Junior AI Engineer): Test Failure Triage Agent for WireMock + Jira.

- `tools/make_product_case.py` - builds PRODUCT golden cases from real WireMock bug fixes
  (buggy main code + the fix's tests -> real failures with a known cause).
- `cases/<sha>/` - one golden case: `change.diff`, `metadata.json`, `results/*.xml`.
- `triage/` - the agent package: `junit.py` (JUnit XML -> failures), `stacktrace.py` (frames),
  `diff.py` (unified diff -> hunks), `grouping.py` (pass 1: stack-trace signature; pass 2: merge groups that
  point to the same diff hunk), `graph.py` (LangGraph: load_run -> group -> classify -> propose_bugs),
  `classify.py` + `verdict.py` (LLM, structured output), `bugs.py` (bug drafts), `jira.py` (Jira client),
  `allure.py` (Allure results with the verdicts).
- `python -m triage.cli cases/<id>` - show how a case's failures are grouped (`--json`, `--no-merge`, `--frames N`).
- `python -m triage.run cases/<id>` - triage one case: dry run by default; `--jira` acts in Jira (comment on
  duplicates, ask before new bugs); `--allure [DIR]` writes Allure results (default `out/allure-results/<id>`).
- `python -m triage.evaluate` - run all usable cases and score them against `metadata.json` (`eval/runs/`).
- `tests/` - pytest.
- `docs/` - project brief (Russian), course map, graph picture and the consultation deck; copies of
  `naya-final-project/docs/`, refreshed before a commit.

## Python environment
The agent runs in WSL2 Ubuntu: on Windows, Smart App Control blocks the `meteorjson` DLL that LangGraph needs.

```bash
python3 -m venv ~/venvs/triage-agent
~/venvs/triage-agent/bin/pip install -r <(grep -v '^colorama==' requirements.lock | tr -d '\r')
cd /mnt/c/dev/my/naya-final-project/triage-agent
source ~/venvs/triage-agent/bin/activate
python -m pytest -p no:cacheprovider
python -m triage.cli cases/8939df930
```
- `.env.example` - Jira and OpenAI settings; copy to `.env`.

## Allure report (Windows)
Allure 2 CLI needs Java (17+). Installed from Maven Central (`io.qameta.allure:allure-commandline`, zip) into
`C:\Users\user\tools\allure-2.46.2`. After `python -m triage.run cases/<id> --allure` (in WSL), on Windows:

```powershell
C:\Users\user\tools\allure-2.46.2\bin\allure.bat generate --single-file out\allure-results\<id> -o out\allure-report\<id> --clean
```
`out/allure-report/<id>/index.html` opens without a server. Categories tab = the agent's categories;
Behaviors tab = category -> bug -> tests. Each failed test: Description = the agent's analysis (verdict, bug,
expected/actual, how to reproduce, suspected change, evidence); attachments "Triage analysis" (the same, formatted),
"Bug draft (<project>)" (exactly what goes to Jira) and "Suspected change" (the hunk); the Jira link when the run
used `--jira`. Allure strips styles and most tags from descriptions, hence the plain "■ HEADING" layout there.

## Cleaning Jira (e.g. before the demo)

`tools/jira_cleanup.py` works only on issues labelled `triage-agent` in PROD/AUT/SYS (GOLD and hand-made issues are
never selected; the client also refuses an issue without the label):

    python tools/jira_cleanup.py                 # list, change nothing
    python tools/jira_cleanup.py --close         # comment + move the open ones to Done
    python tools/jira_cleanup.py --delete        # delete for good, after you type "delete"
    python tools/jira_cleanup.py --close --label triage-group-<id>   # one failure group only

A closed issue no longer counts as a duplicate, so the next run opens a fresh bug for that group.
