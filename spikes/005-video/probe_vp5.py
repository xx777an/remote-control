"""Probe #5: use the D3D11 debug layer / info queue to explain E_INVALIDARG."""
import ctypes as cc
import uuid
from pipeline_spike import Guid, HRESULT, P, PP, TextureDesc, method, release
from probe_vp3 import ContentDesc, Rational
from wake_probe import wake_display

IID_VIDEO_DEVICE = '10ec4d5b-975a-4689-b9e4-d0aac30fe333'
IID_INFO_QUEUE = '6543dbb6-1b48-42f5-ab82-e97ec74326f6'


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
    hr = create(adapter, 0, None, 0x802, None, 0, 7, cc.byref(device), None, None)  # DEBUG|VIDEO
    print('device with debug layer', hex(hr & 0xffffffff))
    if hr < 0:
        print('debug layer not installed (needs Graphics Tools)')
        return
    vd = P()
    method(device, 0, HRESULT, cc.POINTER(Guid), PP)(
        device, cc.byref(Guid.from_buffer_copy(uuid.UUID(IID_VIDEO_DEVICE).bytes_le)),
        cc.byref(vd))
    enum = P()
    cd = ContentDesc(0, Rational(60, 1), 1920, 1080, Rational(60, 1), 1920, 1080, 0)
    method(vd, 10, HRESULT, cc.POINTER(ContentDesc), PP)(vd, cc.byref(cd), cc.byref(enum))
    proc = P()
    method(vd, 4, HRESULT, P, cc.c_uint32, PP)(vd, enum, 0, cc.byref(proc))
    ct = method(device, 5, HRESULT, cc.POINTER(TextureDesc), P, PP)
    td = TextureDesc(1920, 1080, 1, 1, 87, 1, 0, 0, 0x20, 0, 0)
    tex = P()
    ct(device, cc.byref(td), None, cc.byref(tex))
    view = P()
    hr = method(vd, 8, HRESULT, P, P, P, PP)(vd, tex, enum, None, cc.byref(view))
    print('input view', hex(hr & 0xffffffff))

    queue = P()
    hr = method(device, 0, HRESULT, cc.POINTER(Guid), PP)(
        device, cc.byref(Guid.from_buffer_copy(uuid.UUID(IID_INFO_QUEUE).bytes_le)),
        cc.byref(queue))
    print('info queue QI', hex(hr & 0xffffffff))
    if hr < 0:
        return
    # ID3D11InfoQueue: 3..: GetMessageCount 3, GetMessage 4 (UINT64 index, D3D11_MESSAGE *pMessage,
    # SIZE_T *pMessageByteLength)
    class Msg(cc.Structure):
        _fields_ = [('category', cc.c_int32), ('severity', cc.c_int32), ('id', cc.c_int32),
                    ('description', cc.c_char_p)]

    count = cc.c_uint64()
    method(queue, 3, cc.c_uint64)(queue, cc.byref(count))
    print('messages', count.value)
    for index in range(min(count.value, 8)):
        length = cc.c_size_t()
        msg = Msg()
        method(queue, 4, HRESULT, cc.c_uint64, cc.POINTER(Msg), cc.POINTER(cc.c_size_t))(
            queue, index, cc.byref(msg), cc.byref(length))
        print('  [%d] sev=%d cat=%d id=%d %s' % (index, msg.severity, msg.category, msg.id,
                                                (msg.description or b'')[:300]))


if __name__ == '__main__':
    main()
