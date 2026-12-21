from concurrent.futures import ThreadPoolExecutor
import deploy_s63_trial as d


def inspect(peer=None):
    ps = '''$env:COMPUTERNAME; Get-Date -Format o;
    $roots='C:/rtc/run_v32.log';
    foreach ($f in $roots) { if (Test-Path -LiteralPath $f) {
        $item=Get-Item -LiteralPath $f; "$f updated=$($item.LastWriteTime.ToString('o'))";
        Get-Content -LiteralPath $f -Tail 250 | Select-String 'S61_|Traceback|Exception|Error|FATAL' | Select-Object -Last 20 | ForEach-Object { $_.Line }
    }}
    Get-CimInstance Win32_Process | Where-Object { ($_.Name -like 'python*' -and $_.CommandLine -like '*clipboard_session.py*') -or $_.Name -eq 'rtc_v32.exe' } | ForEach-Object {
      "$($_.Name) id=$($_.ProcessId) session=$($_.SessionId) created=$($_.CreationDate.ToString('o')) S63=$($_.CommandLine -like '*s63*')"
    }'''
    return d.ps(ps, peer)

if __name__ == '__main__':
    with ThreadPoolExecutor() as pool:
        for result in pool.map(inspect, [None, *d.old.PEERS]):
            print(result)
