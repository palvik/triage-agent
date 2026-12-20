# Starts one WireMock version in this window, for playing by hand (Ctrl+C stops it).
#   .\playground\start.ps1                          # fixed version on port 8080
#   .\playground\start.ps1 -Version 8939df930 -Port 8081
# Then: http://localhost:8080/__admin/mappings, POST stubs to /__admin/mappings, see /__admin/requests.
param(
    [string]$Version = "fixed",
    [int]$Port = 8080
)
$ErrorActionPreference = "Stop"
$jars = if ($env:WIREMOCK_JARS) { $env:WIREMOCK_JARS } else { "C:\Users\user\tools\wiremock" }
$name = if ($Version -eq "fixed") { "wiremock-fixed.jar" } else { "wiremock-$Version-buggy.jar" }
$jar = Join-Path $jars $name
if (-not (Test-Path $jar)) { throw "$jar not found: run .\playground\build-jars.ps1" }
$root = Join-Path $env:TEMP "wiremock-playground-$Port"  # own mappings/__files, not the current folder
New-Item -ItemType Directory -Force "$root\mappings", "$root\__files" | Out-Null
Write-Host "WireMock $Version on http://localhost:$Port  (root $root)"
& java -jar $jar --port $Port --root-dir $root --verbose
