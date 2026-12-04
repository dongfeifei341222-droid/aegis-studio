param([switch]$Json)

$ErrorActionPreference = 'Stop'
$projectRoot = Split-Path -Parent $PSScriptRoot
$venvPython = Join-Path $projectRoot '.venv\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $venvPython)) {
    throw 'Missing .venv. Create it with Python 3.12 and install requirements-dev.txt.'
}
Push-Location -LiteralPath $projectRoot
try {
    & $venvPython -c "import importlib.metadata,json,platform,sys; names=['cadquery','cadquery-ocp','fastapi','pydantic','pytest','pytest-cov','httpx','hypothesis','psutil']; assert sys.version_info[:2] == (3,12), 'Use the tested Python 3.12 runtime'; print(json.dumps({'python':sys.version,'platform':platform.platform(),'executable':sys.executable,'packages':{n:importlib.metadata.version(n) for n in names}},indent=2))"
    if ($LASTEXITCODE -ne 0) { throw 'Environment check failed.' }
    & $venvPython -m pip check
    if ($LASTEXITCODE -ne 0) { throw 'Dependency consistency check failed.' }
} finally {
    Pop-Location
}

