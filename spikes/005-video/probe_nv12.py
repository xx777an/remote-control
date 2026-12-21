"""Probe: which flags make CreateTexture2D accept DXGI_FORMAT_NV12 on this GPU?"""
import ctypes as c
from pipeline_spike import TextureDesc, HRESULT, P, PP, method, release
from wake_probe import wake_display
import ctypes as cc

NV12 = 103

def main():
    wake_display()
    factory = P()
    create_factory = cc.WinDLL('dxgi').CreateDXGIFactory1
    import uuid
    from pipeline_spike import Guid
    create_factory.argtypes = (c.POINTER(Guid), PP)
    create_factory.restype = HRESULT
    iid = Guid.from_buffer_copy(uuid.UUID('770aae78-f26f-4dba-a829-253c83d1b387').bytes_le)
    create_factory(c.byref(iid), c.byref(factory))
    adapter = P()
    method(factory, 12, HRESULT, c.c_uint32, PP)(factory, 0, c.byref(adapter))
    create = cc.WinDLL('d3d11').D3D11CreateDevice
    create.argtypes = (P, c.c_uint32, P, c.c_uint32, P, c.c_uint32, c.c_uint32, PP,
                       c.POINTER(c.c_uint32), PP)
    create.restype = HRESULT
    for flags in (0, 0x800, 0x820):
        device = P()
        hr = create(adapter, 0, None, flags, None, 0, 7, c.byref(device), None, None)
        print('device flags=%#x -> %s' % (flags, hex(hr & 0xffffffff)))
        if hr < 0:
            continue
        ct = method(device, 5, HRESULT, c.POINTER(TextureDesc), P, PP)
        for (w, h) in ((1920, 1080), (1920, 1088), (640, 360)):
            for bind in (0, 8, 0x40, 0x48, 0x200, 0x208, 0x40 | 0x200):
                desc = TextureDesc(width=w, height=h, mips=1, array_size=1, format=NV12,
                                   sample_count=1, sample_quality=0, usage=0, bind=bind,
                                   cpu_access=0, misc=0)
                tex = P()
                hr = ct(device, c.byref(desc), None, c.byref(tex))
                print('  %dx%d bind=%#06x -> %s' % (w, h, bind,
                                                    'OK' if hr >= 0 else hex(hr & 0xffffffff)))
                if hr >= 0:
                    release(tex)
        release(device)


if __name__ == '__main__':
    main()
