"""Probe #4: which DXGI formats can the video processor take as input / output?"""
import ctypes as cc
import uuid
from pipeline_spike import Guid, HRESULT, P, PP, method
from probe_vp3 import ContentDesc, Rational
from wake_probe import wake_display

IID_VIDEO_DEVICE = '10ec4d5b-975a-4689-b9e4-d0aac30fe333'
NAMES = {87: 'B8G8R8A8_UNORM', 28: 'R8G8B8A8_UNORM', 103: 'NV12', 115: 'P010',
         10: 'R16_UNORM', 88: 'B8G8R8X8_UNORM', 2: 'R32G32B32A32_FLOAT'}


def main():
    wake_display()
    factory = P()
    cf = cc.WinDLL('dxgi').CreateDXGIFactory1
    cf.argtypes = (cc.POINTER(Guid), PP)
    cf.restype = HRESULT
    cf(cc.byref(Guid.from_buffer_copy(uuid.UUID('770aae78-f26f-4dba-a829-253c83d1b387').bytes_le)),
       cc.byref(factory))
    adapter = P()
    method(factory, 12, HRESULT, cc.c_uint32, PP)(factory, 0, cc.byref(adapter))
    create = cc.WinDLL('d3d11').D3D11CreateDevice
    create.argtypes = (P, cc.c_uint32, P, cc.c_uint32, P, cc.c_uint32, cc.c_uint32, PP,
                       cc.POINTER(cc.c_uint32), PP)
    create.restype = HRESULT
    device = P()
    create(adapter, 0, None, 0x800, None, 0, 7, cc.byref(device), None, None)
    vd = P()
    method(device, 0, HRESULT, cc.POINTER(Guid), PP)(
        device, cc.byref(Guid.from_buffer_copy(uuid.UUID(IID_VIDEO_DEVICE).bytes_le)),
        cc.byref(vd))
    enum = P()
    desc = ContentDesc(input_format=0, input_rate=Rational(60, 1), input_width=1920,
                       input_height=1080, output_rate=Rational(60, 1), output_width=1920,
                       output_height=1080, usage=0)
    method(vd, 10, HRESULT, cc.POINTER(ContentDesc), PP)(vd, cc.byref(desc), cc.byref(enum))
    check_fmt = method(enum, 8, HRESULT, cc.c_int32, cc.POINTER(cc.c_uint32))
    for fmt, name in NAMES.items():
        flags = cc.c_uint32()
        hr = check_fmt(enum, fmt, cc.byref(flags))
        print('%-20s (%3d) hr=%s flags=%#x%s%s' % (
            name, fmt, hex(hr & 0xffffffff), flags.value,
            ' INPUT' if flags.value & 1 else '',
            ' OUTPUT' if flags.value & 2 else ''))


if __name__ == '__main__':
    main()
