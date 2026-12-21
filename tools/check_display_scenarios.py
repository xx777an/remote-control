"""Automated display-scenario check: multi-adapter outputs, rotation and HDR.

Run from the logged-in desktop session (or through an Interactive scheduled task).
It creates a small topmost 4-quadrant test window on every active output, captures
with the production encoder (`vplenc --capture auto`), decodes the bitstream with the
bundled ffmpeg and checks the quadrant brightness order.  That catches blank capture
and a wrong rotation/orientation.  Optional switches mutate one display setting for
the duration of the check and always restore it in `finally`:

    python check_display_scenarios.py               # inventory + capture on all outputs
    python check_display_scenarios.py --rotate      # also test a real 90-degree rotated output
    python check_display_scenarios.py --hdr         # also test real HDR (advanced colour) capture

Writes result.json next to this script.  Exit codes: 0 pass, 1 check failed,
2 crash, 3 skipped (session locked / no active output).
"""
import argparse
import ctypes as c
import ctypes.wintypes as w
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
A = Path(r'C:\rtc-numeric\RemoteClientLanTrial')
sys.path.insert(0, str(A / 'engine/tools'))
sys.path.insert(0, str(HERE))
try:
    from input_server import output_rect
except Exception:
    output_rect = None
try:
    import display_topology as dt
    from display_scale import LUID
except Exception:
    dt = None
    LUID = None

U = c.windll.user32
G = c.windll.gdi32
U.SetProcessDpiAwarenessContext(c.c_void_p(-4))
U.CreateWindowExW.restype = w.HWND
U.CreateWindowExW.argtypes = [w.DWORD, w.LPCWSTR, w.LPCWSTR, w.DWORD, c.c_int, c.c_int, c.c_int, c.c_int,
                              w.HWND, w.HMENU, w.HINSTANCE, w.LPVOID]
U.GetDC.argtypes = [w.HWND]; U.GetDC.restype = w.HDC
U.FillRect.argtypes = [w.HDC, c.POINTER(w.RECT), w.HBRUSH]
U.SetWindowPos.argtypes = [w.HWND, w.HWND, c.c_int, c.c_int, c.c_int, c.c_int, w.UINT]
G.CreateSolidBrush.restype = w.HBRUSH
G.DeleteObject.argtypes = [w.HANDLE]
U.ReleaseDC.argtypes = [w.HWND, w.HDC]
U.DestroyWindow.argtypes = [w.HWND]

WIN_W, WIN_H = 480, 320
QUADS = (64, 140, 200, 96)  # TL TR BL BR


class HDR_GET(c.Structure):
    _fields_ = [('type', c.c_int32), ('size', w.UINT), ('adapterId', LUID), ('id', w.UINT),
                ('value', w.UINT), ('colorEncoding', w.UINT), ('bitsPerColorChannel', w.UINT)]


class HDR_SET(c.Structure):
    _fields_ = [('type', c.c_int32), ('size', w.UINT), ('adapterId', LUID), ('id', w.UINT),
                ('value', w.UINT)]


def hdr_state():
    if dt is None:
        return []
    U.DisplayConfigSetDeviceInfo.argtypes = [c.c_void_p]
    U.DisplayConfigSetDeviceInfo.restype = w.LONG
    out = []
    np, paths, nm, modes = dt._query_active()
    for i in range(np):
        ti = paths[i].targetInfo
        req = HDR_GET(); req.type = 9; req.size = c.sizeof(HDR_GET)
        req.adapterId = ti.adapterId; req.id = ti.id
        err = dt._user32.DisplayConfigGetDeviceInfo(c.byref(req))
        out.append({'name': dt._source_name(paths[i]), 'adapter': (int(ti.adapterId.LowPart), int(ti.adapterId.HighPart)),
                    'id': int(ti.id), 'err': int(err), 'value': int(req.value),
                    'supported': bool(req.value & 1), 'enabled': bool(req.value & 2), 'bpc': int(req.bitsPerColorChannel)})
    return out


def hdr_set(entry, enabled):
    req = HDR_SET(); req.type = 10; req.size = c.sizeof(HDR_SET)
    req.adapterId = LUID(entry['adapter'][0], entry['adapter'][1]); req.id = entry['id']
    req.value = 1 if enabled else 0
    return int(dt._user32.DisplayConfigSetDeviceInfo(c.byref(req)))


def wake_display():
    try:
        class _MI(c.Structure):
            _fields_ = [('dx', w.LONG), ('dy', w.LONG), ('mouseData', w.DWORD), ('dwFlags', w.DWORD),
                        ('time', w.DWORD), ('dwExtraInfo', c.c_void_p)]
        class _U(c.Union):
            _fields_ = [('mi', _MI), ('pad', c.c_byte * 32)]
        class _I(c.Structure):
            _fields_ = [('type', w.DWORD), ('u', _U)]
        U.SendInput.argtypes = [w.UINT, c.POINTER(_I), c.c_int]
        U.SendInput.restype = w.UINT
        U.OpenInputDesktop.restype = w.HANDLE
        U.OpenInputDesktop.argtypes = [w.DWORD, w.BOOL, w.DWORD]
        U.SetThreadDesktop.argtypes = [w.HANDLE]
        U.GetThreadDesktop.restype = w.HANDLE
        U.GetThreadDesktop.argtypes = [w.DWORD]
        U.CloseDesktop.argtypes = [w.HANDLE]
        old = U.GetThreadDesktop(c.windll.kernel32.GetCurrentThreadId())
        hd = U.OpenInputDesktop(0, False, 0x0001 | 0x0100 | 0x0040 | 0x0080 | 0x0020 | 0x0008 | 0x0010)
        switched = False
        if hd:
            try:
                switched = bool(U.SetThreadDesktop(hd))
            except Exception:
                switched = False
        items = (_I * 2)()
        for i, (dx, dy) in enumerate(((4, 0), (-4, 0))):
            items[i].type = 0; items[i].u.mi = _MI(dx, dy, 0, 0x0001, 0, None)
        U.SendInput(2, items, c.sizeof(_I))
        try:
            U.PostMessageW(w.HWND(0xffff), 0x0112, 0xF170, w.LPARAM(0xFFFFFFFF))
        except Exception:
            pass
        c.windll.kernel32.SetThreadExecutionState(0x80000000 | 0x00000002 | 0x00000001)
        time.sleep(0.25)
        if switched and old:
            try:
                U.SetThreadDesktop(old)
            except Exception:
                pass
        if hd:
            try:
                U.CloseDesktop(hd)
            except Exception:
                pass
        time.sleep(0.35)
    except Exception:
        pass


def rot_by_name():
    out = {}
    if dt is None:
        return out
    try:
        np, paths, nm, modes = dt._query_active()
        for i in range(np):
            out[(dt._source_name(paths[i]) or '').lower().rstrip('\\')] = int(paths[i].targetInfo.rotation)
    except Exception as exc:
        out['_error'] = repr(exc)
    return out


def paint_window(win):
    dc = U.GetDC(win)
    qw, qh = WIN_W // 2, WIN_H // 2
    for idx, (x, y) in enumerate(((0, 0), (qw, 0), (0, qh), (qw, qh))):
        br = G.CreateSolidBrush(QUADS[idx] * 0x010101)
        rc = w.RECT(x, y, x + qw, y + qh)
        U.FillRect(dc, c.byref(rc), br)
        G.DeleteObject(br)
    U.ReleaseDC(win, dc)
    G.GdiFlush()


def sample_luma(rgb, W, H, px, py):
    s = n = 0
    for yy in range(max(0, py - 4), min(H, py + 5)):
        for xx in range(max(0, px - 4), min(W, px + 5)):
            o = (yy * W + xx) * 3
            s += rgb[o] + rgb[o + 1] + rgb[o + 2]
            n += 3
    return s / max(1, n)


def run_capture(idx, extra_env=None, seconds=1.2, during=None):
    outfile = HERE / f'capture-{idx}.bin'
    if outfile.exists():
        outfile.unlink()
    cmd = [str(A / 'viewer/vplenc-combined.exe'), '--threaded', '--unpaced', '--capture', 'auto',
           '--output', str(idx), '--seconds', str(seconds), '--kbps', '6000', '--fps', '30',
           '--async', '1', '--out', str(outfile)]
    env = dict(os.environ)
    if extra_env:
        env.update(extra_env)
    t0 = time.time()
    try:
        p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding='utf8',
                             errors='replace', creationflags=subprocess.CREATE_NO_WINDOW, env=env,
                             cwd=str(A / 'viewer'))
        while p.poll() is None and time.time() - t0 < 20:
            if during:
                try:
                    during()
                except Exception:
                    pass
            time.sleep(0.08)
        if p.poll() is None:
            p.kill()
        out, err = p.communicate(timeout=5)
        log = (err or '') + '\n' + (out or '')
        rc = p.returncode
    except Exception as exc:
        log = 'EXC %r' % (exc,)
        rc = -1
    lines = [l.strip() for l in log.splitlines() if l.strip()]
    parsed = {'outputs_seen': None, 'device_adapter': None, 'screen_adapter': None, 'gdi': None,
              'hdr': None, 'encoder': None, 'capture_source': None, 'rotated_log': None,
              'fallback_wgc': any('DXGI duplication unavailable' in l for l in lines),
              'wire_bytes': outfile.stat().st_size if outfile.exists() else 0, 'rc': rc,
              'elapsed': round(time.time() - t0, 2),
              'lines': [l for l in lines if re.search(
                  r'outputs seen|device on adapter|DXGI rect|WGC|display:|trial capture size|'
                  r'capture source|FATAL|encode target|encoder:|HDR|rotated|NVENC_RESULT|AMF', l, re.I)][-16:]}
    for l in lines:
        m = re.search(r'outputs seen=(\d+)', l)
        if m: parsed['outputs_seen'] = int(m.group(1))
        m = re.search(r'device on adapter (\d+), screen (-?\d+) on adapter (\d+)', l)
        if m: parsed['device_adapter'] = int(m.group(1)); parsed['screen_adapter'] = int(m.group(3))
        m = re.search(r'gdi=(\\\\\.\\DISPLAY\d+)', l)
        if m: parsed['gdi'] = m.group(1)
        m = re.search(r'display: gdi=.*?\bhdr=(\d)', l)
        if m: parsed['hdr'] = int(m.group(1))
        if 'encoder:' in l: parsed['encoder'] = l
        if 'capture source:' in l: parsed['capture_source'] = l
        if 'rotated output' in l: parsed['rotated_log'] = l
    payload = outfile.read_bytes() if outfile.exists() else b''
    try:
        outfile.unlink()
    except OSError:
        pass
    parsed['payload'] = payload
    return parsed


def decode_frame(payload, log_lines, W, H):
    hevc = any(('HEVC' in l or 'HDR10' in l) for l in log_lines)
    fmt = 'hevc' if hevc else 'h264'
    ffmpeg = A / 'features/ffmpeg.exe'
    if not ffmpeg.exists():
        return {'ok': False, 'error': 'ffmpeg missing'}
    try:
        r = subprocess.run([str(ffmpeg), '-v', 'error', '-f', fmt, '-i', 'pipe:0', '-frames:v', '1',
                            '-f', 'rawvideo', '-pix_fmt', 'rgb24', 'pipe:1'],
                           input=payload, capture_output=True, timeout=25,
                           creationflags=subprocess.CREATE_NO_WINDOW)
    except Exception as exc:
        return {'ok': False, 'error': repr(exc)}
    frame = r.stdout
    need = W * H * 3
    return {'ok': len(frame) >= need and r.returncode == 0, 'bytes': len(frame), 'need': need,
            'frame': frame[:need], 'stderr': (r.stderr or b'').decode('utf8', 'replace')[-300:], 'fmt': fmt}


def test_output(idx, rect, rotations):
    left, top, right, bottom = rect
    W, H = right - left, bottom - top
    res = {'index': idx, 'rect': list(rect), 'size': [W, H], 'checks': [], 'fails': []}
    wake_display()
    x, y = left + 64, top + 64
    win = U.CreateWindowExW(0x08000088, 'STATIC', 'display scenario test', 0x80000000, x, y, WIN_W, WIN_H,
                            None, None, None, None)
    if not win:
        res['fails'].append('window create failed')
        return res
    U.ShowWindow(w.HWND(win), 8)
    U.SetWindowPos(win, w.HWND(-1), x, y, WIN_W, WIN_H, 0x0010)
    paint_window(win)
    U.UpdateWindow(win)
    try:
        time.sleep(0.3)
        cap = run_capture(idx, during=lambda: paint_window(win))
        log = cap.pop('lines'); payload = cap.pop('payload')
        res['capture'] = cap; res['log'] = log
        rot = rotations.get((cap.get('gdi') or '').lower().rstrip('\\'))
        res['rotation'] = rot; res['hdr'] = cap.get('hdr')
        if cap['rc'] != 0 or not payload:
            res['fails'].append(f"capture failed rc={cap['rc']} bytes={len(payload)}")
        dec = decode_frame(payload, log, W, H) if payload else {'ok': False, 'error': 'no payload'}
        if not dec.get('ok'):
            res['fails'].append(f"decode failed {dec.get('error') or dec.get('stderr')}")
        else:
            res['decode'] = {'fmt': dec['fmt'], 'bytes': dec['bytes']}
            qw, qh = WIN_W // 2, WIN_H // 2
            pts = ((64 + qw // 2, 64 + qh // 2), (64 + qw + qw // 2, 64 + qh // 2),
                   (64 + qw // 2, 64 + qh + qh // 2), (64 + qw + qw // 2, 64 + qh + qh // 2))
            lum = [round(sample_luma(dec['frame'], W, H, px, py), 1) for px, py in pts]
            res['quadrants'] = {'TL': lum[0], 'TR': lum[1], 'BL': lum[2], 'BR': lum[3]}
            if not (lum[2] == max(lum) and lum[0] == min(lum) and lum[1] > lum[3]):
                res['fails'].append(f'quadrant brightness order wrong {res["quadrants"]}')
            if max(lum) - min(lum) < 20:
                res['fails'].append('capture looks blank/low contrast')
        if rot is not None and rot != 1:
            res['checks'].append('rotation')
            using_wgc = cap.get('fallback_wgc') or 'WGC' in (cap.get('capture_source') or '')
            if not using_wgc and cap.get('rotated_log') is None:
                res['fails'].append('rotated output captured via DXGI without rotation transform')
        if cap.get('hdr') == 1:
            res['checks'].append('hdr')
            enc = cap.get('encoder') or ''
            using_wgc = cap.get('fallback_wgc') or 'WGC' in (cap.get('capture_source') or '')
            mode = 'hdr10' if ('HEVC Main10' in enc or 'HDR10' in enc) else ('degraded_sdr' if using_wgc else 'sdr')
            res['hdr_mode'] = mode
            if not using_wgc and mode != 'hdr10':
                res['fails'].append('HDR output captured via DXGI but encoder did not open HDR10')
            if not using_wgc and not any('HDR path' in l for l in log):
                res['fails'].append('HDR output missing scRGB->P010 conversion log')
            if mode != 'hdr10':
                forced = run_capture(idx, {'RTC_FORCE_HDR': '1'}, during=lambda: paint_window(win))
                flog = forced.pop('lines'); fpayload = forced.pop('payload')
                fdec = decode_frame(fpayload, flog, W, H) if fpayload else {'ok': False}
                res['forced_hdr'] = {'rc': forced['rc'], 'bytes': len(fpayload),
                                     'encoder': forced.get('encoder'),
                                     'hdr_path': any('HDR path' in l for l in flog),
                                     'decoded': fdec.get('ok')}
                if forced['rc'] != 0 or not fpayload or not fdec.get('ok') or not res['forced_hdr']['hdr_path']:
                    res['fails'].append('forced HDR10 encoder path failed')
    finally:
        U.DestroyWindow(win)
    return res


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--rotate', action='store_true')
    ap.add_argument('--hdr', action='store_true')
    args = ap.parse_args()
    info = {'at': time.strftime('%Y-%m-%d %H:%M:%S'), 'computer': os.environ.get('COMPUTERNAME'),
            'flags': vars(args), 'outputs': []}
    restore_rotation = None
    restore_hdr = None
    try:
        try:
            ps = "Get-CimInstance Win32_VideoController | Select-Object Name,DriverVersion | ConvertTo-Json -Compress"
            r = subprocess.run(['powershell', '-NoProfile', '-Command', ps], capture_output=True, text=True, timeout=20,
                               creationflags=subprocess.CREATE_NO_WINDOW)
            info['video_controllers'] = json.loads(r.stdout) if r.stdout.strip() else []
        except Exception as exc:
            info['video_controllers_error'] = repr(exc)
        locked = U.GetForegroundWindow() == 0
        info['locked'] = bool(locked)
        if args.rotate and dt is not None:
            np, paths, nm, modes = dt._query_active()
            dt._snapshot(np, paths, nm, modes)
            info['rotate_before'] = [{'name': dt._source_name(paths[i]), 'rotation': int(paths[i].targetInfo.rotation)}
                                     for i in range(np)]
            paths[0].targetInfo.rotation = 2
            info['rotate_set_err'] = int(dt._user32.SetDisplayConfig(
                np, paths, nm, c.cast(modes, c.c_void_p),
                dt.SDC_USE_SUPPLIED_DISPLAY_CONFIG | dt.SDC_APPLY | dt.SDC_ALLOW_CHANGES))
            restore_rotation = True
            time.sleep(1.2)
        if args.hdr:
            states = hdr_state()
            info['hdr_before'] = states
            target = next((e for e in states if e.get('supported')), None)
            if target is not None:
                info['hdr_set_err'] = hdr_set(target, True)
                restore_hdr = (target, bool(target.get('enabled')))
                time.sleep(1.5)
        rects = []
        if output_rect is not None:
            for i in range(16):
                try:
                    rr = output_rect(i)
                except Exception:
                    rr = None
                if not rr:
                    break
                rects.append(rr)
        info['rects'] = rects
        rotations = rot_by_name()
        info['rotations'] = rotations
        if locked:
            info['skipped'] = 'locked_session'
            info['outputs'] = [{'index': i, 'rect': rr, 'fails': [], 'skipped': 'locked_session'}
                               for i, rr in enumerate(rects)]
            ok = None
        elif not rects:
            info['skipped'] = 'no_active_output'
            ok = None
        else:
            for i, rr in enumerate(rects):
                try:
                    row = test_output(i, rr, rotations)
                except Exception as exc:
                    row = {'index': i, 'rect': rr, 'fails': ['exception ' + repr(exc)]}
                info['outputs'].append(row)
            info['multi_gpu'] = {
                'controllers': [v.get('Name') for v in info.get('video_controllers', [])],
                'screen_adapters': sorted({(o.get('capture') or {}).get('screen_adapter')
                                           for o in info['outputs'] if o.get('capture')}),
                'device_adapters': sorted({(o.get('capture') or {}).get('device_adapter')
                                           for o in info['outputs'] if o.get('capture')})}
            ok = all(not o.get('fails') for o in info['outputs'])
    finally:
        if restore_hdr is not None:
            target, original = restore_hdr
            try:
                info['hdr_restore_err'] = hdr_set(target, original)
                time.sleep(1.0)
                info['hdr_after_restore'] = hdr_state()
            except Exception as exc:
                info['hdr_restore_exc'] = repr(exc)
        if restore_rotation and dt is not None:
            try:
                info['rotate_restore'] = bool(dt.restore())
                time.sleep(0.8)
                np2, paths2, nm2, modes2 = dt._query_active()
                info['rotate_after_restore'] = [{'name': dt._source_name(paths2[i]),
                                                 'rotation': int(paths2[i].targetInfo.rotation)}
                                                for i in range(np2)]
            except Exception as exc:
                info['rotate_restore_exc'] = repr(exc)
    # after-restore verification
    if restore_hdr is not None and info.get('hdr_after_restore'):
        enabled_after = [e.get('enabled') for e in info['hdr_after_restore'] if e.get('supported')]
        if restore_hdr[1] is False and any(enabled_after):
            info['restore_fail'] = 'hdr not restored'
            if ok is True:
                ok = False
    if restore_rotation and info.get('rotate_before') and info.get('rotate_after_restore'):
        before = [r['rotation'] for r in info['rotate_before']]
        after = [r['rotation'] for r in info['rotate_after_restore']]
        if before != after:
            info['restore_fail'] = 'rotation not restored'
            if ok is True:
                ok = False
    info['ok'] = ok
    (HERE / 'result.json').write_text(json.dumps(info, ensure_ascii=False, indent=1), encoding='utf-8')
    (HERE / 'done.txt').write_text('done', encoding='utf-8')
    if info.get('restore_fail'):
        return 1
    if ok is None:
        return 3
    return 0 if ok else 1


if __name__ == '__main__':
    try:
        code = main()
    except BaseException as exc:
        (HERE / 'result.json').write_text(json.dumps({'fatal': repr(exc)}, ensure_ascii=False), encoding='utf-8')
        (HERE / 'done.txt').write_text('done', encoding='utf-8')
        code = 2
    sys.exit(code)
