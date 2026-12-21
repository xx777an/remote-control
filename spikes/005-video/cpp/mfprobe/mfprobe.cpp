// mfprobe.cpp - does the Windows built-in H.264 decoder (Media Foundation) give us
// a correct GPU texture on this machine, from the same stream vpldec plays badly?
// Decodes an Annex B file, writes frame N as BMP. No window, no presentation.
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
#include <deque>

#pragma comment(lib, "mfplat")
#pragma comment(lib, "mfuuid")

static void hrx(HRESULT hr, const char* what) {
    if (FAILED(hr)) { printf("FATAL: %s hr=0x%08lX\n", what, (unsigned long)hr); exit(1); }
}

// ---- Annex B -> access units (same rule as vpldec) ----
struct Au { size_t off, len; };
static std::vector<Au> split_aus(const std::vector<uint8_t>& b) {
    std::vector<std::pair<size_t,size_t>> nals;
    size_t i = 0;
    while (i + 3 < b.size()) {
        if (b[i]==0 && b[i+1]==0 && b[i+2]==1) { nals.push_back({i,i+3}); i += 3; }
        else if (b[i]==0 && b[i+1]==0 && b[i+2]==0 && b[i+3]==1) { nals.push_back({i,i+4}); i += 4; }
        else i++;
    }
    std::vector<Au> aus; size_t begin = 0;
    for (auto& n : nals) {
        size_t hdr = n.second; if (hdr >= b.size()) break;
        int t = b[hdr] & 0x1F;
        if ((t == 1 || t == 5) && hdr+1 < b.size() && (b[hdr+1] & 0x80)) {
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
    std::vector<uint8_t> b(n); fread(b.data(), 1, n, f); fclose(f); return b;
}

static bool write_bmp(const char* path, const uint8_t* bgra, int w, int h, int stride) {
    FILE* f = fopen(path, "wb"); if (!f) return false;
    int row = w * 3, pad = (4 - (row & 3)) & 3, img = (row + pad) * h, sz = 54 + img;
    uint8_t hd[54] = {'B','M'};
    *(int*)(hd+2) = sz; *(int*)(hd+10) = 54; *(int*)(hd+14) = 40;
    *(int*)(hd+18) = w; *(int*)(hd+22) = h; *(short*)(hd+26) = 1; *(short*)(hd+28) = 24;
    *(int*)(hd+34) = img;
    fwrite(hd, 1, 54, f);
    std::vector<uint8_t> line(row + pad, 0);
    for (int y = h - 1; y >= 0; --y) {
        const uint8_t* s = bgra + (size_t)y * stride;
        for (int x = 0; x < w; ++x) { line[x*3+0] = s[x*4+0]; line[x*3+1] = s[x*4+1]; line[x*3+2] = s[x*4+2]; }
        fwrite(line.data(), 1, line.size(), f);
    }
    fclose(f); return true;
}

int main(int argc, char** argv) {
    const char* file = argc > 1 ? argv[1] : "out/s42-chk.h264";
    int want = argc > 2 ? atoi(argv[2]) : 300;
    const char* outbmp = argc > 3 ? argv[3] : "out/mf-frame.bmp";

    CoInitializeEx(nullptr, COINIT_MULTITHREADED);
    hrx(MFStartup(MF_VERSION), "MFStartup");

    // D3D11 device that a decoder MFT can use
    ID3D11Device* dev = nullptr; ID3D11DeviceContext* ctx = nullptr;
    D3D_FEATURE_LEVEL got{};
    UINT flags = D3D11_CREATE_DEVICE_BGRA_SUPPORT | D3D11_CREATE_DEVICE_VIDEO_SUPPORT;
    HRESULT hr = D3D11CreateDevice(nullptr, D3D_DRIVER_TYPE_HARDWARE, nullptr, flags, nullptr, 0,
                                   D3D11_SDK_VERSION, &dev, &got, &ctx);
    hrx(hr, "D3D11CreateDevice");
    ID3D10Multithread* mt = nullptr;
    if (SUCCEEDED(dev->QueryInterface(__uuidof(ID3D10Multithread), (void**)&mt)) && mt) {
        mt->SetMultithreadProtected(TRUE); mt->Release();
    }

    UINT token = 0;
    IMFDXGIDeviceManager* mgr = nullptr;
    hrx(MFCreateDXGIDeviceManager(&token, &mgr), "MFCreateDXGIDeviceManager");
    hrx(mgr->ResetDevice(dev, token), "ResetDevice");

    // The built-in "Microsoft H264 Video Decoder MFT" is the one that does DXVA/D3D11VA
    // on every vendor; vendor MFTs are optional extras. Try it first, then any hardware MFT.
    IMFTransform* mft = nullptr;
    hr = CoCreateInstance(CLSID_MSH264DecoderMFT, nullptr, CLSCTX_INPROC_SERVER,
                          __uuidof(IMFTransform), (void**)&mft);
    printf("CMSH264DecoderMFT: hr=0x%08lX mft=%p\n", (unsigned long)hr, (void*)mft);
    if (FAILED(hr)) mft = nullptr;
    if (!mft) {
        IMFActivate** acts = nullptr; UINT n = 0;
        MFT_REGISTER_TYPE_INFO in_t = { MFMediaType_Video, MFVideoFormat_H264 };
        MFT_REGISTER_TYPE_INFO out_t = { MFMediaType_Video, MFVideoFormat_NV12 };
        hrx(MFTEnumEx(MFT_CATEGORY_VIDEO_DECODER, MFT_ENUM_FLAG_SORTANDFILTER,
                      &in_t, &out_t, &acts, &n), "MFTEnumEx");
        printf("H.264 decoders enumerated: %u\n", n);
        for (UINT i = 0; i < n && !mft; ++i) {
            IMFTransform* cand = nullptr;
            if (SUCCEEDED(acts[i]->ActivateObject(__uuidof(IMFTransform), (void**)&cand)) && cand) mft = cand;
        }
        for (UINT i = 0; i < n; ++i) acts[i]->Release();
        CoTaskMemFree(acts);
    }
    hrx(mft ? S_OK : E_FAIL, "no H.264 decoder MFT");
    { IMFAttributes* a = nullptr; UINT32 d3d = 0, d11 = 0;
      if (SUCCEEDED(mft->GetAttributes(&a)) && a) {
          a->GetUINT32(MF_SA_D3D_AWARE, &d3d); a->GetUINT32(MF_SA_D3D11_AWARE, &d11);
          printf("mft says D3D_AWARE=%u D3D11_AWARE=%u\n", d3d, d11); a->Release(); } }

    // tell it about the D3D manager
    IMFAttributes* attrs = nullptr;
    hrx(mft->GetAttributes(&attrs), "GetAttributes");
    attrs->SetUINT32(MF_SA_D3D11_BINDFLAGS, D3D11_BIND_DECODER | D3D11_BIND_SHADER_RESOURCE);
    attrs->Release();
    hrx(mft->ProcessMessage(MFT_MESSAGE_SET_D3D_MANAGER, (ULONG_PTR)mgr), "SET_D3D_MANAGER");

    auto data = read_all(file);
    auto aus = split_aus(data);
    printf("AUs %zu\n", aus.size());

    // input type: H.264 with sequence header (first SPS/PPS found)
    IMFMediaType* it = nullptr;
    hrx(MFCreateMediaType(&it), "MFCreateMediaType");
    it->SetGUID(MF_MT_MAJOR_TYPE, MFMediaType_Video);
    it->SetGUID(MF_MT_SUBTYPE, MFVideoFormat_H264);
    hrx(mft->SetInputType(0, it, 0), "SetInputType");
    it->Release();

    // ask the decoder which output types it will accept (NV12 with a frame size, usually)
    IMFMediaType* ot = nullptr;
    for (DWORD i = 0; ; ++i) {
        IMFMediaType* cand = nullptr;
        HRESULT r = mft->GetOutputAvailableType(0, i, &cand);
        if (r == MF_E_NO_MORE_TYPES) break;
        if (FAILED(r)) { printf("GetOutputAvailableType(%lu) hr=0x%08lX\n", (unsigned long)i, (unsigned long)r); break; }
        GUID sub{}; UINT32 fw0 = 0, fh0 = 0; cand->GetGUID(MF_MT_SUBTYPE, &sub);
        MFGetAttributeSize(cand, MF_MT_FRAME_SIZE, &fw0, &fh0);
        printf("  out type %lu: fmt=%08lX-%04X frame=%ux%u\n", (unsigned long)i,
               (unsigned long)sub.Data1, sub.Data2, fw0, fh0);
        if (!ot && sub == MFVideoFormat_NV12) { ot = cand; continue; }
        cand->Release();
    }
    hrx(ot ? S_OK : E_FAIL, "no NV12 output type");
    hrx(mft->SetOutputType(0, ot, 0), "SetOutputType");

    MFT_OUTPUT_STREAM_INFO si{};
    hrx(mft->GetOutputStreamInfo(0, &si), "GetOutputStreamInfo");
    printf("output stream: flags=0x%X size=%u align=%u\n", si.dwFlags, si.cbSize, si.cbAlignment);

    UINT32 fw2 = 0, fh2 = 0; MFGetAttributeSize(ot, MF_MT_FRAME_SIZE, &fw2, &fh2);
    int W = (int)fw2, H = (int)fh2;
    printf("frame size %dx%d\n", W, H);
    ot->Release();

    hrx(mft->ProcessMessage(MFT_MESSAGE_NOTIFY_BEGIN_STREAMING, 0), "BEGIN_STREAMING");
    hrx(mft->ProcessMessage(MFT_MESSAGE_NOTIFY_START_OF_STREAM, 0), "START_OF_STREAM");

    LONGLONG dur = 10000000LL / 60;   // source was ~60-95 fps; exact value is irrelevant here
    int produced = 0;
    LONGLONG t = 0;
    for (size_t i = 0; i < aus.size(); ++i) {
        IMFMediaBuffer* buf = nullptr;
        hrx(MFCreateMemoryBuffer((DWORD)aus[i].len, &buf), "MFCreateMemoryBuffer");
        BYTE* p = nullptr; DWORD mx = 0;
        buf->Lock(&p, &mx, nullptr);
        memcpy(p, data.data() + aus[i].off, aus[i].len);
        buf->Unlock(); buf->SetCurrentLength((DWORD)aus[i].len);
        IMFSample* s = nullptr;
        MFCreateSample(&s);
        s->AddBuffer(buf); buf->Release();
        s->SetSampleTime(t); s->SetSampleDuration(dur);
        t += dur;
        hr = mft->ProcessInput(0, s, 0);
        s->Release();
        if (hr == MF_E_NOTACCEPTING) {
            // drain, then retry once
            for (;;) {
                MFT_OUTPUT_DATA_BUFFER ob{}; ob.dwStreamID = 0;
                DWORD st = 0;
                HRESULT r = mft->ProcessOutput(0, 1, &ob, &st);
                if (r == MF_E_TRANSFORM_NEED_MORE_INPUT) break;
                if (FAILED(r)) { if (r == MF_E_TRANSFORM_STREAM_CHANGE) { printf("stream change\n"); break; } printf("out hr=0x%08lX\n", (unsigned long)r); break; }
                produced++;
                if (ob.pSample) {
                    if (produced == want) {
                        IMFMediaBuffer* mb = nullptr; ob.pSample->GetBufferByIndex(0, &mb);
                        IMFDXGIBuffer* dxb = nullptr;
                        if (mb && SUCCEEDED(mb->QueryInterface(__uuidof(IMFDXGIBuffer), (void**)&dxb)) && dxb) {
                            ID3D11Texture2D* tex = nullptr;
                            dxb->GetResource(__uuidof(ID3D11Texture2D), (void**)&tex);
                            UINT sub = 0; dxb->GetSubresourceIndex(&sub);
                            if (tex) {
                                D3D11_TEXTURE2D_DESC d{}; tex->GetDesc(&d);
                                printf("frame %d on texture %ux%u fmt=%u sub=%u\n", produced, d.Width, d.Height, d.Format, sub);
                                // NV12 -> BGRA with the video processor (same as the client does)
                                ID3D11VideoDevice* vd = nullptr; dev->QueryInterface(__uuidof(ID3D11VideoDevice), (void**)&vd);
                                ID3D11VideoContext* vc = nullptr; ctx->QueryInterface(__uuidof(ID3D11VideoContext), (void**)&vc);
                                ID3D11VideoProcessorEnumerator* ve = nullptr; ID3D11VideoProcessor* vp = nullptr;
                                D3D11_VIDEO_PROCESSOR_CONTENT_DESC cd{};
                                cd.InputFrameFormat = D3D11_VIDEO_FRAME_FORMAT_PROGRESSIVE;
                                cd.InputWidth = d.Width; cd.InputHeight = d.Height;
                                cd.OutputWidth = d.Width; cd.OutputHeight = d.Height;
                                cd.Usage = D3D11_VIDEO_USAGE_PLAYBACK_NORMAL;
                                if (vd && vc && SUCCEEDED(vd->CreateVideoProcessorEnumerator(&cd, &ve)) &&
                                    SUCCEEDED(vd->CreateVideoProcessor(ve, 0, &vp))) {
                                    D3D11_TEXTURE2D_DESC od = d;
                                    od.Format = DXGI_FORMAT_B8G8R8A8_UNORM; od.Usage = D3D11_USAGE_DEFAULT;
                                    od.BindFlags = D3D11_BIND_RENDER_TARGET | D3D11_BIND_SHADER_RESOURCE; od.MiscFlags = 0;
                                    ID3D11Texture2D* outt = nullptr;
                                    if (SUCCEEDED(dev->CreateTexture2D(&od, nullptr, &outt))) {
                                        D3D11_VIDEO_PROCESSOR_INPUT_VIEW_DESC ivd{};
                                        ivd.FourCC = 0; ivd.ViewDimension = D3D11_VPIV_DIMENSION_TEXTURE2D;
                                        ivd.Texture2D.MipSlice = 0; ivd.Texture2D.ArraySlice = sub;
                                        ID3D11VideoProcessorInputView* iv = nullptr;
                                        vd->CreateVideoProcessorInputView(tex, ve, &ivd, &iv);
                                        D3D11_VIDEO_PROCESSOR_OUTPUT_VIEW_DESC ovd{};
                                        ovd.ViewDimension = D3D11_VPOV_DIMENSION_TEXTURE2D;
                                        ID3D11VideoProcessorOutputView* ov = nullptr;
                                        vd->CreateVideoProcessorOutputView(outt, ve, &ovd, &ov);
                                        if (iv && ov) {
                                            vc->VideoProcessorSetStreamFrameFormat(vp, 0, D3D11_VIDEO_FRAME_FORMAT_PROGRESSIVE);
                                            vc->VideoProcessorSetStreamOutputRate(vp, 0, (D3D11_VIDEO_PROCESSOR_OUTPUT_RATE)0, TRUE, nullptr);
                                            vc->VideoProcessorSetOutputTargetRect(vp, TRUE, nullptr);
                                            vc->VideoProcessorSetStreamDestRect(vp, 0, TRUE, nullptr);
                                            RECT src{}; src.right = d.Width; src.bottom = d.Height;
                                            vc->VideoProcessorSetStreamSourceRect(vp, 0, TRUE, &src);
                                            hrx(vc->VideoProcessorBlt(vp, ov, 0, 1, nullptr), "Blt");
                                            D3D11_TEXTURE2D_DESC sd = od; sd.Usage = D3D11_USAGE_STAGING;
                                            sd.BindFlags = 0; sd.CPUAccessFlags = D3D11_CPU_ACCESS_READ;
                                            ID3D11Texture2D* st = nullptr;
                                            hrx(dev->CreateTexture2D(&sd, nullptr, &st), "staging");
                                            ctx->CopyResource(st, outt);
                                            D3D11_MAPPED_SUBRESOURCE m{};
                                            hrx(ctx->Map(st, 0, D3D11_MAP_READ, 0, &m), "Map");
                                            write_bmp(outbmp, (const uint8_t*)m.pData, d.Width, d.Height, (int)m.RowPitch);
                                            ctx->Unmap(st, 0);
                                            printf("dumped %s\n", outbmp);
                                        }
                                        if (iv) iv->Release(); if (ov) ov->Release();
                                        outt->Release();
                                    }
                                }
                                if (vp) vp->Release(); if (ve) ve->Release(); if (vc) vc->Release(); if (vd) vd->Release();
                                tex->Release();
                            }
                            dxb->Release();
                        }
                        if (mb) mb->Release();
                    }
                    ob.pSample->Release();
                }
                if (ob.pEvents) ob.pEvents->Release();
            }
        }
    }
    // flush
    mft->ProcessMessage(MFT_MESSAGE_COMMAND_DRAIN, 0);
    for (;;) {
        MFT_OUTPUT_DATA_BUFFER ob{}; DWORD st = 0;
        HRESULT r = mft->ProcessOutput(0, 1, &ob, &st);
        if (r == MF_E_TRANSFORM_NEED_MORE_INPUT) break;
        if (FAILED(r)) break;
        produced++;
        if (ob.pSample) ob.pSample->Release();
        if (ob.pEvents) ob.pEvents->Release();
    }
    printf("decoded=%d of %zu AUs\n", produced, aus.size());

    mft->Release(); mgr->Release(); ctx->Release(); dev->Release();
    MFShutdown(); CoUninitialize();
    return 0;
}
