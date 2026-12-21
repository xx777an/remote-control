"""Matrix probe: why does DuplicateOutput1 return DXGI_ERROR_UNSUPPORTED?

Tries device creation flags (0 / BGRA_SUPPORT) x duplication flags (0 / 1)
x format lists, while one output is duplicated at a time.

    python -u probe_dup1.py
"""
import ctypes as c
from ctypes import wintypes as w
import uuid

from pipeline_spike import Guid, HRESULT, P, PP, method, release
from wake_probe import wake_display

IID_OUT5 = '80a07424-ab52-42eb-833c-0c42fd282d98'
FORMATS = {87: 'B8G8R8A8_UNORM', 103: 'NV12'}


def iid(text):
    return Guid.from_buffer_copy(uuid.UUID(text).bytes_le)


def main():
    wake_display()
    factory = P()
    create_factory = c.WinDLL('dxgi').CreateDXGIFactory1
    create_factory.argtypes = (c.POINTER(Guid), PP)
    create_factory.restype = HRESULT
    assert create_factory(c.byref(iid('770aae78-f26f-4dba-a829-253c83d1b387')),
                          c.byref(factory)) >= 0
    adapter = P()
    assert method(factory, 12, HRESULT, c.c_uint32, PP)(factory, 0, c.byref(adapter)) >= 0
    output = P()
    assert method(adapter, 7, HRESULT, c.c_uint32, PP)(adapter, 0, c.byref(output)) >= 0
    out5 = P()
    print('QI IDXGIOutput5:', hex(method(output, 0, HRESULT, c.POINTER(Guid), PP)(
        output, c.byref(iid(IID_OUT5)), c.byref(out5)) & 0xffffffff))

    create = c.WinDLL('d3d11').D3D11CreateDevice
    create.argtypes = (P, c.c_uint32, P, c.c_uint32, P, c.c_uint32, c.c_uint32, PP,
                       c.POINTER(c.c_uint32), PP)
    create.restype = HRESULT

    for dev_flags in (0, 0x20):                      # 0x20 = BGRA_SUPPORT
        device = P()
        hr = create(adapter, 0, None, dev_flags, None, 0, 7, c.byref(device), None, None)
        print('device flags=%#x hr=%s' % (dev_flags, hex(hr & 0xffffffff)))
        if hr < 0:
            continue
        for dup_flags in (0, 1):
            for formats in ([87], [103], [87, 103], [87, 103, 10]):
                array = (c.c_int32 * len(formats))(*formats)
                duplication = P()
                hr = method(out5, 26, HRESULT, P, c.c_uint32, c.c_uint32,
                            c.POINTER(c.c_int32), PP)(out5, device, dup_flags, len(formats),
                                                      array, c.byref(duplication))
                print('  dev=%#x dup=%d fmts=%-18s -> %s' % (
                    dev_flags, dup_flags,
                    ','.join(FORMATS.get(f, str(f)) for f in formats),
                    'S_OK' if hr >= 0 else hex(hr & 0xffffffff)))
                if hr >= 0:
                    release(duplication)
        release(device)


if __name__ == '__main__':
    main()
