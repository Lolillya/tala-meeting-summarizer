# Builds backend\dist\tala-backend\ (tala-backend.exe + _internal\) with PyInstaller.
# Needs backend\.venv made from python.org Python 3.12 to 3.14, not Microsoft Store Python.
$ErrorActionPreference = 'Stop'
$backend = Split-Path -Parent $PSScriptRoot
$py = Join-Path $backend '.venv\Scripts\python.exe'

function Stop-Build([string]$Message) {
    [Console]::Error.WriteLine("Tala can't build the backend: $Message")
    exit 1
}

if (-not (Test-Path $py)) {
    Stop-Build 'backend\.venv is missing. Create it with python.org Python 3.14 (see the README).'
}
$info = @(& $py -c "import sys; print(sys._base_executable); print(sys.version_info.major, sys.version_info.minor)")
if ($LASTEXITCODE -ne 0) { Stop-Build 'backend\.venv\Scripts\python.exe does not run. Rebuild .venv (see the README).' }
$base = "$($info[0])".Trim()
$ver = "$($info[1])".Trim() -split ' '
if ($base -like '*\WindowsApps\*') {
    Stop-Build 'backend\.venv uses Microsoft Store Python. Install python.org Python 3.14, rebuild .venv, then try again (see the README).'
}
if ([int]$ver[0] -ne 3 -or [int]$ver[1] -lt 12 -or [int]$ver[1] -gt 14) {
    Stop-Build "Python $($ver[0]).$($ver[1]) is not supported. Use python.org Python 3.12 to 3.14, rebuild .venv (see the README)."
}

Push-Location $backend
try {
    & $py -m pip install -e ".[build]"
    if ($LASTEXITCODE -ne 0) { Stop-Build 'pip install failed.' }
    & $py -m PyInstaller --noconfirm --clean tala-backend.spec
    if ($LASTEXITCODE -ne 0) { Stop-Build 'PyInstaller failed.' }
    $out = Join-Path $backend 'dist\tala-backend'
    if (-not (Test-Path (Join-Path $out 'tala-backend.exe'))) { Stop-Build 'tala-backend.exe was not produced.' }
    $mb = (Get-ChildItem $out -Recurse -File | Measure-Object Length -Sum).Sum / 1MB
    Write-Host ("Built {0} ({1:N0} MB)" -f $out, $mb)
}
finally {
    Pop-Location
}
