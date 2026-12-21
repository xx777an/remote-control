# Reuse a viewer that is already streaming: just drive it (no reconnect needed).
$dir = 'C:/Users/Administrator/AppData/Local/hermes/cache/scratch'
$out = Join-Path $dir 'ui_probe4.out'
& 'C:/hermes/projects/remote-control/spikes/windows-client-lan/ui_probe.ps1' -Dir $dir -WaitSeconds 20 | Out-File -LiteralPath $out -Encoding UTF8
