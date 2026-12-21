"""S2.2 diagnosis: create the device with the D3D11 debug layer and read its messages.

    python -u probe_debug.py

Needs the Windows optional feature "Graphics Tools" (Tools.Graphics.DirectX), which
ships d3d11_1sdklayers.dll. Without it D3D11CreateDevice(DEBUG) returns 0x887A002D.
"""
import ctypes as cc
import uuid
from pipeline_spike import Guid, HRESULT, P, PP, TextureDesc, method, release
from probe_vp3 import ContentDesc, Rational
from wake_probe import wake_display

IID_VIDEO_DEVICE = '10ec4d5b-975a-4689-b9e4-d0aac30fe333'
IID_INFO_QUEUE = '6543dbb6-1b48-42f5-ab82-e97ec74326f6'
SLOT_GET_MESSAGE = 5
SLOT_GET_COUNT = 8


class Message(cc.Structure):
    _fields_ = [('category', cc.c_int32), ('severity', cc.c_int32), ('id', cc.c_int32),
                ('padding', cc.c_int32), ('description', cc.c_char_p),
                ('description_length', cc.c_size_t)]


def qi(obj, iid_text):
    iid = Guid.from_buffer_copy(uuid.UUID(iid_text).bytes_le)
    out = P()
    hr = method(obj, 0, HRESULT, cc.POINTER(Guid), PP)(obj, cc.byref(iid), cc.byref(out))
    return out if hr >= 0 else None


def dump(queue, label):
    count = cc.c_uint64()
    method(queue, SLOT_GET_COUNT, None, cc.POINTER(cc.c_uint64))(queue, cc.byref(count))
    print('--- %s: %d messages' % (label, count.value))
    for index in range(count.value):
        length = cc.c_size_t()
        msg = Message()
        hr = method(queue, SLOT_GET_MESSAGE, HRESULT, cc.c_uint64, cc.POINTER(Message),
                    cc.POINTER(cc.c_size_t))(queue, index, cc.byref(msg), cc.byref(length))
        if hr < 0:
            print('   get_message_hr', hex(hr & 0xffffffff))
            break
        text = (msg.description or b'').decode('utf-8', 'replace').strip()
        print('   [sev=%d cat=%d id=%d] %s' % (msg.severity, msg.category, msg.id,
                                              text[:400]))
    method(queue, 4, None)(queue)          # ClearStoredMessages


def main():
    wake_display(0.3)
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
    hr = create(adapter, 0, None, 0x802, None, 0, 7, cc.byref(device), None, None)
    print('device(DEBUG|VIDEO)', hex(hr & 0xffffffff))
    if hr < 0:
        raise SystemExit('debug layer missing (0x887A002D) or device creation failed')
    queue = qi(device, IID_INFO_QUEUE)
    print('info queue', bool(queue))
    if queue:
        dump(queue, 'device creation')

    vd = qi(device, IID_VIDEO_DEVICE)
    enum = P()
    cd = ContentDesc(0, Rational(60, 1), 1920, 1080, Rational(60, 1), 1920, 1080, 0)
    hr = method(vd, 10, HRESULT, cc.POINTER(ContentDesc), PP)(vd, cc.byref(cd), cc.byref(enum))
    print('enumerator', hex(hr & 0xffffffff))
    proc = P()
    hr = method(vd, 4, HRESULT, P, cc.c_uint32, PP)(vd, enum, 0, cc.byref(proc))
    print('processor', hex(hr & 0xffffffff))
    ct = method(device, 5, HRESULT, cc.POINTER(TextureDesc), P, PP)
    td = TextureDesc(1920, 1080, 1, 1, 87, 1, 0, 0, 0x20, 0, 0)
    tex = P()
    hr = ct(device, cc.byref(td), None, cc.byref(tex))
    print('bgra texture', hex(hr & 0xffffffff))
    if queue:
        dump(queue, 'setup')

    view = P()
    hr = method(vd, 8, HRESULT, P, P, P, PP)(vd, tex, enum, None, cc.byref(view))
    print('input view', hex(hr & 0xffffffff))
    if queue:
        dump(queue, 'CreateVideoProcessorInputView')


if __name__ == '__main__':
    main()
