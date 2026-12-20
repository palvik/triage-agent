# WireMock playground

Run WireMock by hand: the fixed version (current `main` of the clone) and the buggy versions of the golden cases.
Windows PowerShell, Java 17+. Jars live outside git in `C:\Users\user\tools\wiremock` (override: `$env:WIREMOCK_JARS`).

```powershell
.\playground\build-jars.ps1                  # wiremock-fixed.jar + wiremock-<case>-buggy.jar (~2 min)
.\playground\repro.ps1 -Case 8939df930       # fixed vs buggy side by side
.\playground\repro.ps1 -Case fec249424
.\playground\start.ps1                       # fixed on :8080, Ctrl+C stops it
.\playground\start.ps1 -Version 8939df930 -Port 8081
```

| Case | What breaks | Seen from |
|---|---|---|
| `8939df930` | request labelled `Content-Encoding: gzip` with a plain body -> HTTP 500 `ZipException` (fixed: passed through as-is) | HTTP (`repro.ps1`) |
| `fec249424` | `null` parameter value -> `NullPointerException` / `JsonException` | Java API (`null-parameter.jsh` in `jshell`); over HTTP nulls are dropped before the buggy code |
| `ca32b117f` | dribbled (chunked, delayed) body stream not closed | nothing outside: a resource leak, only the test sees it |

## Playing by hand (server from `start.ps1` on :8080)

```powershell
# a stub: GET /hello -> 200 JSON
Invoke-RestMethod -Method Post http://localhost:8080/__admin/mappings -ContentType application/json -Body '{
  "request":  { "method": "GET", "url": "/hello" },
  "response": { "status": 200, "jsonBody": { "msg": "hi" }, "headers": { "Content-Type": "application/json" } } }'
Invoke-RestMethod http://localhost:8080/hello                   # -> msg = hi
Invoke-RestMethod http://localhost:8080/__admin/mappings        # all stubs
Invoke-RestMethod http://localhost:8080/__admin/requests        # request journal: what came in, what matched
```

Unmatched requests get 404 with a "closest stub" diff. More: response templating (`"transformers": ["response-template"]`),
delays (`"fixedDelayMilliseconds"`), faults (`"fault": "CONNECTION_RESET_BY_PEER"`), webhooks, proxying and recording -
https://wiremock.org/docs/
