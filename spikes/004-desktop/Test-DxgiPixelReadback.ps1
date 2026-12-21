$ErrorActionPreference='Stop'
Add-Type -AssemblyName System.Windows.Forms,System.Drawing
$dir=Join-Path $env:TMPDIR ('dxgi-pixel-'+[guid]::NewGuid().ToString('N'))
if(-not (Test-Path -LiteralPath $env:TMPDIR -PathType Container)){throw 'Scratch directory missing'}
New-Item -Path $dir -ItemType Directory | Out-Null
$form=New-Object Windows.Forms.Form
try {
    $exe=Join-Path $dir Probe.exe
    & (Join-Path $env:WINDIR 'Microsoft.NET\Framework64\v4.0.30319\csc.exe') /nologo /platform:x64 /r:System.Drawing.dll /r:System.Windows.Forms.dll "/out:$exe" (Join-Path $PSScriptRoot 'SecureDxgiReadProbe.cs')
    if($LASTEXITCODE -ne 0){throw 'Compile failed'}
    $b=[Windows.Forms.Screen]::PrimaryScreen.Bounds
    $form.StartPosition='Manual'
    $form.FormBorderStyle='None'; $form.ShowInTaskbar=$false; $form.TopMost=$true
    $form.Bounds=[Drawing.Rectangle]::new($b.Left+[int]($b.Width/2)-240,$b.Top+[int]($b.Height/2)-180,480,360)
    $form.BackColor=[Drawing.Color]::Blue
    $form.Show()
    foreach($swatch in 'Blue','Lime','Blue') {
        $form.BackColor=[Drawing.Color]::FromName($swatch); $form.Refresh()
        [Windows.Forms.Application]::DoEvents(); Start-Sleep -Milliseconds 250
        $raw=@(& $exe fixture $swatch)
        if($LASTEXITCODE -ne 0 -or ($raw -join ' ') -notmatch "MATCH $swatch"){throw "Fixture mismatch: $swatch; $($raw -join ' ')"}
        Write-Output "PASS: DXGI in-memory pixels match $swatch"
    }
    $unexpected=@(& $exe fixture Lime)
    if($LASTEXITCODE -eq 0 -or ($unexpected -join ' ') -notmatch 'MISMATCH'){throw 'Wrong fixture color accepted'}
    Write-Output 'PASS: wrong fixture color rejected'
} finally {
    $form.Dispose()
    Remove-Item -LiteralPath $dir -Recurse -Force
}
