"""Pin the ID3D11VideoDevice vtable: CreateAuthenticatedChannel should be slot 5."""
import ctypes as cc
import uuid
from pipeline_spike import Guid, HRESULT, P, PP, method, release
from probe_vp3 import ContentDesc, Rational
from wake_probe import wake_display

IID_VIDEO_DEVICE = '10ec4d5b-975a-4689-b9e4-d0aac30fe333'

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
    create(adapter, 0, None, 0x800, None, 0, 7, cc.byref(device), None, None)
    vd = P()
    method(device, 0, HRESULT, cc.POINTER(Guid), PP)(
        device, cc.byref(Guid.from_buffer_copy(uuid.UUID(IID_VIDEO_DEVICE).bytes_le)),
        cc.byref(vd))
    print('slot4 (CreateVideoProcessor probe) start')
    enum = P()
    cd = ContentDesc(0, Rational(60, 1), 640, 360, Rational(60, 1), 640, 360, 0)
    print(' slot10 enum', hex(method(vd, 10, HRESULT, cc.POINTER(ContentDesc), PP)(vd, cc.byref(cd), cc.byref(enum)) & 0xffffffff))
    proc = P()
    print(' slot4 processor', hex(method(vd, 4, HRESULT, P, cc.c_uint32, PP)(vd, enum, 0, cc.byref(proc)) & 0xffffffff))
    ch = P()
    for slot in (5, 6, 7):
        ch = P()
        hr = method(vd, slot, HRESULT, cc.c_int32, PP)(vd, 1, cc.byref(ch))
        print(' slot%d with AuthChannel args -> %s ptr=%s' % (slot, hex(hr & 0xffffffff), bool(ch.value)))
        if hr >= 0 and ch.value:
            release(ch)

if __name__ == '__main__':
    main()
