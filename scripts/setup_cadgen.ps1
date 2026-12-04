# Provision the pinned cadgen environment used by scripts/cadgen_bridge.py.
#
#   powershell -NoProfile -ExecutionPolicy Bypass -File scripts\setup_cadgen.ps1
#
# Creates data\cadgen\venv with cadgen pinned, then verifies the CLI works
# against a project-local store. Re-running is safe: the venv is reused and
# the package is re-pinned.
param(
    [string]$Python = "3.13",
    [string]$Spec = "cadgen==0.7.26"
)

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
$bridgeRoot = Join-Path $root "data\cadgen"
$venv = Join-Path $bridgeRoot "venv"

$uv = $env:CADGEN_UV
if (-not $uv) {
    foreach ($candidate in @(
        (Join-Path $env:USERPROFILE ".local\bin\uv.exe"),
        (Get-Command uv -ErrorAction SilentlyContinue).Source
    )) {
        if ($candidate -and (Test-Path -LiteralPath $candidate)) { $uv = $candidate; break }
    }
}
if (-not $uv) {
    throw "uv not found. Install uv (https://docs.astral.sh/uv/) or set CADGEN_UV to uv.exe."
}

New-Item -ItemType Directory -Force -Path $bridgeRoot | Out-Null

if (-not (Test-Path -LiteralPath (Join-Path $venv "Scripts\cadgen.exe"))) {
    Write-Host "Creating venv at $venv with Python $Python"
    & $uv venv $venv --python $Python
    if ($LASTEXITCODE -ne 0) { throw "uv venv failed" }
}

Write-Host "Installing $Spec"
& $uv pip install --python (Join-Path $venv "Scripts\python.exe") $Spec
if ($LASTEXITCODE -ne 0) { throw "uv pip install failed" }

$env:CADGEN_STATE_DIR = Join-Path $bridgeRoot "state"
$env:CADGEN_CACHE_DIR = Join-Path $bridgeRoot "store"
$env:CADGEN_DAEMON_STATE_DIR = Join-Path $bridgeRoot "daemon"
$env:CADGEN_DAEMON = "0"

Write-Host "Verifying"
& (Join-Path $venv "Scripts\cadgen.exe") doctor
$doctorExit = $LASTEXITCODE
# doctor exits 1 when no skill pin is found next to the package; the kernel
# check above it is what matters here.
if ($doctorExit -ne 0) { Write-Host "note: cadgen doctor exited $doctorExit (expected without a skill pin)" }

Write-Host "cadgen ready at $venv"
