<#
.SYNOPSIS
  Starts the NightShift frontend (web/) and prints its health. Frontend only: it never starts, stops or changes the control plane.

.DESCRIPTION
  -Mode snapshot  (default) serves the saved real captures in web/snapshots/. Needs no stack and no token.
  -Mode live      reads the running control plane through the same-origin proxy (needs `docker compose up -d --wait`).
                  The token is NOT passed here: paste it into the page (it is kept in memory only).
  The production build is used (`next build` then `next start`) so what you see is what ships.

.EXAMPLE
  powershell -File scripts/start-frontend-demo.ps1 -Mode snapshot
  powershell -File scripts/start-frontend-demo.ps1 -Mode live -Port 3000
  powershell -File scripts/start-frontend-demo.ps1 -Stop
#>
param(
  [ValidateSet("snapshot", "live")] [string]$Mode = "snapshot",
  [int]$Port = 3000,
  [string]$ControlUrl = "http://127.0.0.1:8088",
  [switch]$SkipBuild,
  [switch]$Stop
)

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
$web = Join-Path $root "web"
$pidFile = Join-Path $web ".demo.pid"

function Say($m) { Write-Host $m }

if ($Stop) {
  if (Test-Path $pidFile) {
    $p = [int](Get-Content $pidFile)
    Stop-Process -Id $p -Force -ErrorAction SilentlyContinue
    Remove-Item $pidFile -Force
    Say "stopped frontend (pid $p)"
  } else { Say "no frontend pid file; nothing to stop" }
  exit 0
}

Say "NightShift frontend demo: mode=$Mode port=$Port"

# 1. Node
$node = Get-Command node -ErrorAction SilentlyContinue
if (-not $node) { Say "FAIL: Node.js not found on PATH (need 20.19 or newer)"; exit 1 }
Say ("node " + (& node --version))

# 2. Port free?
$busy = Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue
if ($busy) { Say "FAIL: port $Port is already in use (pid $($busy[0].OwningProcess)). Pick another with -Port, or run with -Stop."; exit 1 }
Say "port $Port is free"

# 3. Mode prerequisites
if ($Mode -eq "live") {
  try {
    $h = Invoke-WebRequest -UseBasicParsing -Uri "$ControlUrl/healthz" -TimeoutSec 5
    Say "control plane healthz: $($h.StatusCode) $($h.Content)"
  } catch {
    Say "FAIL: control plane not reachable at $ControlUrl. Start it first: docker compose up -d --wait"
    exit 1
  }
} else {
  $need = "state-incident.json", "events-incident.json", "manifest-incident.json"
  $missing = $need | Where-Object { -not (Test-Path (Join-Path $web "snapshots\$_")) }
  if ($missing) {
    Say "WARN: no saved snapshot found ($($missing -join ', ')). The pages will show an error frame."
    Say "      Capture one with the stack running: node scripts/capture-snapshots.mjs capture --label incident"
  } else {
    Say "snapshots found in web/snapshots"
  }
}

# 4. Dependencies and build (needs no network after npm install; fonts are bundled)
Push-Location $web
try {
  if (-not (Test-Path "node_modules")) { Say "installing dependencies (npm ci) ..."; npm ci | Out-Null }
  $env:NEXT_PUBLIC_DATA_MODE = $Mode
  $env:NEXT_TELEMETRY_DISABLED = "1"
  $env:NS_DIST_DIR = ".next-demo-$Mode"
  if (-not $SkipBuild) {
    Say "building ($Mode) ..."
    & node node_modules/next/dist/bin/next build
    if ($LASTEXITCODE -ne 0) { Say "FAIL: build failed"; exit 1 }
  }
  # 5. Start in the background, remember the pid
  $p = Start-Process -FilePath "node" -ArgumentList @("node_modules/next/dist/bin/next", "start", "-p", "$Port") -PassThru -WindowStyle Hidden -RedirectStandardOutput (Join-Path $web ".demo.log") -RedirectStandardError (Join-Path $web ".demo.err.log")
  Set-Content -Path $pidFile -Value $p.Id
} finally { Pop-Location }

# 6. Health
$ok = $false
for ($i = 0; $i -lt 30; $i++) {
  Start-Sleep -Milliseconds 500
  try { $r = Invoke-WebRequest -UseBasicParsing -Uri "http://localhost:$Port/safety" -TimeoutSec 3; if ($r.StatusCode -eq 200) { $ok = $true; break } } catch { }
}
if (-not $ok) { Say "FAIL: the frontend did not answer on port $Port"; exit 1 }
Say "frontend answers: http://localhost:$Port/  (pid $($p.Id))"

if ($Mode -eq "live") {
  try {
    $r = Invoke-WebRequest -UseBasicParsing -Uri "http://localhost:$Port/ns/healthz" -TimeoutSec 5
    Say "proxy to control plane: $($r.StatusCode) $($r.Content)"
  } catch { Say "WARN: proxy /ns/healthz failed: $($_.Exception.Message)" }
  Say "Open the page and paste the control token (docker compose logs control). It stays in memory only."
} else {
  Say "snapshot mode: read-only, no token. Try ?snapshot=incident, ?snapshot=empty or ?snapshot=live"
}
Say "stop with: powershell -File scripts/start-frontend-demo.ps1 -Stop"
