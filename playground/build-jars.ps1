# Builds standalone WireMock jars for the playground (Windows, Java 17+).
#   fixed            = the main clone (all fixes in)       -> wiremock-fixed.jar
#   <case> (buggy)   = the case worktree (pre-fix code)     -> wiremock-<case>-buggy.jar
# Jars go to $env:WIREMOCK_JARS (default C:\Users\user\tools\wiremock), outside git.
#
#   .\playground\build-jars.ps1                       # fixed + 8939df930 + fec249424
#   .\playground\build-jars.ps1 -Cases ca32b117f -SkipFixed
param(
    [string[]]$Cases = @("8939df930", "fec249424"),
    [switch]$SkipFixed
)
$ErrorActionPreference = "Stop"
$agent = Split-Path -Parent $PSScriptRoot
$jars = if ($env:WIREMOCK_JARS) { $env:WIREMOCK_JARS } else { "C:\Users\user\tools\wiremock" }
New-Item -ItemType Directory -Force $jars | Out-Null

function Build-Jar([string]$checkout, [string]$target) {
    Write-Host "== $checkout -> $target"
    Push-Location $checkout
    try {
        & .\gradlew.bat :wiremock-standalone:shadowJar --console=plain -q
        if ($LASTEXITCODE -ne 0) { throw "gradle failed in $checkout" }
    } finally { Pop-Location }
    $jar = Get-ChildItem "$checkout\wiremock-standalone\build\libs\wiremock-standalone-*.jar" |
        Where-Object { $_.Name -notmatch "sources|javadoc|fixtures" } | Select-Object -First 1
    Copy-Item $jar.FullName (Join-Path $jars $target) -Force
}

if (-not $SkipFixed) {
    Build-Jar (Join-Path (Split-Path -Parent $agent) "wiremock") "wiremock-fixed.jar"
}
foreach ($c in $Cases) {
    Build-Jar (Join-Path $agent "cases\_worktrees\$c") "wiremock-$c-buggy.jar"
}
Get-ChildItem $jars -Filter *.jar | Select-Object Name, Length, LastWriteTime
