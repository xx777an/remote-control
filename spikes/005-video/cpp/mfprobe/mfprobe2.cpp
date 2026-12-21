// mfprobe2.cpp - Windows built-in H.264 decoder (Media Foundation MFT, D3D11 aware).
// Decodes an Annex B file and writes frame N as BMP, so picture quality can be judged
// with the same PSNR method used for the oneVPL client.
#include <windows.h>
#include <initguid.h>
#include <d3d11.h>
#include <d3d10_1.h>
#include <dxgi1_2.h>
#include <mfapi.h>
#include <mfidl.h>
#include <mftransform.h>
#include <mfobjects.h>
#include <mferror.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <stdint.h>
#include <vector>
#include <utility>

static void hrx(HRESULT hr, const char* what, int line) {
    if (FAILED(hr)) { printf("FATAL: %s hr=0x%08lX (line %d)\n", what, (unsigned long)hr, line); exit(1); }
}
#define HRX(x) hrx((x), #x, __LINE__)

struct Au { size_t off, len; };

static std::vector<Au> split_aus(const std::vector<uint8_t>& b) {
    std::vector<std::pair<size_t, size_t>> nals;
    size_t i = 0;
    while (i + 3 < b.size()) {
        if (b[i] == 0 && b[i+1] == 0 && b[i+2] == 1) { nals.push_back({i, i+3}); i += 3; }
        else if (b[i] == 0 && b[i+1] == 0 && b[i+2] == 0 && b[i+3] == 1) { nals.push_back({i, i+4}); i += 4; }
        else i++;
    }
    std::vector<Au> aus; size_t begin = 0;
    for (auto& n : nals) {
        size_t hdr = n.second; if (hdr >= b.size()) break;
        int t = b[hdr] & 0x1F;
        if ((t == 1 || t == 5) && hdr + 1 < b.size() && (b[hdr+1] & 0x80)) {
            if (n.first > begin) aus.push_back({begin, n.first - begin});
            begin = n.first;
        }
    }
    if (begin < b.size()) aus.push_back({begin, b.size() - begin});
    return aus;
}

static std::vector<uint8_t> read_all(const char* p) {
    FILE* f = fopen(p, "rb"); if (!f) { printf("FATAL: open %s\n", p); exit(1); }
    fseek(f, 0, SEEK_END); long n = ftell(f); fseek(f, 0, SEEK_SET);
    std::vector<uint8_t> b((size_t)n);
    size_t got = fread(b.data(), 1, (size_t)n, f); (void)got; fclose(f); return b;
}

static bool write_bmp(const char* path, const uint8_t* bgra, int w, int h, int stride) {
    FILE* f = fopen(path, "wb"); if (!f) return false;
    int row = w * 3, pad = (4 - (row & 3)) & 3, img = (row + pad) * h, sz = 54 + img;
    uint8_t hd[54] = {'B','M'};
    *(int*)(hd+2) = sz; *(int*)(hd+10) = 54; *(int*)(hd+14) = 40;
    *(int*)(hd+18) = w; *(int*)(hd+22) = h; *(short*)(hd+26) = 1; *(short*)(hd+28) = 24;
    *(int*)(hd+34) = img;
    fwrite(hd, 1, 54, f);
    std::vector<uint8_t> line((size_t)row + pad, 0);
    for (int y = h - 1; y >= 0; --y) {
        const uint8_t* s = bgra + (size_t)y * stride;
        for (int x = 0; x < w; ++x) { line[x*3+0] = s[x*4+0]; line[x*3+1] = s[x*4+1]; line[x*3+2] = s[x*4+2]; }
        fwrite(line.data(), 1, line.size(), f);
    }
    fclose(f); return true;
}

struct Gpu {
    ID3D11Device* dev = nullptr;
    ID3D11DeviceContext* ctx = nullptr;
    ID3D11VideoDevice* vd = nullptr;
    ID3D11VideoContext* vc = nullptr;
    ID3D11VideoProcessorEnumerator* ve = nullptr;
    ID3D11VideoProcessor* vp = nullptr;
    ID3D11Texture2D* out = nullptr;
    ID3D11VideoProcessorOutputView* ov = nullptr;
    int w = 0, h = 0;
};

static void gpu_make_output(Gpu& g, int w, int h) {
    if (g.out && g.w == w && g.h == h) return;
    if (g.ov) { g.ov->Release(); g.ov = nullptr; }
    if (g.vp) { g.vp->Release(); g.vp = nullptr; }
    if (g.ve) { g.ve->Release(); g.ve = nullptr; }
    if (g.out) { g.out->Release(); g.out = nullptr; }
    D3D11_VIDEO_PROCESSOR_CONTENT_DESC cd{};
    cd.InputFrameFormat = D3D11_VIDEO_FRAME_FORMAT_PROGRESSIVE;
    cd.InputWidth = w; cd.InputHeight = h; cd.OutputWidth = w; cd.OutputHeight = h;
    cd.Usage = D3D11_VIDEO_USAGE_PLAYBACK_NORMAL;
    HRX(g.vd->CreateVideoProcessorEnumerator(&cd, &g.ve));
    HRX(g.vd->CreateVideoProcessor(g.ve, 0, &g.vp));
    D3D11_TEXTURE2D_DESC td{};
    td.Width = w; td.Height = h; td.MipLevels = 1; td.ArraySize = 1;
    td.Format = DXGI_FORMAT_B8G8R8A8_UNORM; td.SampleDesc.Count = 1;
    td.Usage = D3D11_USAGE_DEFAULT;
    td.BindFlags = D3D11_BIND_RENDER_TARGET | D3D11_BIND_SHADER_RESOURCE;
    HRX(g.dev->CreateTexture2D(&td, nullptr, &g.out));
    D3D11_VIDEO_PROCESSOR_OUTPUT_VIEW_DESC ovd{};
    ovd.ViewDimension = D3D11_VPOV_DIMENSION_TEXTURE2D;
    HRX(g.vd->CreateVideoProcessorOutputView(g.out, g.ve, &ovd, &g.ov));
    g.w = w; g.h = h;
    printf("output texture %dx%d\n", w, h);
}

static void gpu_blit_and_dump(Gpu& g, ID3D11Texture2D* tex, UINT sub, const char* bmp) {
    D3D11_TEXTURE2D_DESC d{}; tex->GetDesc(&d);
    printf("blit: tex %ux%u fmt=%u array=%u sub=%u bind=0x%X misc=0x%X usage=%u\n",
           d.Width, d.Height, d.Format, d.ArraySize, sub, d.BindFlags, d.MiscFlags, d.Usage);
    gpu_make_output(g, (int)d.Width, (int)d.Height);
    D3D11_VIDEO_PROCESSOR_INPUT_VIEW_DESC ivd{};
    ivd.ViewDimension = D3D11_VPIV_DIMENSION_TEXTURE2D;
    ivd.Texture2D.ArraySlice = sub;
    ID3D11VideoProcessorInputView* iv = nullptr;
    printf("creating input view...\n");
    HRX(g.vd->CreateVideoProcessorInputView(tex, g.ve, &ivd, &iv));
    printf("input view ok\n");
    printf("step1 frameFormat\n");
    g.vc->VideoProcessorSetStreamFrameFormat(g.vp, 0, D3D11_VIDEO_FRAME_FORMAT_PROGRESSIVE);
    printf("step2 outputRate\n");
    g.vc->VideoProcessorSetStreamOutputRate(g.vp, 0, (D3D11_VIDEO_PROCESSOR_OUTPUT_RATE)0, TRUE, nullptr);
    printf("step3 targetRect\n");
    g.vc->VideoProcessorSetOutputTargetRect(g.vp, TRUE, nullptr);
    printf("step4 destRect\n");
    g.vc->VideoProcessorSetStreamDestRect(g.vp, 0, TRUE, nullptr);
    RECT src{}; src.right = (LONG)d.Width; src.bottom = (LONG)d.Height;
    printf("step5 srcRect\n");
    g.vc->VideoProcessorSetStreamSourceRect(g.vp, 0, TRUE, &src);
    printf("step6 blt\n");
    HRX(g.vc->VideoProcessorBlt(g.vp, g.ov, 0, 1, nullptr));
    printf("step7 blt done\n");
    iv->Release();

    D3D11_TEXTURE2D_DESC sd = d;
    sd.Usage = D3D11_USAGE_STAGING; sd.BindFlags = 0; sd.CPUAccessFlags = D3D11_CPU_ACCESS_READ;
    sd.Format = DXGI_FORMAT_B8G8R8A8_UNORM; sd.MiscFlags = 0;
    ID3D11Texture2D* st = nullptr;
    HRX(g.dev->CreateTexture2D(&sd, nullptr, &st));
    g.ctx->CopyResource(st, g.out);
    D3D11_MAPPED_SUBRESOURCE m{};
    HRX(g.ctx->Map(st, 0, D3D11_MAP_READ, 0, &m));
    write_bmp(bmp, (const uint8_t*)m.pData, (int)d.Width, (int)d.Height, (int)m.RowPitch);
    g.ctx->Unmap(st, 0);
    st->Release();
    printf("dumped %s (%ux%u)\n", bmp, d.Width, d.Height);
}

int main(int argc, char** argv) {
    const char* file = argc > 1 ? argv[1] : "s42-mf.h264";
    int want = argc > 2 ? atoi(argv[2]) : 300;
    const char* outbmp = argc > 3 ? argv[3] : "mf-frame.bmp";
    const char* mode = argc > 4 ? argv[4] : "hw";   // hw | sw

    setvbuf(stdout, NULL, _IONBF, 0);
    HRX(CoInitializeEx(nullptr, COINIT_MULTITHREADED));
    HRX(MFStartup(MF_VERSION));

    Gpu g;
    UINT flags = D3D11_CREATE_DEVICE_BGRA_SUPPORT | D3D11_CREATE_DEVICE_VIDEO_SUPPORT;
    HRX(D3D11CreateDevice(nullptr, D3D_DRIVER_TYPE_HARDWARE, nullptr, flags, nullptr, 0,
                          D3D11_SDK_VERSION, &g.dev, nullptr, &g.ctx));
    { ID3D10Multithread* mt = nullptr;
      if (SUCCEEDED(g.dev->QueryInterface(__uuidof(ID3D10Multithread), (void**)&mt)) && mt) {
          mt->SetMultithreadProtected(TRUE); mt->Release(); } }
    HRX(g.dev->QueryInterface(__uuidof(ID3D11VideoDevice), (void**)&g.vd));
    HRX(g.ctx->QueryInterface(__uuidof(ID3D11VideoContext), (void**)&g.vc));

    UINT token = 0;
    IMFDXGIDeviceManager* mgr = nullptr;
    HRX(MFCreateDXGIDeviceManager(&token, &mgr));
    HRX(mgr->ResetDevice(g.dev, token));

    IMFTransform* mft = nullptr;
    HRESULT hr = CoCreateInstance(CLSID_MSH264DecoderMFT, nullptr, CLSCTX_INPROC_SERVER,
                                  __uuidof(IMFTransform), (void**)&mft);
    printf("MSH264DecoderMFT: hr=0x%08lX\n", (unsigned long)hr);
    HRX(hr);
    { IMFAttributes* a = nullptr; UINT32 d3d = 0, d11 = 0;
      if (SUCCEEDED(mft->GetAttributes(&a)) && a) {
          a->GetUINT32(MF_SA_D3D_AWARE, &d3d); a->GetUINT32(MF_SA_D3D11_AWARE, &d11);
          printf("D3D_AWARE=%u D3D11_AWARE=%u\n", d3d, d11);
          a->SetUINT32(MF_SA_D3D11_BINDFLAGS, D3D11_BIND_DECODER | D3D11_BIND_SHADER_RESOURCE);
          a->Release(); } }
    if (strcmp(mode, "sw") != 0) {
        HRESULT rh = mft->ProcessMessage(MFT_MESSAGE_SET_D3D_MANAGER, (ULONG_PTR)mgr);
        printf("SET_D3D_MANAGER hr=0x%08lX\n", (unsigned long)rh);
    }

    auto data = read_all(file);
    auto aus = split_aus(data);
    printf("AUs %zu mode=%s\n", aus.size(), mode);

    IMFMediaType* it = nullptr;
    HRX(MFCreateMediaType(&it));
    it->SetGUID(MF_MT_MAJOR_TYPE, MFMediaType_Video);
    it->SetGUID(MF_MT_SUBTYPE, MFVideoFormat_H264);
    HRX(mft->SetInputType(0, it, 0));
    it->Release();

    IMFMediaType* ot = nullptr;
    for (DWORD i = 0;; ++i) {
        IMFMediaType* cand = nullptr;
        HRESULT r = mft->GetOutputAvailableType(0, i, &cand);
        if (FAILED(r)) break;
        GUID sub{}; UINT32 fw = 0, fh = 0;
        cand->GetGUID(MF_MT_SUBTYPE, &sub);
        MFGetAttributeSize(cand, MF_MT_FRAME_SIZE, &fw, &fh);
        printf("  out type %lu fmt=%08lX frame=%ux%u\n", (unsigned long)i, (unsigned long)sub.Data1, fw, fh);
        if (!ot && sub == MFVideoFormat_NV12) { ot = cand; continue; }
        cand->Release();
    }
    HRX(ot ? S_OK : E_FAIL);
    HRX(mft->SetOutputType(0, ot, 0));
    { UINT32 fw = 0, fh = 0; MFGetAttributeSize(ot, MF_MT_FRAME_SIZE, &fw, &fh);
      printf("output %ux%u\n", fw, fh); }
    ot->Release();

    MFT_OUTPUT_STREAM_INFO si{};
    HRX(mft->GetOutputStreamInfo(0, &si));
    printf("output stream flags=0x%X\n", si.dwFlags);

    auto renegotiate = [&]() {
        for (DWORD i = 0;; ++i) {
            IMFMediaType* nt = nullptr;
            HRESULT r = mft->GetOutputAvailableType(0, i, &nt);
            if (FAILED(r)) { printf("  reneg: no type %lu\n", (unsigned long)i); return; }
            GUID sub{}; UINT32 fw = 0, fh = 0;
            nt->GetGUID(MF_MT_SUBTYPE, &sub);
            MFGetAttributeSize(nt, MF_MT_FRAME_SIZE, &fw, &fh);
            if (sub == MFVideoFormat_NV12) {
                HRESULT sr = mft->SetOutputType(0, nt, 0);
                printf("  reneg -> NV12 %ux%u hr=0x%08lX\n", fw, fh, (unsigned long)sr);
                nt->Release(); return;
            }
            nt->Release();
        }
    };

    HRX(mft->ProcessMessage(MFT_MESSAGE_NOTIFY_BEGIN_STREAMING, 0));
    HRX(mft->ProcessMessage(MFT_MESSAGE_NOTIFY_START_OF_STREAM, 0));

    LONGLONG dur = 10000000LL / 60, t = 0;
    int produced = 0, streamchanges = 0;

    auto handle_output = [&](MFT_OUTPUT_DATA_BUFFER& ob) {
        produced++;
        if (ob.pSample && produced == want) {
            IMFMediaBuffer* mb = nullptr;
            if (SUCCEEDED(ob.pSample->GetBufferByIndex(0, &mb)) && mb) {
                IMFDXGIBuffer* dxb = nullptr;
                if (SUCCEEDED(mb->QueryInterface(__uuidof(IMFDXGIBuffer), (void**)&dxb)) && dxb) {
                    ID3D11Texture2D* tex = nullptr;
                    dxb->GetResource(__uuidof(ID3D11Texture2D), (void**)&tex);
                    UINT sub = 0; dxb->GetSubresourceIndex(&sub);
                    if (tex) { gpu_blit_and_dump(g, tex, sub, outbmp); tex->Release(); }
                    dxb->Release();
                } else {
                    printf("frame %d: no IMFDXGIBuffer (CPU buffer)\n", produced);
                }
                mb->Release();
            }
        }
        if (ob.pSample) ob.pSample->Release();
        if (ob.pEvents) ob.pEvents->Release();
    };

    for (size_t i = 0; i < aus.size(); ++i) {
        IMFMediaBuffer* buf = nullptr;
        HRX(MFCreateMemoryBuffer((DWORD)aus[i].len, &buf));
        BYTE* p = nullptr; DWORD mx = 0;
        buf->Lock(&p, &mx, nullptr);
        memcpy(p, data.data() + aus[i].off, aus[i].len);
        buf->Unlock();
        buf->SetCurrentLength((DWORD)aus[i].len);
        IMFSample* s = nullptr;
        HRX(MFCreateSample(&s));
        s->AddBuffer(buf); buf->Release();
        s->SetSampleTime(t); s->SetSampleDuration(dur);
        t += dur;

        for (int guard = 0; guard < 64; ++guard) {
            hr = mft->ProcessInput(0, s, 0);
            if (hr == S_OK) break;
            if (hr != MF_E_NOTACCEPTING) { printf("ProcessInput hr=0x%08lX at AU %zu\n", (unsigned long)hr, i); break; }
            MFT_OUTPUT_DATA_BUFFER ob{}; DWORD st = 0;
            HRESULT r = mft->ProcessOutput(0, 1, &ob, &st);
            if (r == MF_E_TRANSFORM_STREAM_CHANGE) { streamchanges++; renegotiate(); continue; }
            if (r == MF_E_TRANSFORM_NEED_MORE_INPUT) break;
            if (FAILED(r)) { printf("ProcessOutput hr=0x%08lX\n", (unsigned long)r); break; }
            handle_output(ob);
        }
        s->Release();
    }

    mft->ProcessMessage(MFT_MESSAGE_COMMAND_DRAIN, 0);
    for (int guard = 0; guard < 100000; ++guard) {
        MFT_OUTPUT_DATA_BUFFER ob{}; DWORD st = 0;
        HRESULT r = mft->ProcessOutput(0, 1, &ob, &st);
        if (r == MF_E_TRANSFORM_STREAM_CHANGE) { streamchanges++; renegotiate(); continue; }
        if (r == MF_E_TRANSFORM_NEED_MORE_INPUT) break;
        if (FAILED(r)) break;
        handle_output(ob);
    }
    printf("decoded=%d of %zu AUs streamchanges=%d\n", produced, aus.size(), streamchanges);

    if (g.ov) g.ov->Release(); if (g.out) g.out->Release();
    if (g.vp) g.vp->Release(); if (g.ve) g.ve->Release();
    g.vc->Release(); g.vd->Release(); g.ctx->Release(); g.dev->Release();
    mft->Release(); mgr->Release();
    MFShutdown(); CoUninitialize();
    return 0;
}
