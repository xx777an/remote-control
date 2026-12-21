"""Remote update helper shared by the host native stream and Android gateway.

Checks the installed Windows client version, consults the signed update feed, and
starts a detached self-update (same package layout as the desktop updater).
"""
import base64, hashlib, json, os, re, subprocess, sys, tempfile, threading, time, urllib.parse, urllib.request, zipfile
from pathlib import Path

UPDATE_BASE = os.environ.get('RTC_UPDATE_BASE', 'http://192.168.6.2:9080/rtc-updates/')
MODULUS_B64 = ('st8WQx5EZxmCMlt/+62pU8CyUdVnjSNCv0JTmSQyYMw60UyhgLbRZaw2TB7/DrxAIu5sHWDxoFYbUkVnG4rbCGiObIO746azRn1Q9BelmB1xB/E0AlTClvTNWspUhrQ6TJ6BsYbc6RwPZenkbVGfZwYS9JF5y70DLoMds20n6Ku8g1vHTUOWifs6ZG455t5egi4iuKeVYFdE8l5xNtriQV6g0gUGEvr6ix90232biR8OsKNnYDrgRA2W64OpmejyKhyusyoqaSbnzxXjlL0EMiQMTGczPb8jc3R53q0SsxLbxx9rJHcoSooBBDvcmDoH0tH4KWLT5TDMaSJmsHA84w==')
_EXPONENT = 65537
_lock = threading.Lock()
_updating = False


def find_app_root(start=None):
    if start:
        p = Path(start)
        if (p / 'RemoteClientLanTrial.exe').is_file():
            return p
    here = Path(__file__).resolve()
    for cand in [here.parent, *here.parents[1:4]]:
        if (cand / 'RemoteClientLanTrial.exe').is_file():
            return cand
    env = os.environ.get('RTC_APP_ROOT')
    if env:
        return Path(env)
    return Path(r'C:\rtc-numeric\RemoteClientLanTrial')


def vkey(v):
    out = []
    for x in (v or '').split('.'):
        try: out.append(int(x))
        except ValueError: out.append(0)
    return tuple(out)


def installed_version(root=None):
    root = Path(root) if root else find_app_root()
    try:
        data = (root / 'RemoteClientLanTrial.exe').read_bytes().decode('utf-16le', 'ignore')
        found = set(re.findall(r'2026\.\d{1,2}\.\d{1,2}\.\d{1,3}', data))
        return max(found, key=vkey) if found else ''
    except Exception:
        return ''


def _opener():
    return urllib.request.build_opener(urllib.request.ProxyHandler({}))


def _verify(version, file, sha, sig_b64):
    try:
        from cryptography.hazmat.primitives import hashes
        from cryptography.hazmat.primitives.asymmetric import padding, rsa
        n = int.from_bytes(base64.b64decode(MODULUS_B64), 'big')
        pub = rsa.RSAPublicNumbers(_EXPONENT, n).public_key()
        blob = ('%s|%s|%s' % (version, file, sha)).encode('utf-8')
        pub.verify(base64.b64decode(sig_b64), blob, padding.PKCS1v15(), hashes.SHA256())
        return True
    except Exception:
        return False


def latest_info(timeout=5):
    url = UPDATE_BASE.rstrip('/') + '/version.json?ts=%d' % int(time.time() * 1000)
    with _opener().open(url, timeout=timeout) as r:
        raw = r.read(262144)
    info = json.loads(raw.decode('utf-8', 'replace'))
    version, file, sha, sig = (info.get(k) or '' for k in ('version', 'file', 'sha256', 'signature'))
    if not re.fullmatch(r'2026\.\d{1,2}\.\d{1,2}\.\d{1,3}', version or ''):
        raise ValueError('bad version in update feed')
    if not re.fullmatch(r'[A-Za-z0-9._-]+\.zip', file or '') or not re.fullmatch(r'[0-9a-f]{64}', sha or ''):
        raise ValueError('bad update feed fields')
    if not sig or not _verify(version, file, sha, sig):
        raise ValueError('update feed signature invalid')
    info['version'], info['file'], info['sha256'] = version, file, sha
    return info


def check(root=None, timeout=5):
    root = Path(root) if root else find_app_root()
    cur = installed_version(root)
    try:
        info = latest_info(timeout=timeout)
    except Exception as exc:
        return {'ok': False, 'error': str(exc)[:160], 'current': cur, 'latest': '', 'update_available': False}
    latest = info['version']
    upd = bool(cur) and vkey(latest) > vkey(cur)
    return {'ok': True, 'current': cur, 'latest': latest, 'update_available': upd,
            'notes': info.get('notes', '')[:300]}


def _ps_quote(value):
    return "'" + (value or '').replace("'", "''") + "'"


def trigger_update(root=None, timeout=12):
    global _updating
    root = Path(root) if root else find_app_root()
    if not _lock.acquire(blocking=False):
        return {'ok': False, 'error': 'update already in progress', 'current': installed_version(root)}
    try:
        if _updating:
            return {'ok': False, 'error': 'update already in progress', 'current': installed_version(root)}
        cur = installed_version(root)
        try:
            info = latest_info(timeout=5)
        except Exception as exc:
            return {'ok': False, 'error': str(exc)[:160], 'current': cur}
        latest, file, sha = info['version'], info['file'], info['sha256']
        if cur and vkey(latest) <= vkey(cur):
            return {'ok': True, 'current': cur, 'latest': latest, 'update_available': False,
                    'message': '已是最新版本（%s）' % cur}
        work = Path(tempfile.gettempdir()) / ('rtc-remote-update-' + latest)
        if work.exists():
            import shutil
            shutil.rmtree(work, ignore_errors=True)
        work.mkdir(parents=True, exist_ok=True)
        zpath = work / 'update.zip'
        url = UPDATE_BASE.rstrip('/') + '/' + urllib.parse.quote(file)
        with _opener().open(url, timeout=timeout) as r, open(zpath, 'wb') as f:
            while True:
                chunk = r.read(262144)
                if not chunk: break
                f.write(chunk)
        got = hashlib.sha256(zpath.read_bytes()).hexdigest()
        if got.lower() != sha.lower():
            return {'ok': False, 'error': '更新包校验失败', 'current': cur}
        with zipfile.ZipFile(zpath) as z:
            try:
                pexe = z.read('RemoteClientLanTrial.exe')
            except KeyError:
                return {'ok': False, 'error': '更新包缺少主程序', 'current': cur}
            if latest not in pexe.decode('utf-16le', 'ignore'):
                return {'ok': False, 'error': '更新包内主程序版本与目标版本不一致', 'current': cur}
        stamp = time.strftime('%Y%m%d%H%M%S')
        task_name = 'HermesRtcRemoteUpdate-%s-%s' % (latest.replace('.', ''), stamp)
        rb = root / 'rollback' / ('pre-' + latest + '-' + stamp)
        ps = work / 'apply.ps1'
        cleanup = "& schtasks.exe /Delete /TN " + _ps_quote(task_name) + " /F 1>$null 2>$null"
        lines = [
            "$ErrorActionPreference='Stop'",
            "Set-Content -LiteralPath " + _ps_quote(str(work / 'apply-started.txt')) + " -Value (Get-Date -Format o) -Encoding UTF8",
            "Start-Sleep -Milliseconds 1200",
            "Get-Process RemoteClientLanTrial,ffdec_client,vplenc-combined -ErrorAction SilentlyContinue | Stop-Process -Force -ErrorAction SilentlyContinue",
            "$svcName='HermesRtcSystemService'",
            "$svc=Get-Service -Name $svcName -ErrorAction SilentlyContinue",
            "if($svc -and $svc.Status -ne 'Stopped'){ Stop-Service -Name $svcName -Force -ErrorAction SilentlyContinue; for($i=0;$i -lt 60;$i++){ if((Get-Service -Name $svcName -ea SilentlyContinue).Status -eq 'Stopped'){ break }; Start-Sleep -Milliseconds 500 } }",
            "if(Test-Path -LiteralPath " + _ps_quote(str(rb)) + "){ Remove-Item -LiteralPath " + _ps_quote(str(rb)) + " -Recurse -Force }",
            "New-Item -ItemType Directory -Force -Path " + _ps_quote(str(rb)) + " | Out-Null",
            "$work=" + _ps_quote(str(work / 'files')),
            "$root=" + _ps_quote(str(root)),
            "Expand-Archive -LiteralPath " + _ps_quote(str(zpath)) + " -DestinationPath $work -Force",
            "$files=@(Get-ChildItem -LiteralPath $work -Recurse -File)",
            "try {",
            "  foreach($f in $files){ $rel=$f.FullName.Substring($work.Length).TrimStart('\\'); $dst=Join-Path $root $rel; if(Test-Path -LiteralPath $dst){ $bak=Join-Path " + _ps_quote(str(rb)) + " $rel; $bd=Split-Path -Parent $bak; if(-not(Test-Path -LiteralPath $bd)){ New-Item -ItemType Directory -Force -Path $bd | Out-Null }; Copy-Item -LiteralPath $dst -Destination $bak -Force } }",
            "  foreach($f in $files){ $rel=$f.FullName.Substring($work.Length).TrimStart('\\'); $dst=Join-Path $root $rel; $dd=Split-Path -Parent $dst; if(-not(Test-Path -LiteralPath $dd)){ New-Item -ItemType Directory -Force -Path $dd | Out-Null }; Copy-Item -LiteralPath $f.FullName -Destination $dst -Force }",
            "  if($svc){ Start-Service -Name $svcName; for($i=0;$i -lt 80;$i++){ if((Get-Service -Name $svcName -ea SilentlyContinue).Status -eq 'Running'){ break }; Start-Sleep -Milliseconds 500 } }",
            "} catch {",
            "  if(Test-Path -LiteralPath " + _ps_quote(str(rb)) + "){ Get-ChildItem -LiteralPath " + _ps_quote(str(rb)) + " -Recurse -File | ForEach-Object { $rel=$_.FullName.Substring(" + _ps_quote(str(rb)) + ".Length).TrimStart('\\'); $dst=Join-Path $root $rel; $dd=Split-Path -Parent $dst; if(-not(Test-Path -LiteralPath $dd)){ New-Item -ItemType Directory -Force -Path $dd | Out-Null }; Copy-Item -LiteralPath $_.FullName -Destination $dst -Force } }",
            "  if($svc){ try { Start-Service -Name $svcName -ErrorAction SilentlyContinue } catch {} }",
            "  " + cleanup,
            "  throw",
            "}",
            cleanup,
        ]
        ps.write_text('\r\n'.join(lines) + '\r\n', encoding='utf-8-sig')
        # Launch through Task Scheduler as SYSTEM: a PowerShell child of the service
        # would be killed when the service stops itself for the file replacement.
        tr = 'powershell.exe -NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File "' + str(ps) + '"'
        create = ['schtasks.exe', '/Create', '/TN', task_name, '/TR', tr, '/SC', 'ONCE', '/ST', '23:59', '/RU', 'SYSTEM', '/RL', 'HIGHEST', '/F']
        flags = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
        made = subprocess.run(create, capture_output=True, timeout=15, creationflags=flags)
        if made.returncode != 0:
            return {'ok': False, 'error': '无法创建更新任务', 'current': cur}
        ran = subprocess.run(['schtasks.exe', '/Run', '/TN', task_name], capture_output=True, timeout=15, creationflags=flags)
        if ran.returncode != 0:
            subprocess.run(['schtasks.exe', '/Delete', '/TN', task_name, '/F'], capture_output=True, timeout=15, creationflags=flags)
            return {'ok': False, 'error': '无法启动更新任务', 'current': cur}
        _updating = True
        return {'ok': True, 'current': cur, 'latest': latest, 'update_available': True, 'started': True,
                'message': '正在更新被控端到 %s' % latest}
    except Exception as exc:
        return {'ok': False, 'error': str(exc)[:200], 'current': installed_version(root)}
    finally:
        _lock.release()
