# triage-agent

Final project (Naya Junior AI Engineer): Test Failure Triage Agent for WireMock + Jira.

- `tools/make_product_case.py` - builds PRODUCT golden cases from real WireMock bug fixes
  (buggy main code + the fix's tests -> real failures with a known cause).
- `cases/<sha>/` - one golden case: `change.diff`, `metadata.json`, `results/*.xml`.
- `triage/` - the agent package. So far: `junit.py` (JUnit XML -> failures), `stacktrace.py` (frames),
  `diff.py` (unified diff -> hunks), `grouping.py` (pass 1: stack-trace signature; pass 2: merge groups that
  point to the same diff hunk).
- `python -m triage.cli cases/<id>` - show how a case's failures are grouped (`--json`, `--no-merge`, `--frames N`).
- `tests/` - pytest: `.venv\Scripts\python -m pytest`.
- `.env.example` - Jira and OpenAI settings; copy to `.env`.
