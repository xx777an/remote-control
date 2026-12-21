"""Bounded DXGI smoke test. Keep frames on the GPU; emit metadata only."""
import argparse
import contextlib
import ctypes as c
from ctypes import wintypes as w
import json
import sys
import time
import uuid

P = c.c_void_p
PP = c.POINTER(P)
UINT = c.c_uint32
HRESULT = c.c_int32

class Guid(c.Structure):
    _fields_ = [('bytes', c.c_ubyte * 16)]

class FrameInfo(c.Structure):
    _fields_ = [('last_present', c.c_int64), ('last_mouse', c.c_int64),
                ('accumulated', UINT), ('rects_coalesced', w.BOOL),
                ('protected_masked', w.BOOL), ('pointer', w.POINT),
                ('pointer_visible', w.BOOL), ('metadata_size', UINT), ('shape_size', UINT)]

class TextureDesc(c.Structure):
    _fields_ = [(name, UINT) for name in ('width', 'height', 'mips', 'array_size',
                'format', 'sample_count', 'sample_quality', 'usage', 'bind', 'cpu_access', 'misc')]

class DxgiError(Exception):
    def __init__(self, stage, hr):
        self.stage = stage
        self.hr = hr & 0xffffffff


def method(obj, index, result, *types):
    table = c.cast(obj, c.POINTER(c.POINTER(P)))[0]
    return c.WINFUNCTYPE(result, P, *types)(table[index])


def release(obj):
    if obj:
        method(obj, 2, UINT)(obj)


def check(stage, hr):
    if hr < 0:
        raise DxgiError(stage, hr)


def query(scope, obj, guid, stage):
    iid = Guid.from_buffer_copy(uuid.UUID(guid).bytes_le)
    out = P()
    check(stage, method(obj, 0, HRESULT, c.POINTER(Guid), PP)(obj, c.byref(iid), c.byref(out)))
    scope.callback(release, out)
    return out


def capture(output):
    dll = c.WinDLL('d3d11')
    create = dll.D3D11CreateDevice
    create.argtypes = (P, UINT, P, UINT, P, UINT, UINT, PP, c.POINTER(UINT), PP)
    create.restype = HRESULT
    with contextlib.ExitStack() as scope:
        device, adapter, display, duplication = P(), P(), P(), P()
        for obj in (device, adapter, display, duplication):
            scope.callback(release, obj)
        check('D3D11CreateDevice', create(None, 1, None, 0, None, 0, 7, c.byref(device), None, None))
        dxgi = query(scope, device, '54ec77fa-1377-44e6-8c32-88fd5f44c84c', 'IDXGIDevice')
        check('GetAdapter', method(dxgi, 7, HRESULT, PP)(dxgi, c.byref(adapter)))
        check('EnumOutputs', method(adapter, 7, HRESULT, UINT, PP)(adapter, output, c.byref(display)))
        output1 = query(scope, display, '00cddea8-939b-4b83-a340-a685226666cc', 'IDXGIOutput1')
        check('DuplicateOutput', method(output1, 22, HRESULT, P, PP)(output1, device, c.byref(duplication)))
        acquire = method(duplication, 8, HRESULT, UINT, c.POINTER(FrameInfo), PP)
        release_frame = method(duplication, 14, HRESULT)
        deadline = time.monotonic() + 4
        while time.monotonic() < deadline:
            info, resource = FrameInfo(), P()
            hr = acquire(duplication, 300, c.byref(info), c.byref(resource))
            if hr & 0xffffffff == 0x887a0027:
                continue
            check('AcquireNextFrame', hr)
            try:
                if not info.last_present:
                    continue  # Pointer-only update, not a presented desktop frame.
                if not resource:
                    raise DxgiError('MissingFrameResource', 0x80004005)
                with contextlib.ExitStack() as frame:
                    texture = query(frame, resource, '6f15aaf2-d208-4e89-9ab4-489535d34f9c', 'ID3D11Texture2D')
                    desc = TextureDesc()
                    method(texture, 10, None, c.POINTER(TextureDesc))(texture, c.byref(desc))
                    if not desc.width or not desc.height:
                        raise DxgiError('EmptyFrameTexture', 0x80004005)
                    result = dict(kind='desktop-frame', width=desc.width, height=desc.height,
                                  present_tick=info.last_present, protected_content_masked=bool(info.protected_masked))
                return result
            finally:
                release(resource)
                check('ReleaseFrame', release_frame(duplication))
        raise DxgiError('AcquireNextFrame', 0x887a0027)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--output', type=int, default=0)
    args = parser.parse_args()
    try:
        print(json.dumps(capture(args.output)))
    except DxgiError as exc:
        print(json.dumps(dict(kind='no-frame', stage=exc.stage, hresult=f'0x{exc.hr:08X}')))
        return 1
    return 0

if __name__ == '__main__':
    sys.exit(main())
