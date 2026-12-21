import re, sys, pathlib

src = pathlib.Path('main.cpp').read_text(encoding='utf-8')
s = src

# ---------------------------------------------------------------- 1. includes
s = s.replace(
"""// S4.2 client spike: H.264 AUs -> hardware decode (oneVPL, D3D11) -> VideoProcessorBlt -> flip-model""",
"""// S4.2 client spike: H.264 AUs -> system H.264 MFT (D3D11VA) -> VideoProcessorBlt -> flip-model""")

s = s.replace(
"""#define ONEVPL_EXPERIMENTAL
#include <vpl/mfx.h>
#include <vpl/mfxmemory.h>""",
"""#define ONEVPL_EXPERIMENTAL
#include <vpl/mfx.h>
#include <vpl/mfxmemory.h>

// Media Foundation: the system H.264 decoder MFT is the one path that works on Intel iGPU,
// NVIDIA and AMD alike (it drives DXVA/D3D11VA internally), so no vendor SDK is needed.
#include <initguid.h>
#include <mfapi.h>
#include <mfidl.h>
#include <mftransform.h>
#include <mfobjects.h>
#include <mferror.h>""")

# ---------------------------------------------------------------- 2. decoder setup
start = s.index("    // ---- decoder\n    if (!LoadVpl()) return 2;")
end_anchor = """    sts = p_DecInit(session, &par);
    printf("Decode Init -> %s\\n", sts_name(sts));
    if (sts < 0) {
        printf("FATAL: decode init\\n");
        return 3;
    }
"""
end = s.index(end_anchor) + len(end_anchor)

new_dec = """    // ---- decoder: system H.264 MFT via D3D11VA (Intel iGPU / NVIDIA / AMD, one code path)
    Com<IMFDXGIDeviceManager> mgr;
    UINT mgr_token = 0;
    HRESULT hr0 = MFCreateDXGIDeviceManager(&mgr_token, &mgr);
    if (FAILED(hr0)) {
        printf("FATAL: MFCreateDXGIDeviceManager 0x%08lX\\n", (unsigned long)hr0);
        return 3;
    }
    mgr->ResetDevice(dev.get(), mgr_token);
    Com<IMFTransform> mft;
    hr0 = CoCreateInstance(CLSID_MSH264DecoderMFT, nullptr, CLSCTX_INPROC_SERVER,
                           __uuidof(IMFTransform), (void**)&mft);
    printf("MSH264DecoderMFT -> 0x%08lX\\n", (unsigned long)hr0);
    if (FAILED(hr0)) {
        printf("FATAL: no H.264 decoder MFT\\n");
        return 3;
    }
    {
        Com<IMFAttributes> ma;
        if (SUCCEEDED(mft->GetAttributes(&ma)) && ma) {
            UINT32 d11 = 0;
            ma->GetUINT32(MF_SA_D3D11_AWARE, &d11);
            printf("decoder D3D11_AWARE=%u\\n", d11);
            ma->SetUINT32(MF_SA_D3D11_BINDFLAGS, D3D11_BIND_DECODER | D3D11_BIND_SHADER_RESOURCE);
        }
    }
    hr0 = mft->ProcessMessage(MFT_MESSAGE_SET_D3D_MANAGER, (ULONG_PTR)mgr.get());
    printf("SET_D3D_MANAGER -> 0x%08lX\\n", (unsigned long)hr0);

    int VW = 1920, VH = 1080;                       // picture size, the letterbox reference
    int CROPX = 0, CROPY = 0, CROPW = 1920, CROPH = 1080;
    int TEXW = 0, TEXH = 0;                         // decoded texture size (1088 tall for 1080p)
    UINT latest_sub = 0;
    Com<IMFSample> latest_sample;

    Source src;
    std::thread reader;
    if (!o.annexb.empty()) reader = std::thread(reader_file, &src, o.annexb);
    else reader = std::thread(reader_url, &src, o.url, o.seconds + 30.0);

    AU first;
    {
        std::unique_lock<std::mutex> lk(src.m);
        src.cv.wait_for(lk, std::chrono::seconds(10), [&] { return !src.q.empty() || src.eof; });
    }
    if (!src.pop(first)) {
        printf("FATAL: no access unit received\\n");
        src.finish();
        if (reader.joinable()) reader.detach();
        return 3;
    }

    {
        Com<IMFMediaType> it;
        MFCreateMediaType(&it);
        it->SetGUID(MF_MT_MAJOR_TYPE, MFMediaType_Video);
        it->SetGUID(MF_MT_SUBTYPE, MFVideoFormat_H264);
        hr0 = mft->SetInputType(0, it.get(), 0);
        printf("SetInputType -> 0x%08lX\\n", (unsigned long)hr0);
        if (FAILED(hr0)) return 3;
        UINT32 fw = 0, fh = 0;
        MFGetAttributeSize(it.get(), MF_MT_FRAME_SIZE, &fw, &fh);
        if (fw && fh) {
            VW = (int)fw;
            VH = (int)fh;
            CROPW = VW;
            CROPH = VH;
        }
    }

    // The MFT only offers types it likes, and it renegotiates 1080 -> 1088 on the first picture.
    auto neg_out = [&]() -> HRESULT {
        for (DWORD i = 0;; ++i) {
            Com<IMFMediaType> cand;
            HRESULT r = mft->GetOutputAvailableType(0, i, &cand);
            if (FAILED(r)) return E_FAIL;
            GUID sub = {};
            cand->GetGUID(MF_MT_SUBTYPE, &sub);
            if (sub != MFVideoFormat_NV12) continue;
            UINT32 fw = 0, fh = 0;
            MFGetAttributeSize(cand.get(), MF_MT_FRAME_SIZE, &fw, &fh);
            r = mft->SetOutputType(0, cand.get(), 0);
            if (FAILED(r)) return r;
            TEXW = (int)fw;
            TEXH = (int)fh;
            printf("output type NV12 %dx%d -> surface %dx%d picture %dx%d\\n", fw, fh, TEXW, TEXH, CROPW, CROPH);
            return S_OK;
        }
    };
    hr0 = neg_out();
    if (FAILED(hr0)) {
        printf("FATAL: no NV12 output type\\n");
        return 3;
    }
    mft->ProcessMessage(MFT_MESSAGE_NOTIFY_BEGIN_STREAMING, 0);
    mft->ProcessMessage(MFT_MESSAGE_NOTIFY_START_OF_STREAM, 0);
"""
s = s[:start] + new_dec + s[end:]

# ---------------------------------------------------------------- 3. video processor becomes lazy
vp_start = s.index("    // ---- video processor: NV12 decoded -> BGRA backbuffer (S2.2 constants)")
vp_anchor = """        printf("colour space: YCbCr matrix=%s nominal=16-235\\n", cs.YCbCr_Matrix ? "BT.709" : "BT.601");
    }
"""
vp_end = s.index(vp_anchor) + len(vp_anchor)
new_vp = """    // ---- video processor: NV12 decoded -> BGRA backbuffer. Created lazily on the first decoded
    // texture, because the MFT's real surface size (1088 tall) is only known after the first picture.
    Com<ID3D11VideoDevice> vdev;
    Com<ID3D11VideoContext> vctx;
    Com<ID3D11VideoProcessorEnumerator> vpe;
    Com<ID3D11VideoProcessor> vp;
    dev->QueryInterface(__uuidof(ID3D11VideoDevice), (void**)&vdev);
    ctx->QueryInterface(__uuidof(ID3D11VideoContext), (void**)&vctx);
    int OUTW = CW, OUTH = CH;
    int vp_in_w = 0, vp_in_h = 0;
    auto ensure_vp = [&](int inw, int inh) -> bool {
        if (vpe && vp && vp_in_w == inw && vp_in_h == inh) return true;
        vp.reset();
        vpe.reset();
        D3D11_VIDEO_PROCESSOR_CONTENT_DESC cd = {};
        cd.InputFrameFormat = D3D11_VIDEO_FRAME_FORMAT_PROGRESSIVE;
        cd.InputFrameRate.Numerator = 60;
        cd.InputFrameRate.Denominator = 1;
        cd.InputWidth = inw;
        cd.InputHeight = inh;
        cd.OutputFrameRate.Numerator = 60;
        cd.OutputFrameRate.Denominator = 1;
        cd.OutputWidth = OUTW;
        cd.OutputHeight = OUTH;
        cd.Usage = D3D11_VIDEO_USAGE_PLAYBACK_NORMAL;
        HRESULT hr = vdev->CreateVideoProcessorEnumerator(&cd, &vpe);
        if (FAILED(hr)) {
            printf("FATAL: CreateVideoProcessorEnumerator(%dx%d) hr=0x%08lX\\n", inw, inh, (unsigned long)hr);
            return false;
        }
        hr = vdev->CreateVideoProcessor(vpe.get(), 0, &vp);
        if (FAILED(hr)) {
            printf("FATAL: CreateVideoProcessor hr=0x%08lX\\n", (unsigned long)hr);
            return false;
        }
        D3D11_VIDEO_PROCESSOR_COLOR_SPACE cs = {};
        cs.Usage = 0;
        cs.RGB_Range = 0;
        cs.YCbCr_Matrix = (CROPH >= 720) ? 1 : 0;   // 1 = BT.709
        cs.Nominal_Range = D3D11_VIDEO_PROCESSOR_NOMINAL_RANGE_16_235;
        vctx->VideoProcessorSetStreamColorSpace(vp.get(), 0, &cs);
        D3D11_VIDEO_PROCESSOR_COLOR_SPACE oc = cs;
        vctx->VideoProcessorSetOutputColorSpace(vp.get(), &oc);
        printf("video processor in %dx%d -> out %dx%d, colour %s\\n", inw, inh, OUTW, OUTH,
               cs.YCbCr_Matrix ? "BT.709" : "BT.601");
        vp_in_w = inw;
        vp_in_h = inh;
        return true;
    };
"""
s = s[:vp_start] + new_vp + s[vp_end:]

# ---------------------------------------------------------------- 4. feed loop
f_start = s.index("        // 1. feed + drain the decoder")
f_anchor = "        // 2. present when there is something new (video frame or cursor move)"
f_end = s.index(f_anchor)
new_feed = """        // 1. feed one access unit, then take every picture the decoder has ready
        int fed = 0;
        while (fed < 1) {
            if (!have_pending) {
                if (!src.pop(pending)) {
                    feed_empty++;
                    break;
                }
                have_pending = true;
            }
            Com<IMFMediaBuffer> ib;
            if (FAILED(MFCreateMemoryBuffer((DWORD)pending.data.size(), &ib))) {
                have_pending = false;
                continue;
            }
            BYTE* dp = nullptr;
            DWORD dmax = 0;
            ib->Lock(&dp, &dmax, nullptr);
            memcpy(dp, pending.data.data(), pending.data.size());
            ib->Unlock();
            ib->SetCurrentLength((DWORD)pending.data.size());
            Com<IMFSample> smp;
            MFCreateSample(&smp);
            smp->AddBuffer(ib.get());
            smp->SetSampleTime((LONGLONG)pending.pts * 10);   // 90 kHz -> 100 ns
            smp->SetSampleDuration(10000000LL / 60);

            clk::time_point t0 = clk::now();
            HRESULT pin = mft->ProcessInput(0, smp.get(), 0);
            t_decode.push_back(ms_between(t0, clk::now()));
            if (pin == MF_E_NOTACCEPTING) {
                // queue full: pull one picture out and retry the same AU (never skip a frame)
                MFT_OUTPUT_DATA_BUFFER ob = {};
                DWORD st = 0;
                HRESULT r = mft->ProcessOutput(0, 1, &ob, &st);
                if (r == MF_E_TRANSFORM_STREAM_CHANGE) {
                    HRESULT rr = neg_out();
                    printf("stream change -> 0x%08lX surface %dx%d\\n", (unsigned long)rr, TEXW, TEXH);
                    if (ob.pSample) ob.pSample->Release();
                    if (ob.pEvents) ob.pEvents->Release();
                    if (FAILED(rr)) { g_quit = true; break; }
                    continue;
                }
                if (SUCCEEDED(r) && ob.pSample) {
                    Com<IMFMediaBuffer> mb;
                    Com<IMFDXGIBuffer> dxb;
                    if (SUCCEEDED(ob.pSample->GetBufferByIndex(0, &mb)) && mb &&
                        SUCCEEDED(mb->QueryInterface(__uuidof(IMFDXGIBuffer), (void**)&dxb)) && dxb) {
                        Com<ID3D11Texture2D> tex;
                        dxb->GetResource(__uuidof(ID3D11Texture2D), (void**)&tex);
                        UINT sub = 0;
                        dxb->GetSubresourceIndex(&sub);
                        if (tex) {
                            D3D11_TEXTURE2D_DESC td = {};
                            tex->GetDesc(&td);
                            TEXW = (int)td.Width;
                            TEXH = (int)td.Height;
                            latest_tex.reset();
                            latest_tex.p = tex.p;
                            latest_tex.p->AddRef();
                            latest_sub = sub;
                            latest_sample.p = ob.pSample;
                            latest_sample.p->AddRef();
                            LONGLONG stime = 0;
                            if (SUCCEEDED(ob.pSample->GetSampleTime(&stime))) latest_pts = (uint64_t)(stime / 10);
                            latest_arrive = pending.at;
                            decoded++;
                            new_video = true;
                        }
                    }
                    ob.pSample->Release();
                } else if (FAILED(r) && r != MF_E_TRANSFORM_NEED_MORE_INPUT) {
                    printf("ProcessOutput -> 0x%08lX\\n", (unsigned long)r);
                }
                if (ob.pEvents) ob.pEvents->Release();
                continue;
            }
            if (FAILED(pin)) {
                printf("ProcessInput -> 0x%08lX\\n", (unsigned long)pin);
                if (pin == 0xC00D3704 /* MF_E_DXGI_DEVICE_REMOVED */) {
                    g_quit = true;
                    break;
                }
                have_pending = false;
                continue;
            }
            have_pending = false;
            fed++;
            if (pending.pts <= last_pts) pts_nonmono++;
            else last_pts = pending.pts;

            for (;;) {
                MFT_OUTPUT_DATA_BUFFER ob = {};
                DWORD st = 0;
                HRESULT r = mft->ProcessOutput(0, 1, &ob, &st);
                if (r == MF_E_TRANSFORM_NEED_MORE_INPUT) break;
                if (r == MF_E_TRANSFORM_STREAM_CHANGE) {
                    HRESULT rr = neg_out();
                    printf("stream change -> 0x%08lX surface %dx%d\\n", (unsigned long)rr, TEXW, TEXH);
                    if (FAILED(rr)) { g_quit = true; }
                    continue;
                }
                if (FAILED(r)) {
                    printf("ProcessOutput -> 0x%08lX\\n", (unsigned long)r);
                    break;
                }
                if (ob.pSample) {
                    Com<IMFMediaBuffer> mb;
                    Com<IMFDXGIBuffer> dxb;
                    if (SUCCEEDED(ob.pSample->GetBufferByIndex(0, &mb)) && mb &&
                        SUCCEEDED(mb->QueryInterface(__uuidof(IMFDXGIBuffer), (void**)&dxb)) && dxb) {
                        Com<ID3D11Texture2D> tex;
                        dxb->GetResource(__uuidof(ID3D11Texture2D), (void**)&tex);
                        UINT sub = 0;
                        dxb->GetSubresourceIndex(&sub);
                        if (tex) {
                            D3D11_TEXTURE2D_DESC td = {};
                            tex->GetDesc(&td);
                            TEXW = (int)td.Width;
                            TEXH = (int)td.Height;
                            latest_tex.reset();
                            latest_tex.p = tex.p;
                            latest_tex.p->AddRef();
                            latest_sub = sub;
                            latest_sample.p = ob.pSample;
                            latest_sample.p->AddRef();
                            LONGLONG stime = 0;
                            if (SUCCEEDED(ob.pSample->GetSampleTime(&stime))) latest_pts = (uint64_t)(stime / 10);
                            latest_arrive = pending.at;
                            decoded++;
                            new_video = true;
                        }
                    }
                    ob.pSample->Release();
                }
                if (ob.pEvents) ob.pEvents->Release();
            }
        }

"""
s = s[:f_start] + new_feed + s[f_end:]

# ---------------------------------------------------------------- 5. present path uses the MFT subresource
s = s.replace("""            RECT srcr = {CROPX, CROPY, CROPX + CROPW, CROPY + CROPH};""",
"""            if (!ensure_vp(TEXW, TEXH)) { g_quit = true; break; }
            RECT srcr = {CROPX, CROPY, CROPX + CROPW, CROPY + CROPH};""")

s = s.replace("""            ivd.Texture2D.ArraySlice = 0;""",
"""            ivd.Texture2D.ArraySlice = latest_sub;""")

# release the decoder's sample only after the picture has been presented
s = s.replace("""            presented++;
            { clk::time_point now = clk::now();""",
"""            presented++;
            latest_sample.reset();   // the MFT may reuse that surface now that it is on screen
            { clk::time_point now = clk::now();""")

# ---------------------------------------------------------------- 6. stats / cleanup
s = s.replace("""    printf("video %dx%d -> client %dx%d, surface pool %u\\n", VW, VH, OUTW, OUTH, resp.NumFrameActual);""",
"""    printf("picture %dx%d (surface %dx%d) -> client %dx%d\\n", CROPW, CROPH, TEXW, TEXH, OUTW, OUTH);""")
s = s.replace("""                resp.NumFrameActual, decoded, presented, decoded / wall, presented / wall);""",
"""                0, decoded, presented, decoded / wall, presented / wall);""")
s = s.replace("""    p_DecClose(session);
    p_MFXClose(session);
    p_MFXUnload(loader);""",
"""    latest_sample.reset();
    mft.reset();
    mgr.reset();
    MFShutdown();
    CoUninitialize();""")

# ---------------------------------------------------------------- 7. COM / MF lifetime
s = s.replace("""    g_opt = o;
    const int CW = o.w, CH = o.h;""",
"""    g_opt = o;
    const int CW = o.w, CH = o.h;
    CoInitializeEx(nullptr, COINIT_MULTITHREADED);
    MFStartup(MF_VERSION);""")


# ---------------------------------------------------------------- 8. video processor generation
s = s.replace("    int vp_in_w = 0, vp_in_h = 0;",
              "    int vp_in_w = 0, vp_in_h = 0;\n    int vp_gen = 0;   // bumped whenever the enumerator is rebuilt")
s = s.replace("""        vp.reset();
        vpe.reset();""",
"""        vp.reset();
        vpe.reset();
        vp_gen++;""")
s = s.replace("        if (rtv[idx]) return true;",
              "        if (rtv[idx] && ovs[idx]) return true;")
s = s.replace("    std::vector<Com<ID3D11VideoProcessorOutputView>> ovs(4);",
              "    std::vector<Com<ID3D11VideoProcessorOutputView>> ovs(4);\n    int last_vp_gen = -1;")
s = s.replace("""            UINT idx = sc3->GetCurrentBackBufferIndex();""",
"""            if (!ensure_vp(TEXW, TEXH)) { g_quit = true; break; }
            if (vp_gen != last_vp_gen) {
                // the enumerator was rebuilt: every output view made from the old one is stale
                for (auto& v : ovs) v.reset();
                last_vp_gen = vp_gen;
            }
            UINT idx = sc3->GetCurrentBackBufferIndex();""")
s = s.replace("""            if (!ensure_vp(TEXW, TEXH)) { g_quit = true; break; }
            RECT srcr =""",
"""            RECT srcr =""")

pathlib.Path('main_mf.cpp').write_text(s, encoding='utf-8')
print('wrote main_mf.cpp', len(s), 'bytes')
