<#
.SYNOPSIS
  Starts the FIXTURE stack: a fake control plane that replays CAPTURED responses (not a live stream) plus a live-mode build of the
  frontend that talks to it. Used to look at states the running stack does not have right now (for example a pending approval).
  Frontend only; it never touches the real control plane on :8088.

  Needs the captured files in web/snapshots (node scripts/capture-snapshots.mjs). The fixture token is "fixture-token".
.EXAMPLE
  powershell -File scripts/start-fixture-demo.ps1          # fake control on :8099, frontend on :3302
  powershell -File scripts/start-fixture-demo.ps1 -Stop
#>
param([int]$Port = 3302, [int]$ApiPort = 8099, [switch]$Stop)

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
$web = Join-Path $root "web"
$pids = Join-Path $web ".fixture.pids"

if ($Stop) {
  if (Test-Path $pids) { Get-Content $pids | ForEach-Object { Stop-Process -Id ([int]$_) -Force -ErrorAction SilentlyContinue }; Remove-Item $pids -Force; "stopped fixture stack" }
  else { "no fixture pid file" }
  exit 0
}

foreach ($p in $Port, $ApiPort) {
  if (Get-NetTCPConnection -LocalPort $p -State Listen -ErrorAction SilentlyContinue) { "FAIL: port $p is in use"; exit 1 }
}
Push-Location $web
try {
  $env:NEXT_PUBLIC_DATA_MODE = "live"
  $env:NS_DIST_DIR = ".next-demo-fixture"
  $env:NS_CONTROL_URL = "http://127.0.0.1:$ApiPort"
  $env:NEXT_TELEMETRY_DISABLED = "1"
  $env:FIXTURE_PORT = "$ApiPort"
  "building the live-mode frontend pointed at the fixture ..."
  & node node_modules/next/dist/bin/next build
  if ($LASTEXITCODE -ne 0) { "FAIL: build"; exit 1 }
  $api = Start-Process -FilePath node -ArgumentList @("tests/fixtures/fake-control.mjs") -PassThru -WindowStyle Hidden -RedirectStandardOutput (Join-Path $web ".fixture-api.log") -RedirectStandardError (Join-Path $web ".fixture-api.err.log")
  $app = Start-Process -FilePath node -ArgumentList @("node_modules/next/dist/bin/next", "start", "-p", "$Port") -PassThru -WindowStyle Hidden -RedirectStandardOutput (Join-Path $web ".fixture-app.log") -RedirectStandardError (Join-Path $web ".fixture-app.err.log")
  Set-Content -Path $pids -Value @($api.Id, $app.Id)
} finally { Pop-Location }

for ($i = 0; $i -lt 40; $i++) {
  Start-Sleep -Milliseconds 500
  try {
    $a = Invoke-WebRequest -UseBasicParsing -Uri "http://127.0.0.1:$ApiPort/healthz" -TimeoutSec 3
    $b = Invoke-WebRequest -UseBasicParsing -Uri "http://localhost:$Port/safety" -TimeoutSec 3
    if ($a.StatusCode -eq 200 -and $b.StatusCode -eq 200) { "fixture control plane: $($a.Content)"; "frontend: http://localhost:$Port/ (paste token: fixture-token)"; "THIS IS A FIXTURE: captured responses, not a live stream"; exit 0 }
  } catch { }
}
"FAIL: the fixture stack did not answer"
exit 1
