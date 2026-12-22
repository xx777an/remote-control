param(
    [ValidateSet('install','uninstall','status')]
    [string]$Action = 'status',
    [string]$ServiceName = 'yuankong-service',
    [string]$AppRoot = '',
    [string]$QueueDir = 'C:\ProgramData\yuankong\syshost',
    [string]$DataDir = 'C:\ProgramData\yuankong\service',
    [string]$PackageDir = $PSScriptRoot,
    [string]$ListenAddress = '',
    [string]$OldTask = 'yuankong-service-host',
    [switch]$SkipIdentity,
    [switch]$ForceIdentity,
    [switch]$SkipHeadless,
    [string]$ExtraManagedFile = '',
    [string]$ExtraStopTasks = '',
    [string]$SharedSpec = ''
)

$ErrorActionPreference = 'Stop'

if (-not $AppRoot) {
    $rootHint = Join-Path $PackageDir 'app-root.txt'
    if (Test-Path -LiteralPath $rootHint) {
        $candidate = (Get-Content -LiteralPath $rootHint -Raw -Encoding UTF8).Trim()
        if ($candidate -and (Test-Path -LiteralPath $candidate)) { $AppRoot = $candidate }
    }
    if (-not $AppRoot) { $AppRoot = Join-Path ($env:SystemDrive + '\') 'rtc-numeric\RemoteClientLanTrial' }

}

function Write-Utf8([string]$path, [string]$text) {
    $dir = Split-Path -Parent $path
    if ($dir -and -not (Test-Path $dir)) { New-Item -ItemType Directory -Force -Path $dir | Out-Null }
    [IO.File]::WriteAllText($path, $text, (New-Object System.Text.UTF8Encoding($false)))
}

function Assert-Admin {
    $id = [Security.Principal.WindowsIdentity]::GetCurrent()
    $pr = New-Object Security.Principal.WindowsPrincipal($id)
    if (-not $pr.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
        throw 'Administrator privileges required'
    }
}

function Get-ServiceState([string]$name) {
    $s = Get-Service -Name $name -ErrorAction SilentlyContinue
    if ($s) { return [string]$s.Status }
    return ''
}

function Secure-DataDir([string]$dir) {
    New-Item -ItemType Directory -Force -Path $dir | Out-Null
    & icacls.exe $dir /inheritance:r /grant:r '*S-1-5-18:(OI)(CI)F' '*S-1-5-32-544:(OI)(CI)F' | Out-Null
}

function Wait-ServiceRunning([string]$name, [int]$seconds = 20) {
    $deadline = (Get-Date).AddSeconds($seconds)
    while ((Get-Date) -lt $deadline) {
        $state = Get-ServiceState $name
        if ($state -eq 'Running') { return $true }
        Start-Sleep -Milliseconds 250
    }
    return $false
}

function Wait-FileText([string]$path, [string]$pattern, [int]$seconds = 25) {
    $deadline = (Get-Date).AddSeconds($seconds)
    while ((Get-Date) -lt $deadline) {
        if (Test-Path $path) {
            $text = Get-Content -Raw -Encoding UTF8 $path -ErrorAction SilentlyContinue
            if ($text -and $text -match $pattern) { return $true }
        }
        Start-Sleep -Milliseconds 300
    }
    return $false
}

function Do-Install {
    Assert-Admin
    if (-not (Test-Path $AppRoot)) { throw "AppRoot not found: $AppRoot" }
    try { Write-Utf8 (Join-Path $PackageDir 'app-root.txt') $AppRoot } catch { }
    $serviceExe = Join-Path $AppRoot 'RtcSystemService.exe'
    $pkgExe = Join-Path $PackageDir 'RtcSystemService.exe'
    if (-not (Test-Path $pkgExe)) { $pkgExe = $serviceExe }
    if (-not (Test-Path $pkgExe)) { throw "RtcSystemService.exe not found in package or AppRoot" }
    $toolsDir = Join-Path $DataDir 'tools'
    Secure-DataDir $DataDir
    New-Item -ItemType Directory -Force -Path $toolsDir | Out-Null
    foreach ($f in @('service_identity_setup.py','headless_host.py','lock_desktop.py')) {
        $src = Join-Path $PackageDir $f
        if (Test-Path $src) { Copy-Item -Force $src (Join-Path $toolsDir $f) }
    }
    $statePath = Join-Path $DataDir 'install-state.json'
    if (-not (Test-Path $statePath)) {
        $task = Get-ScheduledTask -TaskName $OldTask -ErrorAction SilentlyContinue
        $state = @{
            installed_at = (Get-Date).ToString('o')
            old_task_name = $OldTask
            old_task_existed = [bool]$task
            old_task_enabled = if ($task) { [bool]$task.Settings.Enabled } else { $false }
            old_task_state = if ($task) { [string]$task.State } else { '' }
            old_extra_tasks = @()
            service_was_installed = ((Get-ServiceState $ServiceName) -ne '')
        }
        if ($ExtraStopTasks) {
            $extraList = @()
            foreach ($tn in ($ExtraStopTasks -split ',')) {
                $tn = $tn.Trim()
                if (-not $tn) { continue }
                $et = Get-ScheduledTask -TaskName $tn -ErrorAction SilentlyContinue
                $extraList += @{ name = $tn; existed = [bool]$et; enabled = if ($et) { [bool]$et.Settings.Enabled } else { $false }; state = if ($et) { [string]$et.State } else { '' } }
            }
            $state.old_extra_tasks = $extraList
        }
        Write-Utf8 $statePath (($state | ConvertTo-Json -Depth 6))
    }
    $task = Get-ScheduledTask -TaskName $OldTask -ErrorAction SilentlyContinue
    if ($task) {
        try { Stop-ScheduledTask -TaskName $OldTask -ErrorAction SilentlyContinue } catch { }
        try { Disable-ScheduledTask -TaskName $OldTask -ErrorAction SilentlyContinue | Out-Null } catch { }
    }
    Get-Process -Name 'RtcSystemHost' -ErrorAction SilentlyContinue | Stop-Process -Force -ErrorAction SilentlyContinue
    if ($ExtraStopTasks) {
        foreach ($tn in ($ExtraStopTasks -split ',')) {
            $tn = $tn.Trim()
            if (-not $tn) { continue }
            $et = Get-ScheduledTask -TaskName $tn -ErrorAction SilentlyContinue
            if ($et) {
                try { Stop-ScheduledTask -TaskName $tn -ErrorAction SilentlyContinue } catch { }
                try { Disable-ScheduledTask -TaskName $tn -ErrorAction SilentlyContinue | Out-Null } catch { }
            }
        }
    }

    $old = Get-Service -Name $ServiceName -ErrorAction SilentlyContinue
    if ($old) {
        try { Stop-Service -Name $ServiceName -Force -ErrorAction SilentlyContinue } catch { }
        $deadline = (Get-Date).AddSeconds(8)
        while ($deadline -gt (Get-Date)) {
            if ((Get-ServiceState $ServiceName) -eq '' -or (Get-ServiceState $ServiceName) -eq 'Stopped') { break }
            Start-Sleep -Milliseconds 250
        }
        & sc.exe delete $ServiceName | Out-Null
        Start-Sleep -Milliseconds 800
    }
    if (Test-Path $serviceExe) {
        if (-not (Test-Path ($serviceExe + '.pre-install'))) { Copy-Item -Force $serviceExe ($serviceExe + '.pre-install') }
    }
    if ((Resolve-Path $pkgExe).Path -ne (Join-Path (Resolve-Path $AppRoot).Path 'RtcSystemService.exe')) {
        Copy-Item -Force $pkgExe $serviceExe
    }
    $managedPath = Join-Path $DataDir 'managed.json'
    $binPath = '"' + $serviceExe + '" --queue "' + $QueueDir + '" --managed "' + $managedPath + '" --service-name "' + $ServiceName + '"'
    New-Service -Name $ServiceName -BinaryPathName $binPath -DisplayName '远控桌面端服务' -StartupType Automatic -Description 'yuankong desktop SYSTEM service: secure headless host and local task queue' | Out-Null
    & sc.exe failure $ServiceName 'reset=' 86400 'actions=' 'restart/5000/restart/5000/restart/5000' | Out-Null
    Start-Service -Name $ServiceName
    if (-not (Wait-ServiceRunning $ServiceName 20)) { throw 'service did not reach Running' }
    $queueReady = Wait-FileText (Join-Path $QueueDir 'host.log') 'service started' 10
    if (-not $queueReady) { throw 'service queue did not start' }

    $python = Join-Path $AppRoot 'runtime\python.exe'
    $serviceJson = Join-Path $DataDir 'service.json'
    $profileDir = Join-Path $DataDir 'profile'
    $createdCode = ''
    if (-not $SkipHeadless -and -not $SkipIdentity -and ($SharedSpec -or $ForceIdentity -or -not (Test-Path $serviceJson))) {
        New-Item -ItemType Directory -Force -Path $profileDir | Out-Null
        $sharedArgs = @()
        $localSpec = ''
        if ($SharedSpec) {
            if (-not (Test-Path -LiteralPath $SharedSpec)) { throw "SharedSpec not found: $SharedSpec" }
            $localSpec = Join-Path $DataDir 'shared-spec.json'
            Copy-Item -LiteralPath $SharedSpec -Destination $localSpec -Force
            & icacls.exe $localSpec /inheritance:r /grant:r '*S-1-5-18:F' '*S-1-5-32-544:F' | Out-Null
            $sharedArgs = @('--shared-spec', $localSpec)
        }
        $addr = $ListenAddress
        if (-not $addr) {
            $ip = Get-NetIPAddress -AddressFamily IPv4 -ErrorAction SilentlyContinue |
                  Where-Object { $_.AddressState -eq 'Preferred' -and $_.IPAddress -match '^(10\.|192\.168\.|172\.(1[6-9]|2[0-9]|3[01])\.)' -and $_.IPAddress -notlike '169.254.*' -and $_.PrefixOrigin -ne 'WellKnown' } |
                  Sort-Object InterfaceMetric | Select-Object -First 1
            if ($ip) { $addr = $ip.IPAddress }
        }
        if (-not $addr) { throw 'ListenAddress required' }
        $rid = 'bootstrap-' + (Get-Date -Format 'yyyyMMddHHmmssfff')
        $resultPath = Join-Path $DataDir 'service.result.json'
        Remove-Item $resultPath -Force -ErrorAction SilentlyContinue
        $req = @{
            exe = $python
            cwd = $DataDir
            log = (Join-Path $DataDir 'bootstrap.log')
            owner = 0
            args = @('-u','-B',(Join-Path $toolsDir 'service_identity_setup.py'),
                     '--app-root',$AppRoot,'--profile',$profileDir,
                     '--address',$addr,'--out',$serviceJson) + $sharedArgs
        }
        Write-Utf8 (Join-Path $QueueDir ('req-' + $rid + '.json')) ($req | ConvertTo-Json -Depth 6)
        $deadline = (Get-Date).AddSeconds(35)
        while ((Get-Date) -lt $deadline -and -not (Test-Path $resultPath)) { Start-Sleep -Milliseconds 300 }
        if (-not (Test-Path $resultPath)) { throw 'identity setup timed out' }
        if ($localSpec) { Remove-Item -LiteralPath $localSpec -Force -ErrorAction SilentlyContinue }
        $res = Get-Content -Raw -Encoding UTF8 $resultPath | ConvertFrom-Json
        if (-not $res.ok) { throw 'identity setup failed' }
        $createdCode = [string]$res.code
        if (Test-Path $serviceJson) {
            & icacls.exe $serviceJson /inheritance:r /grant:r '*S-1-5-18:F' '*S-1-5-32-544:F' | Out-Null
        }
    }
    $existingExtra = @()
    if (Test-Path $managedPath) {
        try {
            $oldManaged = Get-Content -Raw -Encoding UTF8 $managedPath | ConvertFrom-Json
            foreach ($op in @($oldManaged.processes)) {
                if ($op.name -and ([string]$op.name) -ne 'headless') { $existingExtra += $op }
            }
        } catch { }
    }
    $procs = @()
    if (-not $SkipHeadless) {
        $procs += @{
            name = 'headless'
            exe = $python
            args = @('-u','-B',(Join-Path $toolsDir 'headless_host.py'),$serviceJson)
            cwd = $DataDir
            log = (Join-Path $DataDir 'service_headless_stdout.log')
            desktop = 'default'
            restart_ms = 3000
        }
    }
    if ($ExtraManagedFile -and (Test-Path $ExtraManagedFile)) {
        $extra = Get-Content -Raw -Encoding UTF8 $ExtraManagedFile | ConvertFrom-Json
        foreach ($x in @($extra)) {
            if ($procs | Where-Object { $_.name -eq ([string]$x.name) }) { continue }
            $xargs = @()
            if ($x.args) { $xargs = @($x.args | ForEach-Object { [string]$_ }) }
            $procs += @{
                name = [string]$x.name
                exe = [string]$x.exe
                args = $xargs
                cwd = if ($x.cwd) { [string]$x.cwd } else { $DataDir }
                log = if ($x.log) { [string]$x.log } else { (Join-Path $DataDir ('service_' + [string]$x.name + '.log')) }
                desktop = if ($x.desktop) { [string]$x.desktop } else { 'default' }
                restart_ms = if ($x.restart_ms) { [int]$x.restart_ms } else { 3000 }
            }
        }
    }
    foreach ($op in $existingExtra) {
        if (-not ($procs | Where-Object { $_.name -eq ([string]$op.name) })) { $procs += $op }
    }
    $managed = @{
        stop_flag = (Join-Path $DataDir 'stop.flag')
        processes = $procs
    }
    Write-Utf8 $managedPath ($managed | ConvertTo-Json -Depth 6)
    $headlessLog = Join-Path $DataDir 'headless.log'
    if (-not $SkipHeadless) { Remove-Item $headlessLog -Force -ErrorAction SilentlyContinue }
    Restart-Service -Name $ServiceName -Force
    if (-not (Wait-ServiceRunning $ServiceName 20)) { throw 'service restart failed' }
    $ready = $true
    if (-not $SkipHeadless) {
        $ready = Wait-FileText $headlessLog 'PASSWORD_APPLIED' 25
        if (-not $ready) { Write-Warning 'headless started but PASSWORD_APPLIED not seen yet; check headless.log' }
    } else {
        Start-Sleep -Seconds 2
    }
    [pscustomobject]@{
        action = 'install'; service = $ServiceName; state = (Get-ServiceState $ServiceName)
        bin_path = $binPath; device_code = $createdCode
        identity_ready = (Test-Path $serviceJson); headless_ready = $ready
        managed_count = $procs.Count; data_dir = $DataDir
    } | Format-List
}

function Do-Uninstall {
    Assert-Admin
    if (Get-Service -Name $ServiceName -ErrorAction SilentlyContinue) {
        try { Stop-Service -Name $ServiceName -Force -ErrorAction SilentlyContinue } catch { }
        $deadline = (Get-Date).AddSeconds(10)
        while ((Get-Date) -lt $deadline -and (Get-ServiceState $ServiceName) -eq 'Running') { Start-Sleep -Milliseconds 250 }
        & sc.exe delete $ServiceName | Out-Null
        Start-Sleep -Milliseconds 800
    }
    $statePath = Join-Path $DataDir 'install-state.json'
    if (Test-Path $statePath) {
        $st = Get-Content -Raw -Encoding UTF8 $statePath | ConvertFrom-Json
        if ($st.old_task_existed) {
            $task = Get-ScheduledTask -TaskName $OldTask -ErrorAction SilentlyContinue
            if ($task) {
                try { Enable-ScheduledTask -TaskName $OldTask -ErrorAction SilentlyContinue | Out-Null } catch { }
                if ($st.old_task_enabled) { Start-ScheduledTask -TaskName $OldTask -ErrorAction SilentlyContinue }
            }
        }
        if ($st.PSObject.Properties.Name -contains 'old_extra_tasks' -and $st.old_extra_tasks) {
            foreach ($et in @($st.old_extra_tasks)) {
                if ($et.existed) {
                    $t2 = Get-ScheduledTask -TaskName ([string]$et.name) -ErrorAction SilentlyContinue
                    if ($t2) {
                        try { Enable-ScheduledTask -TaskName ([string]$et.name) -ErrorAction SilentlyContinue | Out-Null } catch { }
                        if ($et.enabled) { Start-ScheduledTask -TaskName ([string]$et.name) -ErrorAction SilentlyContinue }
                    }
                }
            }
        }
    }
    [pscustomobject]@{
        action = 'uninstall'; service_removed = ((Get-ServiceState $ServiceName) -eq '')
        old_task_state = [string](Get-ScheduledTask -TaskName $OldTask -ErrorAction SilentlyContinue).State
        data_dir = $DataDir
    } | Format-List
}

function Do-Status {
    $svc = Get-Service -Name $ServiceName -ErrorAction SilentlyContinue
    $task = Get-ScheduledTask -TaskName $OldTask -ErrorAction SilentlyContinue
    [pscustomobject]@{
        service = $ServiceName
        service_state = if ($svc) { [string]$svc.Status } else { 'missing' }
        old_task = $OldTask
        old_task_state = if ($task) { [string]$task.State } else { 'missing' }
        old_task_enabled = if ($task) { [bool]$task.Settings.Enabled } else { $false }
        managed = (Join-Path $DataDir 'managed.json')
        managed_exists = (Test-Path (Join-Path $DataDir 'managed.json'))
        identity_exists = (Test-Path (Join-Path $DataDir 'service.json'))
        headless_log = (Join-Path $DataDir 'headless.log')
    } | Format-List
    Get-CimInstance Win32_Process -Filter "Name = 'python.exe' OR Name = 'RtcSystemService.exe'" -ErrorAction SilentlyContinue |
        Where-Object { $_.CommandLine -match 'headless_host\.py|lan_backend\.py' } |
        ForEach-Object { 'proc ' + $_.ProcessId + ' ' + $_.CommandLine }
}

if ($Action -eq 'install') { Do-Install }
elseif ($Action -eq 'uninstall') { Do-Uninstall }
else { Do-Status }
