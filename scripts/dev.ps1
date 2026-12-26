param([Parameter(Mandatory=$true)][ValidateSet('Databases','Backend','Frontend','Stop','Status')][string]$Action)
$ErrorActionPreference = 'Stop'
$ProjectRoot = Split-Path -Parent $PSScriptRoot
$Runtime = Join-Path $ProjectRoot '.runtime'
$BackendRoot = Join-Path $ProjectRoot 'backend'
$FrontendRoot = Join-Path $ProjectRoot 'frontend'
$PythonExe = Join-Path $BackendRoot '.venv\Scripts\python.exe'
$Compose = Join-Path $ProjectRoot 'compose.yaml'

function Test-Port([int]$Port) {
    $client = New-Object Net.Sockets.TcpClient
    try { return $client.ConnectAsync('127.0.0.1',$Port).Wait(400) -and $client.Connected }
    catch { return $false } finally { $client.Dispose() }
}
function Invoke-Compose([string[]]$Arguments) {
    & docker compose --project-directory $ProjectRoot -f $Compose @Arguments
    if ($LASTEXITCODE -ne 0) { throw 'Docker Compose failed; no original project service was changed.' }
}
function Test-Owned([string]$Role,[int]$ServiceId) {
    $info = Get-CimInstance Win32_Process -Filter "ProcessId=$ServiceId" -ErrorAction Stop
    if (-not $info -or -not $info.CommandLine) { return $false }
    if ($Role -eq 'backend') {
        if ($info.CommandLine -notmatch 'uvicorn.*app.main:app.*8100') { return $false }
        if ($info.ExecutablePath -ieq $PythonExe) { return $true }
        if ($info.CommandLine.IndexOf($BackendRoot,[StringComparison]::OrdinalIgnoreCase) -ge 0 -and $info.CommandLine -match '--app-dir') { return $true }
        # Windows venv python.exe is a redirector; the listening child may use
        # the base interpreter, while its live parent is the exact venv launcher.
        $parentInfo = Get-CimInstance Win32_Process -Filter ("ProcessId="+$info.ParentProcessId) -ErrorAction Stop
        return ($parentInfo -and $parentInfo.ExecutablePath -ieq $PythonExe -and $parentInfo.CommandLine -match 'uvicorn.*app.main:app.*8100')
    }
    return ($info.CommandLine.IndexOf($FrontendRoot,[StringComparison]::OrdinalIgnoreCase) -ge 0 -and $info.CommandLine -match 'vite.*5173')
}
function Get-Owned([string]$Role,[int]$Port) {
    if (-not (Test-Port $Port)) { return @() }
    # A denied process inspection is not evidence that a busy port is free.
    $ids = @(Get-NetTCPConnection -State Listen -LocalPort $Port -ErrorAction Stop | Select-Object -ExpandProperty OwningProcess -Unique)
    if ($ids.Count -eq 0) { throw "Port $Port is busy but its owner cannot be identified." }
    foreach ($serviceId in $ids) {
        if (-not (Test-Owned $Role $serviceId)) { throw "Port $Port is occupied by an unrelated process; nothing was stopped." }
    }
    return $ids
}
function Start-App([string]$Role,[int]$Port,[string]$Executable,[string[]]$Arguments,[string]$Directory) {
    if (@(Get-Owned $Role $Port).Count -gt 0) { Write-Host "$Role already running."; return }
    New-Item -ItemType Directory -Path $Runtime -Force | Out-Null
    $process = Start-Process -FilePath $Executable -ArgumentList $Arguments -WorkingDirectory $Directory -WindowStyle Hidden -PassThru `
        -RedirectStandardOutput (Join-Path $Runtime "$Role.out.log") -RedirectStandardError (Join-Path $Runtime "$Role.err.log")
    $watch = [Diagnostics.Stopwatch]::StartNew()
    while (-not (Test-Port $Port)) {
        if ($process.HasExited) { throw "$Role exited. See .runtime/$Role.err.log" }
        if ($watch.Elapsed.TotalSeconds -gt 40) { throw "$Role start timeout. See .runtime logs." }
        Start-Sleep -Milliseconds 500
    }
    Write-Host "$Role ready on port $Port. This launcher window may be closed."
}
try {
    switch ($Action) {
        'Databases' {
            if (-not (Test-Path (Join-Path $ProjectRoot '.env'))) { throw 'Run scripts/init_local.py first; .env is missing.' }
            # Existing locked containers can start entirely offline.
            $existing = @(& docker compose --project-directory $ProjectRoot -f $Compose ps -a --services)
            if (@('mysql','neo4j','redis' | Where-Object { $_ -notin $existing }).Count -eq 0) {
                Invoke-Compose @('start','--wait','--wait-timeout','180')
            } else { Invoke-Compose @('up','-d','--wait','--wait-timeout','180') }
            Write-Host 'Independent EduGraph databases ready.'
        }
        'Backend' {
            foreach ($port in @(13306,17687,16379)) { if (-not (Test-Port $port)) { throw 'Start EduGraph databases first.' } }
            & $PythonExe -m alembic -c (Join-Path $BackendRoot 'alembic.ini') upgrade head
            if ($LASTEXITCODE -ne 0) { throw 'Alembic migration failed.' }
            Start-App 'backend' 8100 $PythonExe @('-m','uvicorn','app.main:app','--host','127.0.0.1','--port','8100','--app-dir',('"'+$BackendRoot+'"'),'--no-access-log','--no-proxy-headers') $BackendRoot
        }
        'Frontend' {
            $node = (Get-Command node.exe -ErrorAction Stop).Source
            $entry = Join-Path $FrontendRoot 'node_modules\vite\bin\vite.js'
            Start-App 'frontend' 5173 $node @(('"'+$entry+'"'),'--host','127.0.0.1','--port','5173','--strictPort') $FrontendRoot
        }
        'Stop' {
            # Verify both application ports before stopping either.
            $webIds = @(Get-Owned 'frontend' 5173)
            $apiIds = @(Get-Owned 'backend' 8100)
            foreach ($serviceId in @($webIds)+@($apiIds)) { Stop-Process -Id $serviceId -Force }
            Invoke-Compose @('stop')
            Write-Host 'EduGraph stopped; volumes and original project are preserved.'
        }
        'Status' {
            foreach ($port in @(13306,17474,17687,16379,8100,5173)) { Write-Host ("Port {0}: {1}" -f $port,(Test-Port $port)) }
        }
    }
    exit 0
} catch { Write-Host ('ERROR: '+$_.Exception.Message); exit 1 }
