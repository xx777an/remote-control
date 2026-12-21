#include <deque>
#include <algorithm>
#pragma once
#include "capture_convert.hpp"
#include "hdr_convert.hpp"
// The internal LAN build uses the same captured D3D11 adapter for NVENC/AMF.
// No user desktop pixels are read back into system memory.
#include <d3dcompiler.h>
extern "C" {
#include <libavcodec/avcodec.h>
#include <libavutil/hwcontext.h>
#include <libavutil/hwcontext_d3d11va.h>
#include <libavutil/opt.h>
#include <libavutil/mastering_display_metadata.h>
}

static void nvenc_log(void*, int level, const char* message, va_list args) {
    if (level <= AV_LOG_WARNING) vfprintf(stdout, message, args);
}

struct NvencTrial {
    AVBufferRef *device = nullptr, *frames = nullptr;
    AVCodecContext* codec = nullptr;
    AVFrame* frame = nullptr;
    AVPacket* packet = nullptr;
    ~NvencTrial() { reset(); }
    // Tear the session down without destroying the object: a capture that reports a different
    // size than the pre-session probe has to rebuild the encoder at the real size.
    void reset() {
        av_packet_free(&packet);
        av_frame_free(&frame);
        avcodec_free_context(&codec);
        av_buffer_unref(&frames);
        av_buffer_unref(&device);
    }

    bool hdr = false;
    float meta_min = 0.05f, meta_max = 1000.0f, meta_max_full = 400.0f;
    float prim_r[2] = {0.708f, 0.292f}, prim_g[2] = {0.170f, 0.797f};
    float prim_b[2] = {0.131f, 0.046f}, white_pt[2] = {0.3127f, 0.3290f};

    int open(ID3D11Device* d3d, int w, int h, int fps, int kbps, bool amd=false, bool use_hdr=false,
             float min_lum=0.05f, float max_lum=1000.0f, float max_full=400.0f,
             const float* pr=nullptr, const float* pg=nullptr, const float* pb=nullptr,
             const float* wp=nullptr, const char* vcodec="h264") {
        hdr = use_hdr; meta_min = min_lum; meta_max = max_lum; meta_max_full = max_full;
        if (pr) for (int i=0;i<2;++i) prim_r[i]=pr[i];
        if (pg) for (int i=0;i<2;++i) prim_g[i]=pg[i];
        if (pb) for (int i=0;i<2;++i) prim_b[i]=pb[i];
        if (wp) for (int i=0;i<2;++i) white_pt[i]=wp[i];
        const bool av1 = vcodec && std::string(vcodec) == "av1";
        const bool hevc = hdr || (vcodec && std::string(vcodec) == "hevc");
        const char* enc_name = amd ? (av1 ? "av1_amf" : (hevc ? "hevc_amf" : "h264_amf"))
                                   : (av1 ? "av1_nvenc" : (hevc ? "hevc_nvenc" : "h264_nvenc"));
        auto* encoder = avcodec_find_encoder_by_name(enc_name);
        if (!encoder) return AVERROR_ENCODER_NOT_FOUND;
        device = av_hwdevice_ctx_alloc(AV_HWDEVICE_TYPE_D3D11VA);
        if (!device) return AVERROR(ENOMEM);
        auto* device_info = reinterpret_cast<AVHWDeviceContext*>(device->data);
        auto* d3d_info = static_cast<AVD3D11VADeviceContext*>(device_info->hwctx);
        d3d->AddRef();
        d3d_info->device = d3d;
        int r = av_hwdevice_ctx_init(device);
        if (r < 0) return r;
        frames = av_hwframe_ctx_alloc(device);
        if (!frames) return AVERROR(ENOMEM);
        auto* pool = reinterpret_cast<AVHWFramesContext*>(frames->data);
        pool->format = AV_PIX_FMT_D3D11;
        pool->sw_format = hdr ? AV_PIX_FMT_P010 : AV_PIX_FMT_BGRA;
        pool->width = w;
        pool->height = h;
        if ((r = av_hwframe_ctx_init(frames)) < 0) return r;
        codec = avcodec_alloc_context3(encoder);
        frame = av_frame_alloc();
        packet = av_packet_alloc();
        if (!codec || !frame || !packet) return AVERROR(ENOMEM);
        codec->hw_frames_ctx = av_buffer_ref(frames);
        if (!codec->hw_frames_ctx) return AVERROR(ENOMEM);
        codec->width = w;
        codec->height = h;
        codec->pix_fmt = AV_PIX_FMT_D3D11;
        codec->time_base = {1, 90000};
        codec->framerate = {fps, 1};
        codec->max_b_frames = 0;
        codec->gop_size = fps * 10;
        codec->bit_rate = codec->rc_max_rate = int64_t(kbps) * 1000;
        // A keyframe of a full desktop is far larger than one P-frame. With a VBV of only
        // a few frames (~0.44 Mbit at 144 fps) every I-frame gets quantised down to nothing,
        // and an unchanging desktop is nothing but I-frames -> the picture looks blurred
        // until something moves. A quarter second of budget leaves room for a sharp I-frame;
        // frames are still emitted on arrival (zerolatency, delay 0), so this adds no delay.
        codec->rc_buffer_size = std::max<int64_t>(int64_t(kbps) * 1000 / 4, 64000);
        if (hdr) {
            codec->color_primaries = AVCOL_PRI_BT2020;
            codec->color_trc = AVCOL_TRC_SMPTE2084;
            codec->colorspace = AVCOL_SPC_BT2020_NCL;
            codec->color_range = AVCOL_RANGE_MPEG;
        }
        if (amd) {
            if ((r = av_opt_set(codec->priv_data, "usage", "ultralowlatency", 0)) < 0) return r;
            // Optional: older AMF builds reject a name, and that must not kill the stream.
            av_opt_set(codec->priv_data, "quality", "speed", 0);
            av_opt_set(codec->priv_data, "rc", "cbr", 0);
            // Without this the AMF encoder turns a requested I frame into a non-IDR I frame,
            // so the viewer (which restarts from an IDR NAL) never gets a decodable keyframe.
            av_opt_set(codec->priv_data, "forced_idr", "1", 0);
            if (hdr) {
                // hevc_amf requires a 10-bit bit depth for Main10; profile 2 = main10.
                if ((r = av_opt_set_int(codec->priv_data, "bitdepth", 10, 0)) < 0) return r;
                if ((r = av_opt_set_int(codec->priv_data, "profile", 2, 0)) < 0) return r;
            }
        } else {
            for (auto [name, value] : {std::pair{"preset", "p1"}, {"tune", "ull"}, {"rc", "cbr"},
                                       {"zerolatency", "1"}, {"delay", "0"}, {"forced-idr", "1"}}) {
                if ((r = av_opt_set(codec->priv_data, name, value, 0)) < 0) {
                    if (!av1) return r;
                }
            }
            if (hdr && !av1) {
                if ((r = av_opt_set_int(codec->priv_data, "profile", 1, 0)) < 0) return r;
            }
        }
        return avcodec_open2(codec, encoder, nullptr);
    }
};

static int run_nvenc_trial(const Opts& o, Com<IDXGIAdapter1>& adapter, ID3D11Device* dev,
                           ID3D11DeviceContext* ctx, int w, int h, bool amd=false) {
    if (!o.threaded || o.pattern || o.fps < 1 || o.fps > 240 || o.kbps < 100 || o.kbps > 500000) return 2;
    av_log_set_callback(nvenc_log); // stderr is the binary S32 transport.
    Duplicator source;
    if (o.codec_test && (o.cursor_port || *o.idr_file || *o.pointer_file || std::string(o.out)=="s32:pipe" || o.seconds>5)) return 2;
    if (!o.codec_test) {
        const int cmode = o.capture_wgc ? 2 : o.capture_mode;
        if (cmode == 3) {
            RECT gr = {0, 0, w, h};
            if (!source.init_gdi(dev, w, h, adapter, o.output_index, gr)) return 3;
        } else if (!source.init(dev, adapter, o.output_index, cmode)) return 3;
    }
    NvencTrial enc;
    int initial_kbps = o.kbps;
    if (o.kbps_file && *o.kbps_file) {
        if (FILE* kf = fopen(o.kbps_file, "rb")) {
            int v = 0;
            if (fscanf(kf, "%d", &v) == 1 && v >= 100 && v <= 500000) initial_kbps = v;
            fclose(kf);
        }
    }
    int applied_kbps = initial_kbps;
    bool kbps_restart = false;
    const char* vc_env = getenv("HERMES_VIDEO_CODEC");
    std::string vcodec = (vc_env && *vc_env) ? vc_env : "h264";
    if (vcodec != "av1" && vcodec != "hevc" && vcodec != "h264") vcodec = "h264";
    const char* allow_env = getenv("HERMES_ALLOW_HDR");
    const bool allow_hdr = allow_env ? (allow_env[0] == '1') : true;
    const bool force_sdr = getenv("HERMES_NVENC_SDR") && getenv("HERMES_NVENC_SDR")[0] == '1';
    bool use_hdr = !force_sdr && allow_hdr && vcodec != "h264" && (source.hdr() ||
                   (getenv("RTC_FORCE_HDR") && getenv("RTC_FORCE_HDR")[0] == '1'));
    auto open_enc = [&](int ew, int eh, int ekbps) {
        return enc.open(dev, ew, eh, o.fps, ekbps, amd, use_hdr, source.hdr_min(), source.hdr_max(),
                        source.hdr_max_full(), source.prim_r(), source.prim_g(), source.prim_b(), source.white(), vcodec.c_str());
    };
    auto open_enc_any = [&](int ew, int eh, int ekbps) {
        int r = open_enc(ew, eh, ekbps);
        if (r < 0 && use_hdr) {
            printf("HDR encoder open failed (%d), retrying as H.264 SDR\n", r);
            use_hdr = false;
            enc.reset();
            r = open_enc(ew, eh, ekbps);
        }
        return r;
    };
    int rc = open_enc_any(w, h, initial_kbps);
    if (rc < 0) {
        char msg[AV_ERROR_MAX_STRING_SIZE];
        printf("FATAL: %s open: %s\n", amd ? "AMD AMF" : "NVIDIA NVENC", av_make_error_string(msg, sizeof(msg), rc));
        return 3;
    }
    printf("encoder: %s D3D11 %dx%d codec=%s %s\n", amd ? "AMD AMF" : "NVIDIA NVENC", w, h, vcodec.c_str(),
           use_hdr ? "HDR10 Main10 (PQ/BT.2020)" : "SDR");
    Com<ID3D11Texture2D> current;
    D3D11_TEXTURE2D_DESC desc{};
    desc.Width = w; desc.Height = h;
    desc.MipLevels = desc.ArraySize = desc.SampleDesc.Count = 1;
    desc.Format = DXGI_FORMAT_B8G8R8A8_UNORM;
    desc.BindFlags = D3D11_BIND_RENDER_TARGET;
    if (FAILED(dev->CreateTexture2D(&desc, nullptr, &current))) return 3;
    PointerRenderer pr;
    if (!pr.init(dev, ctx)) printf("pointer: renderer init failed\n");
    Com<ID3D11RenderTargetView> current_rtv;
    if (FAILED(dev->CreateRenderTargetView(current.get(), nullptr, &current_rtv.p))) return 3;

    g_curs_send_default = o.cursor_default;
    CursorServer cursor;
    if (o.cursor_port > 0) {
        g_curs_enabled = true;
        if (!cursor.start(o.cursor_port, &g_cpub)) return 3;
    }
    const bool live = std::string(o.out) == "s32:pipe";
    FILE* output = live ? stderr : fopen(o.out, "wb");
    int count = 0;
    CaptureToBgra conv;
    conv.dev = dev;
    conv.ctx = ctx;
    CaptureToP010 p010conv;
    p010conv.dev = dev;
    p010conv.ctx = ctx;
    Com<ID3D11Texture2D> hdr_tex;   // last P010 frame (owned by p010conv; borrowed pointer)
    bool converted_once = false;
    // Capture instant per submitted frame, in epoch microseconds. The stream then carries
    // "when the pixels were grabbed", which is what a latency panel needs to show: the
    // encoder's own send time would hide the encode cost entirely.
    std::deque<uint64_t> cap_q;
    // Monotonic, process local: only differences are used, so no machine's wall clock can
    // skew the number. The encoder reports "capture to packet written" on this clock.
    auto mono_us = []() -> uint64_t {
        return (uint64_t)std::chrono::duration_cast<std::chrono::microseconds>(
                   std::chrono::steady_clock::now().time_since_epoch())
            .count();
    };
    auto drain = [&]() {
        for (;;) {
            int r = avcodec_receive_packet(enc.codec, enc.packet);
            if (r == AVERROR(EAGAIN) || r == AVERROR_EOF) return true;
            if (r < 0 || enc.packet->size <= 0 || enc.packet->size > (8 << 20) || enc.packet->pts < 0) return false;
            uint32_t length = enc.packet->size;
            uint64_t pts = enc.packet->pts;
            uint64_t cap = 0;
            if (!cap_q.empty()) {
                cap = cap_q.front();
                cap_q.pop_front();
            }
            uint64_t encode_us = cap ? (mono_us() > cap ? mono_us() - cap : 0) : 0;
            if (live && (fwrite(&length, 4, 1, output) != 1 || fwrite(&pts, 8, 1, output) != 1 ||
                         fwrite(&encode_us, 8, 1, output) != 1)) return false;
            if (fwrite(enc.packet->data, 1, length, output) != length || fflush(output)) return false;
            av_packet_unref(enc.packet);
            ++count;
        }
    };
    bool ok = output && (!live || _setmode(_fileno(output), _O_BINARY) >= 0);
    if (o.codec_test) {
        std::vector<uint32_t> color(size_t(w)*h,0xff23a557);
        ctx->UpdateSubresource(current.get(),0,nullptr,color.data(),UINT(w*4),0);
    }
    bool have = o.codec_test, fresh = o.codec_test, requested = false, reopened = false;
    long long idr_seen = 0;
    int64_t last_pts = -1;
    BenchTimer timer;
    const auto start = clk::now();
    auto next_frame = start, next_poll = start, next_idr = start;
    auto refine_until = start;
    auto last_emit = start - std::chrono::seconds(1);
    g_ptr_switch.init(o.pointer_file);
    bool wgc_fallback_tried = o.capture_wgc;
    while (ok && ms_since(start) < o.seconds * 1000) {
        auto now = clk::now();
        ID3D11Texture2D* src = nullptr;
        if(o.codec_test) fresh=true;
        // On high-rate DDA capture, wait for the producer instead of polling and
        // sleeping: a background process's Sleep(1) can take an entire 15-ms tick.
        // Bound idle waits so cursor sampling, IDRs and shutdown remain responsive.
        const bool wait_for_dda = !o.codec_test && !source.cursorless && o.fps > 60;
        UINT wait_ms = 0;
        if (wait_for_dda) {
            if (!fresh) wait_ms = 8;
            else if (now < next_frame) {
                auto us = std::chrono::duration_cast<std::chrono::microseconds>(next_frame-now).count();
                wait_ms = static_cast<UINT>(std::min<long long>(8, (us+999)/1000));
            }
        }
        if (!have && !wgc_fallback_tried && !o.codec_test && ms_since(start) >= 1500.0) {
            // DXGI duplication can be created yet never deliver even the initial frame (AMD
            // laptop driver). WGC captures the same monitor; switch once if no frame arrived.
            wgc_fallback_tried = true;
            if (!source.switch_to_wgc("no first frame from DXGI duplication")) {
                printf("FATAL: DXGI duplication produced no frame and WGC fallback failed\n");
                ok = false; break;
            }
        }
        int acquired = o.codec_test ? 0 : source.acquire(&src, wait_ms);
        if (wait_for_dda) now = clk::now();  // the acquisition itself may have waited
        if (acquired < 0) { ok = false; break; }
        if (acquired > 0) {
            D3D11_TEXTURE2D_DESC actual{};
            src->GetDesc(&actual);
            const int rot = source.rotation();
            const bool swapped = (rot == DXGI_MODE_ROTATION_ROTATE90 || rot == DXGI_MODE_ROTATION_ROTATE270);
            const bool rotated_geometry = rot != 0 &&
                (swapped ? (actual.Width == desc.Height && actual.Height == desc.Width)
                         : (actual.Width == desc.Width && actual.Height == desc.Height));
            if ((actual.Width != desc.Width || actual.Height != desc.Height) && !rotated_geometry) {
                // The captured surface is the truth. A host whose displays are ordered differently
                // in DXGI and in the desktop enumeration used to probe a size it never receives;
                // rebuild once at the real size instead of dying. The encoder target stays BGRA8;
                // HDR/scRGB surfaces are converted in the converter below.
                if (reopened) {
                    printf("FATAL: capture surface %ux%u format=%u, expected %ux%u format=%u\n",
                           actual.Width, actual.Height, unsigned(actual.Format), desc.Width, desc.Height,
                           unsigned(desc.Format));
                    source.release(); ok = false; break;
                }
                reopened = true;
                printf("NVENC: capture surface %ux%u, probed %ux%u; rebuilding encoder at the real size\n",
                       actual.Width, actual.Height, desc.Width, desc.Height);
                enc.reset();
                desc.Width = actual.Width; desc.Height = actual.Height;
                desc.Format = DXGI_FORMAT_B8G8R8A8_UNORM;
                current.reset();
                if (FAILED(dev->CreateTexture2D(&desc, nullptr, &current))) { source.release(); ok = false; break; }
                if (open_enc_any((int)desc.Width, (int)desc.Height, applied_kbps) < 0) {
                    source.release(); ok = false; break;
                }
                requested = true;   // the rebuilt session needs a fresh IDR
            }
            if (rot != 0 && !converted_once) {
                converted_once = true;
                printf("capture: rotated output (rotation %d) on GPU %ux%u -> %ux%u\n",
                       rot, actual.Width, actual.Height, desc.Width, desc.Height);
            }
            if (use_hdr) {
                const bool linear = actual.Format == DXGI_FORMAT_R16G16B16A16_FLOAT;
                if (!converted_once) {
                    converted_once = true;
                    printf("capture: HDR path format=%u %ux%u rot=%d -> P010 %ux%u scRGB_ref=80nit\n",
                           unsigned(actual.Format), actual.Width, actual.Height, rot,
                           (unsigned)desc.Width, (unsigned)desc.Height);
                }
                // scRGB linear 1.0 is defined as 80 nits (SDR white at 240 nits is scRGB 3.0);
                // multiplying by 240 here made the whole HDR10 stream 3x too bright.
                ID3D11Texture2D* p = p010conv.convert(src, actual, (int)desc.Width, (int)desc.Height,
                                                      rot, linear, 80.0f);
                if (!p) {
                    printf("FATAL: cannot convert capture format=%u (%ux%u) to P010\n",
                           unsigned(actual.Format), actual.Width, actual.Height);
                    source.release(); ok = false; break;
                }
                hdr_tex.reset();
                hdr_tex.p = p; p->AddRef();
            } else if (rot != 0) {
                const float sd = source.hdr() ? (80.0f / std::max(80.0f, source.sdr_white())) : 1.0f;
                if (!conv.convert(src, current.get(), actual, rot, sd)) {
                    printf("FATAL: cannot rotate capture (%ux%u rotation %d)\n",
                           actual.Width, actual.Height, rot);
                    source.release(); ok = false; break;
                }
            } else if (actual.Format == DXGI_FORMAT_B8G8R8A8_UNORM) {
                ctx->CopyResource(current.get(), src);
            } else {
                if (!converted_once) {
                    converted_once = true;
                    printf("capture: surface format=%u converted to BGRA8 on GPU\n", unsigned(actual.Format));
                }
                const float sd = source.hdr() ? (80.0f / std::max(80.0f, source.sdr_white())) : 1.0f;
                if (!conv.convert(src, current.get(), actual, 0, sd)) {
                    printf("FATAL: cannot convert capture format=%u (%ux%u)\n",
                           unsigned(actual.Format), actual.Width, actual.Height);
                    source.release(); ok = false; break;
                }
            }
            if (use_hdr && hdr_tex) {
                // pointer is composited after the P010 conversion separately below
            } else if (current_rtv && g_ptr_switch.want() && !source.gdi_active()) {
                double pms = 0;
                pr.draw(current_rtv.get(), source.ptr, (int)desc.Width, (int)desc.Height, &pms);
            }
            ctx->Flush();
            source.release();
            have = fresh = true;
        }
        if (now >= next_poll) {
            next_poll = now + std::chrono::milliseconds(50);
            if (o.kbps_file && *o.kbps_file) {
                if (FILE* f = fopen(o.kbps_file, "rb")) {
                    int v = 0;
                    const int got = fscanf(f, "%d", &v);
                    fclose(f);
                    if (got == 1 && v >= 100 && v <= 500000 && v != applied_kbps) {
                        // Reopen the encoder in a fresh worker so rate control starts clean.
                        printf("kbps change %d -> %d, restarting encoder\n", applied_kbps, v);
                        fflush(stdout);
                        kbps_restart = true;
                        ok = false;
                        break;
                    }
                }
            }
            if (*o.idr_file) {
                if (FILE* f = fopen(o.idr_file, "rb")) {
                    long long id;
                    if (fscanf(f, "%lld", &id) == 1 && id != idr_seen) { idr_seen = id; requested = true; }
                    fclose(f);
                }
            }
        }
        const bool force_idr = requested || now >= next_idr;
        // An unchanging desktop yields no new capture frames at all. Re-sending the last
        // texture once a second as a P-frame is what UU shows idle: 1 fps, tens of kbps,
        // and it lets the encoder refine whatever the last keyframe left coarse. 30 fps of
        // idle frames cost ~1.5 Mbps for no visible gain.
        const bool idle_due = have && !fresh && !force_idr && ms_since(last_emit) >= 1000.0;
        // A single idle P frame per second does not give NVENC/AMF enough frames to refine
        // a coarse keyframe on a motionless desktop. Follow each fresh keyframe with a short
        // 30 fps P-frame burst (same texture) so a newly attached/switched viewer becomes
        // sharp right away; afterwards settle back to the 1 fps idle keepalive.
        const bool refine_due = have && !fresh && !force_idr && now < refine_until;
        if (have && (fresh || force_idr || idle_due || refine_due) && now >= next_frame) {
            int cap_fps = o.fps;
            if (source.refresh_hz > 0 && source.refresh_hz < cap_fps) cap_fps = source.refresh_hz;
            if (cap_fps < 1) cap_fps = o.fps;
            if (refine_due && cap_fps > 30) cap_fps = 30;
            next_frame = now + std::chrono::microseconds(1000000 / cap_fps);
            if ((rc = av_hwframe_get_buffer(enc.frames, enc.frame, 0)) < 0) { ok = false; break; }
            auto* dst = reinterpret_cast<ID3D11Texture2D*>(enc.frame->data[0]);
            auto slice = static_cast<UINT>(reinterpret_cast<uintptr_t>(enc.frame->data[1]));
            ID3D11Texture2D* src_tex = (use_hdr && hdr_tex) ? hdr_tex.get() : current.get();
            ctx->CopySubresourceRegion(dst, slice, 0, 0, 0, src_tex, 0, nullptr);
            ctx->Flush();
            if (use_hdr && enc.hdr) {
                if (AVMasteringDisplayMetadata* md = av_mastering_display_metadata_create_side_data(enc.frame)) {
                    const float pr[3][2] = {{enc.prim_r[0], enc.prim_r[1]}, {enc.prim_g[0], enc.prim_g[1]}, {enc.prim_b[0], enc.prim_b[1]}};
                    for (int i = 0; i < 3; ++i)
                        for (int j = 0; j < 2; ++j)
                            md->display_primaries[i][j] = { (int)lroundf(pr[i][j] * 100000.0f), 100000 };
                    md->white_point[0] = { (int)lroundf(enc.white_pt[0] * 100000.0f), 100000 };
                    md->white_point[1] = { (int)lroundf(enc.white_pt[1] * 100000.0f), 100000 };
                    md->min_luminance = { (int)lroundf(enc.meta_min * 10000.0f), 10000 };
                    md->max_luminance = { (int)lroundf(enc.meta_max * 10000.0f), 10000 };
                    md->has_primaries = md->has_luminance = 1;
                }
                if (AVContentLightMetadata* cl = av_content_light_metadata_create_side_data(enc.frame)) {
                    cl->MaxCLL = (unsigned)lroundf(enc.meta_max);
                    cl->MaxFALL = (unsigned)lroundf(enc.meta_max_full);
                }
            }
            enc.frame->pts = last_pts = std::max<int64_t>(last_pts + 1, int64_t(ms_since(start) * 90));
            cap_q.push_back(mono_us());
            while (cap_q.size() > 240) cap_q.pop_front();
            enc.frame->pict_type = force_idr ? AV_PICTURE_TYPE_I : AV_PICTURE_TYPE_NONE;
            if (force_idr) enc.frame->flags |= AV_FRAME_FLAG_KEY;
            rc = avcodec_send_frame(enc.codec, enc.frame);
            av_frame_unref(enc.frame);
            ok = rc >= 0 && drain();
            fresh = false;
            last_emit = clk::now();
            if (force_idr) {
                requested = false;
                next_idr = now + std::chrono::seconds(60);
                refine_until = now + std::chrono::milliseconds(1500);
            }
        } else if (!wait_for_dda) {
            Sleep(1);
        }
    }
    if (ok) ok = avcodec_send_frame(enc.codec, nullptr) >= 0 && drain();
    cursor.shutdown();
    if (output && !live) fclose(output);
    if (!ok) printf("NVENC capture/encode failed rc=%d\n", rc);
    printf("NVENC_RESULT encoded=%d\n", count);
    if (source.resize_pending || kbps_restart) return kCaptureResizeExit;
    return ok && count ? 0 : 3;
}
