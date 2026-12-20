# Shows a golden-case bug by hand, the fixed WireMock next to the buggy one of the case.
#   .\playground\repro.ps1 -Case 8939df930   # over HTTP: starts fixed (port 8080) and buggy (8081) servers, sends a
#                                            # request labelled gzip whose body is not gzipped -> buggy: HTTP 500
#   .\playground\repro.ps1 -Case fec249424   # Java API: null parameter values -> buggy: NullPointerException.
#                                            # Not visible over HTTP (WireMock drops nulls from stub JSON first).
# ca32b117f (dribbled body stream not closed) is a resource leak: invisible from outside, only the test sees it.
param(
    [Parameter(Mandatory = $true)][ValidateSet("8939df930", "fec249424")][string]$Case,
    [int]$FixedPort = 8080,
    [int]$BuggyPort = 8081
)
$ErrorActionPreference = "Stop"
$jars = if ($env:WIREMOCK_JARS) { $env:WIREMOCK_JARS } else { "C:\Users\user\tools\wiremock" }
$fixedJar = Join-Path $jars "wiremock-fixed.jar"
$buggyJar = Join-Path $jars "wiremock-$Case-buggy.jar"
foreach ($j in $fixedJar, $buggyJar) { if (-not (Test-Path $j)) { throw "$j not found: run .\playground\build-jars.ps1" } }
$logs = Join-Path (Split-Path -Parent $PSScriptRoot) "out\playground"
New-Item -ItemType Directory -Force $logs | Out-Null

Add-Type -AssemblyName System.Net.Http
$script:http = [System.Net.Http.HttpClient]::new()
$script:http.Timeout = [TimeSpan]::FromSeconds(15)

# Returns @{ Status; Body } for any status code (Invoke-WebRequest throws on 4xx/5xx and hides the body).
function Send-Http([string]$Method, [string]$Url, [string]$Body, [hashtable]$Headers = @{},
                   [string]$ContentType = "application/json") {
    $req = [System.Net.Http.HttpRequestMessage]::new([System.Net.Http.HttpMethod]::new($Method), $Url)
    if ($Body) { $req.Content = [System.Net.Http.StringContent]::new($Body, [Text.Encoding]::UTF8, $ContentType) }
    foreach ($k in $Headers.Keys) {
        # Content-Encoding and the like are content headers, not request headers
        if (-not $req.Headers.TryAddWithoutValidation($k, [string]$Headers[$k])) {
            $req.Content.Headers.TryAddWithoutValidation($k, [string]$Headers[$k]) | Out-Null
        }
    }
    $resp = $script:http.SendAsync($req).GetAwaiter().GetResult()
    return @{ Status = [int]$resp.StatusCode; Body = $resp.Content.ReadAsStringAsync().GetAwaiter().GetResult() }
}

function Start-WireMock([string]$Jar, [int]$Port, [string]$Name) {
    $root = Join-Path $env:TEMP "wiremock-playground-$Port"  # own mappings/__files, nothing kept between runs
    Remove-Item -Recurse -Force $root -ErrorAction SilentlyContinue
    New-Item -ItemType Directory -Force "$root\mappings", "$root\__files" | Out-Null
    $p = Start-Process java -ArgumentList "-jar", "`"$Jar`"", "--port", $Port, "--root-dir", "`"$root`"", "--verbose" `
        -RedirectStandardOutput "$logs\$Name.log" -RedirectStandardError "$logs\$Name.err.log" `
        -WindowStyle Hidden -PassThru
    for ($i = 0; $i -lt 60; $i++) {
        Start-Sleep -Milliseconds 500
        if ($p.HasExited) { break }
        try { if ((Send-Http GET "http://localhost:$Port/__admin/mappings").Status -eq 200) { return $p } } catch { }
    }
    if (-not $p.HasExited) { Stop-Process -Id $p.Id -Force }
    throw "WireMock $Name did not start on port $Port (see $logs\$Name.log)"
}

function Test-Gzip([int]$Port) {
    $base = "http://localhost:$Port"
    $stub = '{"request": {"method": "POST", "url": "/mislabelled-gzip-request",' +
            ' "bodyPatterns": [{"equalTo": "request body"}]},' +
            ' "response": {"status": 200, "body": "response body"}}'
    Send-Http POST "$base/__admin/mappings" $stub | Out-Null
    $r = Send-Http POST "$base/mislabelled-gzip-request" "request body" @{ "Content-Encoding" = "gzip" } "text/plain"
    $body = $r.Body
    if ($body -match "<title>(.*?)</title>") { $body = $Matches[1] }  # Jetty's error page: keep its title
    return "HTTP $($r.Status)  $body"
}

if ($Case -eq "8939df930") {
    Write-Host "POST /mislabelled-gzip-request, header Content-Encoding: gzip, body 'request body' (plain text)"
    Write-Host "stub: body equal to 'request body' -> 200 'response body'"
    $started = @()
    try {
        $started += Start-WireMock $fixedJar $FixedPort "fixed"
        $started += Start-WireMock $buggyJar $BuggyPort "$Case-buggy"
        Write-Host ""
        Write-Host "fixed  (:$FixedPort)  $(Test-Gzip $FixedPort)"
        Write-Host "buggy  (:$BuggyPort)  $(Test-Gzip $BuggyPort)"
        Write-Host ""
        Write-Host "Server logs (with the stack trace): $logs"
    } finally {
        foreach ($p in $started) { if (-not $p.HasExited) { Stop-Process -Id $p.Id -Force } }
    }
} else {
    $script = Join-Path $PSScriptRoot "null-parameter.jsh"
    foreach ($v in @(@("fixed", $fixedJar), @("buggy", $buggyJar))) {
        Write-Host "$($v[0]):"
        & jshell --feedback silent --class-path $v[1] $script
    }
}
