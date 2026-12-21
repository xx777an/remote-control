param(
  [string]$In = 'C:/Users/Administrator/AppData/Local/hermes/cache/scratch/s41-native.h264',
  [string]$OutDir = 'C:/Users/Administrator/AppData/Local/hermes/cache/scratch'
)
$ErrorActionPreference = 'Continue'
$hw = Join-Path $OutDir 'dec-hw2.log'
$sw = Join-Path $OutDir 'dec-sw2.log'
& ffmpeg -hide_banner -benchmark -init_hw_device d3d11va=gpu -hwaccel d3d11va -hwaccel_device gpu -hwaccel_output_format d3d11 -i $In -vf "hwdownload,format=nv12" -f null - 2>&1 | Out-File -FilePath $hw -Encoding ASCII
& ffmpeg -hide_banner -benchmark -i $In -f null - 2>&1 | Out-File -FilePath $sw -Encoding ASCII
'-- hw'; Get-Content $hw | Select-String -Pattern 'bench:|frame= |-> #0:0|hwaccel|d3d11'
'-- sw'; Get-Content $sw | Select-String -Pattern 'bench:|frame= |-> #0:0'
