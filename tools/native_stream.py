import hmac
"""S4.2 local streamer: run vplenc as a live source and serve its 12-byte framed AUs over HTTP.

Why: the browser harness needs SSH + Edge on the peer. A native client only needs the AU stream.
Wire format is vplenc's s32:pipe output (threaded.hpp:98): u32 len | u64 pts(90 kHz) | AU payload,
all of it written to vplenc's stderr, stdout carries the encoder log.

Usage:
  python tools/native_stream.py --output 0 --fps 60 --kbps 12000 --seconds 120 [--port 8777]
Then: vpldec.exe --url http://127.0.0.1:8777/live --seconds 60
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
import argparse, atexit, base64, collections, hashlib, http.server, os, socket, struct, subprocess as sp, sys, threading, time, pathlib
import queue as _queue
import ctypes
from ctypes import wintypes
import urllib.parse
import json
import ipaddress
from warm_route import WarmRoute
from warm_cursor import listener as cursor_listener

ROOT = pathlib.Path(__file__).resolve().parents[1]

# ---- Parsec VDD keeper: the driver unplugs virtual displays unless UPDATE is sent ~1/s --------
_vdd_keeper = None
_vdd_lock = threading.Lock()


class _VddKeeper:
    def __init__(self, ctl):
        self.proc = sp.Popen([sys.executable, '-u', str(ctl), 'keep'], stdin=sp.PIPE, stdout=sp.PIPE,
                             stderr=sp.STDOUT, text=True, bufsize=1,
                             creationflags=getattr(sp, 'CREATE_NO_WINDOW', 0))
        self.q = _queue.Queue()
        threading.Thread(target=self._read, daemon=True).start()

    def _read(self):
        try:
            for line in self.proc.stdout:
                self.q.put(line.rstrip('\r\n'))
        finally:
            self.q.put(None)

    def wait_for(self, pred, timeout):
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            try:
                line = self.q.get(timeout=max(0.02, end - time.monotonic()))
            except _queue.Empty:
                return None
            if line is None:
                return None
            if pred(line):
                return line
        return None

    def send(self, text):
        self.proc.stdin.write(text + '\n')
        self.proc.stdin.flush()

    def close(self):
        try:
            self.send('quit')
        except Exception:
            pass
        try:
            self.proc.wait(timeout=1.5)
        except Exception:
            try:
                self.proc.terminate()
            except Exception:
                pass


def vdd_keeper_stop():
    global _vdd_keeper
    keeper = _vdd_keeper
    _vdd_keeper = None
    if keeper is not None:
        try:
            keeper.close()
        except Exception:
            pass


atexit.register(vdd_keeper_stop)
try:
    import display_topology as _display_topology
    atexit.register(_display_topology.restore)
except Exception:
    _display_topology = None


def vdd_command(action, index=0):
    """add/remove through one long-lived vdd_ctl keep process so the heartbeat stays alive."""
    global _vdd_keeper
    with _vdd_lock:
        ctl = pathlib.Path(__file__).with_name('vdd_ctl.py')
        if not ctl.exists():
            return False, 'vdd_ctl.py missing'
        try:
            if _vdd_keeper is None or _vdd_keeper.proc.poll() is not None:
                if _vdd_keeper is not None:
                    try:
                        _vdd_keeper.close()
                    except Exception:
                        pass
                _vdd_keeper = _VddKeeper(ctl)
                if _vdd_keeper.wait_for(lambda line: line == 'READY', 6.0) is None:
                    _vdd_keeper.close()
                    _vdd_keeper = None
                    return False, 'vdd keeper did not start'
            keeper = _vdd_keeper
            if action == 'add':
                keeper.send('add')
                line = keeper.wait_for(lambda text: text.startswith('RESULT add'), 12.0)
                if not line:
                    return False, 'vdd add timeout'
                parts = line.split()
                ok = len(parts) >= 3 and parts[2] == '1'
                detail = 'add ok index=' + (parts[3] if len(parts) > 3 else '?') if ok else line
                return ok, detail
            keeper.send('remove %d' % index)
            line = keeper.wait_for(lambda text: text.startswith('RESULT remove'), 8.0)
            if not line:
                return False, 'vdd remove timeout'
            parts = line.split()
            ok = len(parts) >= 3 and parts[2] == '1'
            return ok, ('remove ok index=%d' % index) if ok else line
        except Exception as exc:
            return False, str(exc)

VPL = ROOT / 'spikes/005-video/cpp/vplenc'

ap = argparse.ArgumentParser()
ap.add_argument('--encoder', type=pathlib.Path, default=VPL / 'bin/vplenc.exe',
                help='encoder binary, for isolated A/B tests')
ap.add_argument('--capture-mode', default='',
                help='capture backend override: dxgi, wgc, gdi, auto')
ap.add_argument('--output', type=int, default=0, help='DXGI output index to capture')
ap.add_argument('--fps', type=int, default=144)
ap.add_argument('--kbps', type=int, default=12000)
ap.add_argument('--seconds', type=float, default=120)
ap.add_argument('--port', type=int, default=8777)
ap.add_argument('--host', default='127.0.0.1', help='bind address; 0.0.0.0 exposes the stream on the LAN')
ap.add_argument('--idr-file', default='', help='control file: bumping it makes the encoder emit an IDR')
ap.add_argument('--pointer-file', default='',
                help='control file for pointer compositing: "1" draws the host pointer into the video, "0" does not')
ap.add_argument('--cursor-default', type=int, default=1,
                help='1 = send DEFAULT for the plain scheme arrow (client keeps its own arrow), '
                     '0 = always send the arrow bitmap, so a custom arrow scheme reaches the client')
ap.add_argument('--cursor-port', type=int, default=8851,
                help='TCP port of the CURS cursor channel (shape+position, independent of the video); 0 = off')
ap.add_argument('--log', default='')
ap.add_argument('--tee', default='', help='also write the forwarded byte stream to this file')
ap.add_argument('--file', default='', help='replay this Annex B file at --fps instead of running the encoder')
ap.add_argument('--file-fps', type=float, default=60.0)
ap.add_argument('--udp-port', type=int, default=0, help='also serve the AUs over UDP on this port')
ap.add_argument('--udp-token', default='', help='if set, UDP clients must AUTH with this token before HELLO')
ap.add_argument('--output-file', default='',
                help='file holding the DXGI output index shared with the input service')
ap.add_argument('--warm-displays', action='store_true', help='experimental loopback UDP multi-display')
ap.add_argument('--trial-warm-http', action='store_true', help='lease-owned loopback HTTP multi-display, optionally with UDP')
ap.add_argument('--warm-daily', action='store_true', help='enable warm displays on the existing daily service ports')
ap.add_argument('--warm-peer', type=ipaddress.IPv4Address, help='one allowed IPv4 peer for a bounded warm test')
a = ap.parse_args()
if a.warm_daily:
    a.warm_displays = True
if a.warm_displays and ((not a.warm_daily and a.host != '127.0.0.1' and (not a.warm_peer or a.host == '0.0.0.0')) or a.file or not a.udp_port or not a.output_file):
    ap.error('warm displays require an allowed bind, UDP, and --output-file')
if a.trial_warm_http and (a.host != '127.0.0.1' or a.file or a.warm_displays or a.warm_peer or not a.output_file):
    ap.error('trial warm HTTP requires loopback and an output file, without extra warm peers')


def warm_peer_allowed(ip):
    return a.warm_daily or ip == '127.0.0.1' or (a.warm_peer is not None and ip == str(a.warm_peer)) or bool(a.trial_warm_http and a.udp_port and a.udp_token)
if a.output_file and os.path.exists(a.output_file):
    try:
        a.output = int(open(a.output_file).read().strip() or a.output)
    except (OSError, ValueError):
        pass

# Runtime controls shared by every warm worker: the encoder polls this file (--kbps-file).
KBPS_FILE = None
if a.output_file and not a.file:
    KBPS_FILE = pathlib.Path(a.output_file).with_suffix('.kbps')
    try:
        KBPS_FILE.write_text(str(a.kbps), encoding='ascii')
    except OSError:
        KBPS_FILE = None

def output_count():
    """How many monitors the desktop has, in the same left-to-right order input_server uses."""
    import ctypes
    from ctypes import wintypes
    n = [0]
    proto = ctypes.WINFUNCTYPE(ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p,
                               ctypes.POINTER(wintypes.RECT), ctypes.c_void_p)

    def cb(hmon, hdc, lprc, lp):
        n[0] += 1
        return 1
    ctypes.windll.user32.EnumDisplayMonitors(None, None, proto(cb), 0)
    return max(1, n[0])


# A virtual display (Parsec/ToDesk/GameViewer/WinDisc/...) is a real monitor to Windows but not
# a real screen to the person sitting there, so it gets its own label instead of a number.
VIRTUAL_DISPLAY_HINTS = ('parsec', 'virtual', 'todesk', 'gameviewer', 'zako', 'windisc',
                         'spacedesk', 'mtt', 'idd')
DIGITS_CN = '零一二三四五六七八九'


def chinese_number(n):
    if n >= 100:
        return '一百'
    head = '' if n < 20 else DIGITS_CN[n // 10]
    out = head + ('十' if n >= 10 else '')
    if n < 10 or n % 10:
        out += DIGITS_CN[n % 10]
    return out


def active_monitors():
    """(RECT, adapter name) for every active monitor, in the same left-to-right order Windows uses."""
    import ctypes
    from ctypes import wintypes

    class MONITORINFOEXW(ctypes.Structure):
        _fields_ = [('cbSize', wintypes.DWORD), ('rcMonitor', wintypes.RECT), ('rcWork', wintypes.RECT),
                    ('dwFlags', wintypes.DWORD), ('szDevice', wintypes.WCHAR * 32)]

    class DISPLAY_DEVICEW(ctypes.Structure):
        _fields_ = [('cb', wintypes.DWORD), ('DeviceName', wintypes.WCHAR * 32),
                    ('DeviceString', wintypes.WCHAR * 128), ('StateFlags', wintypes.DWORD),
                    ('DeviceID', wintypes.WCHAR * 128), ('DeviceKey', wintypes.WCHAR * 128)]

    user32 = ctypes.windll.user32
    user32.GetMonitorInfoW.argtypes = [wintypes.HMONITOR, ctypes.POINTER(MONITORINFOEXW)]
    user32.GetMonitorInfoW.restype = wintypes.BOOL
    user32.EnumDisplayDevicesW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD,
                                           ctypes.POINTER(DISPLAY_DEVICEW), wintypes.DWORD]
    user32.EnumDisplayDevicesW.restype = wintypes.BOOL
    proto = ctypes.WINFUNCTYPE(ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p,
                               ctypes.POINTER(wintypes.RECT), ctypes.c_void_p)
    adapters = {}
    index = 0
    while True:
        adapter = DISPLAY_DEVICEW()
        adapter.cb = ctypes.sizeof(adapter)
        if not user32.EnumDisplayDevicesW(None, index, ctypes.byref(adapter), 0):
            break
        adapters[adapter.DeviceName] = adapter.DeviceString or ''
        index += 1
    found = []

    def cb(hmon, hdc, lprc, lp):
        info = MONITORINFOEXW()
        info.cbSize = ctypes.sizeof(info)
        if user32.GetMonitorInfoW(hmon, ctypes.byref(info)):
            found.append((info.rcMonitor, adapters.get(info.szDevice, ''),
                          bool(info.dwFlags & 1)))   # MONITORINFOF_PRIMARY
        return 1
    user32.EnumDisplayMonitors(None, None, proto(cb), 0)
    return found


def active_outputs(outputs):
    """Keep only the outputs that own an active monitor: a TV that is switched off is not a screen."""
    from input_server import output_rect
    rects = {(m.left, m.top, m.right - m.left, m.bottom - m.top) for m, _, _ in active_monitors()}
    kept = [i for i in outputs if rects and tuple(output_rect(i) or ()) in rects]
    return kept or list(outputs)[:1]


def primary_output(outputs):
    """The output that owns the primary monitor: a remote session should open on that screen."""
    from input_server import output_rect
    for mon, _, primary in active_monitors():
        if not primary:
            continue
        for index in outputs:
            rect = output_rect(index)
            if rect and (mon.left, mon.top) == (rect[0], rect[1]) and                     (mon.right - mon.left, mon.bottom - mon.top) == (rect[2], rect[3]):
                return index
    return outputs[0] if outputs else 0


def display_adapter_for_output(index):
    """Adapter DeviceString behind a DXGI output index, matched by the active monitor rectangle."""
    from input_server import output_rect
    try:
        rect = output_rect(index)
    except Exception:
        rect = None
    if rect is None:
        return ''
    for mon, name, primary in active_monitors():
        if (mon.left, mon.top) == (rect[0], rect[1]) and (mon.right - mon.left, mon.bottom - mon.top) == (rect[2], rect[3]):
            return name or ''
    return ''


def display_labels(outputs):
    """Label for each DXGI output index, matched by rectangle: numbered real screens, '虚拟屏' otherwise."""
    kinds = {}
    for index in outputs:
        adapter = display_adapter_for_output(index)
        kinds[index] = any(hint in adapter.lower() for hint in VIRTUAL_DISPLAY_HINTS)
    virtual_total = sum(1 for flag in kinds.values() if flag)
    labels = {}
    real = virtual = 0
    for index in outputs:
        if kinds[index]:
            virtual += 1
            labels[index] = '虚拟屏' if virtual_total == 1 else '虚拟屏' + chinese_number(virtual)
        else:
            real += 1
            labels[index] = '显示屏' + chinese_number(real)
    return labels

CRLF = bytes([13, 10])
logpath = a.log or str(VPL / 'out/s42-encoder.log')
enc = None
pump_thread = None
capture_lock = threading.Lock()
state = {'done': False, 'bytes': 0, 'first': None, 'last': None}


def av1_is_keyframe(au):
    """Parse OBU headers and check an OBU_FRAME/OBU_FRAME_HEADER key frame_type."""
    i = 0
    n = len(au)
    while i < n:
        b = au[i]
        if b & 0x80:
            return False
        typ = (b >> 3) & 0x0F
        j = i + 1
        if b & 0x04:
            j += 1
        size = None
        if b & 0x02:
            val = 0
            shift = 0
            while j < n and shift < 56:
                x = au[j]
                j += 1
                val |= (x & 0x7F) << shift
                if not (x & 0x80):
                    break
                shift += 7
            else:
                break
            size = val
        else:
            size = n - j
        if typ in (3, 6) and j < n:
            p0 = au[j]
            if not (p0 & 0x80) and ((p0 >> 5) & 3) == 0:
                return True
        if size is None or size < 0 or j + size > n:
            break
        i = j + size
    return False


def au_is_idr(au, hevc=None):
    """True when the AU carries an IDR (or HEVC CRA) slice."""
    if hevc is None:
        hevc = bool(feed.hevc)
    if getattr(feed, 'av1', False):
        return av1_is_keyframe(au)
    i = au.find(b'\x00\x00\x01')
    while i >= 0 and i + 4 < len(au):
        if hevc:
            if ((au[i + 3] >> 1) & 0x3F) in (19, 20, 21):
                return True
        elif (au[i + 3] & 0x1F) == 5:
            return True
        i = au.find(b'\x00\x00\x01', i + 4)
    return False


def split_nals(au):
    """(start-code offset, NAL header offset) for every NAL in the AU."""
    out = []
    i = au.find(b'\x00\x00\x01')
    while i >= 0 and i + 3 < len(au):
        out.append((i, i + 3))
        i = au.find(b'\x00\x00\x01', i + 4)
    return out


def _paint_pattern(seconds, out):
    """Paint the numbered test block from the streamer process itself.

    The engine runs in the interactive session, so this is the only way to put
    known moving content on the captured desktop without a second login.
    """
    import ctypes as c, ctypes.wintypes as w
    from input_server import output_rect
    U = c.windll.user32
    G = c.windll.gdi32
    U.SetProcessDpiAwarenessContext(c.c_void_p(-4))
    rect = output_rect(out)
    if not rect:
        return
    x, y, _, _ = rect
    hw = U.CreateWindowExW(0x08000088, 'STATIC', '120 Hz numbered frames', 0x80000000,
                           x + 96, y + 96, 256, 96, None, None, None, None)
    if not hw:
        return
    U.ShowWindow(hw, 8)
    U.UpdateWindow(hw)
    dc = U.GetDC(hw)
    hdr = struct.pack('<IiiHHIIiiII', 40, 16, -2, 1, 32, 0, 128, 0, 0, 0, 0)
    G.StretchDIBits.argtypes = [w.HDC] + [c.c_int] * 8 + [c.c_void_p, c.c_void_p, w.UINT, w.DWORD]
    start = time.perf_counter()
    last = -1
    painted = 0
    try:
        while time.perf_counter() - start < seconds:
            n = int((time.perf_counter() - start) * 120)
            if n != last:
                bits = [1, 0] + [(n >> i) & 1 for i in range(12)] + [0, 1]
                block = b''.join(bytes([95 + 65 * v]) * 3 + bytes([0]) for v in bits + [1 - i for i in bits])
                G.StretchDIBits(dc, 0, 0, 256, 96, 0, 0, 16, 2, block, hdr, 0, 0xCC0020)
                last = n
                painted += 1
            time.sleep(.0005)
    finally:
        print('PAINT_DONE', json.dumps({'painted': painted, 'seconds': round(time.perf_counter() - start, 2)}), flush=True)
        U.ReleaseDC(hw, dc)
        U.DestroyWindow(hw)


class PushGap:
    """Report gaps between complete AUs entering the feed, in the reader's clock."""
    def __init__(self):
        self.prev = None

    def record(self, now, pts, feed):
        prev = self.prev
        self.prev = now
        if prev is None or now - prev < .075:
            return None
        return dict(pts=pts, mono=round(now, 6), gap_ms=round(1000*(now-prev), 2), feed=feed)


class HttpSendGap:
    """Report long gaps with no frame data. Times use the sender's monotonic clock."""
    def __init__(self):
        self.prev = self.pts = self.reported = None

    def record(self, fetched, begin, end, idx, pts, batch, queued_after):
        prev, oldpts = self.prev, self.pts
        self.prev, self.pts = end, pts
        if prev is None or end - prev < .075 or (self.reported is not None and end - self.reported < 2):
            return None
        self.reported = end
        return dict(frame=idx, pts=pts, pts_delta=pts-oldpts, batch=batch, queued_after=queued_after,
                    before_write_ms=round(1000*(begin-prev), 2),
                    fetch_ms=round(1000*max(0, fetched-prev), 2),
                    write_ms=round(1000*(end-begin), 2), mono_end=round(end, 6))


class Feed:
    """Drains the encoder pipe unconditionally.

    vplenc writes its bitstream to stderr, so a client that stops reading fills the
    64 KB pipe and blocks the encoder mid-capture.  One background reader pushes
    every AU into a ring buffer; each /live client is then served from the buffer,
    can join at any time, and several clients can share one encoder.
    """

    def __init__(self, maxlen=400):
        self.aus = collections.deque(maxlen=maxlen)
        self.cond = threading.Condition()
        self.next_idx = 0
        self.done = False
        self.listeners = []
        self.params = b''          # cached SPS/PPS (or HEVC VPS/SPS/PPS), prepended per client
        self.hevc = False
        self.av1 = os.environ.get('HERMES_VIDEO_CODEC', '').strip() == 'av1'
        self._h264_params = False
        self._hevc_types = set()
        self.push_gap = PushGap()

    def push(self, pts, au):
        if self.av1:
            with self.cond:
                self.aus.append((self.next_idx, pts, au))
                self.next_idx += 1
                self.cond.notify_all()
            return
        pkt = split_nals(au)
        for off, hdr in pkt:
            b0 = au[hdr]
            t = b0 & 0x1F
            ht = (b0 >> 1) & 0x3F
            is_hevc_param = ht in (32, 33, 34)
            # H.264 non-IDR slices with nal_ref_idc=2 start with 0x41, which looks like
            # HEVC VPS type 32 when shifted. Only classify as HEVC when two distinct
            # HEVC parameter types are seen and no H.264 SPS/PPS was seen first.
            if t in (7, 8):
                self._h264_params = True
            elif is_hevc_param and not self._h264_params:
                self._hevc_types.add(ht)
                if 32 in self._hevc_types and 33 in self._hevc_types:
                    self.hevc = True
            if is_hevc_param or t in (7, 8):
                start = off
                nxt = next((o for o, h in pkt if o > off), len(au))
                blob = au[start:nxt]
                if blob not in self.params:
                    self.params += blob
                    if len(self.params) > 4096:
                        self.params = blob
        with self.cond:
            if os.environ.get('S32_AUDIT'):
                print('AUDIT_RECV pts=%d t=%.3f' % (int(pts), time.time()), flush=True)
            self.aus.append((self.next_idx, pts, au))
            self.next_idx += 1
            gap = self.push_gap.record(time.perf_counter(), int(pts), self.next_idx)
            print('HTTP_PUSH_GAP', json.dumps(gap), flush=True) if gap else None
            self.cond.notify_all()
            listeners = list(self.listeners)
        for fn in listeners:
            try:
                fn(pts, au)
            except Exception:
                pass

    def finish(self):
        with self.cond:
            self.done = True
            self.cond.notify_all()

    def start_index(self):
        with self.cond:
            for idx, pts, au in reversed(self.aus):
                if au_is_idr(au, self.hevc):
                    return idx
            return self.aus[0][0] if self.aus else self.next_idx

    def next_from(self, idx, timeout):
        with self.cond:
            if not self.aus or self.aus[-1][0] < idx:
                self.cond.wait(timeout)
            return [t for t in self.aus if t[0] >= idx], self.done


feed = Feed()

MAGIC = 0x4F534D32
MAGIC_HEVC = 0x4F534D33
EPOCH = struct.unpack('<I', os.urandom(4))[0]   # per-streamer identity: the client resets on change
FRAG = 1200
FEC_K = 10

# GF(256) (primitive polynomial 0x11D) tables for 2-slot Reed-Solomon-like FEC.
FEC_GF_EXP = [0] * 512
FEC_GF_LOG = [0] * 256
_x = 1
for _i in range(255):
    FEC_GF_EXP[_i] = _x
    FEC_GF_LOG[_x] = _i
    _x <<= 1
    if _x & 0x100:
        _x ^= 0x11D
for _i in range(255, 512):
    FEC_GF_EXP[_i] = FEC_GF_EXP[_i - 255]


def _fec_gf_mul(a, b):
    if a == 0 or b == 0:
        return 0
    return FEC_GF_EXP[FEC_GF_LOG[a] + FEC_GF_LOG[b]]


# Coefficients alpha^i for local fragment i in a group (i = 0..9).
FEC_COEFF_TABLES = [bytes(_fec_gf_mul(FEC_GF_EXP[i], b) for b in range(256))
                    for i in range(FEC_K)]
udp_clients = {}
udp_auth = {}
udp_need_params = set()

def udp_log(msg):
    try:
        folder = os.path.join(os.environ.get('LOCALAPPDATA') or os.path.expanduser('~'), 'HermesRemote', 'logs')
        os.makedirs(folder, exist_ok=True)
        with open(os.path.join(folder, 'udp.log'), 'a', encoding='utf-8') as f:
            f.write(time.strftime('%Y-%m-%d %H:%M:%S ') + msg + '\n')
    except OSError:
        pass
udp_params_left = {}
udp_cache = collections.OrderedDict()   # (epoch, fid) -> (pts32, au bytes) for NACK/RTX
udp_cache_bytes = 0
UDP_CACHE_MAX = 64 << 20
udp_rtx_count = 0
udp_errors = [0, 0.0]
udp_lock = threading.Lock()
udp_feedback = {}          # addr -> (time, loss_permille, jitter_deci_ms, rx_kbps)
udp_fec_until = 0.0        # boost 2-slot FEC for small groups after observed loss
_stats_log_at = 0.0


def udp_cache_put(epoch, fid, pts, au):
    global udp_cache_bytes
    key = (int(epoch) & 0xffffffff, int(fid) & 0xffffffff)
    with udp_lock:
        old = udp_cache.pop(key, None)
        if old is not None:
            udp_cache_bytes -= len(old[1])
        udp_cache[key] = (int(pts) & 0xffffffff, au)
        udp_cache_bytes += len(au)
        while len(udp_cache) > 16 and udp_cache_bytes > UDP_CACHE_MAX:
            _, (_, old_au) = udp_cache.popitem(last=False)
            udp_cache_bytes -= len(old_au)
        while len(udp_cache) > 600:
            _, (_, old_au) = udp_cache.popitem(last=False)
            udp_cache_bytes -= len(old_au)


def udp_cache_get(epoch, fid):
    key = (int(epoch) & 0xffffffff, int(fid) & 0xffffffff) if epoch is not None else None
    with udp_lock:
        if key is not None:
            return udp_cache.get(key)
        for (e, f), v in reversed(udp_cache.items()):
            if f == (int(fid) & 0xffffffff):
                return (e, v[0], v[1])
    return None


def udp_cache_clear():
    global udp_cache_bytes
    with udp_lock:
        udp_cache.clear()
        udp_cache_bytes = 0
udp_publish = None
udp_fixed = None
udp_ready = threading.Event()
_udp_frame = 0
warm = None


def udp_sender():
    """UDP video: optional ECDHE+AES-GCM secure session, NACK/RTX, FEC, pacing."""
    global udp_publish, udp_fixed
    secure_mode = bool(a.udp_token)
    video_key = os.urandom(32)
    nonce_prefix = os.urandom(4)
    secure_peers = {}
    pending_hs = {}
    aes_enc = None
    psk = b''
    if secure_mode:
        from cryptography.hazmat.primitives.asymmetric import ec
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM
        from cryptography.hazmat.primitives import serialization
        aes_enc = AESGCM(video_key)
        tok = a.udp_token.strip()
        if len(tok) % 2 == 0 and all(c in '0123456789abcdefABCDEF' for c in tok):
            psk = bytes.fromhex(tok)
        else:
            psk = tok.encode('ascii')
        def _hkdf(ikm, salt, info):
            prk = hmac.new(salt, ikm, hashlib.sha256).digest()
            return hmac.new(prk, info + b'\x01', hashlib.sha256).digest()[:32]
        def _pub_raw(k):
            n = k.public_key().public_numbers()
            return n.x.to_bytes(32, 'big') + n.y.to_bytes(32, 'big')
        def _transcript(cpub, hpub, nc, ns):
            return b'rtc-hs-v1|' + cpub + hpub + nc + ns
        def _send_raw(pkt, addr):
            try:
                sk.sendto(pkt, addr)
            except OSError:
                pass
    else:
        ec = None
        AESGCM = None
    host = a.host if a.warm_displays else '0.0.0.0'
    dual_stack = host in ('0.0.0.0', '::')
    sk = None
    if dual_stack:
        try:
            sk = socket.socket(socket.AF_INET6, socket.SOCK_DGRAM)
            sk.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 0)
            sk.settimeout(1.0)
            sk.setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, 4 << 20)
            sk.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 4 << 20)
            try:
                sk.ioctl(socket.SIO_UDP_CONNRESET, False)
            except (AttributeError, OSError):
                pass
            sk.bind(('::', a.udp_port))
            host = '::'
        except OSError as exc:
            if sk is not None:
                sk.close()
                sk = None
            udp_log('dual-stack listen failed (%r), falling back to IPv4' % (exc,))
    if sk is None:
        sk = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sk.settimeout(1.0)
        sk.setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, 4 << 20)
        sk.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 4 << 20)
        try:
            # Windows turns an ICMP port-unreachable from a departed client into an error on
            # every following recvfrom, which killed this loop and silently stopped delivery.
            sk.ioctl(socket.SIO_UDP_CONNRESET, False)
        except (AttributeError, OSError):
            pass
        sk.bind((host, a.udp_port))
    print('udp video on %s:%d' % (host, a.udp_port), flush=True)
    udp_log('listen %s:%d token=%d warm=%s' % (host, a.udp_port, 1 if a.udp_token else 0, 1 if warm is not None else 0))

    # ---- frame packet pacer: spread each frame's datagrams over <=10 ms so one
    # keyframe or 4K frame does not arrive as a single switch-buffer-filling burst.
    # 1 ms Windows timer resolution is enough: we enqueue all packets with due
    # timestamps and the pacer sends due batches; NACK retransmits stay direct.
    pace_q = collections.deque()
    pace_cv = threading.Condition()
    pace_stop = [False]
    def pacer_loop():
        try:
            import ctypes
            ctypes.windll.winmm.timeBeginPeriod(1)
        except Exception:
            pass
        while not pace_stop[0]:
            batch = []
            with pace_cv:
                while not pace_q and not pace_stop[0]:
                    pace_cv.wait()
                if pace_stop[0]:
                    break
                now = time.perf_counter()
                if pace_q[0][0] > now:
                    pace_cv.wait(min(max(pace_q[0][0] - now, 0.0001), 0.01))
                    continue
                while pace_q and pace_q[0][0] <= now + 0.0003 and len(batch) < 128:
                    _, addr, pkt = pace_q.popleft()
                    batch.append((addr, pkt))
            for addr, pkt in batch:
                try:
                    sk.sendto(pkt, addr)
                except OSError:
                    pass
    pace_thread = threading.Thread(target=pacer_loop, daemon=True)
    pace_thread.start()

    def pace_put(due, addr, pkt):
        with pace_cv:
            if len(pace_q) > 8192:
                # queue runaway: send immediately rather than pile up latency
                try:
                    sk.sendto(pkt, addr)
                except OSError:
                    pass
                return
            pace_q.append((due, addr, pkt))
            if len(pace_q) == 1:
                pace_cv.notify()

    def send(pts, au):
        global _udp_frame
        with udp_lock:
            targets = [addr for addr, t in udp_clients.items() if time.time() - t < 15.0]
            fresh = set(targets) & udp_need_params
            for addr in fresh:
                udp_need_params.discard(addr)
                udp_params_left[addr] = 8      # prepend SPS/PPS to the next 8 AUs
        if not targets:
            return
        _udp_frame = (_udp_frame + 1) & 0xFFFFFFFF
        fid = _udp_frame
        n = (len(au) + FRAG - 1) // FRAG
        if n == 0 or n > 65535:
            return
        pts32 = int(pts) & 0xFFFFFFFF
        with udp_lock:
            pfresh = [addr for addr in targets if udp_params_left.get(addr, 0) > 0]
            for addr in pfresh:
                udp_params_left[addr] -= 1
        if pfresh and feed.params:
            au = feed.params + au
        wire = send_targets(targets, EPOCH, fid, pts32, au)
        udp_cache_put(EPOCH, fid, pts32, wire)

    def send_targets(targets, epoch, fid, pts, au, fec=True, paced=True, secure=True):
        pts32 = int(pts) & 0xFFFFFFFF
        magic = MAGIC_HEVC if feed.hevc else MAGIC
        payload = au
        if secure and secure_mode and aes_enc is not None:
            nonce = nonce_prefix + struct.pack('<II', int(epoch) & 0xFFFFFFFF, int(fid) & 0xFFFFFFFF)
            aad = struct.pack('<IIII', magic, int(epoch) & 0xFFFFFFFF, int(fid) & 0xFFFFFFFF, pts32)
            payload = aes_enc.encrypt(nonce, au, aad)
        n = (len(payload) + FRAG - 1) // FRAG
        if not 0 < n <= 65535:
            return payload
        now_us = int(time.time() * 1000000) & 0xFFFFFFFF
        chunks = [payload[i * FRAG:(i + 1) * FRAG] for i in range(n)]
        fec_boost = time.time() < udp_fec_until
        def parity_slots(gs):
            return 2 if (gs >= 4 or (fec_boost and gs >= 2)) else 1
        total_pkts = n
        if fec and n >= 2:
            total_pkts += sum(parity_slots(min(n, g * FEC_K + FEC_K) - g * FEC_K)
                              for g in range((n + FEC_K - 1) // FEC_K)
                              if min(n, g * FEC_K + FEC_K) - g * FEC_K >= 2)
        do_pace = paced and total_pkts > 8
        base = time.perf_counter()
        dur = min(0.010, 0.6 / max(1, a.fps), total_pkts * 0.00002)
        spacing = (dur / total_pkts) if total_pkts > 0 else 0.0
        seq = 0
        def emit(addr_list, pkt):
            nonlocal seq
            if do_pace:
                due = base + seq * spacing
                seq += 1
                for addr in addr_list:
                    pace_put(due, addr, pkt)
            else:
                for addr in addr_list:
                    try:
                        sk.sendto(pkt, addr)
                    except OSError:
                        pass
        for i in range(n):
            head = struct.pack('<IIIHHII', magic, int(epoch) & 0xFFFFFFFF, int(fid) & 0xFFFFFFFF, i, n, pts32, now_us)
            emit(targets, head + chunks[i])
        if fec and n >= 2:
            total_groups = (n + FEC_K - 1) // FEC_K
            total_len = len(payload)
            for g in range(total_groups):
                lo = g * FEC_K
                hi = min(n, lo + FEC_K)
                gs = hi - lo
                if gs < 2:
                    continue
                par0 = 0
                par1 = 0
                for j, i in enumerate(range(lo, hi)):
                    c = chunks[i]
                    if len(c) < FRAG:
                        c = c + b'\x00' * (FRAG - len(c))
                    par0 ^= int.from_bytes(c, 'big')
                    par1 ^= int.from_bytes(c.translate(FEC_COEFF_TABLES[j]), 'big')
                slots = parity_slots(gs)
                for slot, par in ((0, par0), (1, par1))[:slots]:
                    body = struct.pack('<I', total_len) + par.to_bytes(FRAG, 'big')
                    head = struct.pack('<IIIHHII', magic, int(epoch) & 0xFFFFFFFF, int(fid) & 0xFFFFFFFF,
                                       0x8000 | ((g << 1) | slot), n, pts32, now_us)
                    emit(targets, head + body)
        return payload
    udp_publish = send
    udp_fixed = send_targets
    if warm is None:
        feed.listeners.append(send)
    def handle_stats(data, addr):
        global _stats_log_at
        toks = data.split()[1:5]
        try:
            ep, loss, jitter, kbps = (int(x) for x in toks)
        except (ValueError, TypeError):
            return
        loss = max(0, min(1000, loss))
        jitter = max(0, jitter)
        kbps = max(0, kbps)
        udp_feedback[addr] = (time.time(), loss, jitter, kbps)
        if loss >= 5:
            globals()['udp_fec_until'] = time.time() + 6.0
        with udp_lock:
            udp_clients[addr] = time.time()
        now = time.time()
        if now - _stats_log_at >= 5.0:
            _stats_log_at = now
            udp_log('stats %s loss=%d.%d%% jitter=%d.%dms kbps=%d' % (
                addr[0], loss // 10, loss % 10, jitter // 10, jitter % 10, kbps))

    def handle_nack(data, addr):
        toks = data.split()[1:9]
        fids = []
        try:
            vals = [int(x) for x in toks]
        except ValueError:
            return
        if len(vals) >= 2:
            ep, fid_req = vals[0], vals[1]
            ent = udp_cache_get(ep, fid_req)
            if ent: fids.append((ep, fid_req, ent))
        elif len(vals) == 1:
            ent = udp_cache_get(None, vals[0])
            if ent: fids.append((ent[0], vals[0], (ent[1], ent[2])))
        for ep, fid_req, (p32, au_c) in fids:
            send_targets([addr], ep, fid_req, p32, au_c, fec=False, paced=False, secure=False)
        if fids:
            globals()['udp_fec_until'] = time.time() + 6.0
            globals()['udp_rtx_count'] = globals().get('udp_rtx_count', 0) + len(fids)
            udp_log('nack %s sent=%d ep=%08x fid=%d bytes=%d' % (addr[0], len(fids), fids[0][0], fids[0][1], len(fids[0][2][1])))
            with udp_lock:
                udp_clients[addr] = time.time()

    udp_ready.set()

    while True:
        try:
            data, addr = sk.recvfrom(2048)
        except socket.timeout:
            continue
        except OSError as e:
            # A local client that closes its socket makes Windows raise WSAECONNRESET on every
            # recvfrom (ICMP port unreachable); SIO_UDP_CONNRESET is supposed to stop that but
            # does not always stick. Log it once per second instead of thousands of lines.
            udp_errors[0] += 1
            now = time.time()
            if now - udp_errors[1] > 1.0:
                udp_errors[1] = now
                print('udp recv error x%d (continuing): %s' % (udp_errors[0], e), flush=True)
                udp_errors[0] = 0
            continue
        if secure_mode:
            if data.startswith(b'HSA '):
                try:
                    blob = base64.b64decode(data[4:].strip())
                    if len(blob) < 80:
                        continue
                    cpub, nc = blob[:64], blob[64:80]
                    ckey = ec.EllipticCurvePublicNumbers(
                        int.from_bytes(cpub[:32], 'big'), int.from_bytes(cpub[32:], 'big'),
                        ec.SECP256R1()).public_key()
                    priv = ec.generate_private_key(ec.SECP256R1())
                    hpub = _pub_raw(priv)
                    ns = os.urandom(16)
                    z = priv.exchange(ec.ECDH(), ckey)
                    wrap_key = _hkdf(z, nc + ns, b'rtc-video-wrap-v1')
                    tr = _transcript(cpub, hpub, nc, ns)
                    mac = hmac.new(psk, tr, hashlib.sha256).digest()
                    wn = nc[:4] + ns[:8]
                    wct = AESGCM(wrap_key).encrypt(wn, video_key, tr)
                    pending_hs[addr] = (tr, mac)
                    reply = b'HSB ' + base64.b64encode(hpub + ns + mac + wct + nonce_prefix)
                    _send_raw(reply, addr)
                except Exception as exc:
                    udp_log('hsa failed %r' % (exc,))
                continue
            if data.startswith(b'HSC '):
                try:
                    got = base64.b64decode(data[4:].strip())
                    pend = pending_hs.pop(addr, None)
                    if pend is not None:
                        tr, mac = pend
                        expect = hmac.new(psk, b'rtc-hs-confirm-v1|' + tr + mac, hashlib.sha256).digest()
                        if hmac.compare_digest(got, expect):
                            secure_peers[addr] = hmac.new(video_key, b'rtc-ctrl-v1', hashlib.sha256).digest()
                            udp_log('secure client %s:%d' % (addr[0], addr[1]))
                        else:
                            udp_log('hsc rejected %s:%d' % (addr[0], addr[1]))
                except Exception as exc:
                    udp_log('hsc failed %r' % (exc,))
                continue
            if data.startswith(b'SEC '):
                parts = data.split(b' ', 2)
                if len(parts) < 3:
                    continue
                sess = secure_peers.get(addr)
                if sess is None:
                    continue
                try:
                    mac = bytes.fromhex(parts[1].decode('ascii'))
                except Exception:
                    continue
                if not hmac.compare_digest(mac, hmac.new(sess, parts[2], hashlib.sha256).digest()):
                    continue
                data = parts[2]
                if data.startswith(b'STATS'):
                    handle_stats(data, addr)
                    continue
                if data.startswith(b'NACK') or data.startswith(b'RTX'):
                    handle_nack(data, addr)
                    continue
            else:
                continue
        elif a.udp_token:
            if data.startswith(b'AUTH '):
                try:
                    token = data[5:].strip().decode('ascii')
                except UnicodeDecodeError:
                    continue
                ok = hmac.compare_digest(token, a.udp_token)
                if ok:
                    with udp_lock:
                        udp_auth[addr] = time.time()
                else:
                    udp_log('auth rejected %s:%d' % (addr[0], addr[1]))
                continue
            with udp_lock:
                fresh_auth = time.time() - udp_auth.get(addr, 0.0) < 6.0
            if not fresh_auth:
                continue
        if data.startswith(b'STATS') and not data.startswith(b'HELLO'):
            handle_stats(data, addr)
            continue
        if not secure_mode and (data.startswith(b'NACK') or data.startswith(b'RTX')):
            handle_nack(data, addr)
            continue
        if warm is not None:
            if not (a.udp_token or warm_peer_allowed(addr[0])):
                continue
            with capture_lock:
                try:
                    warm.datagram(data, addr)
                except (OSError, RuntimeError, sp.TimeoutExpired) as exc:
                    print('warm session:', exc, flush=True)
                    udp_log('warm error %r' % (exc,))
            continue
        if data.startswith(b'HELLO'):
            with udp_lock:
                if addr not in udp_clients:
                    udp_need_params.add(addr)
                udp_clients[addr] = time.time()
            request_idr()   # a joining client needs a keyframe to start from
        elif data.startswith(b'REQIDR'):
            with udp_lock:
                udp_clients[addr] = time.time()
            request_idr()
        else:
            with udp_lock:
                udp_clients[addr] = time.time()


# Per pts: how long the encoder held the frame (capture -> packet), and when it reached
# this process, so the live writer can report encode time and its own queueing separately.
cap_by_pts = collections.OrderedDict()
arrive_by_pts = collections.OrderedDict()


def pump(source, target, *, finish=True, pts_offset=0):
    acc = bytearray()
    while True:
        try:
            block = source.stderr.read1(65536)
        except (ValueError, OSError):
            break
        if not block:
            break
        if state['first'] is None:
            state['first'] = time.time()
        state['last'] = time.time()
        acc += block
        off = 0
        while len(acc) - off >= 20:
            # u32 length | u64 pts | u64 capture time (epoch microseconds, 0 = unknown)
            n, pts, cap = struct.unpack_from('<IQQ', acc, off)
            if n == 0:            # header-only AU: the encoder had nothing to emit
                off += 20
                continue
            if n > (8 << 20):     # nonsense length: resync
                off += 1
                continue
            if len(acc) - off < 20 + n:
                break
            au = bytes(acc[off + 20: off + 20 + n])
            off += 20 + n
            state['bytes'] += len(au)
            if cap:
                cap_by_pts[pts_offset + pts] = cap
                arrive_by_pts[pts_offset + pts] = time.perf_counter()
                while len(cap_by_pts) > 600:
                    cap_by_pts.popitem(last=False)
                while len(arrive_by_pts) > 600:
                    arrive_by_pts.popitem(last=False)
            target.push(pts_offset + pts, au)
        del acc[:off]
    if finish:
        target.finish()


def encoder_command(output):
    # WGC with cursor capture off: Desktop Duplication put the hardware cursor into the
    # picture on 126K's TV output, so the viewer showed a second, host-position arrow.
    # Headless SYSTEM service has no WGC/duplication on Winlogon; its GDI path captures
    # the active input desktop (Default after logon, Winlogon at the lock screen).
    mode = a.capture_mode or os.environ.get('RTC_CAPTURE_MODE') or (
        'gdi' if os.environ.get('RTC_HEADLESS_GDI') == '1' else 'dxgi')
    if mode not in ('dxgi', 'wgc', 'gdi', 'auto'):
        mode = 'dxgi'
    cmd = [str(a.encoder.resolve()), '--threaded', '--unpaced', '--capture', mode,
           '--output', str(output), '--seconds', str(a.seconds),
           '--kbps', str(a.kbps), '--fps', str(a.fps), '--async', '1',
           '--out', 's32:pipe']
    if KBPS_FILE is not None:
        cmd += ['--kbps-file', str(KBPS_FILE.resolve())]
    return cmd


def start_encoder(*, initial=False):
    global enc, pump_thread
    env = dict(os.environ)
    cmd = encoder_command(a.output)
    if a.idr_file:
        if initial:
            pathlib.Path(a.idr_file).write_text('0', encoding='utf-8')
        cmd += ['--idr-file', str(pathlib.Path(a.idr_file).resolve())]
    if a.pointer_file:
        # the encoder polls this file every 100 ms; seed it from S32_NO_POINTER so the
        # first frames behave exactly as the environment asked for
        if initial:
            nop = os.environ.get('S32_NO_POINTER')
            write_pointer(not (nop and nop[0] != '0'))
        cmd += ['--pointer-file', str(pathlib.Path(a.pointer_file).resolve())]
    if a.cursor_port:
        cmd += ['--cursor-port', str(a.cursor_port), '--cursor-default', str(a.cursor_default)]
    # The per-lease workspace is deleted when the session ends, taking the encoder log with it;
    # a session that dies in seconds (empty window) would otherwise leave no evidence at all.
    # Not %TEMP%: the engine runs with TMP/TEMP pointed at the lease workspace, so "temp" there is
    # the directory that is deleted with the session. The shared logger keeps it for 7 days.
    logpath = rtc_logs.path('encoder-%d' % a.output)
    with open(logpath, 'ab') as log:
        enc = sp.Popen(cmd, cwd=VPL, stdout=log, stderr=sp.PIPE, env=env)
    print('encoder pid', enc.pid, 'log', logpath, flush=True)
    pump_thread = threading.Thread(target=pump, args=(enc, feed), daemon=True)
    pump_thread.start()


def stop_encoder():
    global enc, pump_thread
    if enc is None:
        return
    if enc.poll() is None:
        enc.terminate()
    enc.wait(timeout=3)
    pump_thread.join(timeout=3)
    if pump_thread.is_alive():
        raise RuntimeError('encoder pipe did not drain')
    enc.stderr.close()
    enc = pump_thread = None


def switch_capture(output):
    """Caller holds capture_lock. Stop the old producer before publishing a new epoch."""
    global feed, EPOCH, _udp_frame
    previous = a.output
    path = pathlib.Path(a.output_file)
    pending = path.with_suffix(path.suffix + '.switch')
    started = time.perf_counter()
    pending.write_text(str(output), encoding='utf-8')
    try:
        stop_encoder()
        feed = Feed()
        if udp_publish is not None:
            feed.listeners.append(udp_publish)
        with udp_lock:
            EPOCH = (EPOCH + 1) & 0xFFFFFFFF
            _udp_frame = 0
            udp_need_params.update(udp_clients)
            udp_params_left.clear()
            udp_cache_clear()
        pending.replace(path)
        a.output = output
        start_encoder()
    except (OSError, RuntimeError, sp.TimeoutExpired):
        path.write_text(str(previous), encoding='utf-8')
        a.output = previous
        if enc is None:
            start_encoder()
        raise
    finally:
        pending.unlink(missing_ok=True)
    print('switch capture %d -> %d epoch 0x%08X restart_ms=%.0f' %
          (previous, output, EPOCH, (time.perf_counter() - started) * 1000), flush=True)


def write_pointer(on):
    """Write the file the encoder polls: '1' composites the host pointer into the video."""
    state['pointer'] = 1 if on else 0
    if not a.pointer_file:
        return False
    pathlib.Path(a.pointer_file).write_text('1' if on else '0', encoding='utf-8')
    print('pointer composite -> %d' % state['pointer'], flush=True)
    return True


def request_idr():
    """Bump the counter the encoder polls: it encodes the next frame as an IDR."""
    if warm is not None:
        return warm.request_idr()
    if not a.idr_file:
        return False
    p = pathlib.Path(a.idr_file)
    try:
        cur = int(p.read_text(encoding='utf-8').strip() or '0')
    except (OSError, ValueError):
        cur = 0
    p.write_text(str(cur + 1), encoding='utf-8')
    state['idr_requests'] = state.get('idr_requests', 0) + 1
    return True


def split_annexb(buf):
    """Access units split on a VCL NAL whose first_mb_in_slice == 0 (same rule as vpldec)."""
    nals = []
    i = 0
    while i + 3 < len(buf):
        if buf[i] == 0 and buf[i+1] == 0 and buf[i+2] == 1:
            nals.append((i, i+3)); i += 3
        elif buf[i] == 0 and buf[i+1] == 0 and buf[i+2] == 0 and buf[i+3] == 1:
            nals.append((i, i+4)); i += 4
        else:
            i += 1
    aus = []
    begin = 0
    for sc, hdr in nals:
        if hdr >= len(buf):
            break
        t = buf[hdr] & 0x1F
        if t in (1, 5) and hdr + 1 < len(buf) and (buf[hdr+1] & 0x80):
            if sc > begin:
                aus.append((begin, sc - begin))
            begin = sc
    if begin < len(buf):
        aus.append((begin, len(buf) - begin))
    return aus


def split_annexb_hevc(buf):
    """HEVC Annex B AUs: a VCL NAL (type < 32) with first_slice_segment_in_pic_flag = 1 starts a picture."""
    nals = []
    i = 0
    while i + 3 < len(buf):
        if buf[i] == 0 and buf[i+1] == 0 and buf[i+2] == 1:
            nals.append((i, i+3)); i += 3
        elif buf[i] == 0 and buf[i+1] == 0 and buf[i+2] == 0 and buf[i+3] == 1:
            nals.append((i, i+4)); i += 4
        else:
            i += 1
    aus = []
    begin = 0
    seen_vcl = False
    for sc, hdr in nals:
        if hdr + 2 >= len(buf):
            break
        nt = (buf[hdr] >> 1) & 0x3F
        first_slice = nt < 32 and bool(buf[hdr+2] & 0x80)
        if first_slice and seen_vcl and sc > begin:
            aus.append((begin, sc - begin))
            begin = sc
        if nt < 32:
            seen_vcl = True
    if begin < len(buf):
        aus.append((begin, len(buf) - begin))
    return aus


def serve_file(handler, path, fps):
    """Replay an Annex B file through the same 12-byte framing, paced at `fps`."""
    buf = pathlib.Path(path).read_bytes()
    hevc = False
    i = 0
    while i + 4 < len(buf) and not hevc:
        if buf[i] == 0 and buf[i+1] == 0 and buf[i+2] == 1:
            if ((buf[i+3] >> 1) & 0x3F) in (32, 33, 34):
                hevc = True; break
            i += 3
        else:
            i += 1
    aus = split_annexb_hevc(buf) if hevc else split_annexb(buf)
    period = 1.0 / fps
    handler.send_response(200)
    handler.send_header('Content-Type', 'application/octet-stream')
    if hevc:
        handler.send_header('X-Codec', 'hevc')
    handler.send_header('Transfer-Encoding', 'chunked')
    handler.end_headers()
    t0 = time.time()
    try:
        for n, (off, ln) in enumerate(aus):
            due = t0 + n * period
            while time.time() < due:
                time.sleep(0.002)
            payload = struct.pack('<IQ', ln, n * (90000 // max(1, int(fps)))) + buf[off:off+ln]
            handler.wfile.write(b'%X\r\n' % len(payload) + payload + b'\r\n')
            handler.wfile.flush()
            state['bytes'] += len(payload)
    except (BrokenPipeError, ConnectionResetError):
        pass
    finally:
        state['done'] = True
        try:
            handler.wfile.write(b'0\r\n\r\n'); handler.wfile.flush()
        except Exception:
            pass
    return len(aus)


class _DEVMODEW(ctypes.Structure):
    _fields_ = [('dmDeviceName', wintypes.WCHAR * 32), ('dmSpecVersion', wintypes.WORD),
                ('dmDriverVersion', wintypes.WORD), ('dmSize', wintypes.WORD), ('dmDriverExtra', wintypes.WORD),
                ('dmFields', wintypes.DWORD), ('dmPositionX', ctypes.c_long), ('dmPositionY', ctypes.c_long),
                ('dmDisplayOrientation', wintypes.DWORD), ('dmDisplayFixedOutput', wintypes.DWORD),
                ('dmColor', ctypes.c_short), ('dmDuplex', ctypes.c_short), ('dmYResolution', ctypes.c_short),
                ('dmTTOption', ctypes.c_short), ('dmCollate', ctypes.c_short), ('dmFormName', wintypes.WCHAR * 32),
                ('dmLogPixels', wintypes.WORD), ('dmBitsPerPel', wintypes.DWORD), ('dmPelsWidth', wintypes.DWORD),
                ('dmPelsHeight', wintypes.DWORD), ('dmDisplayFlags', wintypes.DWORD),
                ('dmDisplayFrequency', wintypes.DWORD), ('dmICMMethod', wintypes.DWORD),
                ('dmICMIntent', wintypes.DWORD), ('dmMediaType', wintypes.DWORD), ('dmDitherType', wintypes.DWORD),
                ('dmReserved1', wintypes.DWORD), ('dmReserved2', wintypes.DWORD),
                ('dmPanningWidth', wintypes.DWORD), ('dmPanningHeight', wintypes.DWORD)]


def display_device_for_output(index):
    """Windows display device name (\\\\.\\DISPLAYn) behind a DXGI output index."""
    import ctypes
    from ctypes import wintypes
    try:
        from input_server import output_rect
        rect = output_rect(index)
    except Exception:
        rect = None
    # Own WinDLL instance: other modules pin GetMonitorInfoW's argtypes to their own struct types.
    user32 = ctypes.WinDLL('user32')

    class MONITORINFOEXW(ctypes.Structure):
        _fields_ = [('cbSize', wintypes.DWORD), ('rcMonitor', wintypes.RECT), ('rcWork', wintypes.RECT),
                    ('dwFlags', wintypes.DWORD), ('szDevice', wintypes.WCHAR * 32)]

    class DISPLAY_DEVICEW(ctypes.Structure):
        _fields_ = [('cb', wintypes.DWORD), ('DeviceName', wintypes.WCHAR * 32),
                    ('DeviceString', wintypes.WCHAR * 128), ('StateFlags', wintypes.DWORD),
                    ('DeviceID', wintypes.WCHAR * 128), ('DeviceKey', wintypes.WCHAR * 128)]

    user32.GetMonitorInfoW.argtypes = [wintypes.HMONITOR, ctypes.POINTER(MONITORINFOEXW)]
    user32.GetMonitorInfoW.restype = wintypes.BOOL
    user32.EnumDisplayDevicesW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD,
                                           ctypes.POINTER(DISPLAY_DEVICEW), wintypes.DWORD]
    user32.EnumDisplayDevicesW.restype = wintypes.BOOL
    user32.EnumDisplaySettingsW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, ctypes.POINTER(_DEVMODEW)]
    user32.EnumDisplaySettingsW.restype = wintypes.BOOL

    found = []
    proto = ctypes.WINFUNCTYPE(ctypes.c_int, wintypes.HMONITOR, wintypes.HDC,
                               ctypes.POINTER(wintypes.RECT), ctypes.c_void_p)

    def visit(hmon, hdc, lprc, lp):
        mi = MONITORINFOEXW()
        mi.cbSize = ctypes.sizeof(mi)
        if user32.GetMonitorInfoW(hmon, ctypes.byref(mi)):
            r = mi.rcMonitor
            if rect and (r.left, r.top, r.right - r.left, r.bottom - r.top) == tuple(rect):
                found.append(mi.szDevice)
        return 1
    ctypes.windll.user32.EnumDisplayMonitors(None, None, ctypes.WINFUNCTYPE(
        ctypes.c_int, wintypes.HMONITOR, wintypes.HDC, ctypes.POINTER(wintypes.RECT), ctypes.c_void_p)(visit), 0)
    if found:
        return found[0]
    # DPI virtualisation / mixed-DPI desktops can make GetMonitorInfo's rectangle differ from the
    # physical DXGI rectangle. Fall back to matching active display devices by their current mode size.
    devices = []
    i = 0
    while i < 64:
        dd = DISPLAY_DEVICEW()
        dd.cb = ctypes.sizeof(dd)
        if not user32.EnumDisplayDevicesW(None, i, ctypes.byref(dd), 0):
            break
        i += 1
        if not (dd.StateFlags & 0x1) or (dd.StateFlags & 0x8):   # attached to desktop, not mirror
            continue
        devices.append(dd.DeviceName)
    if rect:
        width, height = rect[2], rect[3]
        match = []
        for name in devices:
            dm = _DEVMODEW()
            dm.dmSize = ctypes.sizeof(dm)
            if user32.EnumDisplaySettingsW(name, 0xFFFFFFFF, ctypes.byref(dm)) and \
                    int(dm.dmPelsWidth) == width and int(dm.dmPelsHeight) == height:
                match.append(name)
        if len(match) == 1:
            return match[0]
    return devices[index] if 0 <= index < len(devices) else None


def display_modes(index):
    """[(w, h, hz)] for the display behind a DXGI output index, largest first."""
    import ctypes
    dev = display_device_for_output(index)
    if not dev:
        return []
    user32 = ctypes.windll.user32
    user32.EnumDisplaySettingsW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, ctypes.c_void_p]
    modes, seen = [], set()
    position = 0
    while position < 4096:
        dm = _DEVMODEW()
        dm.dmSize = ctypes.sizeof(_DEVMODEW)
        if not user32.EnumDisplaySettingsW(dev, position, ctypes.byref(dm)):
            break
        position += 1
        key = (int(dm.dmPelsWidth), int(dm.dmPelsHeight), int(dm.dmDisplayFrequency))
        if key[0] < 640 or not key[2] or int(dm.dmBitsPerPel) != 32:
            continue
        if key not in seen:
            seen.add(key)
            modes.append(key)
    # Every resolution and every refresh rate it supports: the client splits them into
    # separate resolution / refresh-rate menus.
    return sorted(modes, key=lambda t: (-t[0] * t[1], t[2]))[:160]


def apply_display_mode(index, width, height, hz):
    import ctypes
    dev = display_device_for_output(index)
    if not dev:
        return False
    user32 = ctypes.windll.user32
    user32.ChangeDisplaySettingsExW.argtypes = [wintypes.LPCWSTR, ctypes.c_void_p, wintypes.HWND,
                                                wintypes.DWORD, ctypes.c_void_p]
    position = 0
    while position < 4096:
        dm = _DEVMODEW()
        dm.dmSize = ctypes.sizeof(_DEVMODEW)
        if not user32.EnumDisplaySettingsW(dev, position, ctypes.byref(dm)):
            break
        position += 1
        if (int(dm.dmPelsWidth) == width and int(dm.dmPelsHeight) == height
                and int(dm.dmDisplayFrequency) == hz and int(dm.dmBitsPerPel) == 32):
            return user32.ChangeDisplaySettingsExW(dev, ctypes.byref(dm), None, 0x00000001, None) == 0
    return False


def _norm_dev(name):
    return (name or '').lower().rstrip('\\')


def current_display_mode(dev):
    """Current (w, h, hz) for a Windows display device, or None."""
    import ctypes
    if not dev:
        return None
    user32 = ctypes.windll.user32
    user32.EnumDisplaySettingsW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, ctypes.c_void_p]
    dm = _DEVMODEW()
    dm.dmSize = ctypes.sizeof(_DEVMODEW)
    if not user32.EnumDisplaySettingsW(dev, 0xffffffff, ctypes.byref(dm)):
        return None
    try:
        return int(dm.dmPelsWidth), int(dm.dmPelsHeight), int(dm.dmDisplayFrequency)
    except Exception:
        return None


def _display_baseline_path():
    base = os.environ.get('LOCALAPPDATA') or os.path.expanduser('~')
    folder = os.path.join(base, 'HermesRtc')
    try:
        os.makedirs(folder, exist_ok=True)
    except OSError:
        pass
    return os.path.join(folder, 'display_baseline.json')


def _load_display_baselines():
    try:
        with open(_display_baseline_path(), 'r', encoding='utf-8') as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def record_display_baseline(dev):
    """Remember the host display's own mode the first time remote changes it."""
    if not dev:
        return
    key = _norm_dev(dev)
    data = _load_display_baselines()
    if key in data:
        return
    cur = current_display_mode(dev)
    if cur:
        data[key] = {'w': cur[0], 'h': cur[1], 'hz': cur[2]}
        try:
            tmp = _display_baseline_path() + '.tmp'
            with open(tmp, 'w', encoding='utf-8') as f:
                json.dump(data, f)
            os.replace(tmp, _display_baseline_path())
        except Exception:
            pass


def host_display_device():
    """The physical host display (not the virtual screen we created for this session)."""
    cur = ''
    try:
        cur = display_device_for_output(a.output) or ''
    except Exception:
        cur = ''
    outs = ()
    if warm is not None:
        try:
            outs = tuple(warm.ensure_outputs() or warm.outputs())
        except Exception:
            outs = tuple(warm.pool.outputs)
    else:
        try:
            outs = tuple(range(output_count()))
        except Exception:
            outs = ()
    try:
        labels = display_labels(outs) if outs else {}
    except Exception:
        labels = {}
    if cur and not str(labels.get(a.output, '')).startswith('虚拟屏'):
        return cur
    src = virtual_fit_state.get('source_dev') or ''
    if src:
        return src
    for o in outs:
        if not str(labels.get(o, '')).startswith('虚拟屏'):
            try:
                dev = display_device_for_output(o) or ''
            except Exception:
                dev = ''
            if dev:
                return dev
    return cur


def host_display_mode():
    """Baseline (original) mode of the host's physical display, falling back to current."""
    dev = host_display_device()
    cur = current_display_mode(dev) if dev else None
    base = None
    if dev:
        item = _load_display_baselines().get(_norm_dev(dev))
        if isinstance(item, dict):
            try:
                w, h, hz = int(item.get('w', 0)), int(item.get('h', 0)), int(item.get('hz', 0))
                if w > 0 and h > 0 and hz > 0:
                    base = (w, h, hz)
            except Exception:
                base = None
    return base or cur


virtual_fit_state = {'vdd': None, 'source_dev': ''}



# Parsec samples custom modes on plug. Borrow only previously unused slots;
# never edit a user's preset or reset the display adapter.
def phone_add(width, height):
    import winreg as reg
    import contextlib
    parent = r'SOFTWARE\Parsec\vdd'
    root = reg.HKEY_LOCAL_MACHINE
    owned = []
    try:
        try:
            with reg.OpenKey(root, parent): pass
            created = False
        except FileNotFoundError:
            created = True
        with reg.CreateKey(root, parent) as top:
            targets = iter((144, 60, 120))
            for idx in range(5):
                child = str(idx)
                try:
                    with reg.OpenKey(top, child): pass
                    continue
                except FileNotFoundError:
                    pass
                hz = next(targets, None)
                if not hz: break
                with reg.CreateKey(top, child) as slot:
                    owned.append(child)
                    for name, value in [('width',width), ('height',height), ('hz',hz)]:
                        reg.SetValueEx(slot, name, 0, reg.REG_DWORD, value)
        return vdd_command('add', 0)
    except OSError:
        return False, 'cannot register temporary phone mode'
    finally:
        for child in owned:
            with contextlib.suppress(OSError):
                reg.DeleteKey(root, parent + '\\' + child)
        if locals().get('created'):
            with contextlib.suppress(OSError):
                with reg.OpenKey(root, parent) as top:
                    empty = reg.QueryInfoKey(top)[:2] == (0,0)
                if empty: reg.DeleteKey(root, parent)


def virtual_display_fit(width, height, hz=60, close_source=False, phone=False):
    """Create/reuse a virtual display at controller resolution; optionally turn off source."""
    import time as _t
    if warm is None:
        return False, {'ok': False, 'error': 'warm route unavailable'}
    source_dev = ''
    if close_source:
        try:
            source_dev = display_device_for_output(a.output) or ''
        except Exception:
            source_dev = ''
    with capture_lock:
        try:
            before = list(warm.ensure_outputs())
        except Exception:
            before = list(warm.pool.outputs)
    try:
        labels = display_labels(before)
    except Exception:
        labels = {}
    # Reuse only a virtual screen backed by OUR Parsec VDD controller. Hosts may also have
    # other virtual display drivers (ToDesk/GameViewer/Zako/Virtual Display Driver) active;
    # treating one of those as ours made delete call vdd_ctl remove on the wrong device.
    existing_virtual = []
    for o in before:
        try:
            adapter = display_adapter_for_output(o).lower()
        except Exception:
            adapter = ''
        if 'parsec' in adapter:
            existing_virtual.append(o)
    created = False
    vdd_idx = None
    target = existing_virtual[-1] if existing_virtual and not phone else None
    fit_vdd_index = (existing_virtual.index(target) if target is not None else None)
    if target is None:
        ok, detail = phone_add(width, height) if phone else vdd_command('add', 0)
        if not ok:
            return False, {'ok': False, 'error': 'virtual display add failed: ' + (detail or '')}
        try:
            vdd_idx = int((detail or '').rsplit('=', 1)[-1])
        except Exception:
            vdd_idx = 0
        created = True
        fit_vdd_index = vdd_idx
        deadline = _t.monotonic() + 8.0
        while _t.monotonic() < deadline:
            _t.sleep(0.25)
            try:
                outs = list(warm.outputs())
            except Exception:
                outs = list(range(output_count()))
            fresh = [o for o in outs if o not in before]
            if phone:
                fresh = [i for i in fresh if 'parsec' in display_adapter_for_output(i).lower()]
            if fresh:
                target = fresh[-1]
                break
        if target is None:
            try:
                vdd_command('remove', vdd_idx)
            except Exception:
                pass
            return False, {'ok': False, 'error': 'virtual display did not appear'}
    def cleanup_created():
        if created and vdd_idx is not None:
            try:
                vdd_command('remove', vdd_idx)
            except Exception:
                pass
    target_dev = ''
    try:
        target_dev = display_device_for_output(target) or ''
    except Exception:
        pass
    modes = display_modes(target)
    candidates = [m for m in modes if m[0] == width and m[1] == height]
    if not candidates:
        cleanup_created()
        return False, {'ok': False, 'error': 'virtual display has no %dx%d mode' % (width, height)}
    pick = next((m[2] for m in candidates if m[2] == hz), None)
    if pick is None:
        pick = next((m[2] for m in candidates if m[2] == 60), None)
    if pick is None:
        pick = min(candidates, key=lambda m: (abs(m[2] - hz), m[2]))[2]
    if not apply_display_mode(target, width, height, pick):
        cleanup_created()
        return False, {'ok': False, 'error': 'virtual display mode switch failed'}
    _t.sleep(0.4)
    closed_source = False
    virtual_fit_state['source_dev'] = source_dev or virtual_fit_state.get('source_dev') or ''
    if close_source and source_dev and _norm_dev(source_dev) != _norm_dev(target_dev):
        if _display_topology is None:
            cleanup_created()
            return False, {'ok': False, 'error': 'display_topology unavailable'}
        if not _display_topology.show_only(target_dev):
            cleanup_created()
            return False, {'ok': False, 'error': 'show virtual display only failed: ' + target_dev}
        closed_source = True
        _t.sleep(0.7)
        # Output indices can renumber after the source display is removed; locate the
        # virtual output again by device name, then by virtual label.
        found = None
        deadline = _t.monotonic() + 4.0
        while _t.monotonic() < deadline:
            try:
                outs = list(warm.outputs())
            except Exception:
                outs = list(range(output_count()))
            for o in outs:
                try:
                    if _norm_dev(display_device_for_output(o) or '') == _norm_dev(target_dev):
                        found = o
                        break
                except Exception:
                    pass
            if found is None:
                try:
                    labs = display_labels(outs)
                    vouts = [o for o in outs if str(labs.get(o, '')).startswith('虚拟屏')]
                    if vouts:
                        found = vouts[-1]
                except Exception:
                    pass
            if found is None and len(outs) == 1:
                found = outs[0]
            if found is not None:
                break
            _t.sleep(0.25)
        if found is None:
            _display_topology.restore()
            cleanup_created()
            return False, {'ok': False, 'error': 'virtual output lost after closing source'}
        target = found
    def fail_after_close(message):
        if closed_source and _display_topology is not None:
            try:
                _display_topology.restore()
            except Exception:
                pass
        cleanup_created()
        return False, {'ok': False, 'error': message}
    _t.sleep(0.35)
    with capture_lock:
        try:
            outs = list(warm.ensure_outputs())
        except Exception:
            outs = list(warm.pool.outputs)
        if target not in outs:
            return fail_after_close('virtual output disappeared')
        try:
            warm.select(target)
        except Exception as exc:
            return fail_after_close('select virtual output failed: %s' % exc)
    virtual_fit_state['vdd'] = fit_vdd_index
    print('virtual-display fit: output=%d %dx%d@%d created=%s closed_source=%s vdd_index=%s fit_vdd=%s' % (
        target, width, height, pick, created, closed_source, vdd_idx, fit_vdd_index), flush=True)
    return True, {'ok': True, 'output': target, 'w': width, 'h': height, 'hz': pick,
                  'created': created, 'closed_source': closed_source, 'vdd_index': vdd_idx}

scale_job = {'running': False, 'pct': None, 'result': None}
scale_job_lock = threading.Lock()
scale_info_cache = None


def start_display_scale_change(dev, pct, output):
    """Apply a Windows per-monitor DPI change without stalling the live stream.

    Follows the flow UU Remote uses: pause capture encoders first (the pinned /live
    viewer stays connected with its last frame), run the DisplayConfig change off the
    HTTP thread, wait until Windows reports the requested scale with a timeout, then
    restart encoders so they attach to the rebuilt desktop. A watchdog always resumes
    the encoders even if the display API or the confirmation poll hangs.
    """
    global scale_info_cache, feed
    with scale_job_lock:
        if scale_job['running']:
            return False
        scale_job['running'] = True
        scale_job['pct'] = pct
        scale_job['result'] = None

    def run():
        global scale_info_cache, feed
        import display_scale as ds
        workers = []
        guard = None
        result = {'ok': False, 'error': 'scale change did not run'}
        legacy_paused = False
        try:
            info0 = ds.get_scale(dev)
            if int(info0.get('current', -1)) == pct:
                result = {'ok': True, 'unchanged': True, **info0}
                return
            if warm is not None:
                with capture_lock:
                    try:
                        warm.ensure_outputs()
                    except Exception as exc:
                        print('display-scale: ensure_outputs: %s' % exc, flush=True)
                    workers = warm.workers_snapshot()
                t0 = time.perf_counter()
                for w in workers:
                    try:
                        if not w.suspend(timeout=3.0):
                            print('display-scale: worker suspend timed out', flush=True)
                    except Exception as exc:
                        print('display-scale: suspend error: %s' % exc, flush=True)
                print('display-scale: paused %d workers in %.0f ms' % (
                    len(workers), (time.perf_counter() - t0) * 1000.0), flush=True)
                guard = threading.Timer(6.5, lambda: warm.resume_all(workers))
                guard.daemon = True
                guard.start()
            else:
                legacy_paused = True
                try:
                    stop_encoder()
                except Exception as exc:
                    print('display-scale: stop_encoder: %s' % exc, flush=True)
                feed.finish()
            t1 = time.perf_counter()
            res = ds.set_scale(dev, pct)
            print('display-scale: set requested=%d -> %s (%.0f ms)' % (
                pct, json.dumps(res, ensure_ascii=False), (time.perf_counter() - t1) * 1000.0), flush=True)
            ok = bool(res.get('ok'))
            final = res
            if ok:
                deadline = time.monotonic() + 4.0
                cur = info0
                while time.monotonic() < deadline:
                    time.sleep(0.08)
                    try:
                        cur = ds.get_scale(dev)
                    except Exception:
                        continue
                    if int(cur.get('current', -1)) == pct:
                        break
                if int(cur.get('current', -1)) == pct:
                    final = {'ok': True, 'applied': pct, **cur}
                else:
                    err = 'timeout waiting for Windows to apply scale %d' % pct
                    print('display-scale: ' + err + ' (reported %r)' % cur.get('current'), flush=True)
                    try:
                        ds.set_scale(dev, int(info0.get('current', 100)))
                    except Exception as exc:
                        print('display-scale: restore failed: %s' % exc, flush=True)
                    final = {'ok': False, 'error': err, 'target': pct,
                             'current': cur.get('current'), 'original': info0.get('current')}
            result = final
            if final.get('ok'):
                scale_info_cache = final
        except Exception as exc:
            print('display-scale job error:', repr(exc), flush=True)
            result = {'ok': False, 'error': repr(exc)}
        finally:
            if guard is not None:
                guard.cancel()
            if warm is not None:
                warm.resume_all(workers, with_idr=True)
            elif legacy_paused:
                try:
                    feed = Feed()
                    if udp_publish is not None:
                        feed.listeners.append(udp_publish)
                    start_encoder()
                except Exception as exc:
                    print('display-scale: legacy restart failed: %s' % exc, flush=True)
            with scale_job_lock:
                scale_job['result'] = result
                scale_job['running'] = False
            print('display-scale: done ok=%s result=%s' % (
                result.get('ok'), json.dumps(result, ensure_ascii=False)), flush=True)

    threading.Thread(target=run, daemon=True).start()
    return True




class _STARTUPINFOW(ctypes.Structure):
    _fields_ = [("cb", wintypes.DWORD), ("lpReserved", wintypes.LPWSTR), ("lpDesktop", wintypes.LPWSTR),
                ("lpTitle", wintypes.LPWSTR), ("dwX", wintypes.DWORD), ("dwY", wintypes.DWORD),
                ("dwXSize", wintypes.DWORD), ("dwYSize", wintypes.DWORD), ("dwXCountChars", wintypes.DWORD),
                ("dwYCountChars", wintypes.DWORD), ("dwFillAttribute", wintypes.DWORD), ("dwFlags", wintypes.DWORD),
                ("wShowWindow", wintypes.WORD), ("cbReserved2", wintypes.WORD), ("lpReserved2", ctypes.c_void_p),
                ("hStdInput", wintypes.HANDLE), ("hStdOutput", wintypes.HANDLE), ("hStdError", wintypes.HANDLE)]


class _PROCESS_INFORMATION(ctypes.Structure):
    _fields_ = [("hProcess", wintypes.HANDLE), ("hThread", wintypes.HANDLE),
                ("dwProcessId", wintypes.DWORD), ("dwThreadId", wintypes.DWORD)]


def _power_lock():
    if os.name != 'nt':
        return False
    try:
        k = ctypes.windll.kernel32
        sid = k.WTSGetActiveConsoleSessionId()
        if sid == 0xFFFFFFFF:
            sid = 1
        tok = wintypes.HANDLE()
        if ctypes.windll.wtsapi32.WTSQueryUserToken(sid, ctypes.byref(tok)):
            dup = wintypes.HANDLE()
            try:
                if ctypes.windll.advapi32.DuplicateTokenEx(tok, 0x02000000, None, 2, 1, ctypes.byref(dup)):
                    si = _STARTUPINFOW()
                    si.cb = ctypes.sizeof(si)
                    pi = _PROCESS_INFORMATION()
                    cmd = ctypes.create_unicode_buffer('rundll32.exe user32.dll,LockWorkStation')
                    ok = ctypes.windll.advapi32.CreateProcessAsUserW(
                        dup, None, cmd, None, None, False, 0x08000000, None, None,
                        ctypes.byref(si), ctypes.byref(pi))
                    if ok:
                        k.CloseHandle(pi.hThread)
                        k.CloseHandle(pi.hProcess)
                        return True
            finally:
                if dup.value:
                    k.CloseHandle(dup)
                k.CloseHandle(tok)
    except Exception:
        pass
    try:
        return bool(ctypes.windll.user32.LockWorkStation())
    except Exception:
        return False


def _power_action(action, delay=2):
    if action == 'lock':
        return _power_lock()
    if action == 'reboot':
        cmd = ['shutdown.exe', '/r', '/t', str(max(1, int(delay))), '/f']
    elif action == 'shutdown':
        cmd = ['shutdown.exe', '/s', '/t', str(max(1, int(delay))), '/f']
    else:
        return False
    flags = getattr(sp, 'CREATE_NO_WINDOW', 0)
    sp.Popen(cmd, stdin=sp.DEVNULL, stdout=sp.DEVNULL, stderr=sp.DEVNULL, creationflags=flags)
    return True


def _fm_norm(raw):
    path = (raw or '').strip()
    if not path:
        return ''
    if len(path) >= 2 and path[1] == ':' and path[0].isalpha() and (len(path) == 2 or path[2] in '\\/'):
        return path[0].upper() + ':\\' + path[3:].lstrip('\\/') if len(path) > 2 else path[0].upper() + ':\\'
    return os.path.abspath(path)


def _fm_drive_list():
    mask = int(ctypes.windll.kernel32.GetLogicalDrives())
    rows = []
    for i in range(26):
        if mask & (1 << i):
            rows.append('D\t%s:\\\t0\t0' % chr(65 + i))
    return rows


def _fm_list(path):
    if not path:
        return _fm_drive_list()
    if not os.path.isdir(path):
        raise FileNotFoundError(path)
    dirs, files = [], []
    with os.scandir(path) as it:
        for ent in it:
            try:
                if ent.is_dir():
                    dirs.append((ent.name, 0, 0))
                else:
                    st = ent.stat()
                    files.append((ent.name, int(st.st_size), int(st.st_mtime)))
            except OSError:
                continue
    key = lambda x: x[0].lower()
    rows = []
    for name, size, mtime in sorted(dirs, key=key):
        rows.append('D\t%s\t0\t%d' % (name, mtime))
    for name, size, mtime in sorted(files, key=key):
        rows.append('F\t%s\t%d\t%d' % (name, size, mtime))
    return rows


def _fm_json_response(handler, code, obj):
    body = json.dumps(obj, ensure_ascii=False).encode('utf-8')
    handler.send_response(code)
    handler.send_header('Content-Type', 'application/json; charset=utf-8')
    handler.send_header('Content-Length', str(len(body)))
    handler.end_headers()
    handler.wfile.write(body)


def _remote_update_helper():
    here = pathlib.Path(__file__).resolve()
    candidates = [here.parent, *here.parents[1:4],
                  pathlib.Path(os.environ.get('RTC_APP_ROOT') or r'C:\rtc-numeric\RemoteClientLanTrial')]
    for cand in candidates:
        if (cand / 'rtc_remote_update.py').is_file():
            if str(cand) not in sys.path:
                sys.path.insert(0, str(cand))
            break
    import rtc_remote_update
    return rtc_remote_update


class H(http.server.BaseHTTPRequestHandler):
    protocol_version = 'HTTP/1.1'

    def log_message(self, *x):
        pass

    def handle_one_request(self):
        # a client that disconnects mid-stream (vpldec closing the window) is normal, not an error
        try:
            super().handle_one_request()
        except (ConnectionResetError, ConnectionAbortedError, BrokenPipeError):
            self.close_connection = True

    def do_POST(self):
        if warm is not None and not warm_peer_allowed(self.client_address[0]):
            self.send_error(403)
            return
        u = urllib.parse.urlparse(self.path)
        if u.path != '/fm/upload':
            self.send_error(404)
            return
        q = urllib.parse.parse_qs(u.query)
        raw_dir = q.get('dir', [''])[0]
        name = q.get('name', [''])[0]
        overwrite = q.get('overwrite', ['0'])[0] == '1'
        try:
            directory = _fm_norm(raw_dir)
            if not directory or not os.path.isdir(directory):
                raise FileNotFoundError(directory)
            name = os.path.basename(name.replace('\\', '/'))
            if not name or name in ('.', '..') or '\x00' in name:
                raise ValueError('invalid file name')
            target = os.path.join(directory, name)
            part = os.path.join(directory, '.%s.rtcpart' % name)
            offset = int(q.get('offset', ['0'])[0])
            total = int(q.get('total', ['0'])[0])
            if offset < 0 or total < 0:
                raise ValueError('invalid offset')
            if offset == 0:
                if os.path.exists(target) and not overwrite:
                    _fm_json_response(self, 409, {'ok': False, 'error': 'exists'})
                    return
                if os.path.exists(target) and not overwrite:
                    return
            else:
                if not os.path.exists(part):
                    _fm_json_response(self, 409, {'ok': False, 'error': 'no partial'})
                    return
                if offset > os.path.getsize(part):
                    _fm_json_response(self, 409, {'ok': False, 'error': 'offset beyond partial'})
                    return
            length = int(self.headers.get('Content-Length', '-1'))
            if length < 0:
                raise ValueError('missing Content-Length')
            if offset == 0:
                f = open(part, 'wb')
            else:
                f = open(part, 'r+b')
                f.seek(offset)
                f.truncate(offset)
            left = length
            try:
                while left > 0:
                    chunk = self.rfile.read(min(262144, left))
                    if not chunk:
                        break
                    f.write(chunk)
                    left -= len(chunk)
            finally:
                f.close()
            if left != 0:
                raise ValueError('incomplete upload')
            new_size = offset + length
            complete = (total > 0 and new_size >= total) or total == 0
            if complete:
                os.replace(part, target)
            _fm_json_response(self, 200, {'ok': True, 'size': new_size, 'complete': complete})
        except FileExistsError:
            _fm_json_response(self, 409, {'ok': False, 'error': 'exists'})
        except FileNotFoundError:
            _fm_json_response(self, 404, {'ok': False, 'error': 'directory not found'})
        except (OSError, ValueError) as exc:
            _fm_json_response(self, 400, {'ok': False, 'error': str(exc)})

    def do_GET(self):
        global scale_info_cache
        if warm is not None and not warm_peer_allowed(self.client_address[0]):
            self.send_error(403)
            return
        u = urllib.parse.urlparse(self.path)
        if u.path in ('/version', '/update'):
            try:
                helper = _remote_update_helper()
                result = helper.check() if u.path == '/version' else helper.trigger_update()
                _fm_json_response(self, 200 if result.get('ok') else 500, result)
            except Exception as exc:
                try:
                    import tempfile, traceback
                    with open(os.path.join(tempfile.gettempdir(), 'rtc-update-endpoint.log'), 'a', encoding='utf-8') as lf:
                        lf.write(time.strftime('%Y-%m-%d %H:%M:%S ') + u.path + ' ' + traceback.format_exc() + '\n')
                except Exception:
                    pass
                _fm_json_response(self, 500, {'ok': False, 'error': str(exc)[:160]})
            return
        if u.path == '/power':
            q = urllib.parse.parse_qs(u.query)
            action = (q.get('action', [''])[0] or '').strip()
            if action not in ('lock', 'reboot', 'shutdown'):
                _fm_json_response(self, 400, {'ok': False, 'error': 'bad action'})
                return
            if action != 'lock':
                raw_delay = (q.get('delay', ['2'])[0] or '2').strip()
                delay = int(raw_delay) if raw_delay.isdecimal() else 2
                delay = max(1, min(300, delay))
            else:
                delay = 0
            ok = _power_action(action, delay)
            _fm_json_response(self, 200 if ok else 500, {'ok': bool(ok), 'action': action})
            return
        if u.path in ('/fm/list', '/fm/download', '/fm/mkdir'):
            q = urllib.parse.parse_qs(u.query)
            raw_path = q.get('path', [''])[0]
            try:
                path = _fm_norm(raw_path)
                if u.path == '/fm/list':
                    rows = _fm_list(path)
                    body = ('\n'.join(rows) + ('\n' if rows else '')).encode('utf-8')
                    self.send_response(200)
                    self.send_header('Content-Type', 'text/plain; charset=utf-8')
                    self.send_header('Content-Length', str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return
                if u.path == '/fm/mkdir':
                    if not path:
                        raise ValueError('missing path')
                    os.makedirs(path, exist_ok=False)
                    _fm_json_response(self, 200, {'ok': True})
                    return
                if not path or not os.path.isfile(path):
                    raise FileNotFoundError(path)
                st = os.stat(path)
                start, end = 0, st.st_size - 1
                rng = self.headers.get('Range', '')
                if rng.startswith('bytes='):
                    part = rng[6:].split(',')[0].strip()
                    start_text, _, end_text = part.partition('-')
                    if start_text.isdigit():
                        start = int(start_text)
                        if end_text.isdigit():
                            end = min(int(end_text), st.st_size - 1)
                    elif end_text.isdigit():
                        start = max(0, st.st_size - int(end_text))
                if start > end or start >= st.st_size:
                    self.send_response(416)
                    self.send_header('Content-Range', 'bytes */%d' % st.st_size)
                    self.send_header('Content-Length', '0')
                    self.end_headers()
                    return
                length = end - start + 1
                name = os.path.basename(path)
                self.send_response(200 if start == 0 and end == st.st_size - 1 else 206)
                self.send_header('Content-Type', 'application/octet-stream')
                self.send_header('Content-Length', str(length))
                if start != 0 or end != st.st_size - 1:
                    self.send_header('Content-Range', 'bytes %d-%d/%d' % (start, end, st.st_size))
                quoted = urllib.parse.quote(name)
                self.send_header('Content-Disposition', "attachment; filename*=UTF-8''" + quoted)
                self.end_headers()
                with open(path, 'rb') as f:
                    f.seek(start)
                    left = length
                    while left > 0:
                        chunk = f.read(min(262144, left))
                        if not chunk:
                            break
                        self.wfile.write(chunk)
                        left -= len(chunk)
                return
            except FileExistsError:
                _fm_json_response(self, 409, {'ok': False, 'error': 'exists'})
                return
            except FileNotFoundError:
                _fm_json_response(self, 404, {'ok': False, 'error': 'not found'})
                return
            except (OSError, ValueError) as exc:
                _fm_json_response(self, 400, {'ok': False, 'error': str(exc)})
                return
        if u.path == '/pointer':
            q = urllib.parse.parse_qs(u.query)
            want = (q.get('on', [''])[0] or '').strip()
            if want not in ('0', '1'):
                body = b'{"error":"use /pointer?on=1 or /pointer?on=0"}'
                self.send_response(400)
                self.send_header('Content-Length', str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
            raw = q.get('n', [''])[0]
            if raw and (warm is None or not raw.isascii() or not raw.isdecimal() or len(raw) > 2):
                self.send_error(400)
                return
            with capture_lock:
                ok = warm.pointer(want == '1', int(raw) if raw else None) if warm else write_pointer(want == '1')
            body = ('{"pointer":%d,"file":%s}' % (int(want), str(ok).lower())).encode()
            self.send_response(200 if ok else 409)
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        if u.path == '/display-tabs' and warm is not None:
            # List displays without spawning encoders for outputs that appeared later
            # (adding a virtual display used to start another VPL/NVENC session at once,
            # which starved the running stream on a low-power host like the N305).
            with capture_lock:
                try:
                    outputs = active_outputs(warm.outputs())
                except RuntimeError:
                    self.send_error(503)
                    return
                current = a.output if a.output in outputs else outputs[0]
                body = (' '.join(map(str, (current, *outputs)))).encode('ascii')
            self.send_response(200)
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        if u.path == '/display-removable':
            with capture_lock:
                try:
                    outputs = active_outputs(warm.outputs()) if warm is not None else active_outputs(tuple(range(output_count())))
                except RuntimeError:
                    outputs = []
                managed = [o for o in outputs if 'parsec' in display_adapter_for_output(o).lower()]
            body = ' '.join(map(str, managed)).encode('ascii')
            self.send_response(200)
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        if u.path == '/display-primary':
            with capture_lock:
                try:
                    outputs = active_outputs(warm.outputs()) if warm is not None else tuple(range(output_count()))
                    body = str(primary_output(outputs)).encode('ascii')
                except RuntimeError:
                    self.send_error(503)
                    return
            self.send_response(200)
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        if u.path == '/display-labels':
            with capture_lock:
                try:
                    outputs = active_outputs(warm.outputs()) if warm is not None else active_outputs(tuple(range(output_count())))
                except RuntimeError:
                    self.send_error(503)
                    return
                try:
                    labels = display_labels(outputs)
                except Exception:
                    labels = {}
                body = '\n'.join('%d=%s' % (i, labels.get(i, '')) for i in outputs).encode('utf-8')
            self.send_response(200)
            self.send_header('Content-Type', 'text/plain; charset=utf-8')
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        if u.path == '/stream-profile' and a.trial_warm_http and warm is not None:
            # Remote stream pacing, never a monitor mode change. Keep the feeds alive.
            q = urllib.parse.parse_qs(u.query)
            fps, k = q.get('fps', [''])[0], q.get('k', [''])[0]
            if (fps not in ('24','30','45','60','90','120','144') or not k.isascii()
                    or not k.isdigit() or len(k)>6 or not 100 <= int(k) <= 300000):
                self.send_error(400)
                return
            ok = False
            with capture_lock:
                if not scale_job['running'] and KBPS_FILE is not None:
                    workers = warm.suspend_all(timeout=2)
                    try:
                        if workers and all(parked for _, parked in workers):
                            tmp = KBPS_FILE.with_suffix('.profile.tmp')
                            tmp.write_text(k, encoding='ascii')
                            tmp.replace(KBPS_FILE)
                            a.fps, a.kbps = int(fps), int(k)
                            ok = True
                    except OSError:
                        pass
                    finally:
                        warm.resume_all([w for w, _ in workers], with_idr=True)
            body = json.dumps(dict(ok=ok, fps=a.fps, kbps=a.kbps)).encode()
            self.send_response(200 if ok else 409)
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        if u.path == '/kbps':
            q = urllib.parse.parse_qs(u.query)
            raw = (q.get('k', [''])[0] or '').strip()
            if not raw.isascii() or not raw.isdecimal() or not (100 <= int(raw) <= 300000):
                self.send_error(400)
                return
            k = int(raw)
            a.kbps = k
            ok = False
            if KBPS_FILE is not None:
                try:
                    tmp = KBPS_FILE.with_suffix('.kbps.tmp')
                    tmp.write_text(str(k), encoding='ascii')
                    tmp.replace(KBPS_FILE)
                    ok = True
                except OSError:
                    ok = False
            body = ('{"kbps":%d,"ok":%s}' % (k, str(ok).lower())).encode()
            self.send_response(200 if ok else 409)
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        if u.path == '/display-modes':
            with capture_lock:
                index = a.output if warm is not None else a.output
                try:
                    modes = display_modes(index)
                    if not modes:
                        print('display-modes: empty for output %r (device %r)' % (index, display_device_for_output(index)), flush=True)
                except Exception as exc:
                    print('display-modes error:', repr(exc), flush=True)
                    modes = []
            lines = []
            if modes:
                try:
                    import ctypes as _c
                    from ctypes import wintypes as _w
                    dev = display_device_for_output(index)
                    cur = _DEVMODEW(); cur.dmSize = _c.sizeof(_DEVMODEW)
                    _c.windll.user32.EnumDisplaySettingsW(dev, -1, _c.byref(cur)) if dev else None
                    current = (int(cur.dmPelsWidth), int(cur.dmPelsHeight), int(cur.dmDisplayFrequency)) if dev else None
                except Exception:
                    current = None
                for w, h, hz in modes:
                    lines.append('%dx%d@%d%s' % (w, h, hz, ' current' if (w, h, hz) == current else ''))
            body = '\n'.join(lines).encode('ascii')
            self.send_response(200)
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        if u.path == '/display-host-mode':
            try:
                mode = host_display_mode()
            except Exception:
                mode = None
            if not mode:
                body = b'{"ok":false}'
                self.send_response(404)
            else:
                body = json.dumps({'ok': True, 'w': mode[0], 'h': mode[1], 'hz': mode[2]}).encode()
                self.send_response(200)
            self.send_header('Content-Type', 'application/json')
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        if u.path == '/display-mode':
            q = urllib.parse.parse_qs(u.query)
            def num(name, lo, hi):
                raw = (q.get(name, [''])[0] or '').strip()
                return int(raw) if raw.isascii() and raw.isdecimal() and lo <= int(raw) <= hi else None
            w = num('w', 640, 16384); h = num('h', 480, 16384); hz = num('hz', 24, 480)
            if w is None or h is None or hz is None:
                self.send_error(400)
                return
            _t0 = time.monotonic()
            try:
                record_display_baseline(display_device_for_output(a.output))
            except Exception:
                pass
            with capture_lock:
                ok = apply_display_mode(a.output, w, h, hz)
            print('display-mode %dx%d@%d -> ok=%s %.0f ms (output %d)' % (
                w, h, hz, ok, (time.monotonic() - _t0) * 1000.0, a.output), flush=True)
            body = ('{"ok":%s,"w":%d,"h":%d,"hz":%d}' % (str(ok).lower(), w, h, hz)).encode()
            self.send_response(200 if ok else 409)
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        if u.path == '/display-scale':
            q = urllib.parse.parse_qs(u.query)
            dev = display_device_for_output(a.output)
            if not dev:
                body = b'{"ok":false,"error":"no display device for output"}'
                self.send_response(404)
                self.send_header('Content-Length', str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
            try:
                import display_scale as _ds
                raw = (q.get('pct', [''])[0] or '').strip()
                if raw:
                    if not (raw.isascii() and raw.isdecimal() and 50 <= int(raw) <= 500):
                        self.send_error(400)
                        return
                    pct = int(raw)
                    if not start_display_scale_change(dev, pct, a.output):
                        body = json.dumps({'ok': False, 'busy': True,
                                           'error': 'display scale change already running'},
                                          ensure_ascii=False).encode('utf8')
                        self.send_response(409)
                        self.send_header('Content-Length', str(len(body)))
                        self.end_headers()
                        self.wfile.write(body)
                        return
                    body = json.dumps({'ok': True, 'pending': True, 'target': pct}, ensure_ascii=False).encode('utf8')
                    self.send_response(200)
                else:
                    if scale_job['running']:
                        cached = dict(scale_info_cache or {})
                        cached.update({'ok': True, 'busy': True,
                                       'target': scale_job.get('pct'),
                                       'current': cached.get('current', 0)})
                        res = cached
                    else:
                        res = _ds.get_scale(dev)
                        if res.get('options') is not None:
                            scale_info_cache = res
                    body = json.dumps(res, ensure_ascii=False).encode('utf8')
                    self.send_response(200)
                self.send_header('Content-Length', str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            except Exception as exc:
                print('display-scale error:', repr(exc), flush=True)
                body = json.dumps({'ok': False, 'error': repr(exc)}, ensure_ascii=False).encode('utf8')
                self.send_response(500)
                self.send_header('Content-Length', str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            return
        if u.path == '/virtual-display':
            q = urllib.parse.parse_qs(u.query)
            action = (q.get('action', ['add'])[0] or 'add').strip()
            raw_index = (q.get('index', ['0'])[0] or '0').strip()
            vdd_index = int(raw_index) if raw_index.isascii() and raw_index.isdecimal() and len(raw_index) <= 2 else 0
            ctl = pathlib.Path(__file__).with_name('vdd_ctl.py')
            if action not in ('add', 'remove', 'create') or not ctl.exists():
                self.send_error(400)
                return
            if action == 'create':
                def _vnum(name, lo, hi):
                    raw = (q.get(name, [''])[0] or '').strip()
                    return int(raw) if raw.isascii() and raw.isdecimal() and lo <= int(raw) <= hi else None
                w, h, hz = _vnum('w', 640, 16384), _vnum('h', 480, 16384), _vnum('hz', 24, 480)
                if w is None or h is None or hz is None:
                    self.send_error(400)
                    return
                close_source = (q.get('close_source', ['0'])[0] or '0').strip() == '1'
                phone = q.get('phone') == ['1']
                if phone and (not a.trial_warm_http or close_source or max(w,h)>4096 or w*h>9000000 or w%2 or h%2):
                    self.send_error(400)
                    return
                ok, info = virtual_display_fit(w, h, hz, close_source=close_source, phone=phone)
                info['action'] = 'create'
                info['detail'] = 'ok' if ok else info.get('error', 'failed')
                print('virtual-display create %dx%d@%d ok=%s detail=%s' % (
                    w, h, hz, ok, str(info.get('detail', '')).replace('\n', ' | ')), flush=True)
                body = json.dumps(info).encode()
                self.send_response(200 if ok else 503)
                self.send_header('Content-Length', str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
            raw_out = (q.get('output', [''])[0] or '').strip()
            removed_out = int(raw_out) if raw_out.isascii() and raw_out.isdecimal() and len(raw_out) <= 2 else None
            if action == 'remove' and removed_out is not None:
                try:
                    rm_adapter = display_adapter_for_output(removed_out).lower()
                except Exception:
                    rm_adapter = ''
                if 'parsec' not in rm_adapter:
                    body = json.dumps({'ok': False, 'action': 'remove',
                                       'error': 'only Parsec virtual displays can be removed (output %d adapter %s)'
                                                % (removed_out, rm_adapter)}).encode()
                    print('virtual-display remove: refused output %r adapter=%r' % (removed_out, rm_adapter), flush=True)
                    self.send_response(409)
                    self.send_header('Content-Length', str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return
            if (action == 'remove' and removed_out is not None and warm is not None
                    and removed_out == a.output and virtual_fit_state.get('vdd') is not None):
                if vdd_index != int(virtual_fit_state['vdd']):
                    print('virtual-display remove: remap vdd index %d -> %d for current virtual output'
                          % (vdd_index, int(virtual_fit_state['vdd'])), flush=True)
                vdd_index = int(virtual_fit_state['vdd'])
            old_out_before = a.output
            old_out_dev = ''
            was_current_remove = False
            if action == 'remove' and warm is not None:
                try:
                    old_out_dev = display_device_for_output(old_out_before) or ''
                except Exception:
                    old_out_dev = ''
                was_current_remove = removed_out is not None and (
                    removed_out == old_out_before or removed_out == warm.selected_output)
                if removed_out is not None:
                    # Stop the VDD capture BEFORE restoring/closing topology: an active DXGI
                    # duplication on the VDD can stall SetDisplayConfig/vdd removal, and after
                    # restore the output indexes renumber so the old index is no longer valid.
                    with capture_lock:
                        try:
                            if warm.pool.drop(removed_out):
                                print('virtual-display remove: stopped capture for output %r before restore' % (removed_out,), flush=True)
                        except Exception as exc:
                            print('virtual-display remove: pre-stop failed: %s' % exc, flush=True)
            if action == 'remove' and _display_topology is not None and q.get('phone') != ['1']:
                try:
                    _display_topology.restore()
                    time.sleep(0.5)
                except Exception as exc:
                    print('virtual-display remove: topology restore failed: %s' % exc, flush=True)
            ok, detail = vdd_command(action, vdd_index)
            if ok and action == 'remove' and virtual_fit_state.get('vdd') == vdd_index:
                virtual_fit_state['vdd'] = None
            detail = (detail or '')[-400:]
            print('virtual-display %s index=%d ok=%s detail=%s' % (action, vdd_index, ok, detail.replace('\n', ' | ')), flush=True)
            if ok and action == 'remove':
                # If the removed screen was the one being streamed, move to the restored
                # physical display (primary) and bump EPOCH so the viewer reconnects to a
                # live feed instead of staying on a worker whose output no longer exists.
                time.sleep(0.4)
                with capture_lock:
                    try:
                        remaining = warm.ensure_outputs() if warm is not None else tuple(range(output_count()))
                    except Exception:
                        remaining = ()
                    if remaining and warm is not None:
                        target = None
                        if was_current_remove or old_out_before not in remaining or warm.selected is None:
                            target = primary_output(remaining)
                        else:
                            for o in remaining:
                                try:
                                    if old_out_dev and _norm_dev(display_device_for_output(o) or '') == _norm_dev(old_out_dev):
                                        target = o
                                        break
                                except Exception:
                                    pass
                            if target is None or target not in remaining:
                                target = primary_output(remaining)
                        try:
                            need_select = was_current_remove or warm.selected is None or warm.selected_output not in remaining
                            if not need_select:
                                try:
                                    need_select = (warm.pool.select(target) is not warm.selected) or a.output != target
                                except Exception:
                                    need_select = True
                            if need_select:
                                warm.select(target)
                                print('virtual-display remove: switched output %r -> %r' % (old_out_before, target), flush=True)
                        except Exception as exc:
                            print('virtual-display remove: switch failed: %s' % exc, flush=True)
                    elif remaining and (was_current_remove or old_out_before not in remaining):
                        target = primary_output(remaining)
                        switch_capture(target)
                        print('virtual-display remove: switched output %r -> %r' % (old_out_before, target), flush=True)
            body = json.dumps({'action': action, 'ok': ok, 'detail': detail}).encode()
            self.send_response(200 if ok else 503)
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        if u.path == '/display-restore':
            ok = True
            had = False
            try:
                if _display_topology is not None:
                    had = bool(_display_topology.has_saved())
                    ok = bool(_display_topology.restore())
            except Exception:
                ok = False
            body = json.dumps({'ok': ok, 'had_saved': had}).encode()
            self.send_response(200 if ok else 503)
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        if u.path == '/outputs':
            body = ('{"count":%d,"current":%d}' % (output_count(), a.output)).encode()
            self.send_response(200)
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        if u.path == '/paint':
            q = urllib.parse.parse_qs(u.query)
            seconds = float(q.get('seconds', ['0'])[0] or 0)
            out = int(q.get('out', ['0'])[0] or 0)
            if 0 < seconds <= 120:
                threading.Thread(target=_paint_pattern, args=(seconds, out), daemon=True).start()
            body = json.dumps({'paint': seconds, 'out': out}).encode()
            self.send_response(200)
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        if u.path == '/warm-status' and warm is not None:
            with capture_lock:
                body = json.dumps(warm.status()).encode()
            self.send_response(200)
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        if u.path == '/output':
            q = urllib.parse.parse_qs(u.query)
            want = (q.get('n', [''])[0] or '').strip()
            with capture_lock:
                count = output_count()
                outputs = (warm.ensure_outputs() or tuple(range(count))) if warm else tuple(range(count))
                if not want and q.get('next', [''])[0] == '1':
                    output = outputs[(outputs.index(a.output) + 1) % len(outputs)] if a.output in outputs else (outputs[0] if outputs else -1)
                elif want.isascii() and want.isdecimal() and len(want) <= 6:
                    output = int(want)
                else:
                    output = -1
                # One line per switch: which index was asked for, what each side resolves it to.
                try:
                    from input_server import output_rect as _rect
                    _mon = {idx: _rect(idx) for idx in outputs}
                    _line = 'switch request=%s previous=%d rects=%r' % (want or '(next)', a.output, _mon)
                    print(_line, flush=True)
                    rtc_logs.log('engine', _line)
                except Exception as exc:
                    print('switch probe failed: %s' % exc, flush=True)
                if output not in outputs:
                    status, result = 400, {'error': 'invalid output index'}
                elif output == a.output:
                    status, result = 200, {'output': output, 'restarting': False}
                elif not a.output_file or a.file:
                    status, result = 409, {'error': 'screen switching not enabled'}
                else:
                    try:
                        if warm is not None:
                            warm.select(output)
                        else:
                            switch_capture(output)
                    except (OSError, RuntimeError, sp.TimeoutExpired) as exc:
                        print('switch capture failed:', exc, flush=True)
                        status, result = 503, {'error': 'capture switch failed'}
                    else:
                        status, result = 200, {'output': output, 'restarting': warm is None}
            body = json.dumps(result, separators=(',', ':')).encode()
            self.send_response(status)
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        if self.path.startswith('/idr'):
            q = urllib.parse.parse_qs(u.query)
            raw_n = (q.get('n', [''])[0] or '').strip()
            if warm is not None and raw_n.isascii() and raw_n.isdecimal() and len(raw_n) <= 2:
                ok = False
                try:
                    warm.ensure_outputs()
                    worker = warm.pool.select(int(raw_n))
                    ok = warm.request_idr(worker)
                except (KeyError, RuntimeError, ValueError):
                    ok = False
            else:
                ok = request_idr()
            body = ('{"idr":%s,"requests":%d}' % (str(ok).lower(), state.get('idr_requests', 0))).encode()
            self.send_response(200 if ok else 409)
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        if self.path.startswith('/stats'):
            body = ('{"bytes":%d,"done":%s,"idr_requests":%d,"pointer":%d}' %
                    (state['bytes'], str(state['done']).lower(), state.get('idr_requests', 0),
                     state.get('pointer', -1))).encode()
            self.send_response(200)
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        if not self.path.startswith('/live'):
            self.send_error(404)
            return
        # Every access unit is a short burst of writes.  With Nagle on, the last
        # segment of a frame can wait up to ~40 ms for an ACK, which lands directly
        # in the capture-to-screen latency the user feels.
        try:
            self.connection.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        except OSError:
            pass
        if a.file:
            print('replaying %s at %.1f fps' % (a.file, a.file_fps), flush=True)
            print('AUs sent', serve_file(self, a.file, a.file_fps), flush=True)
            return
        current_feed = feed
        selection_epoch = None
        stamped = False
        if a.trial_warm_http:
            if u.path != '/live':
                self.send_error(404)
                return
            q = urllib.parse.parse_qs(u.query, keep_blank_values=True)
            # Always stamp: the top bit of the length marks it, so no query string has to
            # survive the relay.  A client that predates the stamp reads 12-byte heads and
            # would misparse, which is why every viewer here is deployed with this engine.
            stamped = True
            with capture_lock:
                raw = q.get('n', [str(a.output)])
                if len(raw) != 1 or not raw[0].isascii() or not raw[0].isdecimal() or len(raw[0]) > 2:
                    self.send_error(400)
                    return
                try:
                    warm.ensure_outputs()
                    worker = warm.pool.select(int(raw[0]))
                except RuntimeError:
                    worker = None
                except KeyError:
                    worker = None
                if worker is None:
                    self.send_error(404 if warm is None else 409)
                    return
                if 'n' not in q:
                    selection_epoch = EPOCH
            if worker.process.poll() is not None:
                self.send_error(503)
                return
            current_feed = worker.feed
        elif enc is None:
            self.send_error(409)
            return
        self.send_response(200)
        self.send_header('Content-Type', 'application/octet-stream')
        self.send_header('Cache-Control', 'no-store')
        self.send_header('Transfer-Encoding', 'chunked')
        if stamped:
            self.send_header('X-Stamp', '1')
        if getattr(current_feed, 'av1', False):
            self.send_header('X-Codec', 'av1')
        elif current_feed.hevc:
            self.send_header('X-Codec', 'hevc')
        self.end_headers()
        tee = open(a.tee, 'wb') if a.tee else None
        with current_feed.cond:
            cursor = next((idx for idx, _, au in reversed(current_feed.aus) if au_is_idr(au, current_feed.hevc)),
                          current_feed.next_idx) if a.trial_warm_http else current_feed.next_idx
        pre = current_feed.params
        gap_probe = HttpSendGap() if a.trial_warm_http else None
        need_idr = a.trial_warm_http
        if need_idr:
            warm.request_idr(worker)
        try:
            while selection_epoch is None or selection_epoch == EPOCH:
                batch, done = current_feed.next_from(cursor, 0.03 if selection_epoch is not None else 1.0)
                fetched = time.perf_counter() if gap_probe else 0.0
                for idx, pts, au in batch:
                    if selection_epoch is not None and selection_epoch != EPOCH:
                        break
                    if idx < cursor:
                        continue
                    if a.trial_warm_http and idx != cursor:
                        need_idr = True
                    if need_idr:
                        cursor = idx + 1
                        if not au_is_idr(au, current_feed.hevc):
                            continue
                        pre = current_feed.params
                        need_idr = False
                    payload = (pre + au) if pre else au
                    pre = b''
                    if stamped:
                        # Epoch microseconds in a 20-byte head.  The top bit of the length
                        # says "a stamp follows", so no header negotiation can be lost in
                        # a relay and old 12-byte clients are untouched.
                        # Third field: how long the host held this frame before writing it
                        # (capture -> packet), in microseconds. A duration, not a clock
                        # reading, so a badly set clock on either box changes nothing.
                        arrived = arrive_by_pts.pop(pts, None)
                        queue_us = int((time.perf_counter() - arrived) * 1000000) if arrived else 0
                        head = struct.pack('<IQQQ', len(payload) | 0x80000000, pts,
                                           cap_by_pts.pop(pts, 0), max(queue_us, 0))
                    else:
                        head = struct.pack('<IQ', len(payload), pts)
                    write_begin = time.perf_counter() if gap_probe else 0.0
                    self.wfile.write(('%X' % (len(payload) + len(head))).encode() + CRLF)
                    self.wfile.write(head)
                    self.wfile.write(payload)
                    self.wfile.write(CRLF)
                    if gap_probe:
                        gap = gap_probe.record(fetched, write_begin, time.perf_counter(), idx, pts,
                                               len(batch), current_feed.next_idx - idx - 1)
                        if gap:
                            print('HTTP_SEND_GAP', json.dumps(gap), flush=True)
                    if tee:
                        tee.write(head)
                        tee.write(payload)
                    cursor = idx + 1
                self.wfile.flush()
                if tee:
                    tee.flush()
                if done and not batch:
                    break
        except (BrokenPipeError, ConnectionResetError):
            pass
        finally:
            if tee:
                tee.close()
            try:
                self.wfile.write(b'0' + CRLF + CRLF)
                self.wfile.flush()
            except Exception:
                pass


def headless_virtual_display():
    """A host with no active monitor has nothing to capture: bring one virtual screen up for the
    session and take it away again when the session ends. Only runs when there is really no display."""
    if active_monitors():
        return None
    control = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'vdd_ctl.py')
    if not os.path.exists(control):
        print('headless host: vdd_ctl.py missing, nothing to capture', flush=True)
        return None
    try:
        done = sp.run([sys.executable, '-u', control, 'add'], capture_output=True, text=True, timeout=25)
    except (OSError, sp.TimeoutExpired) as exc:
        print('headless host: virtual display failed (%s)' % exc, flush=True)
        return None
    print('headless host: %s' % (done.stdout.strip() or done.stderr.strip() or 'add attempted'), flush=True)
    for _ in range(24):
        time.sleep(0.5)
        if active_monitors():
            return control
    return control


def release_virtual_display(control):
    if not control:
        return
    try:
        done = sp.run([sys.executable, '-u', control, 'remove', '0'], capture_output=True, text=True, timeout=20)
        print('virtual display removed: %s' % (done.stdout.strip() or done.stderr.strip()), flush=True)
    except (OSError, sp.TimeoutExpired):
        pass


def main():
    rtc_logs.log('engine', 'start ' + ' '.join(sys.argv[1:]))
    global warm
    cursor = None
    # Nothing on screen means nothing to capture: stand one virtual monitor up for this session
    # and remove it again below, so a headless host is still controllable.
    virtual_control = None if a.file else headless_virtual_display()
    if not a.file:
        # The caller always asks for output 0, but output 0 can be a virtual adapter with no
        # monitor attached (137-style boxes), and capturing that yields a stream that closes at
        # once. Start on the first output that really owns an active monitor.
        try:
            from input_server import output_rect
            usable = active_outputs((a.output,))
            if not usable:
                available = [i for i in range(32) if output_rect(i)]
                usable = active_outputs(available)
            if usable and a.output not in usable:
                print('output %d has no active monitor; starting on %d' % (a.output, usable[0]), flush=True)
                a.output = usable[0]
                if a.output_file:
                    pathlib.Path(a.output_file).write_text(str(a.output), encoding='ascii')
        except Exception as exc:   # never let display probing stop the engine
            print('display probe failed: %s' % exc, flush=True)
    if virtual_control:
        import atexit
        atexit.register(release_virtual_display, virtual_control)
    if a.warm_displays or a.trial_warm_http:
        warm = WarmRoute(sys.modules[__name__])
        if a.trial_warm_http:
            warm.pool.pin()
            warm.select(a.output if a.output in warm.pool.outputs else warm.pool.outputs[0])
        if a.cursor_port:
            cursor = cursor_listener((a.host, a.cursor_port), warm_peer_allowed, warm.cursor_port)
            threading.Thread(target=cursor.serve_forever, daemon=True).start()
        if a.pointer_file:
            write_pointer(False)
    if a.udp_port:
        threading.Thread(target=udp_sender, daemon=True).start()
        if not udp_ready.wait(3):
            raise RuntimeError('UDP video socket did not start')
    if not a.file and warm is None:
        start_encoder(initial=True)
    srv = http.server.ThreadingHTTPServer((a.host, a.port), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()

    def _stall_watch():
        # A frozen process shows up as late 10-ms ticks in every thread; a starved
        # single thread does not. Log only the outliers, never the hot path.
        last = time.perf_counter()
        while True:
            time.sleep(.01)
            now = time.perf_counter()
            delay = now - last
            last = now
            if delay > .05:
                print('HTTP_PROC_STALL', json.dumps({'ms': round(1000*delay, 1)}), flush=True)

    threading.Thread(target=_stall_watch, daemon=True).start()
    print('URL http://%s:%d/live' % (a.host, a.port), flush=True)
    print('capture output %d' % a.output, flush=True)
    print('stream epoch 0x%08X  udp header 24 bytes  pointer_file=%s  cursor channel=%s' %
          (EPOCH, a.pointer_file or '(none)', ('tcp %d' % a.cursor_port) if a.cursor_port else 'off'), flush=True)
    try:
        while True:
            with capture_lock:
                if warm is not None:
                    warm.expire()
                elif not a.file and (enc is None or enc.poll() is not None):
                    state['done'] = True
                    break
            time.sleep(0.5)
    except KeyboardInterrupt:
        pass
    finally:
        with capture_lock:
            if warm is not None:
                warm.pool.close()
            else:
                stop_encoder()
        if cursor:
            cursor.shutdown()
            cursor.server_close()
        print('STATS', state, flush=True)


if __name__ == '__main__':
    main()
