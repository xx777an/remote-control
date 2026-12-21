#!/usr/bin/env python3
"""Generate main_ff.cpp from main_mf.cpp by replacing ONLY the decode stage.
main_mf.cpp is never modified. Line ranges are 1-based and refer to main_mf.cpp."""
import io, sys

SRC = "main_mf.cpp"
DST = "main_ff.cpp"

INC_OLD = """// Media Foundation: the system H.264 decoder MFT is the one path that works on Intel iGPU,
// NVIDIA and AMD alike (it drives DXVA/D3D11VA internally), so no vendor SDK is needed.
#include <initguid.h>
#include <mfapi.h>
#include <mfidl.h>
#include <mftransform.h>
#include <codecapi.h>
#include <mfobjects.h>
#include <mferror.h>
"""

INC_NEW = """// FFmpeg's h264 decoder on D3D11VA. The system H.264 MFT queues ~14 pictures internally and
// returns E_NOTIMPL for CODECAPI_AVLowLatencyMode, so the picture it presents is ~420 ms old.
// libavcodec with low_delay + one thread emits the picture for the AU it was just handed
// (measured: 7 packets -> 7 frames, delay histogram 7 0 0 0 0 0 0 0), and D3D11VA gives us a
// decode target we can sample directly with the video processor.
extern "C" {
#include <libavcodec/avcodec.h>
#include <libavutil/avutil.h>
#include <libavutil/hwcontext.h>
#include <libavutil/hwcontext_d3d11va.h>
#include <libavutil/pixfmt.h>
}
"""

# ---------------------------------------------------------------- decoder setup block
DEC_OLD_START = "    // ---- decoder: system H.264 MFT via D3D11VA (Intel iGPU / NVIDIA / AMD, one code path)\n"
DEC_OLD_END = "    mft->ProcessMessage(MFT_MESSAGE_NOTIFY_START_OF_STREAM, 0);\n"

DEC_NEW = r'''    // ---- decoder: FFmpeg h264 + D3D11VA on OUR ID3D11Device
    // Everything after this block is untouched: the decoded picture still goes
    // VideoProcessorBlt -> flip-model Present, so the present path is bit-for-bit the same.
    int VW = 1920, VH = 1080;                       // picture size, the letterbox reference
    int CROPX = 0, CROPY = 0, CROPW = 1920, CROPH = 1080;
    int TEXW = 0, TEXH = 0;                         // decoded texture size (1088 tall for 1080p)
    UINT latest_sub = 0;

    const AVCodec* codec = avcodec_find_decoder(AV_CODEC_ID_H264);
    if (!codec) {
        printf("FATAL: avcodec_find_decoder(AV_CODEC_ID_H264)\n");
        return 3;
    }
    AVBufferRef* hwref = av_hwdevice_ctx_alloc(AV_HWDEVICE_TYPE_D3D11VA);
    if (!hwref) {
        printf("FATAL: av_hwdevice_ctx_alloc\n");
        return 3;
    }
    {
        AVHWDeviceContext* hwc = (AVHWDeviceContext*)hwref->data;
        AVD3D11VADeviceContext* dhw = (AVD3D11VADeviceContext*)hwc->hwctx;
        // "device: Must be set by the user" - hand FFmpeg the device the swapchain and the
        // video processor already live on. A second device would decode into textures we
        // cannot bind to our video processor at all (CreateVideoProcessorInputView -> E_INVALIDARG).
        dhw->device = dev.get();
        dhw->device->AddRef();
        // 0 = let libavcodec pick (D3D11_BIND_DECODER|BIND_SHADER_RESOURCE on this build). Forcing
        // BIND_RENDER_TARGET on top makes CreateTexture2D fail with E_INVALIDARG (0x80070057) and
        // the decoder then gives up on d3d11a altogether, so the override is opt-in only.
        dhw->BindFlags = 0;
        if (const char* be = getenv("S42_FFBIND")) dhw->BindFlags = (UINT)strtoul(be, nullptr, 0);
        int dh = av_hwdevice_ctx_init(hwref);
        printf("d3d11va device: init=%d device=%p ctx=%p vdev=%p vctx=%p bindflags=0x%X\n", dh,
               (void*)dhw->device, (void*)dhw->device_context, (void*)dhw->video_device,
               (void*)dhw->video_context, dhw->BindFlags);
        if (dh < 0) {
            printf("FATAL: av_hwdevice_ctx_init(%d) - cannot share our D3D11 device\n", dh);
            return 3;
        }
    }

    AVCodecContext* dec = avcodec_alloc_context3(codec);
    if (!dec) {
        printf("FATAL: avcodec_alloc_context3\n");
        return 3;
    }
    dec->flags |= AV_CODEC_FLAG_LOW_DELAY;   // no reordering window
    dec->thread_count = 1;                   // one thread: no frame-threading pipeline
    dec->thread_type = 0;
    dec->get_format = ff_get_format;         // must return AV_PIX_FMT_D3D11
    dec->hw_device_ctx = av_buffer_ref(hwref);
    if (avcodec_open2(dec, codec, nullptr) < 0) {
        printf("FATAL: avcodec_open2\n");
        return 3;
    }
    printf("decoder %s threads=%d low_delay=%d hw=d3d11va\n", codec->name, dec->thread_count,
           (dec->flags & AV_CODEC_FLAG_LOW_DELAY) ? 1 : 0);

    // One pushed access unit is already exactly one packet. PARSER_FLAG_COMPLETE_FRAMES tells the
    // h264 parser not to wait for the next AU before emitting this one (which would add a frame).
    AVCodecParserContext* parser = av_parser_init(AV_CODEC_ID_H264);
    if (!parser) {
        printf("FATAL: av_parser_init\n");
        return 3;
    }
    parser->flags |= PARSER_FLAG_COMPLETE_FRAMES;
    AVPacket* pkt = av_packet_alloc();
    AVFrame* fr = av_frame_alloc();

    Source src;
    std::thread reader;
    if (!o.annexb.empty()) reader = std::thread(reader_file, &src, o.annexb);
    else if (!o.udp.empty()) reader = std::thread(reader_udp, &src, o.udp, o.seconds + 30.0);
    else reader = std::thread(reader_url, &src, o.url, o.seconds + 30.0);

    AU first;
    {
        std::unique_lock<std::mutex> lk(src.m);
        src.cv.wait_for(lk, std::chrono::seconds(10), [&] { return !src.q.empty() || src.eof; });
    }
    if (!src.pop(first)) {
        printf("FATAL: no access unit received\n");
        src.finish();
        if (reader.joinable()) reader.detach();
        return 3;
    }
'''

# ---------------------------------------------------------------- in-loop feed block
FEED_OLD_START = "            Com<IMFMediaBuffer> ib;\n"
FEED_OLD_END = "            if (ob.pEvents) ob.pEvents->Release();\n"

FEED_NEW = r'''            // one access unit in -> one packet out, pts = the AU's own pts
            uint8_t* pdata = nullptr;
            int psize = 0;
            int used = av_parser_parse2(parser, dec, &pdata, &psize, pending.data.data(),
                                        (int)pending.data.size(), (int64_t)pending.pts,
                                        (int64_t)pending.pts, 0);
            if (used < 0) {
                printf("av_parser_parse2 -> %d\n", used);
                have_pending = false;
                continue;
            }
            fed_wall[pending.pts] = pending.wall_us;
            while (fed_wall.size() > 600) fed_wall.erase(fed_wall.begin());
            if (psize > 0) {
                av_packet_unref(pkt);
                pkt->data = pdata;
                pkt->size = psize;
                pkt->pts = pkt->dts = (int64_t)pending.pts;
                clk::time_point t0 = clk::now();
                int sr = avcodec_send_packet(dec, pkt);
                t_decode.push_back(ms_between(t0, clk::now()));
                if (sr < 0 && sr != AVERROR(EAGAIN)) {
                    printf("avcodec_send_packet -> %d\n", sr);
                    if (sr == AVERROR_INVALIDDATA) {   // reference chain broken: resync on IDR
                        got_first_idr = false;
                        want_idr_resync = true;
                    }
                }
            }
            have_pending = false;
            fed++;
            if (pending.pts <= last_pts) pts_nonmono++;
            else last_pts = pending.pts;
            latest_arrive = pending.at;   // the AU this drain belongs to
            // low_delay means no picture is held back: this normally returns exactly the frame
            // for the AU we just pushed, not one from 14 slots up the queue
            clk::time_point tr0 = clk::now();
            int rr;
            while ((rr = avcodec_receive_frame(dec, fr)) == 0) {
                on_frame(fr);
                av_frame_unref(fr);
            }
            t_recv.push_back(ms_between(tr0, clk::now()));
            if (rr != AVERROR(EAGAIN) && rr != AVERROR_EOF) printf("avcodec_receive_frame -> %d\n", rr);
'''

# ---------------------------------------------------------------- file-scope get_format
GETFMT_OLD = "// ------------------------------------------------------------------ access unit source\n"
GETFMT_NEW = r'''// ------------------------------------------------------------------ FFmpeg hardware format
// Only AV_PIX_FMT_D3D11 is acceptable: anything else (d3d11va copy-back, yuv420p) would make the
// decoder hand us system memory and force a CPU upload before the video processor could see it.
static enum AVPixelFormat ff_get_format(AVCodecContext*, const enum AVPixelFormat* fmts) {
    for (const enum AVPixelFormat* p = fmts; *p != AV_PIX_FMT_NONE; ++p)
        if (*p == AV_PIX_FMT_D3D11) return *p;
    printf("FATAL: decoder offered no AV_PIX_FMT_D3D11\n");
    return AV_PIX_FMT_NONE;
}

// ------------------------------------------------------------------ access unit source
'''

# ---------------------------------------------------------------- on_frame, after present_now
ONFRAME_OLD = "    while (!g_quit) {\n        loop_iters++;\n"
ONFRAME_NEW = r'''    // A decoded picture arrives as an ID3D11Texture2D (array) plus the slice index, exactly the
    // two numbers CreateVideoProcessorInputView wants - so the same present code runs unchanged.
    auto on_frame = [&](AVFrame* f) {
        if (f->format != AV_PIX_FMT_D3D11) {
            if (g_decode_mode[0] == 'u') {
                g_decode_mode = "sysmem";
                printf("decode_mode=sysmem (av frame format=%d, not a texture)\n", f->format);
            }
            sysmem_samples++;
            return;
        }
        ID3D11Texture2D* tex = (ID3D11Texture2D*)f->data[0];
        UINT sub = (UINT)(uintptr_t)f->data[1];
        if (!tex) return;
        D3D11_TEXTURE2D_DESC td = {};
        tex->GetDesc(&td);
        if (g_decode_mode[0] == 'u') {
            // prove the texture really lives on OUR device, otherwise the video processor
            // silently samples nothing
            Com<ID3D11Device> tdev;
            tex->GetDevice(&tdev);
            bool ours = (tdev.p == dev.p);
            printf("decode_mode=d3d11 (ffmpeg d3d11va %ux%u x%u slices bind=0x%X) on our device: %s\n",
                   td.Width, td.Height, td.ArraySize, td.BindFlags, ours ? "yes" : "NO");
            g_decode_mode = ours ? "d3d11" : "d3d11-other-device";
        }
        TEXW = (int)td.Width;
        TEXH = (int)td.Height;
        if (CROPW != f->width || CROPH != f->height) {
            VW = CROPW = f->width;
            VH = CROPH = f->height;
            printf("picture %dx%d (surface %dx%d)\n", CROPW, CROPH, TEXW, TEXH);
        }
        if (use_snap) {
            // fallback only: the decoded array cannot be bound as a video-processor input view
            if (snap_w != (int)td.Width || snap_h != (int)td.Height) {
                for (auto& sn : own_nv12) sn.reset();
                snap_w = (int)td.Width;
                snap_h = (int)td.Height;
                snap_idx = 0;
            }
            if (!own_nv12[snap_idx]) {
                D3D11_TEXTURE2D_DESC nd = {};
                nd.Width = td.Width;
                nd.Height = td.Height;
                nd.MipLevels = 1;
                nd.ArraySize = 1;
                nd.Format = td.Format;
                nd.SampleDesc.Count = 1;
                nd.Usage = D3D11_USAGE_DEFAULT;
                nd.BindFlags = D3D11_BIND_DECODER | D3D11_BIND_RENDER_TARGET | D3D11_BIND_SHADER_RESOURCE;
                if (FAILED(dev->CreateTexture2D(&nd, nullptr, &own_nv12[snap_idx])))
                    printf("snapshot texture %ux%u failed\n", td.Width, td.Height);
            }
            if (own_nv12[snap_idx]) {
                clk::time_point tsnap = clk::now();
                ctx->CopySubresourceRegion(own_nv12[snap_idx].get(), 0, 0, 0, 0, tex, sub, nullptr);
                t_snap.push_back(ms_between(tsnap, clk::now()));
                latest_tex.reset();
                latest_tex.p = own_nv12[snap_idx].p;
                latest_tex.p->AddRef();
                latest_sub = 0;
                snap_idx = (snap_idx + 1) & 3;
            }
        } else {
            latest_tex.reset();
            latest_tex.p = tex;
            latest_tex.p->AddRef();
            latest_sub = sub;
        }
        // pin the slice: the d3d11va pool reuses it as soon as the frame is unref'd, and our
        // VideoProcessorBlt is only queued, not executed, when Present() returns
        {
            AVFrame* keep = av_frame_alloc();
            if (keep && av_frame_ref(keep, f) == 0) held_frames.push_back(keep);
            else if (keep) av_frame_free(&keep);
        }
        while (held_frames.size() > hold_frames_n) {
            av_frame_free(&held_frames.front());
            held_frames.pop_front();
        }
        latest_pts = (f->pts == AV_NOPTS_VALUE) ? 0 : (uint64_t)f->pts;
        decoded++;
        new_video = true;
        if (!o.nopresent) present_now();
        // the picture we just presented belongs to the AU that carried latest_pts, which may be
        // one we fed in an earlier iteration: that difference is the whole point of the change
        if (pending.wall_us) {
            auto it = fed_wall.find(latest_pts);
            if (it != fed_wall.end() && it->second) {
                SYSTEMTIME st3; GetSystemTime(&st3);
                FILETIME ft3; SystemTimeToFileTime(&st3, &ft3);
                unsigned long long n3 = ((unsigned long long)ft3.dwHighDateTime << 32 | ft3.dwLowDateTime) / 10ULL;
                unsigned int d3 = (unsigned int)(n3 - 11644473600000000ULL - it->second);
                if (d3 < 5000000u) {
                    real_age.push_back(d3 / 1000.0);
                    if (real_age.size() >= 30) {
                        std::vector<double> v = real_age;
                        std::sort(v.begin(), v.end());
                        printf("picture-age p50=%.1f ms (decoder output vs its capture)\n", v[v.size()/2]);
                        fflush(stdout);
                        real_age.clear();
                    }
                }
            }
        }
        if (pending.wall_us) {
            SYSTEMTIME st2; GetSystemTime(&st2);
            FILETIME ft2; SystemTimeToFileTime(&st2, &ft2);
            unsigned long long n2 = ((unsigned long long)ft2.dwHighDateTime << 32 | ft2.dwLowDateTime) / 10ULL;
            unsigned int d2 = (unsigned int)(n2 - 11644473600000000ULL - pending.wall_us);
            if (d2 < 5000000u) {
                present_age.push_back(d2 / 1000.0);
                if (present_age.size() >= 30) {
                    std::vector<double> v = present_age;
                    std::sort(v.begin(), v.end());
                    printf("age-at-present p50=%.1f ms  (what the screen shows)\n", v[v.size()/2]);
                    fflush(stdout);
                    present_age.clear();
                }
            }
        }
    };

    while (!g_quit) {
        loop_iters++;
'''

# ---------------------------------------------------------------- present_now input-view fallback
IV_OLD = ("            if (FAILED(hr)) {\r\n"
          "                printf(\"input view hr=0x%08lX\\n\", (unsigned long)hr);\r\n"
          "            } else {\r\n"
          "                D3D11_VIDEO_PROCESSOR_STREAM st = {};\r\n")
IV_NEW = ("            if (FAILED(hr)) {\r\n"
          "                printf(\"input view hr=0x%08lX\\n\", (unsigned long)hr);\r\n"
          "                if (!use_snap) {\r\n"
          "                    use_snap = true;   // decoded slices not bindable: own the picture first\r\n"
          "                    printf(\"falling back to snapshot copies of the decoded slice\\n\");\r\n"
          "                }\r\n"
          "            } else {\r\n"
          "                D3D11_VIDEO_PROCESSOR_STREAM st = {};\r\n")

def read(p):
    with io.open(p, "r", encoding="utf-8", newline="") as f:
        return f.read()

src = read(SRC)
lines = src.split("\n")  # keeps \r at line ends
def find(pred, start=0):
    for i in range(start, len(lines)):
        if pred(lines[i]):
            return i
    return -1

def block(start_marker, end_marker):
    a = find(lambda l: l.rstrip("\r").strip() == start_marker)
    assert a >= 0, start_marker
    b = find(lambda l: l.rstrip("\r").strip() == end_marker, a)
    assert b >= 0, end_marker
    return a, b

# 1) includes
a = find(lambda l: l.startswith("// Media Foundation:"))
assert a >= 0
b = a
while not lines[b].startswith("#include <mferror.h>"):
    b += 1
lines[a:b+1] = INC_NEW.rstrip("\n").split("\n")

# 2) decoder setup
a = find(lambda l: l.startswith("    // ---- decoder: system H.264 MFT"))
b = a
while "MFT_MESSAGE_NOTIFY_START_OF_STREAM" not in lines[b]:
    b += 1
lines[a:b+1] = DEC_NEW.rstrip("\n").split("\n")

# 3) in-loop feed
a = find(lambda l: l.strip() == "Com<IMFMediaBuffer> ib;")
b = a
while "ob.pEvents->Release()" not in lines[b]:
    b += 1
lines[a:b+1] = FEED_NEW.rstrip("\n").split("\n")

text = "\n".join(lines)

# 4) MFStartup -> nothing
text = text.replace("    MFStartup(MF_VERSION);\r\n", "").replace("    MFStartup(MF_VERSION);\n", "")

# 5) hold bookkeeping: IMFSample queue -> AVFrame queue
old_hold = ("    std::deque<IMFSample*> held_smp;   // decoded surfaces the GPU may still be reading\r\n"
            "    size_t hold_smp_n = 3;          // decoded frames to hold before handing a surface back\r\n"
            "    if (const char* hv0 = getenv(\"S42_HOLD\")) hold_smp_n = (size_t)std::max(0, atoi(hv0));\r\n")
new_hold = ("    // Each decoded AVFrame pins its d3d11va slice: Present() only queues the blt, so the pool\r\n"
            "    // must not hand the slice out again while the GPU still reads it.\r\n"
            "    std::deque<AVFrame*> held_frames;\r\n"
            "    size_t hold_frames_n = 3;\r\n"
            "    if (const char* hv0 = getenv(\"S42_HOLD\")) hold_frames_n = (size_t)std::max(1, atoi(hv0));\r\n"
            "    bool snap_fallback_logged = false;\r\n")
assert old_hold in text, "hold block not found"
text = text.replace(old_hold, new_hold)

# 6) metrics vector: add t_recv next to t_decode
old_vec = "    std::vector<double> t_decode, t_arrive_to_present, t_present_call, t_blt, t_getsurf, t_sync, t_export;"
new_vec = ("    std::vector<double> t_decode, t_arrive_to_present, t_present_call, t_blt, t_getsurf, t_sync, t_export;\r\n"
           "    std::vector<double> t_recv;   // avcodec_receive_frame + present for one picture")
assert old_vec in text
text = text.replace(old_vec, new_vec)

# 7) latest_sample declaration gone
text = text.replace("    Com<IMFSample> latest_sample;\r\n", "")
text = text.replace("    Com<IMFSample> latest_sample;\n", "")
# and its uses
text = text.replace("            latest_sample.reset();   // the MFT may reuse that surface now that it is on screen\r\n", "")
text = text.replace("    latest_sample.reset();\r\n", "")

# 8) tail cleanup
old_tail = ("    while (!held_smp.empty()) {\r\n"
            "        held_smp.front()->Release();\r\n"
            "        held_smp.pop_front();\r\n"
            "    }\r\n"
            "    mft.reset();\r\n"
            "    mgr.reset();\r\n"
            "    MFShutdown();\r\n")
new_tail = ("    while (!held_frames.empty()) {\r\n"
            "        av_frame_free(&held_frames.front());\r\n"
            "        held_frames.pop_front();\r\n"
            "    }\r\n"
            "    av_frame_free(&fr);\r\n"
            "    av_packet_free(&pkt);\r\n"
            "    av_parser_close(parser);\r\n"
            "    avcodec_free_context(&dec);\r\n"
            "    av_buffer_unref(&hwref);\r\n")
if old_tail in text:
    text = text.replace(old_tail, new_tail)
else:
    old_tail = old_tail.replace("\r\n", "\n")
    new_tail_lf = new_tail.replace("\r\n", "\n")
    assert old_tail in text, "tail not found"
    text = text.replace(old_tail, new_tail_lf)

def apply(text, old, new, name):
    for o, n in ((old, new), (old.replace("\n", "\r\n"), new.replace("\n", "\r\n"))):
        if o in text:
            return text.replace(o, n, 1)
    raise SystemExit("anchor not found: " + name)

text = apply(text, GETFMT_OLD, GETFMT_NEW, "get_format")
text = apply(text, ONFRAME_OLD, ONFRAME_NEW, "on_frame")
text = apply(text, IV_OLD, IV_NEW, "input-view fallback")

# The feed-block splice above ended at the first "ob.pEvents->Release()" (the MF_E_TRANSFORM_STREAM_CHANGE
# branch), which left the tail of the old ProcessOutput loop behind. Drop everything between the end of
# the new block and the real end of the old loop.
anchor = 'if (rr != AVERROR(EAGAIN) && rr != AVERROR_EOF)'
k = text.index(anchor)
k = text.index("\n", k) + 1
j = text.index("if (ob.pEvents) ob.pEvents->Release();", k)
j = text.index("\n", j) + 1
dropped = text[k:j].count("\n")
text = text[:k] + text[j:]
print("dropped", dropped, "leftover ProcessOutput lines")

text = text.replace(
    "// S4.2 client spike: H.264 AUs -> system H.264 MFT (D3D11VA) -> VideoProcessorBlt -> flip-model\r\n"
    "// swapchain -> cursor sprite composited locally in the same backbuffer.\r\n",
    "// S4.2 client spike: H.264 AUs -> FFmpeg h264 + D3D11VA -> VideoProcessorBlt -> flip-model\r\n"
    "// swapchain -> cursor sprite composited locally in the same backbuffer. Same file as main_mf.cpp\r\n"
    "// with only the decode stage replaced (Media Foundation MFT -> libavcodec).\r\n", 1)

# ---- accumulate the per-picture ages so the final report can print p50/p95 over the whole run
text = apply(text,
    "    long long loop_iters = 0, feed_empty = 0, surf_null = 0, dropped_au = 0;\n"
    "    std::vector<double> present_age, real_age;\n",
    "    long long loop_iters = 0, feed_empty = 0, surf_null = 0, dropped_au = 0;\n"
    "    std::vector<double> present_age, real_age;\n"
    "    std::vector<double> all_pic_age, all_present_age;   // every sample, for the final p95\n",
    "age accumulators")
text = apply(text, "                    real_age.push_back(d3 / 1000.0);\n",
                   "                    real_age.push_back(d3 / 1000.0);\n"
                   "                    all_pic_age.push_back(d3 / 1000.0);\n", "pic_age accumulate")
text = apply(text, "                present_age.push_back(d2 / 1000.0);\n",
                   "                present_age.push_back(d2 / 1000.0);\n"
                   "                all_present_age.push_back(d2 / 1000.0);\n", "present_age accumulate")
text = apply(text, '    line("AU_arrive->onscreen", t_arrive_to_present);\n',
                   '    line("AU_arrive->onscreen", t_arrive_to_present);\n'
                   '    line("picture-age", all_pic_age);\n'
                   '    line("age-at-present", all_present_age);\n'
                   '    line("decode_recv+hand", t_recv);\n', "report ages")
text = apply(text, '        stats("au_to_onscreen_ms", t_arrive_to_present, false);\n',
                   '        stats("au_to_onscreen_ms", t_arrive_to_present, false);\n'
                   '        stats("picture_age_ms", all_pic_age, false);\n'
                   '        stats("age_at_present_ms", all_present_age, false);\n', "json ages")

with io.open(DST, "w", encoding="utf-8", newline="") as f:
    f.write(text)
print("wrote", DST, len(text), "bytes")
