"""Probe #2: is the input/output view creation the problem, or the desc/struct?"""
import ctypes as cc
import uuid
from pipeline_spike import Guid, HRESULT, P, PP, TextureDesc, method, release
from vp_convert import (ContentDesc, InputViewDesc, OutputViewDesc, IID_VIDEO_DEVICE,
                        VT_CREATE_ENUMERATOR, VT_CREATE_PROCESSOR, VT_CREATE_INPUT_VIEW,
                        VT_CREATE_OUTPUT_VIEW, Rational, D3D11_VIDEO_FRAME_FORMAT_PROGRESSIVE,
                        D3D11_VIDEO_USAGE_PLAYBACK_NORMAL, D3D11_VPIV_DIMENSION_TEXTURE2D,
                        D3D11_VPOV_DIMENSION_TEXTURE2D, D3D11_CREATE_DEVICE_VIDEO_SUPPORT)
from wake_probe import wake_display


def qi(obj, iid_text):
    iid = Guid.from_buffer_copy(uuid.UUID(iid_text).bytes_le)
    out = P()
    hr = method(obj, 0, HRESULT, cc.POINTER(Guid), PP)(obj, cc.byref(iid), cc.byref(out))
    return out if hr >= 0 else None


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
    create(adapter, 0, None, D3D11_CREATE_DEVICE_VIDEO_SUPPORT, None, 0, 7, cc.byref(device),
           None, None)
    vd = qi(device, IID_VIDEO_DEVICE)
    profiles = cc.c_uint32()
    print('decoder profile count', hex(method(vd, 11, HRESULT, cc.POINTER(cc.c_uint32))(
        vd, cc.byref(profiles)) & 0xffffffff), profiles.value)
    enum = P()
    desc = ContentDesc(input_format=D3D11_VIDEO_FRAME_FORMAT_PROGRESSIVE,
                       input_rate=Rational(60, 1), input_width=1920, input_height=1080,
                       output_rate=Rational(60, 1), output_width=1920, output_height=1080,
                       usage=D3D11_VIDEO_USAGE_PLAYBACK_NORMAL)
    method(vd, VT_CREATE_ENUMERATOR, HRESULT, cc.POINTER(ContentDesc), PP)(
        vd, cc.byref(desc), cc.byref(enum))
    proc = P()
    method(vd, VT_CREATE_PROCESSOR, HRESULT, P, cc.c_uint32, PP)(vd, enum, 0, cc.byref(proc))
    ct = method(device, 5, HRESULT, cc.POINTER(TextureDesc), P, PP)
    civ = method(vd, VT_CREATE_INPUT_VIEW, HRESULT, P, P, cc.POINTER(InputViewDesc), PP)
    in_desc = InputViewDesc(four_cc=0, dimension=D3D11_VPIV_DIMENSION_TEXTURE2D,
                            mip_slice=0, array_slice=0)
    print('desc size', cc.sizeof(InputViewDesc), 'out desc size', cc.sizeof(OutputViewDesc))
    for bind in (0, 0x20, 0x28, 8, 0x220):
        tex = P()
        tdesc = TextureDesc(width=1920, height=1080, mips=1, array_size=1, format=87,
                            sample_count=1, sample_quality=0, usage=0, bind=bind,
                            cpu_access=0, misc=0)
        hr = ct(device, cc.byref(tdesc), None, cc.byref(tex))
        if hr < 0:
            print('bind %#06x texture fail %s' % (bind, hex(hr & 0xffffffff)))
            continue
        test = civ(vd, tex, enum, cc.byref(in_desc), None)
        view = P()
        made = civ(vd, tex, enum, cc.byref(in_desc), cc.byref(view))
        print('bind %#06x supported=%s create=%s' % (
            bind, hex(test & 0xffffffff), hex(made & 0xffffffff)))
        if made >= 0:
            release(view)
        release(tex)


if __name__ == '__main__':
    main()
