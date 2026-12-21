param(
  [string]$In = 'C:/Users/Administrator/AppData/Local/hermes/cache/scratch/s41-native.h264',
  [string]$OutDir = 'C:/Users/Administrator/AppData/Local/hermes/cache/scratch'
)
$ErrorActionPreference = 'Continue'
$hw = Join-Path $OutDir 'dec-hw.log'
$sw = Join-Path $OutDir 'dec-sw.log'
& ffmpeg -hide_banner -benchmark -hwaccel d3d11va -i $In -f null - 2>&1 | Out-File -FilePath $hw -Encoding ASCII
& ffmpeg -hide_banner -benchmark -i $In -f null - 2>&1 | Out-File -FilePath $sw -Encoding ASCII
'-- hw (d3d11va)'; Get-Content $hw | Select-String -Pattern 'bench:|frame= |Stream #0:0'
'-- sw'; Get-Content $sw | Select-String -Pattern 'bench:|frame= |Stream #0:0'
