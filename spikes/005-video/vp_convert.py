"""S2.2: BGRA -> NV12 inside the GPU with ID3D11VideoContext::VideoProcessorBlt.

    python -u vp_convert.py --seconds 8

Acquires desktop frames as textures (S2.1), copies them into a texture we own, then
asks the video processor to write NV12 into an encoder-ready texture. No CPU pixel
work in the loop; one readback at the end compares Y against the BGRA luma.

Interfaces / vtable slots come from dxgi1_5.h, d3d11.h (mingw) and wine d3d11.idl:

    ID3D11VideoDevice   CreateVideoProcessor 4, InputView 8, OutputView 9,
                        CreateVideoProcessorEnumerator 10
    ID3D11VideoContext  SetStreamSourceRect 30, VideoProcessorBlt 53
                        (no SetOutputTarget exists in the API: the output view is
                        passed straight to Blt)
"""
import argparse
import ctypes as c
from ctypes import wintypes as w
import json
from pathlib import Path
import time

from gpu_capture import Output5
from pipeline_spike import (DxgiError, Guid, HRESULT, P, PP, TextureDesc, UINT, check, method,
                            release, stats)
from wake_probe import wake_display

IID_VIDEO_DEVICE = '10ec4d5b-975a-4689-b9e4-d0aac30fe333'
IID_VIDEO_CONTEXT = '61f21c45-3c0e-4a74-9cea-67100d9ad5e4'

VT_CREATE_PROCESSOR = 4
VT_CREATE_INPUT_VIEW = 8
VT_CREATE_OUTPUT_VIEW = 9
VT_CREATE_ENUMERATOR = 10
VT_SET_STREAM_SOURCE_RECT = 30
VT_BLIT = 53

FMT_NV12 = 103
FMT_BGRA = 87
D3D11_USAGE_DEFAULT = 0
D3D11_USAGE_STAGING = 3
D3D11_CPU_ACCESS_READ = 0x20000
D3D11_MAP_READ = 1
D3D11_BIND_RENDER_TARGET = 0x20    # video processor output views require this
D3D11_BIND_SHADER_RESOURCE = 0x8
D3D11_VIDEO_FRAME_FORMAT_PROGRESSIVE = 0   # interlaced starts at 1; picking 1 breaks view creation
D3D11_VIDEO_USAGE_PLAYBACK_NORMAL = 0
D3D11_VPIV_DIMENSION_TEXTURE2D = 1   # 0 is D3D11_VPIV_DIMENSION_UNKNOWN
D3D11_VPOV_DIMENSION_TEXTURE2D = 1   # 0 is D3D11_VPOV_DIMENSION_UNKNOWN
D3D11_CREATE_DEVICE_VIDEO_SUPPORT = 0x800


class Rational(c.Structure):
    _fields_ = [('numerator', UINT), ('denominator', UINT)]


class ContentDesc(c.Structure):
    _fields_ = [('input_format', c.c_int32), ('input_rate', Rational),
                ('input_width', UINT), ('input_height', UINT), ('output_rate', Rational),
                ('output_width', UINT), ('output_height', UINT), ('usage', c.c_int32)]


class InputViewDesc(c.Structure):
    _fields_ = [('four_cc', UINT), ('dimension', c.c_int32),
                ('mip_slice', UINT), ('array_slice', UINT)]


class OutputViewDesc(c.Structure):
    # D3D11_VIDEO_PROCESSOR_OUTPUT_VIEW_DESC has NO FourCC: {ViewDimension; union{MipSlice}}
    # (FourCC exists on the input view desc only)
    _fields_ = [('dimension', c.c_int32), ('mip_slice', UINT)]


class Rect(c.Structure):
    _fields_ = [('left', c.c_long), ('top', c.c_long), ('right', c.c_long), ('bottom', c.c_long)]


class Stream(c.Structure):
    _fields_ = [('enable', w.BOOL), ('output_index', UINT), ('input_frame', UINT),
                ('past_frames', UINT), ('future_frames', UINT),
                ('past_surfaces', PP), ('input_surface', P), ('future_surfaces', PP),
                ('past_right', PP), ('input_right', P), ('future_right', PP)]


class Mapped(c.Structure):
    _fields_ = [('data', P), ('row_pitch', UINT), ('depth_pitch', UINT)]


class Box(c.Structure):
    _fields_ = [('left', UINT), ('top', UINT), ('front', UINT),
                ('right', UINT), ('bottom', UINT), ('back', UINT)]


def qi(obj, iid_text):
    import uuid
    iid = Guid.from_buffer_copy(uuid.UUID(iid_text).bytes_le)
    out = P()
    hr = method(obj, 0, HRESULT, c.POINTER(Guid), PP)(obj, c.byref(iid), c.byref(out))
    check('QueryInterface(%s)' % iid_text, hr)
    return out


class VideoConverter:
    """BGRA texture -> NV12 texture, entirely on the GPU."""

    def __init__(self, device, context):
        self.device = device
        self.context = context
        self.video_device = qi(device, IID_VIDEO_DEVICE)
        self.video_context = qi(context, IID_VIDEO_CONTEXT)
        self.enumerator = P()
        self.processor = P()
        self.nv12 = P()
        self.input_view = P()
        self.output_view = P()
        self.key = None
        self._create_texture = method(device, 5, HRESULT, c.POINTER(TextureDesc), P, PP)
        self._copy_region = method(context, 46, None, P, UINT, UINT, UINT, UINT, P, UINT,
                                   c.POINTER(Box))
        self._map = method(context, 14, HRESULT, P, UINT, UINT, UINT, c.POINTER(Mapped))
        self._unmap = method(context, 15, None, P, UINT)
        self._create_enum = method(self.video_device, VT_CREATE_ENUMERATOR, HRESULT,
                                   c.POINTER(ContentDesc), PP)
        self._create_processor = method(self.video_device, VT_CREATE_PROCESSOR, HRESULT,
                                        P, UINT, PP)
        self._create_input_view = method(self.video_device, VT_CREATE_INPUT_VIEW, HRESULT,
                                         P, P, c.POINTER(InputViewDesc), PP)
        self._create_output_view = method(self.video_device, VT_CREATE_OUTPUT_VIEW, HRESULT,
                                          P, P, c.POINTER(OutputViewDesc), PP)
        self._set_rect = method(self.video_context, VT_SET_STREAM_SOURCE_RECT, None, P, UINT,
                                w.BOOL, c.POINTER(Rect))
        self._blit = method(self.video_context, VT_BLIT, HRESULT, P, P, UINT,
                            c.POINTER(Stream))

    def _prepare(self, width, height):
        key = (width, height)
        if key == self.key:
            return
        for attr in ('nv12', 'input_view', 'output_view', 'processor', 'enumerator'):
            handle = getattr(self, attr)
            if handle:
                release(handle)
                setattr(self, attr, P())
        desc = ContentDesc(input_format=D3D11_VIDEO_FRAME_FORMAT_PROGRESSIVE,
                           input_rate=Rational(60, 1), input_width=width, input_height=height,
                           output_rate=Rational(60, 1), output_width=width, output_height=height,
                           usage=D3D11_VIDEO_USAGE_PLAYBACK_NORMAL)
        check('CreateVideoProcessorEnumerator',
              self._create_enum(self.video_device, c.byref(desc), c.byref(self.enumerator)))
        check('CreateVideoProcessor',
              self._create_processor(self.video_device, self.enumerator, 0,
                                     c.byref(self.processor)))
        nv12_desc = TextureDesc(width=width, height=height, mips=1, array_size=1, format=FMT_NV12,
                                sample_count=1, sample_quality=0, usage=D3D11_USAGE_DEFAULT,
                                bind=D3D11_BIND_RENDER_TARGET, cpu_access=0, misc=0)
        check('CreateNV12Texture',
              self._create_texture(self.device, c.byref(nv12_desc), None, c.byref(self.nv12)))
        self.key = key
        self.width, self.height = width, height

    def blit(self, bgra_texture, width, height):
        """Convert one BGRA texture into the NV12 texture; returns elapsed ms."""
        self._prepare(width, height)
        if not self.input_view:
            in_desc = InputViewDesc(four_cc=0, dimension=D3D11_VPIV_DIMENSION_TEXTURE2D,
                                    mip_slice=0, array_slice=0)
            check('CreateVideoProcessorInputView',
                  self._create_input_view(self.video_device, bgra_texture, self.enumerator,
                                          c.byref(in_desc), c.byref(self.input_view)))
            out_desc = OutputViewDesc(dimension=D3D11_VPOV_DIMENSION_TEXTURE2D, mip_slice=0)
            check('CreateVideoProcessorOutputView',
                  self._create_output_view(self.video_device, self.nv12, self.enumerator,
                                           c.byref(out_desc), c.byref(self.output_view)))
            self._set_rect(self.video_context, self.processor, 0, True,
                           c.byref(Rect(0, 0, width, height)))
        stream = Stream(enable=True, output_index=0, input_frame=0, past_frames=0,
                        future_frames=0, past_surfaces=None, input_surface=self.input_view,
                        future_surfaces=None, past_right=None, input_right=None,
                        future_right=None)
        started = time.perf_counter()
        check('VideoProcessorBlt', self._blit(self.video_context, self.processor,
                                              self.output_view, 1, c.byref(stream)))
        return (time.perf_counter() - started) * 1000

    def read_nv12(self):
        """One-time readback: full NV12 -> Y plane mean plus a 4x4 block grid of means."""
        desc = TextureDesc(width=self.width, height=self.height, mips=1, array_size=1,
                           format=FMT_NV12, sample_count=1, sample_quality=0,
                           usage=D3D11_USAGE_STAGING, bind=0,
                           cpu_access=D3D11_CPU_ACCESS_READ, misc=0)
        staging = P()
        check('CreateStagingNV12',
              self._create_texture(self.device, c.byref(desc), None, c.byref(staging)))
        try:
            self._copy_region(self.context, staging, 0, 0, 0, 0, self.nv12, 0, None)
            mapped = Mapped()
            check('MapNV12', self._map(self.context, staging, 0, D3D11_MAP_READ, 0,
                                       c.byref(mapped)))
            try:
                y_plane = c.string_at(mapped.data, mapped.row_pitch * self.height)
                pitch = mapped.row_pitch
            finally:
                self._unmap(self.context, staging, 0)
        finally:
            release(staging)
        rows = []
        step_y, step_x = self.height // 4, self.width // 4
        for by in range(4):
            row = []
            for bx in range(4):
                total = 0
                count = 0
                for y in range(by * step_y, (by + 1) * step_y, 8):
                    line = y_plane[y * pitch + bx * step_x:(y + 1 if False else y) * pitch]
                    line = y_plane[y * pitch + bx * step_x: y * pitch + (bx + 1) * step_x]
                    total += sum(line)
                    count += len(line)
                row.append(round(total / count, 1) if count else None)
            rows.append(row)
        return {'y_mean': round(sum(y_plane) / len(y_plane), 2), 'pitch': pitch,
                'blocks_4x4': rows}

    def read_bgra_luma(self, bgra_texture):
        """Reference luma from the BGRA frame the NV12 was made from (one readback)."""
        desc = TextureDesc(width=self.width, height=self.height, mips=1, array_size=1,
                           format=FMT_BGRA, sample_count=1, sample_quality=0,
                           usage=D3D11_USAGE_STAGING, bind=0, cpu_access=D3D11_CPU_ACCESS_READ,
                           misc=0)
        staging = P()
        check('CreateStagingBGRA',
              self._create_texture(self.device, c.byref(desc), None, c.byref(staging)))
        try:
            self._copy_region(self.context, staging, 0, 0, 0, 0, bgra_texture, 0, None)
            mapped = Mapped()
            check('MapBGRA', self._map(self.context, staging, 0, D3D11_MAP_READ, 0,
                                       c.byref(mapped)))
            try:
                raw = c.string_at(mapped.data, mapped.row_pitch * self.height)
                pitch = mapped.row_pitch
            finally:
                self._unmap(self.context, staging, 0)
        finally:
            release(staging)
        total = 0
        count = 0
        for y in range(0, self.height, 8):
            line = raw[y * pitch: y * pitch + self.width * 4]
            for i in range(0, len(line), 16):
                b, g, r = line[i], line[i + 1], line[i + 2]
                total += 0.114 * b + 0.587 * g + 0.299 * r
                count += 1
        return round(total / count, 2)

    def close(self):
        for attr in ('nv12', 'input_view', 'output_view', 'processor', 'enumerator',
                     'video_context', 'video_device'):
            handle = getattr(self, attr)
            if handle:
                release(handle)
                setattr(self, attr, P())


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--seconds', type=float, default=8.0)
    ap.add_argument('--output', type=int, default=None)
    ap.add_argument('--json', default=None)
    args = ap.parse_args()

    idle_before, _ = wake_display()
    # NV12 texture creation and video processing need a device made with
    # D3D11_CREATE_DEVICE_VIDEO_SUPPORT (0x800); without it CreateTexture2D(NV12)
    # returns E_INVALIDARG.
    cap = Output5([FMT_BGRA], copy_frame=True, output_index=args.output,
                  device_flags=D3D11_CREATE_DEVICE_VIDEO_SUPPORT,
                  own_bind=D3D11_BIND_RENDER_TARGET)
    print('capture %s via %s idle_before=%.0fs' % (cap.output_name, cap.interface, idle_before),
          flush=True)

    first = None
    for _ in range(300):
        first = cap.grab(timeout_ms=100)
        if first and cap.own:
            break
    if not first:
        raise SystemExit('no frame: nothing is redrawing on the captured desktop'
                         ' (run tools/anim_window.py)')
    width, height = cap.own_key[0], cap.own_key[1]
    conv = VideoConverter(cap.device, cap.context)

    blits, cpus, waits = [], [], []
    started = time.perf_counter()
    frames = 0
    try:
        while time.perf_counter() - started < args.seconds:
            frame = cap.grab(timeout_ms=100)
            if frame is None:
                continue
            cpu0 = time.process_time()
            blits.append(conv.blit(cap.own, width, height))
            cpus.append((time.process_time() - cpu0) * 1000)
            waits.append(frame['wait_ms'])
            frames += 1
        elapsed = time.perf_counter() - started
        nv12 = conv.read_nv12()
        reference = conv.read_bgra_luma(cap.own)
    finally:
        conv.close()
        cap.close()

    report = {
        'output': cap.output_name,
        'geometry': '%dx%d' % (width, height),
        'conversion': 'ID3D11VideoContext::VideoProcessorBlt BGRA -> NV12',
        'frames': frames,
        'seconds': round(elapsed, 2),
        'fps': round(frames / elapsed, 2) if elapsed else None,
        'blit_ms': stats(blits),
        'cpu_per_frame_ms': stats(cpus),
        'cpu_total_ms': round(sum(cpus), 1),
        'cpu_pct_of_one_core': round(sum(cpus) / 10 / elapsed, 2) if elapsed else None,
        'nv12_map_ms': None,
        'nv12_y_mean': nv12['y_mean'],
        'bgra_luma_mean': reference,
        'y_minus_reference': round(nv12['y_mean'] - reference, 2),
        'nv12_blocks_4x4': nv12['blocks_4x4'],
    }
    print(json.dumps(report, ensure_ascii=False, indent=2))
    if args.json:
        Path(args.json).write_text(json.dumps(report, ensure_ascii=False, indent=2),
                                   encoding='utf-8')
    ok = frames >= 10 and (report['fps'] or 0) >= 55 and abs(report['y_minus_reference']) < 12
    return 0 if ok else 1


if __name__ == '__main__':
    raise SystemExit(main())
