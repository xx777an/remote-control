// mfprobe3.cpp - Media Foundation H.264 decoder -> D3D11 texture, dump raw NV12 of frame N.
// No video processor here: the probe only needs to know whether the decoded picture is correct.
#include <windows.h>
#include <initguid.h>
#include <d3d11.h>
#include <d3d10_1.h>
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

int main(int argc, char** argv) {
    setvbuf(stdout, NULL, _IONBF, 0);
    const char* file = argc > 1 ? argv[1] : "s42-mf.h264";
    int want = argc > 2 ? atoi(argv[2]) : 300;
    const char* outraw = argc > 3 ? argv[3] : "mf.nv12";

    HRX(CoInitializeEx(nullptr, COINIT_MULTITHREADED));
    HRX(MFStartup(MF_VERSION));

    ID3D11Device* dev = nullptr; ID3D11DeviceContext* ctx = nullptr;
    UINT flags = D3D11_CREATE_DEVICE_BGRA_SUPPORT | D3D11_CREATE_DEVICE_VIDEO_SUPPORT;
    HRX(D3D11CreateDevice(nullptr, D3D_DRIVER_TYPE_HARDWARE, nullptr, flags, nullptr, 0,
                          D3D11_SDK_VERSION, &dev, nullptr, &ctx));
    { IDXGIDevice* dxd = nullptr;
      if (SUCCEEDED(dev->QueryInterface(__uuidof(IDXGIDevice), (void**)&dxd)) && dxd) {
          IDXGIAdapter* ad = nullptr;
          if (SUCCEEDED(dxd->GetAdapter(&ad)) && ad) {
              DXGI_ADAPTER_DESC desc{};
              ad->GetDesc(&desc);
              printf("adapter: %ls vendor=0x%04X device=0x%04X\n", desc.Description, desc.VendorId, desc.DeviceId);
              ad->Release();
          }
          dxd->Release();
      } }
    { ID3D10Multithread* mt = nullptr;
      if (SUCCEEDED(dev->QueryInterface(__uuidof(ID3D10Multithread), (void**)&mt)) && mt) {
          mt->SetMultithreadProtected(TRUE); mt->Release(); } }

    UINT token = 0; IMFDXGIDeviceManager* mgr = nullptr;
    HRX(MFCreateDXGIDeviceManager(&token, &mgr));
    HRX(mgr->ResetDevice(dev, token));

    IMFTransform* mft = nullptr;
    HRESULT hr = CoCreateInstance(CLSID_MSH264DecoderMFT, nullptr, CLSCTX_INPROC_SERVER,
                                  __uuidof(IMFTransform), (void**)&mft);
    printf("MSH264DecoderMFT hr=0x%08lX\n", (unsigned long)hr);
    HRX(hr);
    { IMFAttributes* a = nullptr; UINT32 d11 = 0;
      if (SUCCEEDED(mft->GetAttributes(&a)) && a) {
          a->GetUINT32(MF_SA_D3D11_AWARE, &d11);
          printf("D3D11_AWARE=%u\n", d11);
          a->SetUINT32(MF_SA_D3D11_BINDFLAGS, D3D11_BIND_DECODER | D3D11_BIND_SHADER_RESOURCE);
          a->Release(); } }
    HRX(mft->ProcessMessage(MFT_MESSAGE_SET_D3D_MANAGER, (ULONG_PTR)mgr));

    auto data = read_all(file);
    auto aus = split_aus(data);
    printf("AUs %zu\n", aus.size());

    IMFMediaType* it = nullptr;
    HRX(MFCreateMediaType(&it));
    it->SetGUID(MF_MT_MAJOR_TYPE, MFMediaType_Video);
    it->SetGUID(MF_MT_SUBTYPE, MFVideoFormat_H264);
    HRX(mft->SetInputType(0, it, 0));
    it->Release();

    IMFMediaType* ot = nullptr;
    for (DWORD i = 0;; ++i) {
        IMFMediaType* cand = nullptr;
        if (FAILED(mft->GetOutputAvailableType(0, i, &cand))) break;
        GUID sub{}; UINT32 fw = 0, fh = 0;
        cand->GetGUID(MF_MT_SUBTYPE, &sub);
        MFGetAttributeSize(cand, MF_MT_FRAME_SIZE, &fw, &fh);
        if (!ot && sub == MFVideoFormat_NV12) { ot = cand; printf("out type NV12 %ux%u\n", fw, fh); continue; }
        cand->Release();
    }
    HRX(ot ? S_OK : E_FAIL);
    HRX(mft->SetOutputType(0, ot, 0));
    ot->Release();

    auto renegotiate = [&]() {
        for (DWORD i = 0;; ++i) {
            IMFMediaType* nt = nullptr;
            if (FAILED(mft->GetOutputAvailableType(0, i, &nt))) { printf("reneg failed\n"); return; }
            GUID sub{}; UINT32 fw = 0, fh = 0;
            nt->GetGUID(MF_MT_SUBTYPE, &sub);
            MFGetAttributeSize(nt, MF_MT_FRAME_SIZE, &fw, &fh);
            if (sub == MFVideoFormat_NV12) {
                HRESULT sr = mft->SetOutputType(0, nt, 0);
                printf("reneg -> %ux%u hr=0x%08lX\n", fw, fh, (unsigned long)sr);
                nt->Release(); return;
            }
            nt->Release();
        }
    };

    HRX(mft->ProcessMessage(MFT_MESSAGE_NOTIFY_BEGIN_STREAMING, 0));
    HRX(mft->ProcessMessage(MFT_MESSAGE_NOTIFY_START_OF_STREAM, 0));

    LONGLONG dur = 10000000LL / 60, t = 0;
    int produced = 0, changes = 0;
    ID3D11Texture2D* stage = nullptr;
    D3D11_TEXTURE2D_DESC sdesc{};
    bool dumped = false;

    auto handle = [&](MFT_OUTPUT_DATA_BUFFER& ob) {
        produced++;
        if (!ob.pSample || produced != want || dumped) { if (ob.pSample) ob.pSample->Release(); if (ob.pEvents) ob.pEvents->Release(); return; }
        IMFMediaBuffer* mb = nullptr;
        ob.pSample->GetBufferByIndex(0, &mb);
        IMFDXGIBuffer* dxb = nullptr;
        if (mb && SUCCEEDED(mb->QueryInterface(__uuidof(IMFDXGIBuffer), (void**)&dxb)) && dxb) {
            ID3D11Texture2D* tex = nullptr;
            dxb->GetResource(__uuidof(ID3D11Texture2D), (void**)&tex);
            if (tex) {
                D3D11_TEXTURE2D_DESC d{}; tex->GetDesc(&d);
                printf("frame %d: tex %ux%u fmt=%u array=%u\n", produced, d.Width, d.Height, d.Format, d.ArraySize);
                if (!stage) {
                    sdesc = d;
                    sdesc.Usage = D3D11_USAGE_STAGING; sdesc.BindFlags = 0;
                    sdesc.CPUAccessFlags = D3D11_CPU_ACCESS_READ; sdesc.MiscFlags = 0;
                    sdesc.ArraySize = 1;
                    HRX(dev->CreateTexture2D(&sdesc, nullptr, &stage));
                }
                UINT sub = 0; dxb->GetSubresourceIndex(&sub);
                {   // wait for the GPU to actually finish writing that texture before reading it
                    D3D11_QUERY_DESC qd{}; qd.Query = D3D11_QUERY_EVENT;
                    ID3D11Query* q = nullptr;
                    if (SUCCEEDED(dev->CreateQuery(&qd, &q)) && q) {
                        ctx->End(q);
                        int spins = 0;
                        while (ctx->GetData(q, nullptr, 0, 0) == S_FALSE) { Sleep(0); if (++spins > 2000000) break; }
                        q->Release();
                    }
                }
                ctx->CopySubresourceRegion(stage, 0, 0, 0, 0, tex, sub, nullptr);
                D3D11_MAPPED_SUBRESOURCE m{};
                HRX(ctx->Map(stage, 0, D3D11_MAP_READ, 0, &m));
                int W = (int)sdesc.Width, H = (int)sdesc.Height;
                FILE* f = fopen(outraw, "wb");
                for (int y = 0; y < H; ++y) fwrite((const uint8_t*)m.pData + (size_t)y * m.RowPitch, 1, (size_t)W, f);
                for (int y = 0; y < H / 2; ++y) fwrite((const uint8_t*)m.pData + (size_t)(H + y) * m.RowPitch, 1, (size_t)W, f);
                fclose(f);
                ctx->Unmap(stage, 0);
                printf("dumped %s (%dx%d)\n", outraw, W, H);
                dumped = true;
                tex->Release();
            }
            dxb->Release();
        }
        if (mb) mb->Release();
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
            if (hr != MF_E_NOTACCEPTING) { printf("ProcessInput 0x%08lX\n", (unsigned long)hr); break; }
            MFT_OUTPUT_DATA_BUFFER ob{}; DWORD st = 0;
            HRESULT r = mft->ProcessOutput(0, 1, &ob, &st);
            if (r == MF_E_TRANSFORM_STREAM_CHANGE) { changes++; renegotiate(); continue; }
            if (r == MF_E_TRANSFORM_NEED_MORE_INPUT) break;
            if (FAILED(r)) { printf("ProcessOutput 0x%08lX\n", (unsigned long)r); break; }
            handle(ob);
        }
        s->Release();
        if (dumped) break;
    }
    printf("produced=%d changes=%d dumped=%d\n", produced, changes, (int)dumped);

    if (stage) stage->Release();
    ctx->Release(); dev->Release();
    mft->Release(); mgr->Release();
    MFShutdown(); CoUninitialize();
    return 0;
}
