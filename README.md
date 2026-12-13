# triage-agent

Final project (Naya Junior AI Engineer): Test Failure Triage Agent for WireMock + Jira.

- `tools/make_product_case.py` - builds PRODUCT golden cases from real WireMock bug fixes
  (buggy main code + the fix's tests -> real failures with a known cause).
- `cases/<sha>/` - one golden case: `change.diff`, `metadata.json`, `results/*.xml`.
- `.env.example` - Jira settings; copy to `.env`.
