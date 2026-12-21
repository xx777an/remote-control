"""Input sink for the S4.2/S5 spike: receives mouse/keyboard from the remote client
and injects it with SendInput.  Line protocol over TCP, one command per line:

    p <x> <y>      mouse move, x/y normalised 0..10000 over the virtual desktop
    r <dx> <dy>    relative mouse move (game mode): SendInput MOUSEEVENTF_MOVE
    b <btn> <d|u>  button 0=left 1=right 2=middle
    w <steps>      wheel, positive = up (each step = 120)
    k <vk> <d|u>   key by virtual-key code
    g <0|1>        game mode: 1 = pointer acceleration off (1:1), 0 = restore

`p` uses SetCursorPos (real virtual-desktop pixels) because SendInput's ABSOLUTE
normalisation halves the x axis on multi-monitor setups.  `r` is the opposite: it
must go through SendInput so the movement shows up on the raw-input (WM_INPUT)
path, which is the only path a game reads -- absolute input and SetCursorPos
produce no WM_INPUT at all (see tools/raw_probe.py).
"""
try:
    import rtc_logs
except ImportError:  # the engine is copied into a per-session folder; never let logging break it
    class _NullLogs:
        @staticmethod
        def log(name, message):
            return False

        @staticmethod
        def path(name):
            base = os.environ.get('LOCALAPPDATA') or os.path.expanduser('~')
            folder = os.path.join(base, 'HermesRemote', 'logs')
            try:
                os.makedirs(folder, exist_ok=True)
            except OSError:
                pass
            return os.path.join(folder, name + '.log')

    rtc_logs = _NullLogs()
import argparse
import atexit
import collections, ctypes
import ctypes.wintypes
import json
import os
from pathlib import Path
import signal
import socket
import sys
import threading
import time
import uuid

# must happen before any window/user32 call, otherwise coordinates are virtualised
try:
    ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))  # PER_MONITOR_AWARE_V2
except Exception:
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except Exception:
        pass

user32 = ctypes.WinDLL('user32', use_last_error=True)
user32.SystemParametersInfoW.argtypes = (ctypes.c_uint, ctypes.c_uint, ctypes.c_void_p, ctypes.c_uint)
user32.SystemParametersInfoW.restype = ctypes.c_int
_win = ctypes.wintypes
user32.GetForegroundWindow.restype = _win.HWND
user32.GetAncestor.argtypes = (_win.HWND, _win.UINT)
user32.GetAncestor.restype = _win.HWND
user32.WindowFromPoint.argtypes = (_win.POINT,)
user32.WindowFromPoint.restype = _win.HWND
user32.GetCursorPos.argtypes = (ctypes.POINTER(_win.POINT),)
user32.GetClientRect.argtypes = (_win.HWND, ctypes.POINTER(_win.RECT))
user32.ScreenToClient.argtypes = (_win.HWND, ctypes.POINTER(_win.POINT))
user32.GetClassNameW.argtypes = (_win.HWND, _win.LPWSTR, ctypes.c_int)
user32.GetWindowThreadProcessId.argtypes = (_win.HWND, ctypes.POINTER(_win.DWORD))
user32.GetWindowThreadProcessId.restype = _win.DWORD
user32.OpenInputDesktop.restype = _win.HANDLE
user32.OpenInputDesktop.argtypes = (_win.DWORD, _win.BOOL, _win.DWORD)
user32.SetThreadDesktop.argtypes = (_win.HANDLE,)
user32.CloseDesktop.argtypes = (_win.HANDLE,)
user32.GetUserObjectInformationW.argtypes = (_win.HANDLE, ctypes.c_int, ctypes.c_void_p,
                                              _win.DWORD, ctypes.POINTER(_win.DWORD))
_DESKTOP_ACCESS = 0x0001 | 0x0100 | 0x0040 | 0x0080 | 0x0020 | 0x0008 | 0x0010
_desk_state = {'handle': None, 'name': '', 'at': 0.0}


def _object_name(h):
    buf = ctypes.create_unicode_buffer(256)
    need = _win.DWORD()
    if not user32.GetUserObjectInformationW(h, 2, buf, ctypes.sizeof(buf), ctypes.byref(need)):
        return ''
    return buf.value


def ensure_input_desktop(force=False):
    """Attach this thread to the current input desktop (Default/Winlogon/Screen-saver)."""
    now = time.monotonic()
    if not force and now - _desk_state['at'] < 0.2 and _desk_state['handle']:
        return True
    hd = user32.OpenInputDesktop(0, False, _DESKTOP_ACCESS)
    if not hd:
        return False
    name = _object_name(hd)
    _desk_state['at'] = now
    if _desk_state['handle'] and name == _desk_state['name']:
        user32.CloseDesktop(hd)
        return True
    ok = bool(user32.SetThreadDesktop(hd))
    if ok:
        old = _desk_state['handle']
        _desk_state['handle'] = hd
        _desk_state['name'] = name
        if old:
            try:
                user32.CloseDesktop(old)
            except Exception:
                pass
        return True
    user32.CloseDesktop(hd)
    return False

SM_XVIRTUALSCREEN, SM_YVIRTUALSCREEN = 76, 77
SM_XVIRTUALSCREEN, SM_YVIRTUALSCREEN = 76, 77

# Match vplenc's IDXGIFactory1::EnumAdapters1(0) then IDXGIAdapter::EnumOutputs(index).
# Win32 monitor enumeration (including coordinate sorting) does not share these indices.
class _DXGIOutputDesc(ctypes.Structure):
    _fields_ = [('name', _win.WCHAR * 32), ('rect', _win.RECT),
                ('attached', _win.BOOL), ('rotation', ctypes.c_uint), ('monitor', _win.HANDLE)]


def _com_call(obj, slot, result, *argtypes):
    table = ctypes.cast(obj, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p)))[0]
    return ctypes.WINFUNCTYPE(result, ctypes.c_void_p, *argtypes)(table[slot])


_OUTPUT_CACHE = {'list': None}


class _MonitorInfoEx(ctypes.Structure):
    _fields_ = [('size', _win.DWORD), ('monitor', _win.RECT), ('work', _win.RECT),
                ('flags', _win.DWORD), ('device', _win.WCHAR * 32)]


user32.GetMonitorInfoW.argtypes = (_win.HANDLE, ctypes.POINTER(_MonitorInfoEx))
user32.GetMonitorInfoW.restype = _win.BOOL


def _monitor_rect(handle, name):
    info = _MonitorInfoEx()
    info.size = ctypes.sizeof(info)
    if not handle or not user32.GetMonitorInfoW(handle, ctypes.byref(info)) or info.device.casefold() != name.casefold():
        return None
    r = info.monitor
    if r.right > r.left and r.bottom > r.top:
        return (r.left, r.top, r.right-r.left, r.bottom-r.top)


def _dxgi_all_outputs(monitors=None):
    """Every attached DXGI output on every adapter, ordered top-then-left.

    A second monitor often hangs off a second GPU; enumerating adapter 0 alone made those
    displays invisible, which broke both the display list and screen capture on such boxes.
    """
    ptr = ctypes.c_void_p
    outptr = ctypes.POINTER(ptr)
    hr = ctypes.c_long
    factory, adapter, output = ptr(), ptr(), ptr()
    found = []
    iid = (ctypes.c_ubyte * 16).from_buffer_copy(uuid.UUID('770aae78-f26f-4dba-a829-253c83d1b387').bytes_le)
    make = ctypes.windll.dxgi.CreateDXGIFactory1
    make.argtypes = (ptr, outptr)
    make.restype = hr
    try:
        if make(ctypes.byref(iid), ctypes.byref(factory)) < 0:
            return found
        enum_adapters = _com_call(factory, 12, hr, ctypes.c_uint, outptr)
        for ai in range(64):
            adapter = ptr()
            if enum_adapters(factory, ai, ctypes.byref(adapter)) < 0 or not adapter:
                break
            if _adapter_is_virtual(adapter):
                # Same rule as the encoder: a virtual display adapter owns a desktop but
                # refuses a D3D device, so its screens are left out of the list.
                others = _real_adapter_with_output(factory, enum_adapters, ai)
                _com_call(adapter, 2, ctypes.c_ulong)(adapter)
                if others:
                    continue
                adapter = ptr()
                if enum_adapters(factory, ai, ctypes.byref(adapter)) < 0 or not adapter:
                    break
            for oi in range(64):
                output = ptr()
                if _com_call(adapter, 7, hr, ctypes.c_uint, outptr)(adapter, oi, ctypes.byref(output)) < 0 or not output:
                    break
                desc = _DXGIOutputDesc()
                ok = _com_call(output, 7, hr, ctypes.POINTER(_DXGIOutputDesc))(output, ctypes.byref(desc)) >= 0
                _com_call(output, 2, ctypes.c_ulong)(output)
                if ok and desc.attached:
                    r = desc.rect
                    if monitors is not None:
                        monitors.append((desc.monitor, desc.name))
                    found.append((desc.rect.top, r.left, (r.left, r.top, r.right - r.left, r.bottom - r.top)))
            _com_call(adapter, 2, ctypes.c_ulong)(adapter)
    finally:
        if factory:
            _com_call(factory, 2, ctypes.c_ulong)(factory)
    # Deliberately NOT re-sorted by position: the encoder and the viewer both address displays
    # by this list's positions, and a position sort put 147's portrait screen (x=-1080) first,
    # so the picture came from one display while the pointer was injected into the other.
    found = [(item[2]) for item in found]
    try:
        rtc_logs.log('input', 'outputs ' + repr(found))
    except Exception:
        pass
    return found


class _DXGIAdapterDesc1(ctypes.Structure):
    _fields_ = [("Description", ctypes.c_wchar * 128),
                ("VendorId", ctypes.c_uint), ("DeviceId", ctypes.c_uint),
                ("SubSysId", ctypes.c_uint), ("Revision", ctypes.c_uint),
                ("DedicatedVideoMemory", ctypes.c_size_t),
                ("DedicatedSystemMemory", ctypes.c_size_t),
                ("SharedSystemMemory", ctypes.c_size_t),
                ("AdapterLuid", ctypes.c_byte * 8), ("Flags", ctypes.c_uint)]


VIRTUAL_ADAPTER_WORDS = ('virtual', 'gameviewer', 'basic render', 'indirect', 'remote')


def _adapter_is_virtual(adapter):
    desc = _DXGIAdapterDesc1()
    try:
        if _com_call(adapter, 10, ctypes.c_long, ctypes.POINTER(_DXGIAdapterDesc1))(adapter, ctypes.byref(desc)) < 0:
            return False
    except Exception:
        return False
    name = (desc.Description or '').lower()
    return any(word in name for word in VIRTUAL_ADAPTER_WORDS)


def _real_adapter_with_output(factory, enum_adapters, skip):
    ptr = ctypes.c_void_p
    outptr = ctypes.POINTER(ptr)
    hr = ctypes.c_long
    for bi in range(8):
        if bi == skip:
            continue
        other = ptr()
        if enum_adapters(factory, bi, ctypes.byref(other)) < 0 or not other:
            return False
        virtual = _adapter_is_virtual(other)
        found = False
        if not virtual:
            for oi in range(64):
                out = ptr()
                if _com_call(other, 7, hr, ctypes.c_uint, outptr)(other, oi, ctypes.byref(out)) < 0 or not out:
                    break
                desc = _DXGIOutputDesc()
                ok = _com_call(out, 7, hr, ctypes.POINTER(_DXGIOutputDesc))(out, ctypes.byref(desc)) >= 0
                _com_call(out, 2, ctypes.c_ulong)(out)
                if ok and desc.attached:
                    found = True
                    break
        _com_call(other, 2, ctypes.c_ulong)(other)
        if found:
            return True
    return False

def dxgi_output_rect(index):
    if index < 0:
        return None
    monitors = _OUTPUT_CACHE.get('monitors', ())
    if index < len(monitors):
        current = _monitor_rect(*monitors[index])
        if current is not None:
            return current
    # Cache the output identity, never its pixel bounds. A mode change may
    # invalidate HMONITOR; rebuild the list in the encoder's DXGI order then.
    monitors = []
    cached = _dxgi_all_outputs(monitors)
    _OUTPUT_CACHE['monitors'] = tuple(monitors)
    if cached:
        return _monitor_rect(*monitors[index]) if index < len(monitors) else None
    ptr = ctypes.c_void_p
    outptr = ctypes.POINTER(ptr)
    hr = ctypes.c_long
    factory, adapter, output = ptr(), ptr(), ptr()
    iid = (ctypes.c_ubyte * 16).from_buffer_copy(uuid.UUID('770aae78-f26f-4dba-a829-253c83d1b387').bytes_le)
    make = ctypes.windll.dxgi.CreateDXGIFactory1
    make.argtypes = (ptr, outptr)
    make.restype = hr
    try:
        if make(ctypes.byref(iid), ctypes.byref(factory)) < 0:
            return None
        if _com_call(factory, 12, hr, ctypes.c_uint, outptr)(factory, 0, ctypes.byref(adapter)) < 0:
            return None
        if _com_call(adapter, 7, hr, ctypes.c_uint, outptr)(adapter, index, ctypes.byref(output)) < 0:
            return None
        desc = _DXGIOutputDesc()
        if _com_call(output, 7, hr, ctypes.POINTER(_DXGIOutputDesc))(output, ctypes.byref(desc)) < 0 or not desc.attached:
            return None
        r = desc.rect
        return (r.left, r.top, r.right-r.left, r.bottom-r.top)
    finally:
        for obj in (output, adapter, factory):
            if obj:
                _com_call(obj, 2, ctypes.c_ulong)(obj)


_RECT_CACHE = {}
RECT_TTL = 0.15


def output_rect(index):
    """Screen rectangle for one output, memoized for a moment.

    Rebuilding the DXGI enumeration costs 3.3 ms on this box.  The router asks for
    it on every mouse move, which at 120 moves/s burns 400 ms of CPU per second and
    makes the sink fall behind by half a second; the geometry only changes when a
    display is reconfigured, so a short cache is enough.
    """
    now = time.monotonic()
    hit = _RECT_CACHE.get(index)
    if hit is not None and now - hit[0] < RECT_TTL:
        return hit[1]
    rect = _output_rect_uncached(index)
    _RECT_CACHE[index] = (now, rect)
    return rect


def _output_rect_uncached(index):
    if not 0 <= index < 64: return None
    try:
        rect = dxgi_output_rect(index)
        if rect or (index and dxgi_output_rect(0)): return rect
    except (AttributeError, OSError):
        pass
    # With a basic display driver DXGI can expose no outputs. Both video and
    # pointer mapping must then use the same active Win32 display enumeration.
    rows = []
    cb = ctypes.WINFUNCTYPE(_win.BOOL, _win.HANDLE, _win.HDC, ctypes.POINTER(_win.RECT), _win.LPARAM)
    def visit(monitor, dc, bound, _):
        r = bound.contents
        if r.right > r.left and r.bottom > r.top: rows.append((r.left,r.top,r.right-r.left,r.bottom-r.top))
        return 1
    if not user32.EnumDisplayMonitors(None,None,cb(visit),0): return None
    rows.sort()
    return rows[index] if index < len(rows) else None

SM_XVIRTUALSCREEN, SM_YVIRTUALSCREEN = 76, 77
SM_CXVIRTUALSCREEN, SM_CYVIRTUALSCREEN = 78, 79

INPUT_MOUSE, INPUT_KEYBOARD = 0, 1
MOUSEEVENTF_MOVE = 0x0001
MOUSEEVENTF_ABSOLUTE = 0x8000
MOUSEEVENTF_VIRTUALDESK = 0x4000
MOUSEEVENTF_LEFTDOWN, MOUSEEVENTF_LEFTUP = 0x0002, 0x0004
MOUSEEVENTF_RIGHTDOWN, MOUSEEVENTF_RIGHTUP = 0x0008, 0x0010
MOUSEEVENTF_MIDDLEDOWN, MOUSEEVENTF_MIDDLEUP = 0x0020, 0x0040
MOUSEEVENTF_WHEEL = 0x0800
KEYEVENTF_KEYUP = 0x0002
KEYEVENTF_EXTENDEDKEY = 0x0001
KEYEVENTF_UNICODE = 0x0004

# pointer acceleration ("enhance pointer precision"). SPI_SETMOUSESPEED is a no-op on this
# box, so only the acceleration triple is touched -- {0,0,0} means "accelerate nothing",
# which is what a game needs: one injected pixel is one cursor pixel at any speed.
SPI_GETMOUSE, SPI_SETMOUSE = 0x0003, 0x0004
SPIF_UPDATEINIFILE, SPIF_SENDCHANGE = 0x0001, 0x0002
MAX_DELTA = 10000          # per event, pixels; a wider jump is a bug in the client, not a flick
DEBUG_REL = bool(os.environ.get('INPUT_DEBUG'))   # log every relative move with timestamps
ACCEL_BACKUP = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'state',
                            'mouse_accel_backup.json')

ULONG_PTR = ctypes.c_ulonglong


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [("dx", ctypes.c_long), ("dy", ctypes.c_long), ("mouseData", ctypes.c_ulong),
                ("dwFlags", ctypes.c_ulong), ("time", ctypes.c_ulong),
                ("dwExtraInfo", ULONG_PTR)]


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [("wVk", ctypes.c_ushort), ("wScan", ctypes.c_ushort), ("dwFlags", ctypes.c_ulong),
                ("time", ctypes.c_ulong), ("dwExtraInfo", ULONG_PTR)]


class HARDWAREINPUT(ctypes.Structure):
    _fields_ = [("uMsg", ctypes.c_ulong), ("wParamL", ctypes.c_ushort), ("wParamH", ctypes.c_ushort)]


class _INPUTunion(ctypes.Union):
    _fields_ = [("mi", MOUSEINPUT), ("ki", KEYBDINPUT), ("hi", HARDWAREINPUT)]


class INPUT(ctypes.Structure):
    _fields_ = [("type", ctypes.c_ulong), ("u", _INPUTunion)]


def _send(inp):
    return user32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(INPUT))


def mouse(flags, data=0):
    inp = INPUT(type=INPUT_MOUSE)
    inp.u.mi = MOUSEINPUT(0, 0, data, flags, 0, 0)
    return _send(inp)


def mouse_abs(x, y, *legacy_bounds):
    """Absolute move through SendInput instead of SetCursorPos.

    SetCursorPos only produces the legacy mouse messages, so pointer-based UI (the
    Windows 11 volume flyout, XAML sliders) never saw the drag: the thumb stayed put
    while the cursor moved. MOUSEEVENTF_ABSOLUTE|MOUSEEVENTF_VIRTUALDESK coordinates are
    normalised by Windows over the *whole* virtual desktop, not over the target output:
    normalising by the output rect made the pointer land at x*(virtual_width/output_width),
    so after adding a virtual display clicks on the primary screen went to the other screen.
    x/y are absolute virtual-desktop pixels, so map from SM_XVIRTUALSCREEN..+SM_CXVIRTUALSCREEN.
    """
    vx = user32.GetSystemMetrics(SM_XVIRTUALSCREEN)
    vy = user32.GetSystemMetrics(SM_YVIRTUALSCREEN)
    vw = user32.GetSystemMetrics(SM_CXVIRTUALSCREEN)
    vh = user32.GetSystemMetrics(SM_CYVIRTUALSCREEN)
    ax = int((x - vx) * 65535 / max(1, vw - 1))
    ay = int((y - vy) * 65535 / max(1, vh - 1))
    inp = INPUT(type=INPUT_MOUSE)
    inp.u.mi = MOUSEINPUT(ax, ay, 0,
                          MOUSEEVENTF_MOVE | MOUSEEVENTF_ABSOLUTE | MOUSEEVENTF_VIRTUALDESK, 0, 0)
    return _send(inp)


def mouse_move(dx, dy):
    """Relative move (game mode). Deliberately no SetCursorPos: the pointer must move *because*
    of SendInput, otherwise no WM_INPUT is generated and a game sees nothing at all."""
    inp = INPUT(type=INPUT_MOUSE)
    inp.u.mi = MOUSEINPUT(dx, dy, 0, MOUSEEVENTF_MOVE, 0, 0)
    return _send(inp)


# ---- game mode: pointer acceleration off while the client is in relative mode -------------
_accel_lock = threading.Lock()
_accel = {'saved': None, 'on': False}


def _get_accel():
    v = (ctypes.c_int * 3)()
    if not user32.SystemParametersInfoW(SPI_GETMOUSE, 0, ctypes.byref(v), 0):
        return None
    return [v[0], v[1], v[2]]


def _set_accel(triple, flags=SPIF_UPDATEINIFILE | SPIF_SENDCHANGE):
    v = (ctypes.c_int * 3)(*triple)
    return bool(user32.SystemParametersInfoW(SPI_SETMOUSE, 0, ctypes.byref(v), flags))


# SPIF_SENDCHANGE broadcasts WM_SETTINGCHANGE synchronously: measured 1.2 s on this box because
# one top-level window is slow to answer, which would stall input injection for a second. The
# value itself takes effect in 0.3 ms without it (the raw-input thread reads it directly), so the
# hot call skips the broadcast and a worker re-applies the same triple with SENDCHANGE afterwards.
_notify_cv = threading.Condition()
_notify = {'triple': None, 'seq': 0}
_notify_thread = None


def _notify_worker():
    last_seq = 0
    while True:
        with _notify_cv:
            while _notify['seq'] == last_seq:
                _notify_cv.wait()
            last_seq = _notify['seq']
            tri = _notify['triple']
        _set_accel(tri)                          # blocking broadcast, ~1.2 s on this box
        with _notify_cv:
            if _notify['seq'] != last_seq:       # changed during the broadcast: newest wins now
                _set_accel(_notify['triple'], SPIF_UPDATEINIFILE)


def _set_accel_notify(triple):
    """Apply now, tell the rest of the desktop a moment later (off the input thread)."""
    ok = _set_accel(triple, SPIF_UPDATEINIFILE)
    global _notify_thread
    with _notify_cv:
        _notify['triple'] = triple
        _notify['seq'] += 1
        if _notify_thread is None or not _notify_thread.is_alive():
            _notify_thread = threading.Thread(target=_notify_worker, daemon=True)
            _notify_thread.start()
        _notify_cv.notify()
    return ok


def game_on():
    """Turn acceleration off so one injected pixel is one cursor pixel. The triple is written to
    disk *before* the change, so even a hard kill can be repaired on the next start."""
    with _accel_lock:
        if _accel['on']:
            print('g 1: already on (saved=%s)' % _accel['saved'], flush=True)
            return True
        cur = _get_accel()
        if cur is None:
            print('g 1 FAILED: SPI_GETMOUSE err=%d -- acceleration left untouched'
                  % ctypes.get_last_error(), flush=True)
            return False
        _accel['saved'] = cur
        try:
            with open(ACCEL_BACKUP, 'w') as f:
                json.dump({'saved': cur}, f)
        except OSError as e:
            print('g 1: cannot write %s (%s) -- still restoring on this run' % (ACCEL_BACKUP, e),
                  flush=True)
        ok = _set_accel_notify([0, 0, 0])
        now = _get_accel()
        _accel['on'] = True
        print('g 1: accel %s -> %s (SPI_SETMOUSE ok=%d)' % (cur, now, ok), flush=True)
        return ok


def game_off(why=''):
    with _accel_lock:
        if not _accel['on']:
            return False
        saved = _accel['saved'] or [6, 10, 1]     # Windows default triple, only for a lost state
        ok = _set_accel_notify(saved)
        now = _get_accel()
        _accel['on'] = False
        try:
            os.unlink(ACCEL_BACKUP)
        except OSError:
            pass
        print('g 0%s: accel restored to %s (SPI_SETMOUSE ok=%d, readback=%s)'
              % ((' -- ' + why) if why else '', saved, ok, now), flush=True)
        return ok


def accel_recover():
    """A previous run may have died before restoring. The backup file names the original
    triple, so put it back before serving anyone: acceleration is never left off."""
    try:
        with open(ACCEL_BACKUP) as f:
            saved = json.load(f)['saved']
    except (OSError, ValueError, KeyError):
        return
    cur = _get_accel()
    ok = _set_accel(saved)
    print('recovery: %s said accel was %s -> restored %s (ok=%d)'
          % (ACCEL_BACKUP, cur, _get_accel(), ok), flush=True)
    try:
        os.unlink(ACCEL_BACKUP)
    except OSError:
        pass


def key(vk, up):
    """wScan matters: an IME decides whether Shift/Ctrl toggle 中/英 from the key it sees, and a
    synthetic key with scan 0 is not the same event as a real one (it also breaks some apps that
    read the scan code, e.g. DirectInput-style hotkeys). Derive it like RustDesk does."""
    inp = INPUT(type=INPUT_KEYBOARD)
    flags = KEYEVENTF_KEYUP if up else 0
    if vk in (0x25, 0x26, 0x27, 0x28, 0x21, 0x22, 0x23, 0x24, 0x2D, 0x2E, 0x5B, 0x5C):
        flags |= KEYEVENTF_EXTENDEDKEY
    scan = user32.MapVirtualKeyW(vk, 0)      # MAPVK_VK_TO_VSC
    inp.u.ki = KEYBDINPUT(vk, scan, flags, 0, 0)
    _send(inp)




def unicode_text(text):
    """Inject committed text (including CJK) as UTF-16 Unicode key events."""
    raw = text.encode('utf-16-le')
    for i in range(0, len(raw), 2):
        unit = raw[i] | (raw[i+1] << 8)
        if unit == 0:
            continue
        for up in (False, True):
            inp = INPUT(type=INPUT_KEYBOARD)
            inp.u.ki = KEYBDINPUT(0, unit, KEYEVENTF_UNICODE | (KEYEVENTF_KEYUP if up else 0), 0, 0)
            _send(inp)

RECT_ARG = None

BUTTONS = {0: (MOUSEEVENTF_LEFTDOWN, MOUSEEVENTF_LEFTUP),
           1: (MOUSEEVENTF_RIGHTDOWN, MOUSEEVENTF_RIGHTUP),
           2: (MOUSEEVENTF_MIDDLEDOWN, MOUSEEVENTF_MIDDLEUP)}


LAST = {'nx': None, 'ny': None, 'px': None, 'py': None}


def pick_game_window():
    hwnd = user32.GetForegroundWindow()
    name = ctypes.create_unicode_buffer(256)
    if not hwnd or not user32.GetClassNameW(hwnd, name, len(name)):
        return None
    if name.value in {'Progman', 'WorkerW', 'Shell_TrayWnd', 'Shell_SecondaryTrayWnd'}:
        return None
    pid = _win.DWORD()
    tid = user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    return (hwnd, tid, pid.value) if tid and pid.value else None


def game_point_allowed(target):
    if not target or pick_game_window() != target:
        return False
    hwnd = target[0]
    p, r = _win.POINT(), _win.RECT()
    if not user32.GetCursorPos(ctypes.byref(p)):
        return False
    hit = user32.WindowFromPoint(p)
    if not hit or user32.GetAncestor(hit, 2) != hwnd:
        return False
    if not user32.ScreenToClient(hwnd, ctypes.byref(p)) or not user32.GetClientRect(hwnd, ctypes.byref(r)):
        return False
    return r.left <= p.x < r.right and r.top <= p.y < r.bottom


def release_buttons(stats):
    try:
        ensure_input_desktop(force=True)
    except Exception:
        pass
    held = stats.get('_held', set())
    for btn in tuple(held):
        if mouse(BUTTONS[btn][1]):
            held.remove(btn)
            stats.setdefault('_drop_up', set()).add(btn)


def gamepad_update(stats, parts):
    if len(parts) != 8:
        raise ValueError('gamepad fields')
    vals = [int(x) for x in parts[1:8]]
    buttons, lt, rt, lx, ly, rx, ry = vals
    if not (0 <= buttons <= 0xffff and 0 <= lt <= 255 and 0 <= rt <= 255
            and all(-32768 <= v <= 32767 for v in (lx, ly, rx, ry))):
        raise ValueError('gamepad range')
    pad = stats.get('_gamepad')
    if pad is None:
        try:
            import rtc_gamepad
            pad = rtc_gamepad.X360()
        except Exception as exc:
            stats['gamepad_unavailable'] = type(exc).__name__
            print('gamepad unavailable: %s' % type(exc).__name__, flush=True)
            raise ValueError('gamepad unavailable')
        stats['_gamepad'] = pad
        print('virtual xbox 360 connected', flush=True)
    pad.update(buttons, lt, rt, lx, ly, rx, ry)
    stats['gamepad'] = stats.get('gamepad', 0) + 1


def close_gamepad(stats):
    pad = stats.pop('_gamepad', None)
    if pad is not None:
        try:
            pad.close()
        except Exception:
            pass
        print('virtual xbox 360 removed', flush=True)


def handle(line, stats):
    parts = line.split()
    if not parts:
        return
    c = parts[0]
    try:
        if c == 'g':
            if len(parts) != 8:
                stats['bad'] += 1
                return
            gamepad_update(stats, parts)
            return
        if c != 'n':
            ensure_input_desktop()
        if c == 'n':
            stats['ping'] += 1          # keepalive from the client: nothing to inject
        elif c == 'p' and len(parts) in (3, 4):
            nx, ny = int(parts[1]), int(parts[2])
            x0 = user32.GetSystemMetrics(SM_XVIRTUALSCREEN)
            y0 = user32.GetSystemMetrics(SM_YVIRTUALSCREEN)
            w = user32.GetSystemMetrics(SM_CXVIRTUALSCREEN)
            h = user32.GetSystemMetrics(SM_CYVIRTUALSCREEN)
            rect = stats.get('_rect', RECT_ARG)
            if rect:
                x0, y0, w, h = rect
            px, py = x0 + nx * (w - 1) // 10000, y0 + ny * (h - 1) // 10000
            # SendInput absolute moves take ~2 ms normally and 12-120 ms for a few
            # seconds after a display topology change (and when a virtual display is
            # added), which at pointer-rate input builds a visible queue and inflates
            # the input RTT. SetCursorPos is ~0.4 ms and moves the cursor directly;
            # while a button is held (dragging a slider/scrollbar) we still use
            # SendInput so pointer-based UI follows the drag.
            if stats.get('_held'):
                # SendInput absolute is required for pointer-based UI (XAML sliders) to
                # see the drag at all; SetCursorPos + SendInput to the same position is
                # ignored as a zero move.  Keep this inline; the serve loop coalesces
                # bursts of p lines to the newest position so it cannot backlog.
                if not mouse_abs(px, py):
                    user32.SetCursorPos(px, py)
            elif not user32.SetCursorPos(px, py):
                mouse_abs(px, py)
            if DEBUG_REL:
                pt = ctypes.wintypes.POINT()
                user32.GetCursorPos(ctypes.byref(pt))
                print('p norm=%d,%d target=%d,%d cursor=%d,%d' % (nx, ny, px, py, pt.x, pt.y),
                      flush=True)
            LAST.update(nx=nx, ny=ny, px=px, py=py)
            stats['move'] += 1
            now = time.perf_counter()
            gap = now - stats.get('_last_move_at', now)
            stats['_last_move_at'] = now
            stats['_mv'] = stats.get('_mv', 0) + 1
            stats['_mv_max'] = max(stats.get('_mv_max', 0.0), gap)
            stats['_mv_t0'] = stats.setdefault('_mv_t0', now)
            if len(parts) >= 4:
                # The client stamps each move with its own monotonic milliseconds. The two
                # clocks have an unknown constant offset, so report the spread: min is close
                # to the true one-way delay, and p50/max - min is queueing on this side.
                try:
                    stamp = int(parts[3])
                except ValueError:
                    stamp = None
                if stamp is not None:
                    d = now * 1000.0 - stamp
                    q = stats.setdefault('_lag', collections.deque(maxlen=1200))
                    q.append(d)
                    if now - stats.get('_lag_t0', 0.0) > 5:
                        vals = sorted(q)
                        stats['_lag_t0'] = now
                        line = ('INPUT_LAG n=%d min=%.1f p50=%.1f p95=%.1f max=%.1f ms'
                                % (len(vals), vals[0], vals[len(vals)//2],
                                   vals[int(len(vals) * 0.95)], vals[-1]))
                        print(line, flush=True)
                        # The per-lease folder is deleted when the session ends, taking this
                        # log with it; keep the numbers where they can still be read after.
                        try:
                            with open(os.path.join(os.environ.get('SystemDrive', 'C:'),
                                                   '\\rtc-numeric\\rtc-input-lag.log'), 'a',
                                      encoding='utf-8') as lagf:
                                lagf.write('%.0f %s\n' % (time.time(), line))
                        except OSError:
                            pass
            if now - stats['_mv_t0'] > 5:
                # Handler cost vs arrival rate separates "the sink is behind" from
                # "the bytes are late before they reach us".
                hn = stats.get('_h_n', 0) or 1
                print('INPUT_STATS moves=%d max_gap_ms=%.1f lines=%d avg_ms=%.3f max_ms=%.1f'
                      % (stats['_mv'], 1000 * stats['_mv_max'], stats.get('_h_n', 0),
                         1000 * stats.get('_h_sum', 0.0) / hn, 1000 * stats.get('_h_max', 0.0)),
                      flush=True)
                stats['_mv'] = 0
                stats['_mv_max'] = 0.0
                stats['_mv_t0'] = now
                stats['_h_sum'] = 0.0
                stats['_h_n'] = 0
                stats['_h_max'] = 0.0
        elif c == 'r' and len(parts) == 3:
            # game mode: relative deltas, straight into SendInput(MOUSEEVENTF_MOVE)
            dx, dy = int(parts[1]), int(parts[2])
            dx = MAX_DELTA if dx > MAX_DELTA else (-MAX_DELTA if dx < -MAX_DELTA else dx)
            dy = MAX_DELTA if dy > MAX_DELTA else (-MAX_DELTA if dy < -MAX_DELTA else dy)
            n = mouse_move(dx, dy)
            stats['rel'] += 1
            if n != 1:      # blocked (UIPI / secure desktop): say so, never pretend it worked
                stats['bad'] += 1
                print('r %d %d: SendInput returned %d err=%d' % (dx, dy, n, ctypes.get_last_error()),
                      flush=True)
            elif DEBUG_REL:
                pt = ctypes.wintypes.POINT()
                user32.GetCursorPos(ctypes.byref(pt))
                print('r %d %d sent at %.3f cursor=%d,%d' % (dx, dy, time.perf_counter(), pt.x, pt.y),
                      flush=True)
        elif c == 'g' and len(parts) == 2:
            if parts[1] == '1':
                if '_target' not in stats:
                    release_buttons(stats)
                    stats['_target'] = pick_game_window()
                if game_on():
                    stats['game'] = 1
            elif parts[1] == '0':
                if '_target' in stats:
                    release_buttons(stats)
                    stats.pop('_target')
                game_off('client g 0')
                stats['game'] = 0
        elif c == 'b' and len(parts) == 3:
            btn = int(parts[1])
            down, up = BUTTONS[btn]
            held = stats.setdefault('_held', set())
            drop_up = stats.setdefault('_drop_up', set())
            if parts[2] == 'd':
                if btn in held:
                    return
                if '_target' in stats and not game_point_allowed(stats['_target']):
                    drop_up.add(btn)
                    stats['blocked_pointer'] = stats.get('blocked_pointer', 0) + 1
                    return
                if not mouse(down):
                    drop_up.add(btn)
                    return
                drop_up.discard(btn)
                held.add(btn)
            elif parts[2] == 'u':
                if btn in drop_up:
                    drop_up.discard(btn)
                    return
                if '_target' in stats and btn not in held:
                    return
                if mouse(up):
                    held.discard(btn)
            else:
                return
            if parts[2] == 'd':
                pt = ctypes.wintypes.POINT()
                user32.GetCursorPos(ctypes.byref(pt))
                print('btn %s norm=%s cursor=%d,%d' % (parts[1], (LAST['nx'], LAST['ny']), pt.x, pt.y),
                      flush=True)
            stats['btn'] += 1
        elif c == 'w' and len(parts) == 2:
            if '_target' in stats and not game_point_allowed(stats['_target']):
                stats['blocked_pointer'] = stats.get('blocked_pointer', 0) + 1
                return
            mouse(MOUSEEVENTF_WHEEL, ctypes.c_ulong(int(parts[1]) * 120 & 0xFFFFFFFF).value)
            stats['wheel'] += 1
        elif c == 'k' and len(parts) == 3:
            vk = int(parts[1])
            up = parts[2] == 'u'
            key(vk, up)
            if '_keys' in stats:
                (stats['_keys'].discard if up else stats['_keys'].add)(vk)
            stats['key'] += 1
        elif c == 't' and len(parts) == 2:
            import binascii
            text = binascii.unhexlify(parts[1]).decode('utf-8', 'replace')
            unicode_text(text)
            stats['key'] = stats.get('key', 0) + len(text)
    except (ValueError, KeyError):
        stats['bad'] += 1


def make_screen_handler(path):
    from warm_input import InputOwner, InputRoute

    path = Path(path)

    cache = {'at': -1.0, 'index': None}

    def selected():
        # Same reasoning as output_rect: this runs for every move, and a file read
        # per move is pure overhead compared with how rarely the tab changes.
        now = time.monotonic()
        if now - cache['at'] < 0.08:
            return cache['index']
        try:
            index = int(path.read_text(encoding='ascii'))
        except (OSError, ValueError):
            index = None
        cache['at'] = now
        cache['index'] = index
        return index

    def release(state):
        release_buttons(state)
        for vk in state.get('_keys', ()):
            key(vk, True)
        state.get('_keys', set()).clear()
        if state.get('game') or '_target' in state:
            handle('g 0', state)

    return InputOwner(InputRoute(selected, output_rect, handle, release_buttons), release)


def _nudge():
    """Move the cursor by one pixel: DXGI duplication only delivers frames when the
    desktop changes, so a brand-new client would otherwise stare at a frozen image."""
    pt = ctypes.wintypes.POINT()
    user32.GetCursorPos(ctypes.byref(pt))
    user32.SetCursorPos(pt.x + 1, pt.y)
    time.sleep(0.05)
    user32.SetCursorPos(pt.x, pt.y)


def serve(conn, addr, stats, handler=handle, cleanup=release_buttons, stop=None):
    conn.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
    conn.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)
    conn.settimeout(0.2 if stop else 30)
    buf = b''
    try:
        while stop is None or not stop():
            try:
                chunk = conn.recv(4096)
            except socket.timeout:
                # 30 s without a single input event is normal (the user is just watching the
                # screen).  Treating it as a disconnect silently killed all input for the rest
                # of the session: the client never reconnects, so the host pointer froze and
                # the content-driven encoder went down to ~1 fps.  Keep waiting instead.
                continue
            if not chunk:
                break
            if DEBUG_REL:
                print('recv %d bytes at %.3f' % (len(chunk), time.perf_counter()), flush=True)
            buf += chunk
            if b'\n' in buf:
                raw_lines = buf.split(b'\n')
                buf = raw_lines.pop()
                texts = [raw.decode('ascii', 'ignore') for raw in raw_lines]
                # Absolute pointer moves are positions, not deltas: if send-side and
                # receive-side drift (e.g. while SendInput is briefly slow after a
                # display change), only the newest p in a burst matters.  Never merge
                # r (relative) or button/key lines.
                if len(texts) > 16:
                    merged = []
                    for text in texts:
                        if text.startswith('p ') and merged and merged[-1].startswith('p '):
                            merged[-1] = text
                        else:
                            merged.append(text)
                else:
                    merged = texts
                for text in merged:
                    if text.startswith('y '):
                        # Round-trip probe for the client's stats panel: the client sends its own
                        # clock, we answer with our receive and send times so it can compute both
                        # the RTT and the offset between the two machines' clocks.
                        parts = text.split()
                        if len(parts) == 3:
                            t1 = time.time_ns() // 1000          # when the probe arrived
                            t2 = time.time_ns() // 1000          # when the answer leaves
                            reply = '%s %s %s %d %d\n' % (parts[0], parts[1], parts[2], t1, t2)
                            try:
                                conn.sendall(reply.encode('ascii'))
                            except OSError:
                                pass
                        continue
                    started = time.perf_counter()
                    handler(text, stats)
                    spent = time.perf_counter() - started
                    stats['_h_sum'] = stats.get('_h_sum', 0.0) + spent
                    stats['_h_n'] = stats.get('_h_n', 0) + 1
                    if spent > stats.get('_h_max', 0.0):
                        stats['_h_max'] = spent
            if len(buf) > 4096:
                break
    except (ConnectionResetError, OSError):
        pass
    finally:
        conn.close()
        cleanup(stats)
        close_gamepad(stats)
        # the client holds game mode only while it is connected: never leave acceleration off
        if stats.get('game'):
            game_off('client %s:%d disconnected' % addr[:2])
        print('client gone', addr, stats, flush=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--port', type=int, default=8850)
    ap.add_argument('--host', default='0.0.0.0')
    ap.add_argument('--output', type=int, default=-1,
                    help='DXGI output index the client displays; input is mapped into its rect')
    ap.add_argument('--rect', default='', help='x,y,w,h of the captured area; default = whole virtual desktop')
    ap.add_argument('--output-file', default='',
                    help='file holding the captured output index; the mapping rect follows it')
    ap.add_argument('--trial-stop-file', default='', help=argparse.SUPPRESS)
    ap.add_argument('--trial-ready-file', default='', help=argparse.SUPPRESS)
    a = ap.parse_args()
    if a.trial_stop_file and a.host != '127.0.0.1':
        ap.error('trial input requires loopback')
    stop = (lambda: os.path.exists(a.trial_stop_file)) if a.trial_stop_file else None
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except Exception:
        pass
    accel_recover()                       # repair a previous run that died mid game-mode
    atexit.register(lambda: game_off('process exit'))
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            signal.signal(sig, lambda *_: sys.exit(0))
        except (ValueError, OSError):
            pass
    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    # Windows SO_REUSEADDR permits competing listeners on this input port.
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
    srv.bind((a.host, a.port))
    global RECT_ARG
    if a.rect:
        RECT_ARG = tuple(int(v) for v in a.rect.split(','))
        print('mapping into rect', RECT_ARG, flush=True)
    elif a.output >= 0:
        r = output_rect(a.output)
        if r:
            RECT_ARG = r
            print('mapping into output %d rect %s (virtual desktop %dx%d)' %
                  (a.output, (r,), user32.GetSystemMetrics(SM_CXVIRTUALSCREEN),
                   user32.GetSystemMetrics(SM_CYVIRTUALSCREEN)), flush=True)
        else:
            print('output %d not found -- mapping over the whole virtual desktop' % a.output,
                  flush=True)
    handler = make_screen_handler(a.output_file) if a.output_file else handle

    srv.listen(4)
    if a.trial_ready_file and stop and a.port == 0:
        with open(a.trial_ready_file + '.tmp', 'w', encoding='ascii') as ready:
            ready.write(str(srv.getsockname()[1]))
        os.replace(a.trial_ready_file + '.tmp', a.trial_ready_file)
    if stop:
        srv.settimeout(0.2)
    print('input sink on %s:%d' % (a.host, a.port), flush=True)
    print('mouse acceleration at start: %s' % _get_accel(), flush=True)
    workers = []
    try:
        while stop is None or not stop():
            try:
                conn, addr = srv.accept()
            except socket.timeout:
                continue
            stats = {'move': 0, 'rel': 0, 'btn': 0, 'wheel': 0, 'key': 0, 'bad': 0, 'game': 0, 'ping': 0}
            print('client', addr, flush=True)
            if a.output_file:
                stats['_keys'] = set()
                cleanup = handler.disconnect
            else:
                _nudge()
                cleanup = release_buttons
            if stop:
                workers = [thread for thread in workers if thread.is_alive()]
                if len(workers) >= 8:
                    conn.close()
                    continue
                thread = threading.Thread(target=serve, args=(conn, addr, stats, handler, cleanup, stop))
                thread.start()
                workers.append(thread)
            else:
                threading.Thread(target=serve, args=(conn, addr, stats, handler, cleanup), daemon=True).start()
    finally:
        srv.close()
        for thread in workers:
            thread.join(.3)
        game_off('server shutdown')


if __name__ == '__main__':
    main()
