# triage-agent

Final project (Naya Junior AI Engineer): Test Failure Triage Agent for WireMock + Jira.

- `tools/make_product_case.py` - builds PRODUCT golden cases from real WireMock bug fixes
  (buggy main code + the fix's tests -> real failures with a known cause).
- `cases/<sha>/` - one golden case: `change.diff`, `metadata.json`, `results/*.xml`.
- `triage/` - the agent package. So far: `junit.py` (JUnit XML -> failures), `stacktrace.py` (frames),
  `diff.py` (unified diff -> hunks), `grouping.py` (pass 1: stack-trace signature; pass 2: merge groups that
  point to the same diff hunk).
- `python -m triage.cli cases/<id>` - show how a case's failures are grouped (`--json`, `--no-merge`, `--frames N`).
- `tests/` - pytest.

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
