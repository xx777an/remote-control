"""Update and verify the known trial shortcut only; leave live sessions untouched."""
from stage_pair_trial import BASE, REMOTE, ps

OLD = 'lan-f1fa0e85'
NEW = 'lan-00a91bd1'
NAME = ','.join(str(ord(c)) for c in '自研远程-局域网试用')


def state(remote):
    base = REMOTE if remote else BASE.as_posix()
    body = f'''
$ProgressPreference='SilentlyContinue';
$desktop=[Environment]::GetFolderPath('DesktopDirectory');
$name=-join ({NAME} | ForEach-Object {{[char]$_}});
$link=Join-Path $desktop ($name+'.lnk');
$from=[IO.Path]::GetFullPath('{base}/{OLD}/RemoteClientLanTrial/RemoteClientLanTrial.exe');
$to=[IO.Path]::GetFullPath('{base}/{NEW}/RemoteClientLanTrial/RemoteClientLanTrial.exe');
$backup=Join-Path (Split-Path -Parent (Split-Path -Parent $to)) 'shortcut-before-switch.lnk';
$ws=New-Object -ComObject WScript.Shell;
if (!(Test-Path -LiteralPath $link -PathType Leaf)) {{throw 'Trial shortcut missing'}};
$s=$ws.CreateShortcut($link);
'''
    return body


def run(remote, command):
    return ps(state(remote) + command, remote=remote)


def main():
    sides = (False, True)
    old = "if ($s.TargetPath -ne $from -or $s.Arguments -or !(Test-Path -LiteralPath $to -PathType Leaf) -or (Test-Path -LiteralPath $backup)) {throw 'Unexpected shortcut state'};"
    for side in sides:
        run(side, old)
    attempted = []
    try:
        for side in sides:
            attempted.append(side)
            run(side, old + '''
$tmp=Join-Path $desktop ('.rtc-'+[Guid]::NewGuid().ToString('N')+'.lnk');
try {
 Copy-Item -LiteralPath $link -Destination $tmp;
 $next=$ws.CreateShortcut($tmp); $next.TargetPath=$to; $next.WorkingDirectory=Split-Path -Parent $to; $next.Save();
 if ($ws.CreateShortcut($tmp).TargetPath -ne $to) {throw 'Replacement shortcut failed validation'};
 [IO.File]::Replace($tmp,$link,$backup);
} finally { if (Test-Path -LiteralPath $tmp) {Remove-Item -LiteralPath $tmp} };
''')
        for side in sides:
            result = run(side, "if ($s.TargetPath -ne $to -or !(Test-Path -LiteralPath $backup) -or $ws.CreateShortcut($backup).TargetPath -ne $from) {throw 'Trial release readback failed'}; 'SHORTCUT_VERIFIED '+$s.TargetPath")
            print(('147' if side else 'xj-f'), result, flush=True)
    except Exception:
        for side in reversed(attempted):
            try:
                run(side, '''
if ($s.TargetPath -eq $to -and (Test-Path -LiteralPath $backup) -and $ws.CreateShortcut($backup).TargetPath -eq $from) {
 $tmp=Join-Path $desktop ('.rtc-rollback-'+[Guid]::NewGuid().ToString('N')+'.lnk');
 try {Copy-Item -LiteralPath $backup -Destination $tmp; [IO.File]::Replace($tmp,$link,$null)}
 finally {if (Test-Path -LiteralPath $tmp) {Remove-Item -LiteralPath $tmp}};
};
if ($ws.CreateShortcut($link).TargetPath -ne $from) {throw 'Rollback readback failed'};
''')
            except Exception as error:
                print('ROLLBACK_FAILED', side, error, flush=True)
        raise


if __name__ == '__main__':
    main()
