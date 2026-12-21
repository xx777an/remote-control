"""S2.1: IDXGIOutput5::DuplicateOutput1 - keep captured frames as GPU textures.

    python -u gpu_capture.py --seconds 8

Tests whether the duplication interface can hand us NV12 directly (it would remove
the need for a separate GPU colour conversion) and measures how fast textures can be
acquired with / without a GPU-side CopyResource into a texture we own.

Nothing in the measurement loop maps a texture or touches frame pixels: per-frame CPU
time is measured with time.process_time(). One small validation readback happens after
the loop (a 320x180 corner) so the report can prove the frames were real, not black.
"""
import argparse
import ctypes as c
from ctypes import wintypes as w
import json
from pathlib import Path
import subprocess
import sys
import time

from pipeline_spike import (DxgiError, FrameInfo, Guid, HRESULT, P, PP, TextureDesc, UINT,
                            WAIT_TIMEOUT, check, method, query, release, stats)

IID_OUTPUT1 = '00cddea8-939b-4b83-a340-a685226666cc'
IID_OUTPUT5 = '80a07424-ab52-42eb-833c-0c42fd282d98'   # dxgi1_5.h (not ...0c42acbc1cf2)
IID_TEXTURE2D = '6f15aaf2-d208-4e89-9ab4-489535d34f9c'

FORMATS = {'nv12': 103, 'bgra': 87}
FORMAT_NAMES = {87: 'B8G8R8A8_UNORM', 103: 'NV12'}

VT_GET_DESC = 7            # IDXGIOutput::GetDesc             (confirmed empirically, S2.1)
VT_DUP_OUTPUT = 22         # IDXGIOutput1::DuplicateOutput    (confirmed empirically, 004/005)
VT_DUP_OUTPUT1 = 26        # IDXGIOutput5::DuplicateOutput1   (12 + 4 + 4 + 1 ... + 1)

D3D11_USAGE_DEFAULT = 0
D3D11_USAGE_STAGING = 3
D3D11_CPU_ACCESS_READ = 0x20000
D3D11_MAP_READ = 1


class Box(c.Structure):
    _fields_ = [('left', UINT), ('top', UINT), ('front', UINT),
                ('right', UINT), ('bottom', UINT), ('back', UINT)]


class Mapped(c.Structure):
    _fields_ = [('data', P), ('row_pitch', UINT), ('depth_pitch', UINT)]


class OutputDesc(c.Structure):
    _fields_ = [('name', w.WCHAR * 32), ('left', c.c_long), ('top', c.c_long),
                ('right', c.c_long), ('bottom', c.c_long), ('attached', w.BOOL),
                ('rotation', UINT), ('monitor', P)]


class Output5:
    """DuplicateOutput1 wrapper that never moves pixels through system memory."""

    def __init__(self, requested_formats, copy_frame=True, output_index=None,
                 prefer_primary=True, device_flags=0, own_bind=0):
        import contextlib
        self.stack = contextlib.ExitStack()
        self.notes = []
        factory = P()
        iid = Guid.from_buffer_copy(__import__('uuid').UUID(
            '770aae78-f26f-4dba-a829-253c83d1b387').bytes_le)
        create_factory = c.WinDLL('dxgi').CreateDXGIFactory1
        create_factory.argtypes = (c.POINTER(Guid), PP)
        create_factory.restype = HRESULT
        check('CreateDXGIFactory1', create_factory(c.byref(iid), c.byref(factory)))
        self.stack.callback(release, factory)

        create = c.WinDLL('d3d11').D3D11CreateDevice
        create.argtypes = (P, UINT, P, UINT, P, UINT, UINT, PP, c.POINTER(UINT), PP)
        create.restype = HRESULT
        enum_adapters = method(factory, 12, HRESULT, UINT, PP)

        order = []
        for adapter_index in range(8):
            adapter = P()
            if enum_adapters(factory, adapter_index, c.byref(adapter)) < 0:
                break
            self.stack.callback(release, adapter)
            outputs = []
            for output_index_ in range(4):
                display = P()
                if method(adapter, 7, HRESULT, UINT, PP)(adapter, output_index_,
                                                        c.byref(display)) < 0:
                    break
                desc = OutputDesc()
                method(display, VT_GET_DESC, HRESULT, c.POINTER(OutputDesc))(display, c.byref(desc))
                outputs.append((output_index_, display, desc))
            # primary first so "no --output" picks the physical desktop at (0,0)
            if prefer_primary:
                outputs.sort(key=lambda item: (item[2].left != 0 or item[2].top != 0,
                                               not item[2].attached))
            order.extend((adapter, output_index_, display, desc)
                         for output_index_, display, desc in outputs)
            for _i, display, _d in outputs:
                self.stack.callback(release, display)

        failures = []
        chosen = None
        for adapter, _, display, desc in order:
            if not desc.attached:
                continue
            if output_index is not None and desc.name.rsplit('DISPLAY', 1)[-1] != str(output_index):
                continue
            device = P()
            hr = create(adapter, 0, None, device_flags, None, 0, 7, c.byref(device),
                        None, None)
            if hr < 0:
                failures.append((desc.name, 'D3D11CreateDevice', hr & 0xffffffff))
                continue
            output5 = P()
            if not query_optional(display, IID_OUTPUT5, output5):
                failures.append((desc.name, 'QueryInterface(IDXGIOutput5)', 0))
                release(device)
                continue
            fmt_array = (c.c_int32 * len(requested_formats))(*requested_formats)
            duplication = P()
            hr = method(output5, VT_DUP_OUTPUT1, HRESULT, P, UINT, UINT,
                        c.POINTER(c.c_int32), PP)(output5, device, 0, len(requested_formats),
                                                  fmt_array, c.byref(duplication))
            interface = 'IDXGIOutput5::DuplicateOutput1'
            if hr < 0:
                failures.append((desc.name, 'DuplicateOutput1(%s)' % ','.join(
                    str(f) for f in requested_formats), hr & 0xffffffff))
                # Driver has no DuplicateOutput1 (xj-f Intel UHD: DXGI_ERROR_UNSUPPORTED
                # for every format list). Fall back to DuplicateOutput on the same object,
                # which always hands back a BGRA texture.
                hr = method(output5, VT_DUP_OUTPUT, HRESULT, P, PP)(output5, device,
                                                                   c.byref(duplication))
                interface = 'IDXGIOutput1::DuplicateOutput (fallback)'
            if hr < 0:
                failures.append((desc.name, interface, hr & 0xffffffff))
                release(output5)
                release(device)
                continue
            chosen = (device, output5, duplication, desc, interface)
            break
        if not chosen:
            raise DxgiError('Desktop duplication %r' % (failures,),
                            failures[-1][2] if failures else -1)

        self.device, self.output5, self.duplication, desc, self.interface = chosen
        self.failures = failures
        self.stack.callback(release, self.device)
        self.stack.callback(release, self.output5)
        self.stack.callback(release, self.duplication)
        self.output_name = desc.name
        self.output_rect = (desc.left, desc.top, desc.right, desc.bottom)
        self.requested = tuple(requested_formats)

        context = P()
        method(self.device, 40, None, PP)(self.device, c.byref(context))
        self.stack.callback(release, context)
        self.context = context
        self.copy_frame = copy_frame
        self.own_bind = own_bind
        self.own = P()
        self.own_key = None
        self.frames = 0
        self.formats_seen = {}
        self._acquire = method(self.duplication, 8, HRESULT, UINT, c.POINTER(FrameInfo), PP)
        self._release_frame = method(self.duplication, 14, HRESULT)
        self._create_texture = method(self.device, 5, HRESULT, c.POINTER(TextureDesc), P, PP)
        self._copy_resource = method(self.context, 47, None, P, P)
        self._copy_region = method(self.context, 46, None, P, UINT, UINT, UINT, UINT, P, UINT,
                                   c.POINTER(Box))
        self._map = method(self.context, 14, HRESULT, P, UINT, UINT, UINT, c.POINTER(Mapped))
        self._unmap = method(self.context, 15, None, P, UINT)

    def _own_texture(self, desc):
        key = (desc.width, desc.height, desc.format)
        if key == self.own_key:
            return
        if self.own:
            release(self.own)
            self.own = P()
        own_desc = TextureDesc(width=desc.width, height=desc.height, mips=1, array_size=1,
                               format=desc.format, sample_count=1, sample_quality=0,
                               usage=D3D11_USAGE_DEFAULT, bind=self.own_bind, cpu_access=0,
                               misc=0)
        check('CreateOwnTexture',
              self._create_texture(self.device, c.byref(own_desc), None, c.byref(self.own)))
        self.own_key = key

    def _query(self, obj, iid_text):
        """QueryInterface without registering the result on the exit stack."""
        import uuid
        iid = Guid.from_buffer_copy(uuid.UUID(iid_text).bytes_le)
        out = P()
        check('QueryInterface(%s)' % iid_text, method(obj, 0, HRESULT, c.POINTER(Guid), PP)(
            obj, c.byref(iid), c.byref(out)))
        return out

    def grab(self, timeout_ms=100):
        """Acquire one frame as a texture. Returns a dict or None when nothing new arrived."""
        info, resource = FrameInfo(), P()
        cpu0 = time.process_time()
        t0 = time.perf_counter()
        hr = self._acquire(self.duplication, timeout_ms, c.byref(info), c.byref(resource))
        wait_ms = (time.perf_counter() - t0) * 1000
        if hr & 0xffffffff == WAIT_TIMEOUT:
            return None
        check('AcquireNextFrame', hr)
        try:
            if not info.last_present or not resource:
                return None
            texture = self._query(resource, IID_TEXTURE2D)
            try:
                desc = TextureDesc()
                method(texture, 10, None, c.POINTER(TextureDesc))(texture, c.byref(desc))
                if not desc.width or not desc.height:
                    raise DxgiError('EmptyTexture', 0x80004005)
                t_copy = time.perf_counter()
                if self.copy_frame:
                    self._own_texture(desc)
                    self._copy_resource(self.context, self.own, texture)
                copy_ms = (time.perf_counter() - t_copy) * 1000
            finally:
                release(texture)
            self.frames += 1
            self.formats_seen[desc.format] = self.formats_seen.get(desc.format, 0) + 1
            return {'wait_ms': wait_ms, 'copy_ms': copy_ms, 'frame_no': self.frames,
                    'present_time': info.last_present, 'accumulated': info.accumulated,
                    'width': desc.width, 'height': desc.height, 'format': desc.format,
                    'cpu_ms': (time.process_time() - cpu0) * 1000}
        finally:
            release(resource)
            self._release_frame(self.duplication)

    def validate(self, width=320, height=180):
        """One-time readback of a small corner, only to prove frames are not black."""
        if not self.own:
            return {'skipped': 'no owned texture (copy_frame=False)'}
        fmt = self.own_key[2]
        staging_desc = TextureDesc(width=width, height=height, mips=1, array_size=1, format=fmt,
                                   sample_count=1, sample_quality=0, usage=D3D11_USAGE_STAGING,
                                   bind=0, cpu_access=D3D11_CPU_ACCESS_READ, misc=0)
        staging = P()
        check('CreateStagingTexture',
              self._create_texture(self.device, c.byref(staging_desc), None, c.byref(staging)))
        try:
            box = Box(0, 0, 0, width, height, 1)
            self._copy_region(self.context, staging, 0, 0, 0, 0, self.own, 0, c.byref(box))
            mapped = Mapped()
            check('Map', self._map(self.context, staging, 0, D3D11_MAP_READ, 0, c.byref(mapped)))
            try:
                raw = c.string_at(mapped.data, mapped.row_pitch * height)
                pitch = mapped.row_pitch
            finally:
                self._unmap(self.context, staging, 0)
        finally:
            release(staging)
        result = {'format': FORMAT_NAMES.get(fmt, str(fmt)), 'pitch': pitch,
                  'bytes': len(raw)}
        try:
            import numpy as np
            arr = np.frombuffer(raw, dtype=np.uint8)
        except Exception:
            arr = raw
        if fmt == 103:
            y = arr[:pitch * height] if isinstance(arr, bytes) else arr[:pitch * height]
            result['luma_mean'] = round(float(sum(y) / len(y)), 2) if isinstance(arr, bytes) \
                else round(float(y.mean()), 2)
        else:
            if isinstance(arr, bytes):
                b, g, r = arr[0::4], arr[1::4], arr[2::4]
                result['rgb_mean'] = [round(sum(x) / len(x), 2) for x in (r, g, b)]
            else:
                pixels = arr.reshape(-1)[: (pitch * height)]
                result['rgb_mean'] = [round(float(pixels[i::4].mean()), 2) for i in (2, 1, 0)]
        return result

    def close(self):
        if self.own:
            release(self.own)
            self.own = P()
        self.stack.close()


def query_optional(obj, iid_text, out):
    import uuid
    iid = Guid.from_buffer_copy(uuid.UUID(iid_text).bytes_le)
    hr = method(obj, 0, HRESULT, c.POINTER(Guid), PP)(obj, c.byref(iid), c.byref(out))
    return hr >= 0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--seconds', type=float, default=8.0)
    ap.add_argument('--formats', default='nv12,bgra')
    ap.add_argument('--no-copy', action='store_true')
    ap.add_argument('--output', type=int, default=None, help='display number, e.g. 1')
    ap.add_argument('--json', default=None)
    args = ap.parse_args()

    from wake_probe import wake_display
    idle_before, idle_after = wake_display()
    print('display idle before wake: %.0fs, after: %.1fs' % (idle_before, idle_after), flush=True)

    requested = [FORMATS[name.strip()] for name in args.formats.split(',') if name.strip()]
    cap = Output5(requested, copy_frame=not args.no_copy, output_index=args.output)
    print('captured output: %s rect=%s interface=%s requested=%s' % (
        cap.output_name, cap.output_rect, cap.interface,
        [FORMAT_NAMES.get(f, f) for f in requested]), flush=True)

    waits, copies, cpus = [], [], []
    started = time.perf_counter()
    idle = 0
    last = None
    format_counts = {}
    try:
        while time.perf_counter() - started < args.seconds:
            frame = cap.grab(timeout_ms=100)
            if frame is None:
                idle += 1
                continue
            waits.append(frame['wait_ms'])
            copies.append(frame['copy_ms'])
            cpus.append(frame['cpu_ms'])
            key = FORMAT_NAMES.get(frame['format'], str(frame['format']))
            format_counts[key] = format_counts.get(key, 0) + 1
            if last is not None and frame['present_time'] == last:
                print('  warning: repeated LastPresentTime at frame %d' % frame['frame_no'], flush=True)
            last = frame['present_time']
    finally:
        elapsed = time.perf_counter() - started
        validation = cap.validate()
        frames = cap.frames
        cap.close()

    cpu_total = sum(cpus)
    report = {
        'output': cap.output_name,
        'rect': cap.output_rect,
        'duplication_interface': cap.interface,
        'requested_formats': [FORMAT_NAMES.get(f, f) for f in requested],
        'copy_frame': not args.no_copy,
        'frames': frames,
        'seconds': round(elapsed, 2),
        'fps': round(frames / elapsed, 2) if elapsed else None,
        'idle_waits': idle,
        'frame_formats': format_counts,
        'acquire_wait_ms': stats(waits),
        'gpu_copy_ms': stats(copies),
        'cpu_per_frame_ms': stats(cpus),
        'cpu_total_ms': round(cpu_total, 1),
        'cpu_pct_of_one_core': round(cpu_total / 10 / elapsed, 2) if elapsed else None,
        'validation_one_time_readback': validation,
    }
    print(json.dumps(report, ensure_ascii=False, indent=2))
    if args.json:
        Path(args.json).write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    ok = frames >= 10 and (report['fps'] or 0) >= 55
    return 0 if ok else 1


if __name__ == '__main__':
    sys.exit(main())
