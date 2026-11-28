# Runs every automated check that does not need a phone.
#   1. Start the backend in another terminal (see README, "Run the backend").
#   2. From the repo root:   .\scripts\check-all.ps1
#      (other address:       .\scripts\check-all.ps1 -Url http://localhost:8000)
# The live and browser checks reset the fictional DEMO data. Real accounts are not touched.
param([string]$Url = "http://localhost:8000")

$py = "backend\.venv\Scripts\python.exe"
$env:PYTHONIOENCODING = "utf-8"
$results = @()

function Invoke-Check([string]$Name, [string[]]$PyArgs) {
    Write-Host "`n=== $Name ===" -ForegroundColor Cyan
    & $py @PyArgs
    $script:results += [pscustomobject]@{ Check = $Name; Result = $(if ($LASTEXITCODE -eq 0) { "PASS" } else { "FAIL" }) }
}

Invoke-Check "Backend tests (pytest)" @("-m", "pytest", "backend\tests", "-q")

try { Invoke-RestMethod "$Url/api/health" -TimeoutSec 5 | Out-Null }
catch {
    Write-Host "`nThe backend is not answering at $Url. Start it, then run this script again." -ForegroundColor Yellow
    $results | Format-Table -AutoSize
    exit 1
}

Invoke-Check "Live API checks (real server and database)" @("backend\scripts\verify_phase1.py", $Url)
Invoke-Check "Browser: main flow" @("backend\scripts\browser_checks\web_flow.py", $Url)
Invoke-Check "Browser: native bridge contract" @("backend\scripts\browser_checks\native_bridge.py", $Url)
Invoke-Check "Browser: QR, live sync, offline" @("backend\scripts\browser_checks\live_sync_qr_offline.py", $Url)
Invoke-Check "Browser: role filled after preview" @("backend\scripts\browser_checks\stale_join_preview.py", $Url)
Invoke-Check "Browser: tasks, stars, meetings" @("backend\scripts\browser_checks\tasks_meetings.py", $Url)
Invoke-Check "Browser: leaving and removing" @("backend\scripts\browser_checks\team_exit.py", $Url)
Invoke-Check "Browser: join requests" @("backend\scripts\browser_checks\join_requests.py", $Url)

Write-Host "`n=== Summary ===" -ForegroundColor Cyan
$results | Format-Table -AutoSize
if ($results.Result -contains "FAIL") { exit 1 }
