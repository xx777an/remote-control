"""Vertical slice 1 measurement: DXGI capture -> H.264 (QSV) encode.

    python -u pipeline_spike.py --seconds 10

Captures the primary display with Desktop Duplication, pipes full BGRA frames to
ffmpeg (h264_qsv, no B-frames, GOP 120) and reports per-stage timings. The encoded
stream lands in out/spike.h264 as playable evidence.
"""
import argparse
import contextlib
import ctypes as c
from ctypes import wintypes as w
import json
from pathlib import Path
import subprocess
import sys
import threading
import time
import uuid

P = c.c_void_p
PP = c.POINTER(P)
UINT = c.c_uint32
HRESULT = c.c_int32

FFMPEG = r'C:\Program Files\ImageMagick-7.1.2-Q16-HDRI\ffmpeg.exe'
OUT = Path(__file__).with_name('out')

D3D11_USAGE_STAGING = 3
D3D11_CPU_ACCESS_READ = 0x20000
D3D11_MAP_READ = 1
WAIT_TIMEOUT = 0x887A0027


class Guid(c.Structure):
    _fields_ = [('bytes', c.c_ubyte * 16)]


class FrameInfo(c.Structure):
    _fields_ = [('last_present', c.c_int64), ('last_mouse', c.c_int64),
                ('accumulated', UINT), ('rects_coalesced', w.BOOL),
                ('protected_masked', w.BOOL), ('pointer', w.POINT),
                ('pointer_visible', w.BOOL), ('metadata_size', UINT), ('shape_size', UINT)]


class TextureDesc(c.Structure):
    _fields_ = [(name, UINT) for name in ('width', 'height', 'mips', 'array_size', 'format',
                                          'sample_count', 'sample_quality', 'usage', 'bind',
                                          'cpu_access', 'misc')]


class Box(c.Structure):
    _fields_ = [('left', UINT), ('top', UINT), ('front', UINT),
                ('right', UINT), ('bottom', UINT), ('back', UINT)]


class Mapped(c.Structure):
    _fields_ = [('data', P), ('row_pitch', UINT), ('depth_pitch', UINT)]


class DxgiError(Exception):
    def __init__(self, stage, hr):
        self.stage, self.hr = stage, hr & 0xffffffff
        super().__init__(f'{stage} 0x{self.hr:08X}')


def method(obj, index, result, *types):
    table = c.cast(obj, c.POINTER(c.POINTER(P)))[0]
    return c.WINFUNCTYPE(result, P, *types)(table[index])


def release(obj):
    if obj:
        method(obj, 2, UINT)(obj)


def check(stage, hr):
    if hr < 0:
        raise DxgiError(stage, hr)


def query(scope, obj, iid_guid, stage):
    iid = Guid.from_buffer_copy(uuid.UUID(iid_guid).bytes_le)
    out = P()
    check(stage, method(obj, 0, HRESULT, c.POINTER(Guid), PP)(obj, c.byref(iid), c.byref(out)))
    scope.callback(release, out)
    return out


class OutputDesc(c.Structure):
    _fields_ = [('name', w.WCHAR * 32), ('left', c.c_long), ('top', c.c_long),
                ('right', c.c_long), ('bottom', c.c_long), ('attached', w.BOOL),
                ('rotation', UINT), ('monitor', P)]


def query_optional(obj, iid_text, out):
    iid = Guid.from_buffer_copy(uuid.UUID(iid_text).bytes_le)
    hr = method(obj, 0, HRESULT, c.POINTER(Guid), PP)(obj, c.byref(iid), c.byref(out))
    return hr >= 0


class Duplicator:
    """Desktop Duplication capturer returning complete BGRA frames plus stage timings."""

    def __init__(self, output=None, target_name=None):
        """Pick the first attached output whose DuplicateOutput succeeds."""
        self.stack = contextlib.ExitStack()
        factory = P()
        iid = Guid.from_buffer_copy(uuid.UUID('770aae78-f26f-4dba-a829-253c83d1b387').bytes_le)
        create_factory = c.WinDLL('dxgi').CreateDXGIFactory1
        create_factory.argtypes = (c.POINTER(Guid), PP)
        create_factory.restype = HRESULT
        check('CreateDXGIFactory1', create_factory(c.byref(iid), c.byref(factory)))
        self.stack.callback(release, factory)
        create = c.WinDLL('d3d11').D3D11CreateDevice
        create.argtypes = (P, UINT, P, UINT, P, UINT, UINT, PP, c.POINTER(UINT), PP)
        create.restype = HRESULT
        enum_adapters = method(factory, 12, HRESULT, UINT, PP)
        failures = []
        chosen = None
        for adapter_index in range(8):
            adapter = P()
            if enum_adapters(factory, adapter_index, c.byref(adapter)) < 0:
                break
            self.stack.callback(release, adapter)
            for output_index in range(4):
                display = P()
                if method(adapter, 7, HRESULT, UINT, PP)(adapter, output_index,
                                                        c.byref(display)) < 0:
                    break
                desc = OutputDesc()
                method(display, 7, HRESULT, c.POINTER(OutputDesc))(display, c.byref(desc))
                if target_name and desc.name != target_name:
                    release(display)
                    continue
                if output is not None and output_index != output:
                    release(display)
                    continue
                device = P()
                hr = create(adapter, 0, None, 0, None, 0, 7, c.byref(device), None, None)
                if hr < 0:
                    failures.append((adapter_index, output_index, 'D3D11CreateDevice', hr))
                    release(display)
                    continue
                output1 = P()
                if query_optional(display, '00cddea8-939b-4b83-a340-a685226666cc', output1):
                    duplication = P()
                    hr = method(output1, 22, HRESULT, P, PP)(output1, device,
                                                            c.byref(duplication))
                    if hr >= 0:
                        chosen = (device, display, duplication, desc)
                        break
                    failures.append((adapter_index, output_index, 'DuplicateOutput', hr))
                    release(output1)
                else:
                    failures.append((adapter_index, output_index, 'QueryInterface', -1))
                release(device)
                release(display)
            if chosen:
                break
        if not chosen:
            raise DxgiError('DuplicateOutput', failures[-1][3] if failures else -1)
        self.device, display, self.duplication, desc = chosen
        self.stack.callback(release, self.device)
        self.stack.callback(release, self.duplication)
        self.output_name = desc.name
        self.output_rect = (desc.left, desc.top, desc.right, desc.bottom)
        context = P()
        method(self.device, 40, None, PP)(self.device, c.byref(context))
        self.stack.callback(release, context)
        self.context = context
        self.staging = P()
        self.staging_key = None
        self._acquire = method(self.duplication, 8, HRESULT, UINT, c.POINTER(FrameInfo), PP)
        self._release_frame = method(self.duplication, 14, HRESULT)
        self._create_texture = method(self.device, 5, HRESULT, c.POINTER(TextureDesc), P, PP)
        self._map = method(self.context, 14, HRESULT, P, UINT, UINT, UINT, c.POINTER(Mapped))
        self._unmap = method(self.context, 15, None, P, UINT)
        self._copy = method(self.context, 46, None, P, UINT, UINT, UINT, UINT, P, UINT,
                            c.POINTER(Box))
        self.frames = 0

    def _prepare(self, desc):
        key = (desc.width, desc.height, desc.format)
        if key == self.staging_key:
            return
        if self.staging:
            release(self.staging)
        staging = TextureDesc(width=desc.width, height=desc.height, mips=1, array_size=1,
                              format=desc.format, sample_count=1, sample_quality=0,
                              usage=D3D11_USAGE_STAGING, bind=0,
                              cpu_access=D3D11_CPU_ACCESS_READ, misc=0)
        check('CreateStagingTexture',
              self._create_texture(self.device, c.byref(staging), None, c.byref(self.staging)))
        self.staging_key = key

    def grab(self, timeout_ms=200):
        """Return dict(t_wait_ms, copy_ms, width, height, buffer) or None if no new frame."""
        info, resource = FrameInfo(), P()
        t0 = time.perf_counter()
        hr = self._acquire(self.duplication, timeout_ms, c.byref(info), c.byref(resource))
        t1 = time.perf_counter()
        if hr & 0xffffffff == WAIT_TIMEOUT:
            return None
        check('AcquireNextFrame', hr)
        try:
            if not info.last_present or not resource:
                return None
            texture = query(self.stack, resource, '6f15aaf2-d208-4e89-9ab4-489535d34f9c', 'ID3D11Texture2D')
            desc = TextureDesc()
            method(texture, 10, None, c.POINTER(TextureDesc))(texture, c.byref(desc))
            if not desc.width or not desc.height:
                raise DxgiError('EmptyTexture', 0x80004005)
            self._prepare(desc)
            box = Box(0, 0, 0, desc.width, desc.height, 1)
            self._copy(self.context, self.staging, 0, 0, 0, 0, texture, 0, c.byref(box))
            mapped = Mapped()
            check('Map', self._map(self.context, self.staging, 0, D3D11_MAP_READ, 0, c.byref(mapped)))
            try:
                buffer = c.string_at(mapped.data, mapped.row_pitch * desc.height)
                pitch = mapped.row_pitch
            finally:
                self._unmap(self.context, self.staging, 0)
            self.frames += 1
            return {'t_wait_ms': (t1 - t0) * 1000, 'copy_ms': (time.perf_counter() - t1) * 1000,
                    'width': desc.width, 'height': desc.height, 'buffer': buffer, 'pitch': pitch}
        finally:
            release(resource)
            self._release_frame(self.duplication)

    def close(self):
        if self.staging:
            release(self.staging)
            self.staging = P()
        self.stack.close()




class GdiCapturer:
    """Fallback for headless hosts where DXGI has no attached output."""

    def __init__(self):
        import ctypes
        from ctypes import wintypes as w
        self.c = ctypes
        self.w = w
        self.user32 = ctypes.WinDLL('user32', use_last_error=True)
        self.gdi32 = ctypes.WinDLL('gdi32', use_last_error=True)
        self.width = self.user32.GetSystemMetrics(0)
        self.height = self.user32.GetSystemMetrics(1)
        self.screen = self.user32.GetDC(None)
        self.memdc = self.gdi32.CreateCompatibleDC(self.screen)
        self.bitmap = self.gdi32.CreateCompatibleBitmap(self.screen, self.width, self.height)
        self.old = self.gdi32.SelectObject(self.memdc, self.bitmap)
        class BIH(ctypes.Structure):
            _fields_ = [('biSize', w.DWORD), ('biWidth', ctypes.c_long), ('biHeight', ctypes.c_long),
                        ('biPlanes', w.WORD), ('biBitCount', w.WORD), ('biCompression', w.DWORD),
                        ('biSizeImage', w.DWORD), ('biXPelsPerMeter', ctypes.c_long),
                        ('biYPelsPerMeter', ctypes.c_long), ('biClrUsed', w.DWORD),
                        ('biClrImportant', w.DWORD)]
        self.bih = BIH()
        self.bih.biSize = ctypes.sizeof(BIH)
        self.bih.biWidth = self.width
        self.bih.biHeight = -self.height        # top-down
        self.bih.biPlanes = 1
        self.bih.biBitCount = 32
        self.bih.biCompression = 0
        self.buffer = ctypes.create_string_buffer(self.width * self.height * 4)
        self.frames = 0

    def grab(self, timeout_ms=0):
        t0 = time.perf_counter()
        ok = self.gdi32.BitBlt(self.memdc, 0, 0, self.width, self.height, self.screen, 0, 0,
                               0x00CC0020 | 0x40000000)     # SRCCOPY | CAPTUREBLT
        if not ok:
            raise OSError('BitBlt failed')
        t1 = time.perf_counter()
        lines = self.gdi32.GetDIBits(self.memdc, self.bitmap, 0, self.height, self.buffer,
                                     self.c.byref(self.bih), 0)
        if lines != self.height:
            raise OSError(f'GetDIBits returned {lines}')
        self.frames += 1
        return {'t_wait_ms': 0.0, 'copy_ms': (time.perf_counter() - t1) * 1000,
                'blit_ms': (t1 - t0) * 1000,
                'width': self.width, 'height': self.height,
                'buffer': self.buffer.raw, 'pitch': self.width * 4}

    def close(self):
        self.gdi32.SelectObject(self.memdc, self.old)
        self.gdi32.DeleteObject(self.bitmap)
        self.gdi32.DeleteDC(self.memdc)
        self.user32.ReleaseDC(None, self.screen)


def stats(values):
    if not values:
        return {'p50': None, 'p95': None, 'max': None}
    ordered = sorted(values)

    def pick(pct):
        return round(ordered[min(len(ordered) - 1, int(round(pct / 100 * (len(ordered) - 1))))], 2)
    return {'p50': pick(50), 'p95': pick(95), 'max': round(ordered[-1], 2)}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--seconds', type=float, default=10.0)
    parser.add_argument('--bitrate', default='15M')
    parser.add_argument('--gop', type=int, default=120)
    parser.add_argument('--capture', choices=['auto', 'dxgi', 'gdi'], default='auto')
    parser.add_argument('--fps', type=int, default=60)
    parser.add_argument('--output', default=None)
    parser.add_argument('--no-encode', action='store_true')
    parser.add_argument('--out', default=str(OUT / 'spike.h264'))
    args = parser.parse_args()
    OUT.mkdir(exist_ok=True)
    out_path = Path(args.out)
    if out_path.exists():
        out_path.unlink()

    cap = None
    backend = 'dxgi'
    if args.capture in ('auto', 'dxgi'):
        try:
            target = args.output
            if target == 'vdd':
                try:
                    sys.path.insert(0, 'C:/hermes/projects/remote-control/tools')
                    from vdd2 import find_display
                    target, _active = find_display()
                except Exception as error:
                    raise SystemExit('cannot resolve VDD display: %s' % error)
                if not target:
                    raise SystemExit('VDD display not active')
            if target and target.isdigit():
                target = chr(92) * 2 + '.' + chr(92) + 'DISPLAY' + target
            cap = Duplicator(target_name=target)
        except DxgiError as error:
            if args.capture == 'dxgi':
                raise
            print(f'DXGI unavailable ({error}); falling back to GDI', flush=True)
    if cap is None:
        cap = GdiCapturer()
        backend = 'gdi'
    print(f'capture backend: {backend} {cap.width if backend == "gdi" else ""}', flush=True)
    first = None
    for attempt in range(150):
        first = cap.grab()
        if first is not None:
            break
    if first is None:
        raise SystemExit('no frame within 30s: the captured display is static (nothing redrawing)')
    width, height = first['width'], first['height']
    ff = None
    if not args.no_encode:
        ff = subprocess.Popen(
            [FFMPEG, '-hide_banner', '-loglevel', 'warning',
             '-f', 'rawvideo', '-pix_fmt', 'bgra', '-s', f'{width}x{height}', '-framerate', str(args.fps),
             '-i', 'pipe:0',
             '-c:v', 'h264_qsv', '-preset', 'veryfast', '-b:v', args.bitrate,
             '-maxrate', args.bitrate, '-bufsize', args.bitrate, '-g', str(args.gop),
             '-bf', '0', '-low_power', '1', '-async_depth', '1',
             '-f', 'h264', str(out_path), '-y'],
            stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    errors = []

    def drain():
        if ff is None:
            return
        for line in ff.stderr:
            text = line.decode('utf-8', 'replace').strip()
            if text:
                errors.append(text)
                if len(errors) > 30:
                    errors.pop(0)
    threading.Thread(target=drain, daemon=True).start()

    waits, copies, writes = [], [], []
    frames = 0
    started = time.perf_counter()
    budget = args.seconds
    try:
        frame = first
        idle = 0
        while time.perf_counter() - started < budget:
            cycle = time.perf_counter()
            if frame is None:
                idle += 1
                time.sleep(0.002)
                frame = cap.grab()
                continue
            t0 = time.perf_counter()
            if ff is not None:
                ff.stdin.write(frame['buffer'])
                ff.stdin.flush()
            writes.append((time.perf_counter() - t0) * 1000)
            waits.append(frame['t_wait_ms'])
            copies.append(frame['copy_ms'])
            frames += 1
            if frames % 60 == 0:
                print(f'  {frames} frames, capture p50={stats(copies)["p50"]}ms '
                      f'write p50={stats(writes)["p50"]}ms', flush=True)
            if backend == 'gdi':
                rest = 1.0 / args.fps - (time.perf_counter() - cycle)
                if rest > 0:
                    time.sleep(rest)
            frame = cap.grab()
        elapsed = time.perf_counter() - started
    finally:
        try:
            if ff is not None:
                ff.stdin.close()
        except Exception:
            pass
        if ff is not None:
            ff.wait(timeout=60)
        cap.close()

    session = c.c_ulong()
    c.windll.kernel32.ProcessIdToSessionId(c.windll.kernel32.GetCurrentProcessId(), c.byref(session))
    size = out_path.stat().st_size if out_path.exists() else 0
    report = {
        'session': session.value,
        'idle_waits': idle,
        'capture_backend': backend,
        'geometry': f'{width}x{height}',
        'frames': frames,
        'seconds': round(elapsed, 2),
        'capture_fps': round(frames / elapsed, 2) if elapsed else None,
        'acquire_wait_ms': stats(waits),
        'copy_map_ms': stats(copies),
        'pipe_write_ms': stats(writes),
        'encoded_bytes': size,
        'encoded_kbps': round(size * 8 / 1000 / elapsed, 1) if elapsed else None,
        'bitrate_requested': args.bitrate,
        'ffmpeg_exit': ff.returncode if ff is not None else None,
        'ffmpeg_errors': errors[-3:],
    }
    print(json.dumps(report, ensure_ascii=False, indent=2))
    ok = frames > 10 and (ff is None or ff.returncode == 0)
    return 0 if ok else 1


if __name__ == '__main__':
    sys.exit(main())
