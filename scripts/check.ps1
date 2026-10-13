param(
    [string]$Python = "$PSScriptRoot\..\.venv\Scripts\python.exe",
    [switch]$FailFirst,
    [string]$EvidencePath = ''
)
$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath (Split-Path -Parent $PSScriptRoot)
if ($FailFirst) {
    & $Python -c "raise SystemExit(7)"
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
}
if ($EvidencePath) { New-Item -ItemType File -Path $EvidencePath | Out-Null }
& $Python docs/plan-v1/tools/verify_plan.py
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
& $Python scripts/check_imports.py
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
& $Python -m pytest tests/contracts -q
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
& $Python -m pytest tests/env tests/verification tests/storage tests/tasks tests/planning tests/orchestration tests/evaluation tests/cli -q
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
& $Python -m mypy src tests/integration/test_ports.py
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
& $Python -m pytest tests/integration -q
exit $LASTEXITCODE
