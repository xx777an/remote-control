"""Two-host fixed-text clipboard check over the existing authorized SSH channel."""
import asyncio
import hashlib
import json
import os
from pathlib import Path
import socket
import sys
import tempfile
import tkinter as tk

HERE = Path(__file__).resolve().parent
REMOTE = 'C:/Users/Administrator/AppData/Local/hermes/cache/scratch/rc-clipboard'
PY = 'C:/Users/Administrator/AppData/Local/Python/bin/python.exe'
SSH = ['ssh', '-T', '-o', 'BatchMode=yes', '-o', 'StrictHostKeyChecking=yes', '-o', 'ConnectTimeout=5',
       '-o', 'ClearAllForwardings=yes', '-o', 'ForwardAgent=no', '-i', str(Path.home() / '.ssh' / 'id_ed25519_147'),
       'Administrator@192.168.6.3']
# Fixed text only; this deliberately replaces both hosts' current clipboard contents.
SAMPLE = '远控剪贴板测试\n第二行🙂'
TEXT = SAMPLE.replace('\n', '\r\n').encode('utf-16-le')
EXPECTED = {'digest': hashlib.sha256(TEXT).hexdigest(), 'bytes': len(TEXT) + 2}


async def ssh(code, body=b'', *, step):
    proc = await asyncio.create_subprocess_exec(*SSH, code, stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
    try:
        out, err = await asyncio.wait_for(proc.communicate(body), timeout=20)
    finally:
        if proc.returncode is None:
            proc.kill()
            await proc.wait()
    if proc.returncode:
        tags = ', '.join(t for t in ('ImportError', 'ModuleNotFoundError', 'PermissionError', 'FileNotFoundError',
                                     'RuntimeError', 'TimeoutError', 'OSError') if t.encode() in err)
        raise RuntimeError(f'{step} failed (exit {proc.returncode}; {tags or "no classified exception"})')
    return out.decode('ascii').strip()


def local_check():
    from windows_clipboard_fixture import SAMPLE as text, win32_functions, exercise
    if text != SAMPLE:
        raise RuntimeError('local fixture sample diverged')
    win32_functions()
    root = tk.Tk()
    root.withdraw()
    try:
        if not exercise(root.winfo_id()):
            raise RuntimeError('xj-f clipboard write/read mismatch')
    finally:
        root.destroy()
    return dict(EXPECTED)


async def run():
    upload = (HERE / 'windows_clipboard_remote.py').read_bytes()
    try:
        staged = await ssh(PY + f' -B -c "import pathlib,sys; d=pathlib.Path({REMOTE!r}); d.mkdir(parents=True, exist_ok=True); '
            "p=d/'windows_clipboard_remote.py'; p.write_bytes(sys.stdin.buffer.read(20000)); print(p.stat().st_size)\"",
            upload, step='147 upload')
        if staged != str(len(upload)):
            raise RuntimeError('147 upload size mismatch')
        if await ssh(PY + f' -B -c "import pathlib,sys; sys.path.insert(0,str(pathlib.Path({REMOTE!r}))); '
                     'from windows_clipboard_remote import functions; functions(); print(\'147_APIS_OK\')"',
                     step='147 preflight') != '147_APIS_OK':
            raise RuntimeError('147 clipboard API preflight failed')
        request = json.dumps({'text': SAMPLE, 'preflight': False}) + '\n'
        remote = json.loads(await ssh(PY + f' -B {REMOTE}/windows_clipboard_remote.py', request.encode(),
                                       step='147 clipboard'))
        if remote != EXPECTED:
            raise RuntimeError('147 fixed clipboard text did not match')
        print('147_CLIPBOARD_FIXED_TEXT_MATCH_AND_CLEARED', flush=True)
        if await asyncio.to_thread(local_check) != remote:
            raise RuntimeError('xj-f and 147 clipboard results differ')
        print('XJF_147_CLIPBOARD_TEXT_IDENTICAL', flush=True)
    finally:
        if await ssh(PY + f' -B -c "import pathlib,shutil; p=pathlib.Path({REMOTE!r}); '
                     'shutil.rmtree(p) if p.is_dir() else None; print(not p.exists())"',
                     step='147 cleanup') != 'True':
            raise RuntimeError('147 staging cleanup unverified')


if __name__ == '__main__':
    if socket.gethostname().lower() != 'xj-f' or sys.argv[1:] != ['--authorized-147-clipboard'] or not __debug__:
        raise SystemExit('requires xj-f and --authorized-147-clipboard')
    with tempfile.TemporaryDirectory(prefix='rc-clipboard-', dir=Path(os.environ['LOCALAPPDATA']) / 'hermes/cache/scratch'):
        asyncio.run(asyncio.wait_for(run(), 70))
    print('CLIPBOARD_147_PASS', flush=True)
