"""Find the real vtable slot for CreateVideoProcessorInputView by trying candidates."""
import ctypes as cc
import sys
import uuid
from pipeline_spike import Guid, HRESULT, P, PP, TextureDesc, method, release
from probe_vp3 import ContentDesc, Rational
from wake_probe import wake_display

IID_VIDEO_DEVICE = '10ec4d5b-975a-4689-b9e4-d0aac30fe333'


def main(index):
    wake_display(settle=0.2)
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
    cd = ContentDesc(0, Rational(60, 1), 640, 360, Rational(60, 1), 640, 360, 0)
    method(vd, 10, HRESULT, cc.POINTER(ContentDesc), PP)(vd, cc.byref(cd), cc.byref(enum))
    ct = method(device, 5, HRESULT, cc.POINTER(TextureDesc), P, PP)
    td = TextureDesc(640, 360, 1, 1, 87, 1, 0, 0, 0x20, 0, 0)
    tex = P()
    ct(device, cc.byref(td), None, cc.byref(tex))
    view = P()
    hr = method(vd, index, HRESULT, P, P, P, PP)(vd, tex, enum, None, cc.byref(view))
    print('slot %d -> %s view=%s' % (index, hex(hr & 0xffffffff), bool(view.value)))


if __name__ == '__main__':
    main(int(sys.argv[1]))
