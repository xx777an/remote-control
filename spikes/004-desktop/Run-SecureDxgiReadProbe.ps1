param([switch]$Preview,[int]$LanPort=0,[switch]$LanFixture,[switch]$LanStream)
$ErrorActionPreference='Stop'
if(($Preview -and $LanPort) -or (($LanFixture -or $LanStream) -and -not $LanPort)){throw 'Conflicting preview modes'}
if($LanPort -and ($LanPort -lt 1024 -or $LanPort -gt 65535 -or -not $env:HERMES_LAN_PREVIEW_TOKEN)){throw 'Invalid LAN relay configuration'}
$tag=[Guid]::NewGuid().ToString('N')
$task='Hermes-ReadOnly-Dxgi-'+$tag
$dir=Join-Path $env:ProgramData $task
$exe=Join-Path $dir 'SecureDxgiReadProbe.exe'
$log=Join-Path $dir 'probe.log'
$registered=$false
$created=$false
$last=-1
$viewer=$null
try {
    $acl=New-Object Security.AccessControl.DirectorySecurity
    $acl.SetAccessRuleProtection($true,$false)
    foreach ($sid in 'S-1-5-18','S-1-5-32-544') {
        $id=New-Object Security.Principal.SecurityIdentifier($sid)
        $rule=New-Object Security.AccessControl.FileSystemAccessRule($id,'FullControl','ContainerInherit,ObjectInherit','None','Allow')
        $acl.AddAccessRule($rule)
    }
    if(Test-Path -LiteralPath $dir){throw 'Unexpected existing stage'}
    [IO.Directory]::CreateDirectory($dir,$acl) | Out-Null
    $created=$true
    $actual=Get-Acl -LiteralPath $dir
    $identity=@($actual.GetAccessRules($true,$true,[Security.Principal.SecurityIdentifier]) | ForEach-Object {$_.IdentityReference.Value})
    if(-not $actual.AreAccessRulesProtected -or $identity.Count -ne 2 -or @($identity|Where-Object {$_ -notin @('S-1-5-18','S-1-5-32-544')}).Count){throw 'Unexpected stage ACL'}
    $csc=Join-Path $env:WINDIR 'Microsoft.NET\Framework64\v4.0.30319\csc.exe'
    & $csc /nologo /target:winexe /platform:x64 /r:System.Drawing.dll /r:System.Windows.Forms.dll "/out:$exe" (Join-Path $PSScriptRoot 'SecureDxgiReadProbe.cs')
    if($LASTEXITCODE -ne 0){throw 'Compile failed'}
    $broker='broker'
    if($Preview -or $LanPort) {
        $broker=if($LanStream){'broker-stream'}elseif($LanPort){'broker-lan'}else{'broker-preview'}
        $viewerArgs=if($LanStream){'stream-relay '+$LanPort}elseif($LanPort){'lan-relay '+$LanPort}else{'viewer'}
        $marker=if($LanPort){' LAN_RELAY_READY$'}else{' VIEWER_READY$'}
        $viewer=Start-Process -FilePath $exe -ArgumentList $viewerArgs -PassThru
        $ready=$false
        for($i=0;$i -lt 40;$i++) {
            if($viewer.HasExited){break}
            if((Test-Path -LiteralPath $log) -and (Get-Content -LiteralPath $log -Encoding UTF8 | Where-Object {$_ -match $marker})){$ready=$true;break}
            Start-Sleep -Milliseconds 100
        }
        if(-not $ready){throw 'Local preview did not become ready'}
    }
    if($LanFixture) {
        $fixtureArgs=if($LanStream){'stream-local-fixture'}else{'lan-local-fixture'}
        $fixture=Start-Process -FilePath $exe -ArgumentList $fixtureArgs -PassThru
        if(-not $fixture.WaitForExit(6000) -or $fixture.ExitCode -ne 0){throw 'Synthetic local producer failed'}
        if(-not $viewer.WaitForExit(10000) -or $viewer.ExitCode -ne 0){throw 'LAN relay failed'}
        Get-Content -LiteralPath $log -Encoding UTF8
        $last=0
    } else {
    $t=New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(-2)
    $t.EndBoundary=(Get-Date).AddMinutes(16).ToString('yyyy-MM-ddTHH:mm:ss')
    # StartWhenAvailable is off; the past trigger is not replayed.
    $a=New-ScheduledTaskAction -Execute $exe -Argument $broker -WorkingDirectory $dir
    $settings=New-ScheduledTaskSettingsSet -ExecutionTimeLimit (New-TimeSpan -Minutes 15) -MultipleInstances IgnoreNew -DeleteExpiredTaskAfter (New-TimeSpan -Minutes 1) -Hidden
    Register-ScheduledTask -TaskName $task -Action $a -Trigger $t -Settings $settings -User 'SYSTEM' -RunLevel Highest | Out-Null
    $registered=$true
    Start-ScheduledTask -TaskName $task
    $timer=[Diagnostics.Stopwatch]::StartNew(); $seen=0
    do {
        if(Test-Path -LiteralPath $log) {
            $rows=@(Get-Content -LiteralPath $log -Encoding UTF8)
            for(;$seen -lt $rows.Count;$seen++){[Console]::WriteLine($rows[$seen])}
        }
        $state=(Get-ScheduledTask -TaskName $task).State
        if($timer.Elapsed.TotalSeconds -gt 3 -and $state -ne 'Running'){break}
        Start-Sleep -Milliseconds 300
    } while($timer.Elapsed.TotalSeconds -lt $(if($LanPort){320}elseif($Preview){700}else{172}))
    if(Test-Path -LiteralPath $log) {
        $rows=@(Get-Content -LiteralPath $log -Encoding UTF8)
        for(;$seen -lt $rows.Count;$seen++){[Console]::WriteLine($rows[$seen])}
    }
    $last=(Get-ScheduledTaskInfo -TaskName $task).LastTaskResult
    if(($Preview -or $LanPort) -and $last -eq 0) {
        if(-not $viewer.WaitForExit(23000) -or $viewer.ExitCode -ne 0){$last=7}
        $rows=@(Get-Content -LiteralPath $log -Encoding UTF8)
        for(;$seen -lt $rows.Count;$seen++){[Console]::WriteLine($rows[$seen])}
    }
    [Console]::WriteLine("TASK_RESULT $last")
    }
} finally {
    if($registered) {
        if((Get-ScheduledTask -TaskName $task -ErrorAction SilentlyContinue).State -eq 'Running'){Stop-ScheduledTask -TaskName $task}
        Unregister-ScheduledTask -TaskName $task -Confirm:$false
    }
    if($created) {
        $remaining=@(Get-CimInstance Win32_Process -Filter "Name='SecureDxgiReadProbe.exe'" | Where-Object {$_.ExecutablePath -eq $exe})
        foreach($p in $remaining){Stop-Process -Id $p.ProcessId -Force}
        Remove-Item -LiteralPath $dir -Recurse -Force
    }
    if((Test-Path -LiteralPath $dir) -or (Get-ScheduledTask -TaskName $task -ErrorAction SilentlyContinue)){throw 'Probe cleanup failed'}
    [Console]::WriteLine('CLEAN task_and_staging_absent')
}
if($last -ne 0){exit 1}
