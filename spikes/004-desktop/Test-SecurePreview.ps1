param([switch]$Window)
$ErrorActionPreference='Stop'
$d=Join-Path $env:TMPDIR ('dxgi-preview-test-'+[Guid]::NewGuid().ToString('N'))
New-Item -ItemType Directory -Path $d|Out-Null
try {
  $e=Join-Path $d 'Preview.exe'
  & "$env:WINDIR\Microsoft.NET\Framework64\v4.0.30319\csc.exe" /nologo /platform:x64 /r:System.Windows.Forms.dll /r:System.Drawing.dll "/out:$e" (Join-Path $PSScriptRoot 'SecureDxgiReadProbe.cs')
  if($LASTEXITCODE -ne 0){throw 'Compile failed'}
  $out=@(& $e preview-test)
  if($LASTEXITCODE -ne 0 -or ($out -join ' ') -notmatch 'PREVIEW_SELFTEST_OK'){throw 'Preview self-test failed'}
  $out
  if($Window) {
    $log=Join-Path $d 'probe.log'
    $gui=Join-Path $d 'PreviewWindow.exe'
    & "$env:WINDIR\Microsoft.NET\Framework64\v4.0.30319\csc.exe" /nologo /target:winexe /platform:x64 /r:System.Windows.Forms.dll /r:System.Drawing.dll "/out:$gui" (Join-Path $PSScriptRoot 'SecureDxgiReadProbe.cs')
    if($LASTEXITCODE -ne 0){throw 'Window compile failed'}
    $v=Start-Process -FilePath $gui -ArgumentList 'viewer-fixture' -PassThru
    try {
      $ready=$false
      for($i=0;$i -lt 40;$i++) {
        if($v.HasExited){break}
        if((Test-Path -LiteralPath $log) -and ((Get-Content -LiteralPath $log) -match ' VIEWER_READY$')){$ready=$true;break}
        Start-Sleep -Milliseconds 100
      }
      if(-not $ready){throw 'Synthetic viewer not ready'}
      $pipe=[IO.Pipes.NamedPipeClientStream]::new('.',((Split-Path $d -Leaf)+'-preview'),[IO.Pipes.PipeDirection]::Out)
      try {
        $buf=[byte[]]::new(640*360*4)
        for($offset=0;$offset -lt $buf.Length;$offset+=4) {
          $buf[$offset]=128
          $buf[$offset+1]=128
          $buf[$offset+3]=255
        }
        $pipe.Connect(1500)
        $pipe.Write($buf,0,$buf.Length)
        $pipe.Flush()
      } finally {$pipe.Dispose()}
      if(-not $v.WaitForExit(5000)){throw 'Synthetic viewer did not exit'}
      $rows=@(Get-Content -LiteralPath $log)
      $rows
      if($v.ExitCode -ne 0 -or -not ($rows -match ' VIEWER_FRAME_RECEIVED tone=nonblack$') -or -not ($rows -match ' PREVIEW_RENDERED$') -or -not ($rows -match ' VIEWER_WINDOW_SHOWN visible=True$')){throw "Synthetic viewer failed: $($v.ExitCode)"}
    } finally {if(-not $v.HasExited){$v.Kill();$v.WaitForExit()};$v.Dispose()}
  }
} finally {Remove-Item -LiteralPath $d -Recurse -Force}
