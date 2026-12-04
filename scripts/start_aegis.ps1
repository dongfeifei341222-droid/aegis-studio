param([switch]$NoPause, [switch]$RestartBackend)

# Create this project's local services. Explicit restart stops only the
# identity-verified project backend tree; other occupied ports are rejected.
$ErrorActionPreference = 'Stop'
$projectRoot = [IO.Path]::GetFullPath((Split-Path -Parent $PSScriptRoot))
$projectPython = Join-Path $projectRoot '.venv\Scripts\python.exe'
$reportRoot = Join-Path $projectRoot 'reports'
$frontendUrl = 'http://127.0.0.1:4173/index.html'
$healthUrl = 'http://127.0.0.1:8000/api/health'

function Test-LocalPort([int]$Port) {
    $client = New-Object Net.Sockets.TcpClient
    try {
        $attempt = $client.ConnectAsync('127.0.0.1', $Port)
        if (-not $attempt.Wait(1000)) { return $false }
        return $client.Connected
    } catch { return $false } finally { $client.Dispose() }
}

function Test-AegisBackend {
    try {
        $health = Invoke-RestMethod -Uri $healthUrl -TimeoutSec 3
        return ($health.service -eq 'aegis-cad' -and $health.ok -eq $true -and
            $health.engine -eq 'cadquery-occt' -and $health.cadquery -eq $true -and
            $health.capabilities.documentSchema -eq '1.0' -and
            $health.capabilities.geometrySource -eq 'B-Rep' -and
            $health.capabilities.generalFeatureExecution -eq $true)
    } catch { return $false }
}

function Test-AegisFrontend {
    # Compare bytes, avoiding code-page differences in PowerShell 5.1. This
    # rejects an unrelated web server even if it also responds with HTTP 200.
    $sha = [Security.Cryptography.SHA256]::Create()
    $response = $null
    $stream = $null
    $buffer = New-Object IO.MemoryStream
    try {
        $request = [Net.HttpWebRequest]::Create($frontendUrl)
        $request.Timeout = 3000
        $request.ReadWriteTimeout = 3000
        $response = $request.GetResponse()
        $stream = $response.GetResponseStream()
        $stream.CopyTo($buffer)
        $served = $buffer.ToArray()
        $local = [IO.File]::ReadAllBytes((Join-Path $projectRoot 'index.html'))
        $servedHash = [Convert]::ToBase64String($sha.ComputeHash($served))
        $localHash = [Convert]::ToBase64String($sha.ComputeHash($local))
        return $servedHash -eq $localHash
    } catch { return $false } finally {
        if ($null -ne $stream) { $stream.Dispose() }
        if ($null -ne $response) { $response.Dispose() }
        $buffer.Dispose(); $sha.Dispose()
    }
}

function Get-ListeningProcess([int]$Port) {
    $listener = Get-NetTCPConnection -LocalAddress '127.0.0.1' -LocalPort $Port -State Listen -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($null -eq $listener) { return $null }
    return Get-CimInstance Win32_Process -Filter ("ProcessId=" + $listener.OwningProcess) -ErrorAction SilentlyContinue
}

function Assert-AegisBackendIdentity([int]$ProcessId) {
    $process = Get-CimInstance Win32_Process -Filter ("ProcessId=" + $ProcessId) -ErrorAction SilentlyContinue
    if ($null -eq $process) { throw 'Cannot read port 8000 process identity; no process was stopped.' }
    $listenerCommand = [string]$process.CommandLine
    if (-not ($listenerCommand -match '(?i)(^|\s)-m\s+uvicorn(\s|$)' -and $listenerCommand -match '(?i)backend\.main:app' -and $listenerCommand -match '(?i)--port\s+8000')) {
        throw 'Port 8000 listener is not the Aegis uvicorn service; no process was stopped.'
    }
    # Windows venv python.exe is a redirector: the listening child can use the
    # base Python executable. Only accept it through its exact project venv
    # parent, then stop that verified parent and its descendants together.
    $candidates = @($process)
    if ($process.ParentProcessId) {
        $parent = Get-CimInstance Win32_Process -Filter ("ProcessId=" + $process.ParentProcessId) -ErrorAction SilentlyContinue
        if ($null -ne $parent) { $candidates += $parent }
    }
    foreach ($candidate in $candidates) {
        $executable = if ($candidate.ExecutablePath) { [IO.Path]::GetFullPath($candidate.ExecutablePath) } else { '' }
        $command = [string]$candidate.CommandLine
        $pythonMatch = $executable -ieq [IO.Path]::GetFullPath($projectPython)
        $rootMatch = $command.IndexOf($projectRoot, [StringComparison]::OrdinalIgnoreCase) -ge 0 -or $command.IndexOf($projectRoot.Replace('\','/'), [StringComparison]::OrdinalIgnoreCase) -ge 0
        $uvicornMatch = $command -match '(?i)(^|\s)-m\s+uvicorn(\s|$)' -and $command -match '(?i)backend\.main:app' -and $command -match '(?i)--port\s+8000'
        if ($pythonMatch -and $rootMatch -and $uvicornMatch) { return $candidate }
    }
    throw 'Port 8000 does not belong to this project venv; no process was stopped.'
}

function Stop-AegisBackendTree([int]$RootProcessId) {
    $children = @(Get-CimInstance Win32_Process -Filter ("ParentProcessId=" + $RootProcessId) -ErrorAction SilentlyContinue)
    foreach ($child in $children) {
        Stop-AegisBackendTree -RootProcessId ([int]$child.ProcessId)
    }
    Stop-Process -Id $RootProcessId -Force -ErrorAction Stop
}

function Wait-Ready([scriptblock]$Check, [string]$Name) {
    for ($attempt = 0; $attempt -lt 20; $attempt++) {
        if (& $Check) { return }
        Start-Sleep -Milliseconds 500
    }
    throw "$Name did not become ready. See reports/start-*.stderr.log."
}

try {
    if (-not (Test-Path -LiteralPath $projectPython -PathType Leaf)) {
        throw 'Missing .venv. Use Python 3.12 to create it and install requirements.txt first.'
    }
    & $projectPython -c "import sys; assert sys.version_info[:2] == (3,12), 'Use Python 3.12'; import cadquery,fastapi,uvicorn; print('Runtime OK: Python '+sys.version.split()[0]+' / CadQuery '+cadquery.__version__)"
    if ($LASTEXITCODE -ne 0) { throw 'CAD runtime check failed. See README setup instructions.' }
    New-Item -ItemType Directory -Force -Path $reportRoot | Out-Null

    # Validate both occupied ports before starting either service.
    $backendRunning = Test-LocalPort 8000
    $frontendRunning = Test-LocalPort 4173
    if ($backendRunning -and -not (Test-AegisBackend)) {
        throw 'Port 8000 is occupied by a different or unhealthy service. Close it yourself or choose another project; no process was stopped.'
    }
    if ($frontendRunning -and -not (Test-AegisFrontend)) {
        throw 'Port 4173 is occupied by a different project. Close it yourself; no process was stopped.'
    }

    if ($RestartBackend -and $backendRunning) {
        $backendProcess = Get-ListeningProcess -Port 8000
        if ($null -eq $backendProcess) { throw 'Cannot read port 8000 process; no process was stopped.' }
        $verifiedBackendRoot = Assert-AegisBackendIdentity -ProcessId ([int]$backendProcess.ProcessId)
        Write-Host "Stopping verified Aegis backend process $($verifiedBackendRoot.ProcessId) to reload the project .env."
        Stop-AegisBackendTree -RootProcessId ([int]$verifiedBackendRoot.ProcessId)
        Wait-Ready -Check { -not (Test-LocalPort 8000) } -Name 'Aegis CAD port release'
        $backendRunning = $false
    } elseif ($RestartBackend) {
        Write-Host 'Aegis backend is not running; starting it with the current project .env.'
    }

    if ($backendRunning) {
        Write-Host 'Reusing verified Aegis CAD service on 8000.'
    } else {
        Start-Process -FilePath $projectPython -WorkingDirectory $projectRoot -WindowStyle Hidden `
            -ArgumentList @('-m', 'uvicorn', 'backend.main:app', '--host', '127.0.0.1', '--port', '8000') `
            -RedirectStandardOutput (Join-Path $reportRoot 'start-backend.stdout.log') `
            -RedirectStandardError (Join-Path $reportRoot 'start-backend.stderr.log') | Out-Null
        Wait-Ready -Check { Test-AegisBackend } -Name 'Aegis CAD service'
        Write-Host 'Started Aegis CAD service on 8000.'
    }

    if ($frontendRunning) {
        Write-Host 'Reusing verified Aegis frontend on 4173.'
    } else {
        # WorkingDirectory confines http.server to this workspace.
        Start-Process -FilePath $projectPython -WorkingDirectory $projectRoot -WindowStyle Hidden `
            -ArgumentList @('scripts/serve_frontend.py') `
            -RedirectStandardOutput (Join-Path $reportRoot 'start-frontend.stdout.log') `
            -RedirectStandardError (Join-Path $reportRoot 'start-frontend.stderr.log') | Out-Null
        Wait-Ready -Check { Test-AegisFrontend } -Name 'Aegis frontend'
        Write-Host 'Started Aegis frontend on 4173.'
    }

    Write-Host ''
    Write-Host "Aegis Studio: $frontendUrl"
    Write-Host "CAD health:   $healthUrl"
    Write-Host 'Open the URL in the Codex browser or your browser. No browser was launched.'
    if (-not $NoPause -and $Host.Name -eq 'ConsoleHost') {
        Read-Host 'Press Enter to close this launcher; background services stay running' | Out-Null
    }
} catch {
    Write-Host "Startup failed: $($_.Exception.Message)" -ForegroundColor Red
    if (-not $NoPause -and $Host.Name -eq 'ConsoleHost') { Read-Host 'Press Enter to close' | Out-Null }
    exit 1
}
