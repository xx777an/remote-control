"""Check 147 -> xj-f preview input against the visible test window only."""
import base64
import ctypes as c
import json
from pathlib import Path
import subprocess
import time

from warm_preview import READY, RUN, inp, wait


def peer(script):
    command = 'powershell -NoProfile -EncodedCommand ' + base64.b64encode(
        ("$ErrorActionPreference='Stop';" + script).encode('utf-16-le')).decode('ascii')
    subprocess.run(['ssh', '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=4', '-i',
                    str(Path.home() / '.ssh/id_ed25519_147'), 'Administrator@192.168.6.3', command],
                   check=True, timeout=15)


def send(lines):
    payload = base64.b64encode(bytes([10]).join(x.encode('ascii') for x in lines) + bytes([10])).decode('ascii')
    return ("$c=[Net.Sockets.TcpClient]::new('192.168.6.2',38762);$s=$c.GetStream();"
            f"$b=[Convert]::FromBase64String('{payload}');$s.Write($b,0,$b.Length);"
            "$c.Close();")


def select(index):
    peer("$u=[Net.Sockets.UdpClient]::new();$u.Connect('192.168.6.2',38761);"
         "$b=[Text.Encoding]::ASCII.GetBytes('HELLO');[void]$u.Send($b,$b.Length);"
         "Start-Sleep -Milliseconds 1100;"
         f"$r=Invoke-RestMethod -TimeoutSec 3 'http://192.168.6.2:38760/output?n={index}';"
         f"if($r.output -ne {index} -or $r.restarting){{throw 'unexpected route'}};$u.Close();")


def main():
    d = json.loads(READY.read_text())
    assert d['control'] and d['expires'] > time.time() + 20
    hwnd = d['target']
    u = inp.user32
    p = inp._win.POINT()
    select(1)
    try:
        peer(send(['p 5000 5000']))
        def at_target():
            return (u.GetCursorPos(c.byref(p)) and (p.x, p.y) == (-961, 539) and
                    u.GetAncestor(u.WindowFromPoint(p), 2) == hwnd)
        assert wait(at_target, 3)
        peer(send(['p 5000 5000', 'b 0 d', 'b 0 u']))
        result = RUN / 'warm-preview-input-result.json'
        assert wait(lambda: result.exists() and json.loads(result.read_text())['click'] >= 1, 3)
        print('147 -> xj-f', (p.x, p.y), result.read_text(), flush=True)
    finally:
        select(0)


if __name__ == '__main__':
    main()
