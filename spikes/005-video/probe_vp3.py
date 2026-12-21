"""Probe #3: verify each video-device call in isolation and dump processor caps."""
import ctypes as cc
import uuid
from pipeline_spike import Guid, HRESULT, P, PP, TextureDesc, method, release
from wake_probe import wake_display

IID_VIDEO_DEVICE = '10ec4d5b-975a-4689-b9e4-d0aac30fe333'
D3D11_CREATE_DEVICE_VIDEO_SUPPORT = 0x800


class Rational(cc.Structure):
    _fields_ = [('numerator', cc.c_uint32), ('denominator', cc.c_uint32)]


class ContentDesc(cc.Structure):
    _fields_ = [('input_format', cc.c_int32), ('input_rate', Rational),
                ('input_width', cc.c_uint32), ('input_height', cc.c_uint32),
                ('output_rate', Rational), ('output_width', cc.c_uint32),
                ('output_height', cc.c_uint32), ('usage', cc.c_int32)]


class Caps(cc.Structure):
    _fields_ = [('device_caps', cc.c_uint32), ('feature_caps', cc.c_uint32),
                ('filter_caps', cc.c_uint32), ('input_format_caps', cc.c_uint32),
                ('auto_stream_caps', cc.c_uint32), ('stereo_caps', cc.c_uint32),
                ('rate_conversion_caps', cc.c_uint32), ('max_input_streams', cc.c_uint32),
                ('max_stream_states', cc.c_uint32)]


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
    print('device', hex(create(adapter, 0, None, D3D11_CREATE_DEVICE_VIDEO_SUPPORT, None, 0, 7,
                               cc.byref(device), None, None) & 0xffffffff))
    vd = P()
    hr = method(device, 0, HRESULT, cc.POINTER(Guid), PP)(
        device, cc.byref(Guid.from_buffer_copy(uuid.UUID(IID_VIDEO_DEVICE).bytes_le)),
        cc.byref(vd))
    print('QI ID3D11VideoDevice', hex(hr & 0xffffffff), 'ptr', bool(vd.value))

    enum = P()
    desc = ContentDesc(input_format=0, input_rate=Rational(60, 1), input_width=1920,
                       input_height=1080, output_rate=Rational(60, 1), output_width=1920,
                       output_height=1080, usage=0)
    hr = method(vd, 10, HRESULT, cc.POINTER(ContentDesc), PP)(vd, cc.byref(desc),
                                                              cc.byref(enum))
    print('CreateVideoProcessorEnumerator', hex(hr & 0xffffffff), 'ptr', bool(enum.value))

    caps = Caps()
    hr = method(enum, 9, HRESULT, cc.POINTER(Caps))(enum, cc.byref(caps))
    print('GetVideoProcessorCaps', hex(hr & 0xffffffff),
          'device_caps', hex(caps.device_caps), 'features', hex(caps.feature_caps),
          'input_formats', hex(caps.input_format_caps), 'max_streams', caps.max_input_streams,
          'rate_caps', caps.rate_conversion_caps)

    proc = P()
    hr = method(vd, 4, HRESULT, P, cc.c_uint32, PP)(vd, enum, 0, cc.byref(proc))
    print('CreateVideoProcessor', hex(hr & 0xffffffff), 'ptr', bool(proc.value))

    ct = method(device, 5, HRESULT, cc.POINTER(TextureDesc), P, PP)
    for label, fmt, bind in (('bgra-rt', 87, 0x20), ('bgra-srv', 87, 0x8),
                             ('bgra-none', 87, 0), ('nv12-srv', 103, 0x8)):
        tex = P()
        tdesc = TextureDesc(width=1920, height=1080, mips=1, array_size=1, format=fmt,
                            sample_count=1, sample_quality=0, usage=0, bind=bind,
                            cpu_access=0, misc=0)
        print(' texture', label, hex(ct(device, cc.byref(tdesc), None, cc.byref(tex)) & 0xffffffff))
        if tex.value:
            release(tex)


if __name__ == '__main__':
    main()
