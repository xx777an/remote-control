# Host inventory only. No guest power, configuration, login, or input operations.
$ErrorActionPreference = 'Stop'
$id = [guid]'82b70059-9ba4-49e8-b32c-4c222f190365'
try {
    $vm = Get-VM -Id $id
    if ($vm.Name -cne 'RemoteControl-Win11') { throw 'Pinned VM name mismatch' }
    $switches = @(Get-VMNetworkAdapter -VM $vm | Where-Object { $_.SwitchId -and $_.SwitchId -ne [guid]::Empty -or $_.SwitchName } | ForEach-Object { [string]$_.SwitchName })
    $copy = @(Get-VMIntegrationService -VM $vm | Where-Object { $_.Id -like '*6C09BB55-D683-4DA0-8931-C9BF705F6480' })
    if ($copy.Count -ne 1) { throw 'Could not identify Guest Service Interface' }
    # Conservative: refuse even another VM's VMConnect client. This local
    # inventory cannot establish absence of remote management/client channels.
    $clients = @(Get-Process vmconnect -ErrorAction SilentlyContinue | Select-Object -ExpandProperty Id)
    $state = [string]$vm.State
    $reason = if ($switches.Count) { 'SWITCH_CONNECTED' }
              elseif ($copy[0].Enabled) { 'GUEST_COPY_ENABLED' }
              elseif ($clients.Count) { 'LOCAL_VMCONNECT_OPEN' }
              elseif ($state -eq 'Off') { 'GUEST_OFF' }
              elseif ($state -ne 'Running') { 'GUEST_NOT_RUNNING' }
              else { 'GUEST_CONSOLE_AND_ISOLATION_UNVERIFIED' }
    [ordered]@{
        vm_id = [string]$vm.Id; vm_name = $vm.Name; vm_state = $state
        switch_connections = $switches; guest_copy_enabled = [bool]$copy[0].Enabled
        console_clients = $clients; enhanced_session_host_setting = [bool](Get-VMHost).EnableEnhancedSessionMode
        armed = $false; reason = $reason
    } | ConvertTo-Json -Compress
    exit 2
} catch {
    [ordered]@{vm_id = [string]$id; armed = $false; reason = 'INVENTORY_FAILED'; detail = $_.FullyQualifiedErrorId} | ConvertTo-Json -Compress
    exit 3
}
