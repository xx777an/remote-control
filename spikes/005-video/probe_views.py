"""Repeat the C#/Vortice experiment in ctypes to find the exact working parameters.

C# (Vortice) results on xj-f: BGRA texture with BindFlags.RenderTarget + proper
input-view desc -> S_OK.  Vortice's output-view struct is missing FourCC (a bug), so
its output view fails; this probe builds both descs by hand.
"""
import ctypes as cc
import uuid
from pipeline_spike import Guid, HRESULT, P, PP, TextureDesc, method, release
from probe_vp3 import ContentDesc, Rational
from wake_probe import wake_display

IID_VIDEO_DEVICE = '10ec4d5b-975a-4689-b9e4-d0aac30fe333'
IID_VIDEO_CONTEXT = '61f21c45-3c0e-4a74-9cea-67100d9ad5e4'


class InputDesc(cc.Structure):
    _fields_ = [('four_cc', cc.c_uint32), ('dimension', cc.c_int32),
                ('mip_slice', cc.c_uint32), ('array_slice', cc.c_uint32)]


class OutputDesc(cc.Structure):
    _fields_ = [('four_cc', cc.c_uint32), ('dimension', cc.c_int32),
                ('mip_slice', cc.c_uint32), ('array_slice', cc.c_uint32)]


def main():
    wake_display(0.2)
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
    print('device', hex(create(adapter, 0, None, 0x800, None, 0, 7, cc.byref(device), None, None)
                        & 0xffffffff))
    vd = P()
    print('QI video device', hex(method(device, 0, HRESULT, cc.POINTER(Guid), PP)(
        device, cc.byref(Guid.from_buffer_copy(uuid.UUID(IID_VIDEO_DEVICE).bytes_le)),
        cc.byref(vd)) & 0xffffffff))
    enum = P()
    cd = ContentDesc(0, Rational(60, 1), 1920, 1080, Rational(60, 1), 1920, 1080, 0)
    print('enumerator', hex(method(vd, 10, HRESULT, cc.POINTER(ContentDesc), PP)(
        vd, cc.byref(cd), cc.byref(enum)) & 0xffffffff))
    proc = P()
    print('processor', hex(method(vd, 4, HRESULT, P, cc.c_uint32, PP)(
        vd, enum, 0, cc.byref(proc)) & 0xffffffff))

    ct = method(device, 5, HRESULT, cc.POINTER(TextureDesc), P, PP)
    civ = method(vd, 8, HRESULT, P, P, cc.POINTER(InputDesc), PP)
    cov = method(vd, 9, HRESULT, P, P, cc.POINTER(OutputDesc), PP)

    def texture(fmt, bind):
        desc = TextureDesc(1920, 1080, 1, 1, fmt, 1, 0, 0, bind, 0, 0)
        out = P()
        hr = ct(device, cc.byref(desc), None, cc.byref(out))
        return out, hr

    print('--- input views (BGRA)')
    for bind in (0x20, 0x28, 0x08, 0x00):
        tex, hr = texture(87, bind)
        if hr < 0:
            print('  bind=%#x texture FAIL %s' % (bind, hex(hr & 0xffffffff)))
            continue
        desc = InputDesc(0, 0, 0, 0)
        view = P()
        hr = civ(vd, tex, enum, cc.byref(desc), cc.byref(view))
        print('  bind=%#x input view %s' % (bind, 'OK' if hr >= 0 else hex(hr & 0xffffffff)))
        if hr >= 0:
            release(view)
        release(tex)

    print('--- output views (NV12)')
    for bind in (0x00, 0x08, 0x200):
        tex, hr = texture(103, bind)
        if hr < 0:
            print('  bind=%#x texture FAIL %s' % (bind, hex(hr & 0xffffffff)))
            continue
        desc = OutputDesc(0, 0, 0, 0)
        view = P()
        hr = cov(vd, tex, enum, cc.byref(desc), cc.byref(view))
        print('  bind=%#x output view %s' % (bind, 'OK' if hr >= 0 else hex(hr & 0xffffffff)))
        if hr >= 0:
            release(view)
        release(tex)


if __name__ == '__main__':
    main()
