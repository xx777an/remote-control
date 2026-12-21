// S4.2 client spike: H.264 AUs -> hardware decode (oneVPL, D3D11) -> VideoProcessorBlt -> flip-model
// swapchain -> cursor sprite composited locally in the same backbuffer.
//
// The point of this binary is that presentation is ours: no canvas, no browser compositor, no CPU
// pixel copy between decode and scanout. Everything measurable is reported as JSON.
//
// Input wire format (vplenc --out s32:pipe, see cpp/vplenc/threaded.hpp:98):
//   u32 length | u64 pts (90 kHz) | H.264 access unit (Annex B)
// --annexb <file> reads raw Annex B instead (access units split on first_mb_in_slice == 0).
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <d3d11.h>
#include <d3d10.h>
#include <dxgi1_4.h>
#include <d3dcompiler.h>
#include <winhttp.h>
#include <chrono>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <string>
#include <vector>
#include <deque>
#include <mutex>
#include <thread>
#include <condition_variable>
#include <algorithm>

#define ONEVPL_EXPERIMENTAL
#include <vpl/mfx.h>
#include <vpl/mfxmemory.h>

// ------------------------------------------------------------------ oneVPL (loaded by hand)
typedef mfxLoader(MFX_CDECL* PFN_MFXLoad)(void);
typedef void(MFX_CDECL* PFN_MFXUnload)(mfxLoader);
typedef mfxConfig(MFX_CDECL* PFN_MFXCreateConfig)(mfxLoader);
typedef mfxStatus(MFX_CDECL* PFN_MFXSetConfigFilterProperty)(mfxConfig, const mfxU8*, mfxVariant);
typedef mfxStatus(MFX_CDECL* PFN_MFXCreateSession)(mfxLoader, mfxU32, mfxSession*);
typedef mfxStatus(MFX_CDECL* PFN_MFXClose)(mfxSession);
typedef mfxStatus(MFX_CDECL* PFN_MFXVideoCORE_SetHandle)(mfxSession, mfxHandleType, mfxHDL);
typedef mfxStatus(MFX_CDECL* PFN_MFXVideoCORE_SetFrameAllocator)(mfxSession, mfxFrameAllocator*);
typedef mfxStatus(MFX_CDECL* PFN_MFXVideoCORE_GetHandle)(mfxSession, mfxHandleType, mfxHDL*);
typedef mfxStatus(MFX_CDECL* PFN_MFXMemory_GetSurfaceForDecode)(mfxSession, mfxFrameSurface1**);
typedef mfxStatus(MFX_CDECL* PFN_MFXVideoCORE_SyncOperation)(mfxSession, mfxSyncPoint, mfxU32);
typedef mfxStatus(MFX_CDECL* PFN_MFXVideoDECODE_Query)(mfxSession, mfxVideoParam*, mfxVideoParam*);
typedef mfxStatus(MFX_CDECL* PFN_MFXVideoDECODE_QueryIOSurf)(mfxSession, mfxVideoParam*, mfxFrameAllocRequest*);
typedef mfxStatus(MFX_CDECL* PFN_MFXVideoDECODE_Init)(mfxSession, mfxVideoParam*);
typedef mfxStatus(MFX_CDECL* PFN_MFXVideoDECODE_DecodeHeader)(mfxSession, mfxBitstream*, mfxVideoParam*);
typedef mfxStatus(MFX_CDECL* PFN_MFXVideoDECODE_DecodeFrameAsync)(mfxSession, mfxBitstream*, mfxFrameSurface1*,
                                                                 mfxFrameSurface1**, mfxSyncPoint*);
typedef mfxStatus(MFX_CDECL* PFN_MFXVideoDECODE_Close)(mfxSession);

static PFN_MFXLoad p_MFXLoad;
static PFN_MFXUnload p_MFXUnload;
static PFN_MFXCreateConfig p_MFXCreateConfig;
static PFN_MFXSetConfigFilterProperty p_MFXSetConfigFilterProperty;
static PFN_MFXCreateSession p_MFXCreateSession;
static PFN_MFXClose p_MFXClose;
static PFN_MFXVideoCORE_SetHandle p_SetHandle;
static PFN_MFXVideoCORE_SetFrameAllocator p_SetAlloc;
static PFN_MFXVideoCORE_GetHandle p_GetHandle;
static PFN_MFXMemory_GetSurfaceForDecode p_GetSurfaceForDecode;
static PFN_MFXVideoCORE_SyncOperation p_SyncOp;
static PFN_MFXVideoDECODE_Query p_DecQuery;
static PFN_MFXVideoDECODE_QueryIOSurf p_DecQueryIOSurf;
static PFN_MFXVideoDECODE_DecodeHeader p_DecHeader;
static PFN_MFXVideoDECODE_Init p_DecInit;
static PFN_MFXVideoDECODE_DecodeFrameAsync p_DecodeFrameAsync;
static PFN_MFXVideoDECODE_Close p_DecClose;

static bool LoadVpl() {
    HMODULE m = LoadLibraryW(L"libvpl.dll");
    if (!m) {
        printf("FATAL: libvpl.dll not loadable (err %lu)\n", GetLastError());
        return false;
    }
    auto get = [&](const char* n) -> void* {
        void* f = (void*)GetProcAddress(m, n);
        if (!f) printf("FATAL: libvpl.dll missing export %s\n", n);
        return f;
    };
    p_MFXLoad = (PFN_MFXLoad)get("MFXLoad");
    p_MFXUnload = (PFN_MFXUnload)get("MFXUnload");
    p_MFXCreateConfig = (PFN_MFXCreateConfig)get("MFXCreateConfig");
    p_MFXSetConfigFilterProperty = (PFN_MFXSetConfigFilterProperty)get("MFXSetConfigFilterProperty");
    p_MFXCreateSession = (PFN_MFXCreateSession)get("MFXCreateSession");
    p_MFXClose = (PFN_MFXClose)get("MFXClose");
    p_SetHandle = (PFN_MFXVideoCORE_SetHandle)get("MFXVideoCORE_SetHandle");
    p_SetAlloc = (PFN_MFXVideoCORE_SetFrameAllocator)get("MFXVideoCORE_SetFrameAllocator");
    p_GetHandle = (PFN_MFXVideoCORE_GetHandle)get("MFXVideoCORE_GetHandle");
    p_GetSurfaceForDecode = (PFN_MFXMemory_GetSurfaceForDecode)get("MFXMemory_GetSurfaceForDecode");
    p_SyncOp = (PFN_MFXVideoCORE_SyncOperation)get("MFXVideoCORE_SyncOperation");
    p_DecQuery = (PFN_MFXVideoDECODE_Query)get("MFXVideoDECODE_Query");
    p_DecQueryIOSurf = (PFN_MFXVideoDECODE_QueryIOSurf)get("MFXVideoDECODE_QueryIOSurf");
    p_DecHeader = (PFN_MFXVideoDECODE_DecodeHeader)get("MFXVideoDECODE_DecodeHeader");
    p_DecInit = (PFN_MFXVideoDECODE_Init)get("MFXVideoDECODE_Init");
    p_DecodeFrameAsync = (PFN_MFXVideoDECODE_DecodeFrameAsync)get("MFXVideoDECODE_DecodeFrameAsync");
    p_DecClose = (PFN_MFXVideoDECODE_Close)get("MFXVideoDECODE_Close");
    return p_MFXLoad && p_DecodeFrameAsync && p_DecInit;
}

static const char* sts_name(mfxStatus s) {
    switch (s) {
        case MFX_ERR_NONE: return "OK";
        case MFX_ERR_UNKNOWN: return "UNKNOWN";
        case MFX_ERR_NULL_PTR: return "NULL_PTR";
        case MFX_ERR_UNSUPPORTED: return "UNSUPPORTED";
        case MFX_ERR_MEMORY_ALLOC: return "MEMORY_ALLOC";
        case MFX_ERR_NOT_ENOUGH_BUFFER: return "NOT_ENOUGH_BUFFER";
        case MFX_ERR_INVALID_HANDLE: return "INVALID_HANDLE";
        case MFX_ERR_LOCK_MEMORY: return "LOCK_MEMORY";
        case MFX_ERR_NOT_INITIALIZED: return "NOT_INITIALIZED";
        case MFX_ERR_NOT_FOUND: return "NOT_FOUND";
        case MFX_ERR_MORE_DATA: return "MORE_DATA";
        case MFX_ERR_MORE_SURFACE: return "MORE_SURFACE";
        case MFX_ERR_ABORTED: return "ABORTED";
        case MFX_ERR_DEVICE_LOST: return "DEVICE_LOST";
        case MFX_ERR_INCOMPATIBLE_VIDEO_PARAM: return "INCOMPATIBLE_VIDEO_PARAM";
        case MFX_ERR_INVALID_VIDEO_PARAM: return "INVALID_VIDEO_PARAM";
        case MFX_WRN_IN_EXECUTION: return "WRN_IN_EXECUTION";
        case MFX_WRN_DEVICE_BUSY: return "WRN_DEVICE_BUSY";
        case MFX_WRN_VIDEO_PARAM_CHANGED: return "WRN_VIDEO_PARAM_CHANGED";
        default: return "?";
    }
}

// ------------------------------------------------------------------ helpers
using clk = std::chrono::steady_clock;
static double ms_between(clk::time_point a, clk::time_point b) {
    return std::chrono::duration<double, std::milli>(b - a).count();
}
static double pct(std::vector<double> v, double p) {
    if (v.empty()) return 0.0;
    std::sort(v.begin(), v.end());
    size_t i = (size_t)(v.size() * p);
    if (i >= v.size()) i = v.size() - 1;
    return v[i];
}
template <typename T>
struct Com {
    T* p = nullptr;
    Com() = default;
    Com(const Com&) = delete;
    Com& operator=(const Com&) = delete;
    ~Com() { reset(); }
    void reset() {
        if (p) {
            p->Release();
            p = nullptr;
        }
    }
    T* get() const { return p; }
    T** operator&() { return &p; }
    T* operator->() const { return p; }
    operator bool() const { return p != nullptr; }
};

// ------------------------------------------------------------------ decoder surface allocator
// Same lesson as the encoder: GetHDL is how the runtime gets the real ID3D11Texture2D*; without it
// every DecodeFrameAsync fails with DEVICE_FAILED.
struct DecAlloc {
    ID3D11Device* dev = nullptr;
    UINT bind = D3D11_BIND_DECODER;
    struct Pool {
        std::vector<ID3D11Texture2D*> tex;
        std::vector<mfxMemId> mids;
    };
    std::vector<Pool*> pools;

    static mfxStatus MFX_CDECL Alloc(mfxHDL pthis, mfxFrameAllocRequest* req, mfxFrameAllocResponse* resp) {
        auto* a = (DecAlloc*)pthis;
        mfxU32 n = req->NumFrameSuggested ? req->NumFrameSuggested : req->NumFrameMin;
        auto* pool = new Pool();
        for (mfxU32 i = 0; i < n; i++) {
            D3D11_TEXTURE2D_DESC d = {};
            d.Width = req->Info.Width;
            d.Height = req->Info.Height;
            d.MipLevels = 1;
            d.ArraySize = 1;
            d.Format = DXGI_FORMAT_NV12;
            d.SampleDesc.Count = 1;
            d.Usage = D3D11_USAGE_DEFAULT;
            d.BindFlags = a->bind;
            if (const char* m = getenv("S42_MISC")) d.MiscFlags = (UINT)strtoul(m, nullptr, 0);
            ID3D11Texture2D* t = nullptr;
            HRESULT hr = a->dev->CreateTexture2D(&d, nullptr, &t);
            if (FAILED(hr)) {
                printf("alloc: NV12 %ux%u bind=0x%X failed hr=0x%08lX\n", d.Width, d.Height, d.BindFlags,
                       (unsigned long)hr);
                return MFX_ERR_MEMORY_ALLOC;
            }
            pool->tex.push_back(t);
            pool->mids.push_back((mfxMemId)t);
        }
        a->pools.push_back(pool);
        resp->mids = pool->mids.data();
        resp->NumFrameActual = (mfxU16)pool->tex.size();
        return MFX_ERR_NONE;
    }
    static mfxStatus MFX_CDECL Lock(mfxHDL, mfxMemId mid, mfxFrameData* p) {
        p->MemId = mid;
        p->Pitch = 0;
        return MFX_ERR_NONE;
    }
    static mfxStatus MFX_CDECL Unlock(mfxHDL, mfxMemId, mfxFrameData*) { return MFX_ERR_NONE; }
    static mfxStatus MFX_CDECL GetHDL(mfxHDL, mfxMemId mid, mfxHDL* h) {
        *h = (mfxHDL)mid;
        return MFX_ERR_NONE;
    }
    static mfxStatus MFX_CDECL FreeCB(mfxHDL pthis, mfxFrameAllocResponse* resp) {
        auto* a = (DecAlloc*)pthis;
        for (size_t i = 0; i < a->pools.size(); i++) {
            if (a->pools[i]->mids.data() == resp->mids) {
                for (auto* t : a->pools[i]->tex) t->Release();
                delete a->pools[i];
                a->pools.erase(a->pools.begin() + i);
                break;
            }
        }
        return MFX_ERR_NONE;
    }
};

// ------------------------------------------------------------------ access unit source
struct AU {
    std::vector<uint8_t> data;
    uint64_t pts = 0;  // 90 kHz, from the stream
    clk::time_point at;
};

struct Source {
    std::deque<AU> q;
    std::mutex m;
    std::condition_variable cv;
    bool eof = false;
    long long bytes = 0;
    int aus = 0;
    int bad_start = 0;

    void push(AU&& a) {
        std::lock_guard<std::mutex> lk(m);
        q.push_back(std::move(a));
        aus++;
        cv.notify_one();
    }
    bool pop(AU& out) {
        std::lock_guard<std::mutex> lk(m);
        if (q.empty()) return false;
        out = std::move(q.front());
        q.pop_front();
        return true;
    }
    size_t depth() {
        std::lock_guard<std::mutex> lk(m);
        return q.size();
    }
    void finish() {
        std::lock_guard<std::mutex> lk(m);
        eof = true;
        cv.notify_one();
    }
};

// Split raw Annex B into access units: a VCL NAL whose first_mb_in_slice == 0 starts a new picture.
static bool is_vcl(uint8_t h) {
    uint8_t t = h & 0x1f;
    return t == 1 || t == 5;
}
static void split_annexb(const std::vector<uint8_t>& buf, std::vector<std::pair<size_t, size_t>>& out) {
    std::vector<std::pair<size_t, size_t>> nals;  // (start-code offset, NAL header offset)
    for (size_t i = 0; i + 3 < buf.size(); i++) {
        if (buf[i] == 0 && buf[i + 1] == 0 && buf[i + 2] == 1) {
            nals.push_back({i, i + 3});
            i += 2;
        } else if (i + 4 < buf.size() && buf[i] == 0 && buf[i + 1] == 0 && buf[i + 2] == 0 && buf[i + 3] == 1) {
            nals.push_back({i, i + 4});
            i += 3;
        }
    }
    if (nals.empty()) return;
    size_t au_begin = 0;
    for (auto& n : nals) {
        size_t hdr = n.second;
        if (hdr >= buf.size()) break;
        if (is_vcl(buf[hdr])) {
            size_t payload = hdr + 1;
            if (payload < buf.size() && (buf[payload] & 0x80)) {  // first_mb_in_slice == 0 -> new picture
                if (n.first > au_begin) out.push_back({au_begin, n.first - au_begin});
                au_begin = n.first;
            }
        }
    }
    if (au_begin < buf.size()) out.push_back({au_begin, buf.size() - au_begin});
}

static void reader_url(Source* src, std::string url, double seconds) {
    // http://host:port/path
    std::wstring w(url.begin(), url.end());
    URL_COMPONENTS uc = {};
    uc.dwStructSize = sizeof(uc);
    wchar_t host[256] = {}, path[1024] = {};
    uc.lpszHostName = host; uc.dwHostNameLength = 256;
    uc.lpszUrlPath = path; uc.dwUrlPathLength = 1024;
    if (!WinHttpCrackUrl(w.c_str(), 0, 0, &uc)) {
        printf("FATAL: bad url\n");
        src->finish();
        return;
    }
    HINTERNET ses = WinHttpOpen(L"s42-vpldec/1.0", WINHTTP_ACCESS_TYPE_NO_PROXY, NULL, NULL, 0);
    HINTERNET con = WinHttpConnect(ses, host, uc.nPort, 0);
    HINTERNET req = WinHttpOpenRequest(con, L"GET", path, NULL, NULL, NULL, 0);
    WinHttpSetTimeouts(req, 5000, 5000, 30000, 30000);
    if (!WinHttpSendRequest(req, NULL, 0, NULL, 0, 0, 0) || !WinHttpReceiveResponse(req, NULL)) {
        printf("FATAL: http request failed %lu\n", GetLastError());
        src->finish();
        return;
    }
    std::vector<uint8_t> acc;
    auto t0 = clk::now();
    std::vector<uint8_t> chunk(65536);
    while (ms_between(t0, clk::now()) < seconds * 1000.0) {
        DWORD got = 0;
        if (!WinHttpReadData(req, chunk.data(), (DWORD)chunk.size(), &got)) break;
        if (!got) break;
        src->bytes += got;
        acc.insert(acc.end(), chunk.begin(), chunk.begin() + got);
        size_t off = 0;
        while (acc.size() - off >= 12) {
            uint32_t n;
            uint64_t pts;
            memcpy(&n, acc.data() + off, 4);
            memcpy(&pts, acc.data() + off + 4, 8);
            if (n == 0 || n > 8u << 20) {
                // Joining a live stream lands mid-header: re-sync byte by byte instead of
                // clearing everything, otherwise the whole session stays misaligned.
                off++;
                src->bad_start++;
                continue;
            }
            if (acc.size() - off < (size_t)n + 12) break;
            {
                const uint8_t* h = acc.data() + off + 12;
                bool sc = (n >= 5) && (h[0] == 0 && h[1] == 0 && (h[2] == 1 || (h[2] == 0 && h[3] == 1)));
                if (!sc) {
                    off++;
                    src->bad_start++;
                    continue;
                }
            }
            AU a;
            a.data.assign(acc.begin() + off + 12, acc.begin() + off + 12 + n);
            if (!(n >= 4 && a.data[0] == 0 && a.data[1] == 0 &&
                  (a.data[2] == 1 || (a.data[2] == 0 && n >= 5 && a.data[3] == 1)))) {
                src->bad_start++;
                if (src->bad_start <= 3)
                    printf("AU without start code: n=%u first bytes %02X %02X %02X %02X %02X\n", n,
                           a.data.size() > 0 ? a.data[0] : 0, a.data.size() > 1 ? a.data[1] : 0,
                           a.data.size() > 2 ? a.data[2] : 0, a.data.size() > 3 ? a.data[3] : 0,
                           a.data.size() > 4 ? a.data[4] : 0);
            }
            a.pts = pts;
            a.at = clk::now();
            src->push(std::move(a));
            off += 12 + n;
        }
        if (off) acc.erase(acc.begin(), acc.begin() + off);
    }
    src->finish();
    WinHttpCloseHandle(req);
    WinHttpCloseHandle(con);
    WinHttpCloseHandle(ses);
}

static void reader_file(Source* src, std::string path) {
    FILE* f = fopen(path.c_str(), "rb");
    if (!f) {
        printf("FATAL: cannot open %s\n", path.c_str());
        src->finish();
        return;
    }
    std::vector<uint8_t> buf;
    uint8_t tmp[1 << 16];
    size_t n;
    while ((n = fread(tmp, 1, sizeof(tmp), f)) > 0) buf.insert(buf.end(), tmp, tmp + n);
    fclose(f);
    src->bytes = (long long)buf.size();
    std::vector<std::pair<size_t, size_t>> aus;
    split_annexb(buf, aus);
    uint64_t pts = 0;
    for (auto& a : aus) {
        AU au;
        au.data.assign(buf.begin() + a.first, buf.begin() + a.first + a.second);
        au.pts = pts;
        pts += 90000 / 60;  // nominal 60 fps for a raw file
        au.at = clk::now();
        src->push(std::move(au));
    }
    src->finish();
}

// ------------------------------------------------------------------ cursor sprite
struct CursorTex {
    Com<ID3D11Texture2D> tex;
    Com<ID3D11ShaderResourceView> srv;
    int w = 26, h = 26;
};

static void emit_cursor_texture(ID3D11Device* dev, CursorTex& out) {
    // Arrow outline borrowed from the browser client's SVG, sampled 4x4 per pixel.
    const int N = 7;
    const float pts[N][2] = {{1, 1}, {1, 17}, {5.4f, 12.8f}, {8.6f, 20}, {11.4f, 18.6f}, {8.2f, 11.6f}, {14, 11.2f}};
    auto inside = [&](float x, float y) {
        bool in = false;
        for (int i = 0, j = N - 1; i < N; j = i++) {
            if (((pts[i][1] > y) != (pts[j][1] > y)) &&
                (x < (pts[j][0] - pts[i][0]) * (y - pts[i][1]) / (pts[j][1] - pts[i][1]) + pts[i][0]))
                in = !in;
        }
        return in;
    };
    auto edge_dist = [&](float x, float y) {
        float best = 1e9f;
        for (int i = 0, j = N - 1; i < N; j = i++) {
            float ax = pts[j][0], ay = pts[j][1], bx = pts[i][0], by = pts[i][1];
            float vx = bx - ax, vy = by - ay, wx = x - ax, wy = y - ay;
            float len2 = vx * vx + vy * vy;
            float t = len2 > 0 ? std::max(0.0f, std::min(1.0f, (wx * vx + wy * vy) / len2)) : 0.0f;
            float dx = wx - t * vx, dy = wy - t * vy;
            float d = sqrtf(dx * dx + dy * dy);
            if (d < best) best = d;
        }
        return best;
    };
    const int S = 4, W = out.w, H = out.h;
    std::vector<uint8_t> px(W * H * 4, 0);
    for (int y = 0; y < H; y++) {
        for (int x = 0; x < W; x++) {
            float a_black = 0, a_white = 0;
            for (int sy = 0; sy < S; sy++) {
                for (int sx = 0; sx < S; sx++) {
                    float fx = x + (sx + 0.5f) / S, fy = y + (sy + 0.5f) / S;
                    if (edge_dist(fx, fy) < 1.35f) a_black += 1;
                    if (inside(fx, fy)) a_white += 1;
                }
            }
            float tot = (float)(S * S);
            a_black /= tot;
            a_white /= tot;
            float alpha = std::max(a_black, a_white);
            float rgb = a_black > a_white * 0.5f ? 0.0f : 255.0f;  // outline wins where both
            if (a_white > 0.98f) rgb = 255.0f;
            if (a_black > 0.85f && a_white < 0.6f) rgb = 0.0f;
            uint8_t* o = &px[(y * W + x) * 4];
            uint8_t c = (uint8_t)rgb;  // straight alpha: blend is SRC_ALPHA/INV_SRC_ALPHA
            o[0] = c;
            o[1] = c;
            o[2] = c;
            o[3] = (uint8_t)(alpha * 255.0f);
        }
    }
    D3D11_TEXTURE2D_DESC d = {};
    d.Width = W; d.Height = H; d.MipLevels = 1; d.ArraySize = 1;
    d.Format = DXGI_FORMAT_B8G8R8A8_UNORM; d.SampleDesc.Count = 1; d.Usage = D3D11_USAGE_DEFAULT;
    d.BindFlags = D3D11_BIND_SHADER_RESOURCE;
    D3D11_SUBRESOURCE_DATA sd = {};
    sd.pSysMem = px.data();
    sd.SysMemPitch = W * 4;
    if (FAILED(dev->CreateTexture2D(&d, &sd, &out.tex))) {
        printf("cursor texture creation failed\n");
        return;
    }
    D3D11_SHADER_RESOURCE_VIEW_DESC sd2 = {};
    sd2.Format = DXGI_FORMAT_B8G8R8A8_UNORM;
    sd2.ViewDimension = D3D11_SRV_DIMENSION_TEXTURE2D;
    sd2.Texture2D.MipLevels = 1;
    if (FAILED(dev->CreateShaderResourceView(out.tex.get(), &sd2, &out.srv))) printf("cursor srv failed\n");
}

// ------------------------------------------------------------------ frame capture
// Read the backbuffer we are about to present and write it as a 32-bit BMP. Used by --dump
// (one frame) and --dump-every (a numbered sequence) so that what actually reached the screen
// can be checked frame by frame without guessing from logs.
static bool write_bgra_bmp(const char* path, const void* data, int w, int h, int pitch) {
    BITMAPFILEHEADER fh = {};
    BITMAPINFOHEADER ih = {};
    ih.biSize = sizeof(ih);
    ih.biWidth = w;
    ih.biHeight = -h;   // top-down
    ih.biPlanes = 1;
    ih.biBitCount = 32;
    ih.biCompression = BI_RGB;
    ih.biSizeImage = w * h * 4;
    fh.bfType = 0x4D42;
    fh.bfOffBits = sizeof(fh) + sizeof(ih);
    fh.bfSize = fh.bfOffBits + ih.biSizeImage;
    FILE* f = fopen(path, "wb");
    if (!f) return false;
    fwrite(&fh, sizeof(fh), 1, f);
    fwrite(&ih, sizeof(ih), 1, f);
    for (int y = 0; y < h; ++y) fwrite((const uint8_t*)data + (size_t)y * pitch, 1, (size_t)w * 4, f);
    fclose(f);
    return true;
}

static bool dump_backbuffer(ID3D11Device* dev, ID3D11DeviceContext* ctx, IDXGISwapChain1* sc, UINT idx,
                            const char* path, int* pw = nullptr, int* ph = nullptr) {
    Com<ID3D11Texture2D> back;
    if (FAILED(sc->GetBuffer(idx, __uuidof(ID3D11Texture2D), (void**)&back)) || !back) return false;
    D3D11_TEXTURE2D_DESC bd = {};
    back->GetDesc(&bd);
    bd.Usage = D3D11_USAGE_STAGING;
    bd.BindFlags = 0;
    bd.CPUAccessFlags = D3D11_CPU_ACCESS_READ;
    bd.MiscFlags = 0;
    Com<ID3D11Texture2D> stage;
    if (FAILED(dev->CreateTexture2D(&bd, nullptr, &stage)) || !stage) return false;
    ctx->CopyResource(stage.get(), back.get());
    D3D11_MAPPED_SUBRESOURCE map;
    if (FAILED(ctx->Map(stage.get(), 0, D3D11_MAP_READ, 0, &map))) return false;
    bool ok = write_bgra_bmp(path, map.pData, (int)bd.Width, (int)bd.Height, (int)map.RowPitch);
    ctx->Unmap(stage.get(), 0);
    if (pw) *pw = (int)bd.Width;
    if (ph) *ph = (int)bd.Height;
    return ok;
}

// ------------------------------------------------------------------ options
struct Opts {
    std::string url;
    std::string annexb;
    double seconds = 20.0;
    int x = 1920, y = 40, w = 1280, h = 720;
    bool tearing = false;
    bool nopresent = false;
    bool sprite_cursor = true;
    std::string json = "out/s42.json";
    std::string dump;        // write the presented backbuffer to a 32-bit BMP once
    int dump_after = 30;
    int dump_every = 0;      // >0: write every Nth presented backbuffer to dump_dir
    std::string dump_dir = "out/seq";
    bool borderless = false;
};

// ------------------------------------------------------------------ globals shared with wndproc
static Opts g_opt;
static int g_mouse_x = -1, g_mouse_y = -1;
static bool g_mouse_dirty = false;
static clk::time_point g_mouse_at;
static long long g_cursor_moves = 0, g_cursor_presents = 0;
static std::vector<double> g_cursor_lat;
static long long g_cursor_without_new_video = 0;
static bool g_quit = false;
static bool g_resize_req = false;
static int g_resize_w = 0, g_resize_h = 0;
static bool g_sprite_ok = false;
static long long g_sprite_draws = 0;   // sprite really reached the backbuffer
static const char* g_decode_mode = "unknown";   // d3d11 | sysmem; set by the decoder path

static LRESULT CALLBACK WndProc(HWND h, UINT m, WPARAM wp, LPARAM lp) {
    switch (m) {
        case WM_MOUSEMOVE: {
            int x = (short)LOWORD(lp), y = (short)HIWORD(lp);
            if (x != g_mouse_x || y != g_mouse_y) {
                g_mouse_x = x;
                g_mouse_y = y;
                g_mouse_dirty = true;
                g_mouse_at = clk::now();
                g_cursor_moves++;
            }
            return 0;
        }
        case WM_SIZE:
            if (wp != SIZE_MINIMIZED && LOWORD(lp) > 0 && HIWORD(lp) > 0) {
                g_resize_w = (int)LOWORD(lp);
                g_resize_h = (int)HIWORD(lp);
                g_resize_req = true;
            }
            return 0;
        case WM_SETCURSOR:
            if (g_opt.sprite_cursor && g_sprite_ok) {
                SetCursor(NULL);
                return TRUE;
            }
            break;
        case WM_KEYDOWN:
            if (wp == VK_ESCAPE) {
                g_quit = true;
                return 0;
            }
            break;
        case WM_DESTROY:
            g_quit = true;
            return 0;
    }
    return DefWindowProcW(h, m, wp, lp);
}

// ------------------------------------------------------------------ main

int main(int argc, char** argv) {
    // must run before the window exists: otherwise WM_MOUSEMOVE reports DPI-virtualised
    // coordinates and every injected pointer lands at the wrong place on the host
    SetProcessDPIAware();   // system DPI aware: stops coordinate virtualisation

    setvbuf(stdout, nullptr, _IONBF, 0);
    Opts o;
    for (int i = 1; i < argc; i++) {
        std::string a = argv[i];
        auto next = [&]() { return std::string(argv[++i]); };
        if (a == "--url") o.url = next();
        else if (a == "--annexb") o.annexb = next();
        else if (a == "--seconds") o.seconds = atof(next().c_str());
        else if (a == "--x") o.x = atoi(next().c_str());
        else if (a == "--y") o.y = atoi(next().c_str());
        else if (a == "--w") o.w = atoi(next().c_str());
        else if (a == "--h") o.h = atoi(next().c_str());
        else if (a == "--tearing") o.tearing = true;
        else if (a == "--nopresent") o.nopresent = true;
        else if (a == "--os-cursor") o.sprite_cursor = false;
        else if (a == "--json") o.json = next();
        else if (a == "--borderless") o.borderless = true;
        else if (a == "--dump") o.dump = next();
        else if (a == "--dump-after") o.dump_after = atoi(next().c_str());
        else if (a == "--dump-every") o.dump_every = atoi(next().c_str());
        else if (a == "--dump-dir") o.dump_dir = next();
        else {
            printf("unknown arg %s\n", a.c_str());
            return 1;
        }
    }
    if (o.url.empty() && o.annexb.empty() && o.udp.empty()) {
        printf("need --url or --annexb\n");
        return 1;
    }
    g_opt = o;
    const int CW = o.w, CH = o.h;
    if (o.dump_every > 0) CreateDirectoryA(o.dump_dir.c_str(), nullptr);

    // ---- D3D11 device
    Com<IDXGIFactory2> factory;
    if (FAILED(CreateDXGIFactory2(0, __uuidof(IDXGIFactory2), (void**)&factory))) {
        printf("FATAL: CreateDXGIFactory1\n");
        return 2;
    }
    Com<IDXGIAdapter1> adapter;
    if (FAILED(factory->EnumAdapters1(0, &adapter))) {
        printf("FATAL: EnumAdapters1\n");
        return 2;
    }
    Com<ID3D11Device> dev;
    Com<ID3D11DeviceContext> ctx;
    UINT flags = D3D11_CREATE_DEVICE_VIDEO_SUPPORT | D3D11_CREATE_DEVICE_BGRA_SUPPORT;
    D3D_FEATURE_LEVEL want[] = {D3D_FEATURE_LEVEL_11_1, D3D_FEATURE_LEVEL_11_0};
    D3D_FEATURE_LEVEL got;
    if (FAILED(D3D11CreateDevice(adapter.get(), D3D_DRIVER_TYPE_UNKNOWN, nullptr, flags, want, 2,
                                 D3D11_SDK_VERSION, &dev, &got, &ctx))) {
        printf("FATAL: D3D11CreateDevice\n");
        return 2;
    }
    {
        // one frame in flight: the default queue of up to three frames is 50 ms at 60 Hz
        Com<IDXGIDevice1> d1;
        if (SUCCEEDED(dev->QueryInterface(__uuidof(IDXGIDevice1), (void**)&d1)) && d1)
            d1->SetMaximumFrameLatency(1);
    }
    {
        Com<ID3D10Multithread> mt;
        if (SUCCEEDED(ctx->QueryInterface(__uuidof(ID3D10Multithread), (void**)&mt)) && mt)
            mt->SetMultithreadProtected(TRUE);
    }

    // ---- decoder
    if (!LoadVpl()) return 2;
    mfxLoader loader = p_MFXLoad();
    auto filter = [&](const char* name, mfxU32 val, mfxU32 vtype = MFX_VARIANT_TYPE_U32) {
        mfxConfig cfg = p_MFXCreateConfig(loader);
        mfxVariant v = {};
        v.Version.Minor = (mfxU8)(MFX_VARIANT_VERSION & 0xFF);
        v.Version.Major = (mfxU8)(MFX_VARIANT_VERSION >> 8);
        v.Type = (mfxVariantType)vtype;
        v.Data.U32 = val;
        mfxStatus s = p_MFXSetConfigFilterProperty(cfg, (const mfxU8*)name, v);
        if (s != MFX_ERR_NONE) printf("filter %s=0x%X -> %s\n", name, val, sts_name(s));
        return s;
    };
    filter("mfxImplDescription.Impl", MFX_IMPL_TYPE_HARDWARE);
    filter("mfxImplDescription.AccelerationMode", MFX_ACCEL_MODE_VIA_D3D11);
    filter("mfxImplDescription.mfxDecoderDescription.decoder.CodecID", MFX_CODEC_AVC);
    mfxSession session = nullptr;
    mfxStatus sts = p_MFXCreateSession(loader, 0, &session);
    printf("MFXCreateSession -> %s\n", sts_name(sts));
    if (sts < 0 || !session) {
        printf("FATAL: no D3D11 hardware decoder implementation\n");
        return 3;
    }
    printf("SetHandle(D3D11) -> %s\n", sts_name(p_SetHandle(session, MFX_HANDLE_D3D11_DEVICE, (mfxHDL)dev.get())));
    // default: runtime-owned pool + Export(). The external allocator path returns
    // MFX_ERR_INVALID_HW_PARAM (-16) on mfx-gen for AVC decode, so it is opt-in only.
    bool internal_pool = !(getenv("S42_EXTERNAL") && getenv("S42_EXTERNAL")[0] != '0');
    mfxMemoryInterface* memIf = nullptr;
    if (internal_pool) {
        mfxStatus gh = p_GetHandle(session, MFX_HANDLE_MEMORY_INTERFACE, (mfxHDL*)&memIf);
        printf("GetHandle(MEMORY_INTERFACE) -> %s iface=%p\n", sts_name(gh), (void*)memIf);
    }
    static DecAlloc alloc;
    alloc.dev = dev.get();
    mfxFrameAllocator fa = {};
    fa.pthis = &alloc;
    fa.Alloc = DecAlloc::Alloc;
    fa.Lock = DecAlloc::Lock;
    fa.Unlock = DecAlloc::Unlock;
    fa.GetHDL = DecAlloc::GetHDL;
    fa.Free = DecAlloc::FreeCB;
    if (internal_pool) printf("SetFrameAllocator skipped (runtime-owned pool)\n");
    else printf("SetFrameAllocator -> %s\n", sts_name(p_SetAlloc(session, &fa)));

    // resolution comes from the stream's first AU (SPS), so ask the decoder to parse it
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
        printf("FATAL: no access unit received\n");
        src.finish();
        if (reader.joinable()) reader.detach();
        return 3;
    }
    int VW = 1920, VH = 1080;
    // let the driver parse SPS/PPS out of the first access unit; hand-written params miss
    // alignment / bit-depth fields and come back as INVALID_VIDEO_PARAM
    mfxVideoParam par = {};
    par.AsyncDepth = 1;
    if (const char* ad = getenv("S42_ASYNCD")) par.AsyncDepth = (mfxU16)std::max(1, atoi(ad));
    par.IOPattern = MFX_IOPATTERN_OUT_VIDEO_MEMORY;
    par.mfx.CodecId = MFX_CODEC_AVC;  // DecodeHeader cannot guess the codec from the bitstream
    {
        mfxBitstream hb = {};
        hb.Data = first.data.data();
        hb.DataLength = (mfxU32)first.data.size();
        hb.MaxLength = hb.DataLength;
        sts = p_DecHeader(session, &hb, &par);
        printf("DecodeHeader -> %s  %ux%u fourcc=0x%X chroma=%u bitdepth=%u/%u\n", sts_name(sts),
               par.mfx.FrameInfo.Width, par.mfx.FrameInfo.Height, par.mfx.FrameInfo.FourCC,
               par.mfx.FrameInfo.ChromaFormat, par.mfx.FrameInfo.BitDepthLuma, par.mfx.FrameInfo.BitDepthChroma);
        if (sts < 0) {
            par.mfx.CodecId = MFX_CODEC_AVC;
            par.mfx.FrameInfo.FourCC = MFX_FOURCC_NV12;
            par.mfx.FrameInfo.ChromaFormat = MFX_CHROMAFORMAT_YUV420;
            par.mfx.FrameInfo.Width = (mfxU16)VW;
            par.mfx.FrameInfo.Height = (mfxU16)((VH + 31) / 32 * 32);
        }
        par.AsyncDepth = 1;
        par.IOPattern = MFX_IOPATTERN_OUT_VIDEO_MEMORY;
    }
    if (const char* ad = getenv("S42_ASYNCD")) par.AsyncDepth = (mfxU16)std::max(1, atoi(ad));
    if (par.mfx.FrameInfo.Width) VW = par.mfx.FrameInfo.Width & 0x7fff;
    if (par.mfx.FrameInfo.Height) VH = par.mfx.FrameInfo.Height & 0x7fff;
    // Width/Height are the aligned surface (e.g. 1920x1088); the picture is CropW x CropH.
    // Blitting the whole surface squashes 8 padding rows into the frame.
    int CROPX = par.mfx.FrameInfo.CropX, CROPY = par.mfx.FrameInfo.CropY;
    int CROPW = par.mfx.FrameInfo.CropW ? par.mfx.FrameInfo.CropW : VW;
    int CROPH = par.mfx.FrameInfo.CropH ? par.mfx.FrameInfo.CropH : VH;
    printf("surface %dx%d crop %d,%d %dx%d\n", VW, VH, CROPX, CROPY, CROPW, CROPH);
    mfxFrameAllocRequest req = {};
    sts = internal_pool ? (mfxStatus)-99 : p_DecQueryIOSurf(session, &par, &req);
    if (internal_pool) { req.Info.Width = par.mfx.FrameInfo.Width; req.Info.Height = par.mfx.FrameInfo.Height; req.NumFrameSuggested = 0; }
    printf("QueryIOSurf -> %s type=0x%X frames=%u %ux%u\n", sts_name(sts), req.Type, req.NumFrameSuggested,
           req.Info.Width, req.Info.Height);
    if (sts < 0 && !internal_pool) {
        printf("FATAL: QueryIOSurf\n");
        return 3;
    }
    // decoder output textures must be DECODER-bound so the video processor accepts them as input
    if (const char* b = getenv("S42_BIND")) alloc.bind = (UINT)strtoul(b, nullptr, 0);
    else alloc.bind = D3D11_BIND_DECODER;
    mfxFrameAllocResponse resp = {};
    if (!internal_pool) sts = DecAlloc::Alloc(&alloc, &req, &resp);
    else { sts = MFX_ERR_NONE; resp.NumFrameActual = 0; }
    if (sts < 0) {
        printf("FATAL: surface alloc\n");
        return 3;
    }
    std::vector<mfxFrameSurface1> surf(resp.NumFrameActual ? resp.NumFrameActual : 1);
    for (mfxU16 i = 0; i < resp.NumFrameActual; i++) {
        memset(&surf[i], 0, sizeof(mfxFrameSurface1));
        surf[i].Info = par.mfx.FrameInfo;
        surf[i].Info.Width = req.Info.Width;
        surf[i].Info.Height = req.Info.Height;
        surf[i].Data.MemId = resp.mids[i];
    }
    if (getenv("S42_SYS") && getenv("S42_SYS")[0] != '0') { par.IOPattern = MFX_IOPATTERN_OUT_SYSTEM_MEMORY; printf("using SYSTEM memory output\n"); }
    sts = p_DecInit(session, &par);
    printf("Decode Init -> %s\n", sts_name(sts));
    if (sts < 0) {
        printf("FATAL: decode init\n");
        return 3;
    }

    // ---- window + swapchain
    HWND hwnd = nullptr;
    Com<IDXGISwapChain1> sc;      // created here; used for GetBuffer/Present
    Com<IDXGISwapChain3> sc3;     // only for GetCurrentBackBufferIndex
    Com<ID3D11RenderTargetView> rtv[4];
    UINT present_flags = o.tearing ? DXGI_SWAP_CHAIN_FLAG_ALLOW_TEARING : 0;
    if (!o.nopresent) {
        WNDCLASSEXW wc = {};
        wc.cbSize = sizeof(wc);
        wc.lpfnWndProc = WndProc;
        wc.hInstance = GetModuleHandleW(nullptr);
        wc.hCursor = LoadCursor(NULL, IDC_ARROW);
        wc.lpszClassName = L"vpldec-s42";
        wc.style = CS_HREDRAW | CS_VREDRAW;
        RegisterClassExW(&wc);
        DWORD style = o.borderless ? (WS_POPUP | WS_VISIBLE) : (WS_OVERLAPPEDWINDOW | WS_VISIBLE);
        RECT r = {0, 0, CW, CH};
        AdjustWindowRect(&r, style, FALSE);
        hwnd = CreateWindowExW(WS_EX_TOPMOST, wc.lpszClassName, L"vpldec S4.2", style, o.x, o.y,
                               r.right - r.left, r.bottom - r.top, nullptr, nullptr, wc.hInstance, nullptr);
        if (!hwnd) {
            printf("FATAL: CreateWindow\n");
            return 3;
        }
        ShowWindow(hwnd, SW_SHOW);
        DXGI_SWAP_CHAIN_DESC1 sd = {};
        sd.Width = CW;
        sd.Height = CH;
        sd.Format = DXGI_FORMAT_B8G8R8A8_UNORM;
        sd.SampleDesc.Count = 1;
        sd.BufferUsage = DXGI_USAGE_RENDER_TARGET_OUTPUT;
        sd.BufferCount = 2;
        sd.SwapEffect = DXGI_SWAP_EFFECT_FLIP_DISCARD;
        sd.Scaling = DXGI_SCALING_STRETCH;
        sd.Flags = present_flags;
        Com<IDXGISwapChain1> local;
        HRESULT hr = factory->CreateSwapChainForHwnd(dev.get(), hwnd, &sd, nullptr, nullptr, &local);
        if (FAILED(hr)) {
            printf("FATAL: CreateSwapChainForHwnd hr=0x%08lX\n", (unsigned long)hr);
            return 3;
        }
        sc.p = local.p;
        sc.p->AddRef();
        if (FAILED(local->QueryInterface(__uuidof(IDXGISwapChain3), (void**)&sc3))) {
            printf("FATAL: QI IDXGISwapChain3\n");
            return 3;
        }
        DXGI_SWAP_CHAIN_DESC1 got = {};
        if (SUCCEEDED(sc->GetDesc1(&got)))
            printf("swapchain desc: %ux%u fmt=%u buffers=%u effect=%u flags=0x%X\n", got.Width, got.Height,
                   got.Format, got.BufferCount, got.SwapEffect, got.Flags);
    }

    // ---- video processor: NV12 decoded -> BGRA backbuffer (S2.2 constants)
    Com<ID3D11VideoDevice> vdev;
    Com<ID3D11VideoContext> vctx;
    Com<ID3D11VideoProcessorEnumerator> vpe;
    Com<ID3D11VideoProcessor> vp;
    dev->QueryInterface(__uuidof(ID3D11VideoDevice), (void**)&vdev);
    ctx->QueryInterface(__uuidof(ID3D11VideoContext), (void**)&vctx);
    int OUTW = CW, OUTH = CH;
    {
        D3D11_VIDEO_PROCESSOR_CONTENT_DESC cd = {};
        cd.InputFrameFormat = D3D11_VIDEO_FRAME_FORMAT_PROGRESSIVE;
        cd.InputFrameRate.Numerator = 60;
        cd.InputFrameRate.Denominator = 1;
        cd.InputWidth = VW;
        cd.InputHeight = VH;
        cd.OutputFrameRate.Numerator = 60;
        cd.OutputFrameRate.Denominator = 1;
        cd.OutputWidth = OUTW;
        cd.OutputHeight = OUTH;
        cd.Usage = D3D11_VIDEO_USAGE_PLAYBACK_NORMAL;
        HRESULT hr = vdev->CreateVideoProcessorEnumerator(&cd, &vpe);
        if (FAILED(hr)) {
            printf("FATAL: CreateVideoProcessorEnumerator hr=0x%08lX\n", (unsigned long)hr);
            return 3;
        }
        hr = vdev->CreateVideoProcessor(vpe.get(), 0, &vp);
        if (FAILED(hr)) {
            printf("FATAL: CreateVideoProcessor hr=0x%08lX\n", (unsigned long)hr);
            return 3;
        }
        // Without an explicit colour space the processor assumes BT.601 for the 1080p NV12 input;
        // a BT.709 stream then shifts hue and lands around 27 dB PSNR against ffmpeg's decode.
        D3D11_VIDEO_PROCESSOR_COLOR_SPACE cs = {};
        cs.Usage = 0;          // playback
        cs.RGB_Range = 0;      // studio range for the BGRA output
        cs.YCbCr_Matrix = (VH >= 720) ? 1 : 0;  // 1 = BT.709, 0 = BT.601
        cs.Nominal_Range = D3D11_VIDEO_PROCESSOR_NOMINAL_RANGE_16_235;
        vctx->VideoProcessorSetStreamColorSpace(vp.get(), 0, &cs);
        D3D11_VIDEO_PROCESSOR_COLOR_SPACE oc = cs;
        vctx->VideoProcessorSetOutputColorSpace(vp.get(), &oc);
        printf("colour space: YCbCr matrix=%s nominal=16-235\n", cs.YCbCr_Matrix ? "BT.709" : "BT.601");
    }
    // input view per decoded texture, output view per backbuffer
    std::vector<Com<ID3D11VideoProcessorOutputView>> ovs(4);
    auto make_output_view = [&](ID3D11Texture2D* t, Com<ID3D11VideoProcessorOutputView>& v) -> HRESULT {
        D3D11_VIDEO_PROCESSOR_OUTPUT_VIEW_DESC od = {};
        od.ViewDimension = D3D11_VPOV_DIMENSION_TEXTURE2D;  // 1
        od.Texture2D.MipSlice = 0;
        return vdev->CreateVideoProcessorOutputView(t, vpe.get(), &od, &v);
    };
    // backbuffer targets are created lazily: with FLIP_DISCARD only the buffer handed out by
    // GetCurrentBackBufferIndex() is valid to fetch before the first Present
    auto ensure_target = [&](UINT idx) -> bool {
        if (idx >= 4) return false;
        if (rtv[idx]) return true;
        Com<ID3D11Texture2D> bb;
        HRESULT gb = sc->GetBuffer(idx, __uuidof(ID3D11Texture2D), (void**)&bb);
        if (FAILED(gb)) {
            printf("GetBuffer(%u) hr=0x%08lX\n", idx, (unsigned long)gb);
            return false;
        }
        if (FAILED(dev->CreateRenderTargetView(bb.get(), nullptr, &rtv[idx]))) {
            printf("CreateRenderTargetView(%u) failed\n", idx);
            return false;
        }
        if (FAILED(make_output_view(bb.get(), ovs[idx]))) {
            printf("output view[%u] failed\n", idx);
            return false;
        }
        return true;
    };

    // ---- cursor sprite pieces
    CursorTex cur;
    Com<ID3D11VertexShader> vs;
    Com<ID3D11PixelShader> ps;
    Com<ID3D11Buffer> cbuf;
    Com<ID3D11SamplerState> smp;
    Com<ID3D11BlendState> blend;
    if (!o.nopresent && o.sprite_cursor) {
        emit_cursor_texture(dev.get(), cur);
        // no vertex buffer / input layout: positions come from SV_VertexID, rect from a cbuffer
        const char* hlsl =
            "cbuffer R : register(b0) { float4 rect; };\n"
            "struct VSOut { float4 p : SV_POSITION; float2 uv : TEXCOORD0; };\n"
            "VSOut VSMain(uint id : SV_VertexID) {\n"
            "  float2 uvs[6] = { float2(0,0), float2(1,0), float2(1,1), float2(0,0), float2(1,1), float2(0,1) };\n"
            "  float2 uv = uvs[id];\n"
            "  float2 p = float2(lerp(rect.x, rect.z, uv.x), lerp(rect.y, rect.w, uv.y));\n"
            "  VSOut o; o.p = float4(p, 0, 1); o.uv = uv; return o;\n"
            "}\n"
            "Texture2D tex : register(t0); SamplerState s : register(s0);\n"
            "float4 PSMain(VSOut i) : SV_Target { float4 c = tex.Sample(s, i.uv); return float4(1, 0, 0, 1); }\n";
        Com<ID3DBlob> vsb, psb, err;
        if (FAILED(D3DCompile(hlsl, strlen(hlsl), "cursor", nullptr, nullptr, "VSMain", "vs_4_0", 0, 0, &vsb, &err))) {
            printf("cursor vs compile failed: %s\n", err ? (char*)err->GetBufferPointer() : "?");
        } else {
            dev->CreateVertexShader(vsb->GetBufferPointer(), vsb->GetBufferSize(), nullptr, &vs);
        }
        if (FAILED(D3DCompile(hlsl, strlen(hlsl), "cursor", nullptr, nullptr, "PSMain", "ps_4_0", 0, 0, &psb, &err))) {
            printf("cursor ps compile failed: %s\n", err ? (char*)err->GetBufferPointer() : "?");
        } else {
            dev->CreatePixelShader(psb->GetBufferPointer(), psb->GetBufferSize(), nullptr, &ps);
        }
        D3D11_BUFFER_DESC bd = {};
        bd.ByteWidth = 16;  // float4 rect in NDC
        bd.Usage = D3D11_USAGE_DYNAMIC;
        bd.BindFlags = D3D11_BIND_CONSTANT_BUFFER;
        bd.CPUAccessFlags = D3D11_CPU_ACCESS_WRITE;
        dev->CreateBuffer(&bd, nullptr, &cbuf);
        D3D11_SAMPLER_DESC sdesc = {};
        sdesc.Filter = D3D11_FILTER_MIN_MAG_MIP_POINT;
        sdesc.AddressU = sdesc.AddressV = sdesc.AddressW = D3D11_TEXTURE_ADDRESS_CLAMP;
        dev->CreateSamplerState(&sdesc, &smp);
        D3D11_BLEND_DESC bld = {};
        bld.RenderTarget[0].BlendEnable = TRUE;
        bld.RenderTarget[0].SrcBlend = D3D11_BLEND_SRC_ALPHA;
        bld.RenderTarget[0].DestBlend = D3D11_BLEND_INV_SRC_ALPHA;
        bld.RenderTarget[0].BlendOp = D3D11_BLEND_OP_ADD;
        bld.RenderTarget[0].SrcBlendAlpha = D3D11_BLEND_ONE;
        bld.RenderTarget[0].DestBlendAlpha = D3D11_BLEND_INV_SRC_ALPHA;
        bld.RenderTarget[0].BlendOpAlpha = D3D11_BLEND_OP_ADD;
        bld.RenderTarget[0].RenderTargetWriteMask = D3D11_COLOR_WRITE_ENABLE_ALL;
        dev->CreateBlendState(&bld, &blend);
        printf("cursor sprite: srv=%d vs=%d ps=%d cbuf=%d smp=%d blend=%d %dx%d", 
               cur.srv.p != nullptr, vs.p != nullptr, ps.p != nullptr,
               cbuf.p != nullptr, smp.p != nullptr, blend.p != nullptr, cur.w, cur.h);
        puts("");
    }

    // ---- run
    std::vector<double> t_decode, t_arrive_to_present, t_present_call, t_blt, t_getsurf, t_sync, t_export;
    std::vector<double> t_snap, t_hold, t_dump, t_src_depth;   // present-side bookkeeping / capture cost
    std::vector<double> t_present_gap;
    clk::time_point last_present_at;
    UINT last_present_count = 0;
    long long decoded = 0, presented = 0, dropped_frame = 0, wait_idle = 0;
    long long sysmem_samples = 0;   // decode outputs that were not DXGI textures
    std::deque<int> in_flight;  // external-pool surfaces the GPU may still be reading
    struct Held { mfxSurfaceInterface* exp = nullptr; mfxFrameSurface1* frame = nullptr; };
    Com<ID3D11Texture2D> own_nv12[4];   // snapshots of decoded frames
    Com<ID3D11Query> fence;
    bool copy_fail_logged = false;
    int snap_idx = 0;
    std::deque<Held> held;
    bool no_surface_logged = false;
    bool export_logged = false;
    // How many presents to hold a decoded surface before handing it back to the decoder. 1 is not
    // enough: mfx-gen can rewrite the texture while our VideoProcessorBlt is still queued.
    size_t hold_n = 3;
    if (const char* hv = getenv("S42_HOLD")) hold_n = (size_t)std::max(1, atoi(hv));  // same idea for runtime-owned frames
    DXGI_FRAME_STATISTICS fs_prev = {};
    bool fs_have = false;
    HRESULT fs_hr = E_FAIL;
    long long fs_present_sum = 0, fs_refresh_sum = 0, fs_samples = 0;
    int fs_max_ppr = 0;  // presents per refresh: >1 would mean we outran the display
    std::deque<std::vector<uint8_t>> bs_alive;
    mfxBitstream bs = {};
    AU pending = std::move(first);
    bool have_pending = true;
    Com<ID3D11Texture2D> latest_tex;
    uint64_t latest_pts = 0;
    clk::time_point latest_arrive;
    bool new_video = false;
    FILETIME c0, e0, k0, u0;
    GetProcessTimes(GetCurrentProcess(), &c0, &e0, &k0, &u0);
    auto t_start = clk::now();

    long long loop_iters = 0, feed_empty = 0, surf_null = 0;
    uint64_t last_pts = 0; long long pts_nonmono = 0;
    while (!g_quit) {
        loop_iters++;
        MSG msg;
        while (PeekMessageW(&msg, nullptr, 0, 0, PM_REMOVE)) {
            TranslateMessage(&msg);
            DispatchMessageW(&msg);
        }
        if (ms_between(t_start, clk::now()) > o.seconds * 1000.0) break;

        // 1. feed + drain the decoder
        int fed = 0;
        while (fed < 1) {
            if (!have_pending) {
                if (!src.pop(pending)) { feed_empty++; break; }
                have_pending = true;
            }
            // find a free surface
            mfxFrameSurface1* work = nullptr;
            if (internal_pool) {
                clk::time_point tg = clk::now();
                mfxStatus gs = p_GetSurfaceForDecode(session, &work);
                t_getsurf.push_back(ms_between(tg, clk::now()));
                if (gs != MFX_ERR_NONE || !work) {
                    surf_null++;
                    if (!no_surface_logged) { printf("GetSurfaceForDecode -> %s\n", sts_name(gs)); no_surface_logged = true; }
                    break;
                }
            }
            if (!internal_pool) {
                for (auto& s : surf)
                    if (!s.Data.Locked) {
                        work = &s;
                        break;
                    }
                if (!work) break;
            }
            // one buffer per AU, kept alive a few frames: the runtime may hold the pointer
            // past DecodeFrameAsync and a shared buffer then feeds it a different picture
            bs_alive.push_back(pending.data);
            if (bs_alive.size() > 4) bs_alive.pop_front();
            uint32_t n = (uint32_t)bs_alive.back().size();
            bs.Data = bs_alive.back().data();
            bs.MaxLength = n;
            bs.DataLength = n;
            bs.DataOffset = 0;
            bs.TimeStamp = pending.pts;
            bs.DecodeTimeStamp = MFX_TIMESTAMP_UNKNOWN;
            mfxFrameSurface1* outsurf = nullptr;
            mfxSyncPoint sync = nullptr;
            clk::time_point t0 = clk::now();
            mfxStatus s = p_DecodeFrameAsync(session, &bs, work, &outsurf, &sync);
            if (getenv("S42_TRACE")) printf("dfs s=%d work=%p out=%p sync=%p len=%u\n", (int)s, (void*)work, (void*)outsurf, (void*)sync, n);
            t_decode.push_back(ms_between(t0, clk::now()));
            if (s == MFX_ERR_MORE_DATA) {
                have_pending = false;  // whole AU consumed, no picture out yet
                continue;
            }
            if (s == MFX_ERR_MORE_SURFACE) {
                work->Data.Locked = 1;  // ask for another surface; retry the same AU
                continue;
            }
            if (s < 0 && s != MFX_WRN_DEVICE_BUSY) {
                printf("DecodeFrameAsync -> %s (%d)\n", sts_name(s), (int)s);
                if (s == MFX_ERR_DEVICE_LOST) {
                    g_quit = true;
                    break;
                }
                have_pending = false;
                continue;
            }
            if (s == MFX_WRN_DEVICE_BUSY) {
                Sleep(1);
                continue;
            }
            have_pending = false;
            if (work) work->Data.Locked = 1;
            fed++;
            if (pending.pts <= last_pts) pts_nonmono++; else last_pts = pending.pts;
            if (sync && outsurf) {
                clk::time_point ts = clk::now();
                do {
                    s = p_SyncOp(session, sync, 200);
                } while (s == MFX_WRN_IN_EXECUTION);
                t_sync.push_back(ms_between(ts, clk::now()));
                latest_pts = outsurf->Data.TimeStamp;
                latest_arrive = pending.at;
                if (getenv("S42_TRACE")) printf("out surf=%p memid=%p frameif=%p\n", (void*)outsurf, (void*)outsurf->Data.MemId, (void*)outsurf->FrameInterface);
                latest_tex.reset();
                Held hold;
                if (internal_pool && outsurf->FrameInterface) {
                    // runtime-owned surfaces hide the texture behind Export(); MemId is an opaque index
                    mfxSurfaceD3D11Tex2D hdr = {};
                    hdr.SurfaceInterface.Header.StructSize = sizeof(mfxSurfaceD3D11Tex2D);
                    hdr.SurfaceInterface.Header.SurfaceType = MFX_SURFACE_TYPE_D3D11_TEX2D;
                    hdr.SurfaceInterface.Header.SurfaceFlags = MFX_SURFACE_FLAG_EXPORT_SHARED;
                    mfxSurfaceHeader* exp = nullptr;
                    clk::time_point te = clk::now();
                    mfxStatus es = outsurf->FrameInterface->Export(outsurf, hdr.SurfaceInterface.Header, &exp);
                    t_export.push_back(ms_between(te, clk::now()));
                    if (es == MFX_ERR_NONE && exp) {
                        auto* t2d = (mfxSurfaceD3D11Tex2D*)exp;
                        // snapshot into a texture we own: reading the decoder's texture directly
                        // interleaves with the next decode and turns moving areas into streaks
                        if (!own_nv12[snap_idx]) {
                            D3D11_TEXTURE2D_DESC nd = {};
                            nd.Width = VW;
                            nd.Height = VH;
                            nd.MipLevels = 1;
                            nd.ArraySize = 1;
                            nd.Format = DXGI_FORMAT_NV12;
                            nd.SampleDesc.Count = 1;
                            nd.Usage = D3D11_USAGE_DEFAULT;
                            nd.BindFlags = D3D11_BIND_DECODER;
                            dev->CreateTexture2D(&nd, nullptr, &own_nv12[snap_idx]);
                        }
                        if (own_nv12[snap_idx]) {
                            if (!fence) {
                                D3D11_QUERY_DESC qd = {};
                                qd.Query = D3D11_QUERY_EVENT;
                                dev->CreateQuery(&qd, &fence);
                            }
                            if (fence) {
                                ctx->End(fence.get());
                                while (ctx->GetData(fence.get(), nullptr, 0, 0) == S_FALSE) Sleep(0);
                            }
                            ctx->CopyResource(own_nv12[snap_idx].get(), (ID3D11Texture2D*)t2d->texture2D);
                            latest_tex.p = own_nv12[snap_idx].p;
                            latest_tex.p->AddRef();
                        }
                        if (!export_logged) {
                            printf("Export -> %s flags=0x%X tex=%p (snapshot into own NV12)\n", sts_name(es),
                                   hdr.SurfaceInterface.Header.SurfaceFlags, (void*)t2d->texture2D);
                            export_logged = true;
                        }
                        snap_idx = (snap_idx + 1) % 4;
                        hold.exp = &t2d->SurfaceInterface;
                    } else if (!export_logged) {
                        printf("Export -> %s\n", sts_name(es));
                        export_logged = true;
                    }
                } else {
                    latest_tex.p = (ID3D11Texture2D*)outsurf->Data.MemId;
                    if (latest_tex.p) latest_tex.p->AddRef();
                }
                decoded++;
                new_video = true;
                if (!internal_pool) {
                    // keep the surface locked while the GPU may still read it; release it 3 frames later
                    in_flight.push_back((int)(outsurf - surf.data()));
                    if (in_flight.size() > 3) {
                        surf[in_flight.front()].Data.Locked = 0;
                        in_flight.pop_front();
                    }
                } else {
                    // runtime-owned pool: the exported surface is what keeps the texture stable,
                    // so both halves are held for hold_n presents and released together
                    if (outsurf->FrameInterface) hold.frame = outsurf;
                    held.push_back(hold);
                    if (held.size() > hold_n) {
                        Held& old = held.front();
                        if (old.exp) old.exp->Release(old.exp);
                        if (old.frame && old.frame->FrameInterface) old.frame->FrameInterface->Release(old.frame);
                        held.pop_front();
                    }
                }
            }
        }

        // 2. present when there is something new (video frame or cursor move)
        bool want_present = !o.nopresent && latest_tex && (new_video || g_mouse_dirty);
        if (want_present) {
            UINT idx = sc3->GetCurrentBackBufferIndex();
            if (!ensure_target(idx)) {
                g_quit = true;
                break;
            }
            clk::time_point tp0 = clk::now();
            const float black[4] = {0, 0, 0, 1};
            ctx->ClearRenderTargetView(rtv[idx].get(), black);
            // letterbox
            float sx = (float)OUTW / CROPW, sy = (float)OUTH / CROPH;
            float k = std::min(sx, sy);
            LONG dw = (LONG)(CROPW * k), dh = (LONG)(CROPH * k);
            RECT dst = {(OUTW - dw) / 2, (OUTH - dh) / 2, (OUTW + dw) / 2, (OUTH + dh) / 2};
            RECT srcr = {CROPX, CROPY, CROPX + CROPW, CROPY + CROPH};
            vctx->VideoProcessorSetStreamSourceRect(vp.get(), 0, TRUE, &srcr);
            vctx->VideoProcessorSetStreamDestRect(vp.get(), 0, TRUE, &dst);
            vctx->VideoProcessorSetOutputTargetRect(vp.get(), TRUE, nullptr);
            D3D11_VIDEO_PROCESSOR_INPUT_VIEW_DESC ivd = {};
            ivd.FourCC = 0;
            ivd.ViewDimension = D3D11_VPIV_DIMENSION_TEXTURE2D;  // 1, not 0
            ivd.Texture2D.MipSlice = 0;
            ivd.Texture2D.ArraySlice = 0;
            Com<ID3D11VideoProcessorInputView> iv;
            HRESULT hr = vdev->CreateVideoProcessorInputView(latest_tex.get(), vpe.get(), &ivd, &iv);
            if (FAILED(hr)) {
                printf("input view hr=0x%08lX\n", (unsigned long)hr);
            } else {
                D3D11_VIDEO_PROCESSOR_STREAM st = {};
                st.Enable = TRUE;
                st.pInputSurface = iv.get();
                clk::time_point tb = clk::now();
                HRESULT bh = vctx->VideoProcessorBlt(vp.get(), ovs[idx].get(), 0, 1, &st);
                t_blt.push_back(ms_between(tb, clk::now()));
                if (FAILED(bh)) printf("VideoProcessorBlt hr=0x%08lX\n", (unsigned long)bh);
            }
            // cursor sprite on top, in window pixels
            if (o.sprite_cursor && cur.srv && vs && ps && cbuf && g_mouse_x >= 0) {
                float x0 = (float)g_mouse_x - 1, y0 = (float)g_mouse_y - 1;
                float x1 = x0 + cur.w, y1 = y0 + cur.h;
                float rect[4] = {x0 / OUTW * 2.0f - 1.0f, 1.0f - y0 / OUTH * 2.0f, x1 / OUTW * 2.0f - 1.0f,
                                1.0f - y1 / OUTH * 2.0f};
                D3D11_MAPPED_SUBRESOURCE map;
                if (SUCCEEDED(ctx->Map(cbuf.get(), 0, D3D11_MAP_WRITE_DISCARD, 0, &map))) {
                    memcpy(map.pData, rect, sizeof(rect));
                    ctx->Unmap(cbuf.get(), 0);
                }
                ctx->IASetInputLayout(nullptr);
                ctx->IASetPrimitiveTopology(D3D11_PRIMITIVE_TOPOLOGY_TRIANGLELIST);
                ctx->VSSetShader(vs.get(), nullptr, 0);
                ctx->VSSetConstantBuffers(0, 1, &cbuf.p);
                ctx->PSSetShader(ps.get(), nullptr, 0);
                ctx->PSSetShaderResources(0, 1, &cur.srv.p);
                ctx->PSSetSamplers(0, 1, &smp.p);
                float bf[4] = {0, 0, 0, 0};
                ctx->OMSetBlendState(blend.get(), bf, 0xffffffff);
                ctx->Draw(6, 0);
                g_sprite_draws++;
                ID3D11ShaderResourceView* none = nullptr;
                ctx->PSSetShaderResources(0, 1, &none);
                ctx->OMSetBlendState(nullptr, nullptr, 0xffffffff);
            }
            // --dump-every N: capture the composed backbuffer of every Nth present, so the order
            // of what actually reached the screen can be checked against the stream.
            if (o.dump_every > 0 && (presented % (long long)o.dump_every) == 0) {
                char path[512];
                snprintf(path, sizeof(path), "%s/%06lld.bmp", o.dump_dir.c_str(), presented);
                int dw = 0, dh = 0;
                clk::time_point td = clk::now();
                dump_backbuffer(dev.get(), ctx.get(), sc.get(), idx, path, &dw, &dh);
                t_dump.push_back(ms_between(td, clk::now()));
                static FILE* dl = nullptr;
                if (!dl) {
                    char lp[512];
                    snprintf(lp, sizeof(lp), "%s/seq.csv", o.dump_dir.c_str());
                    dl = fopen(lp, "wb");
                    if (dl) fprintf(dl, "presented,pts_90k,decoded,tex\n");
                }
                if (dl) {
                    fprintf(dl, "%lld,%llu,%lld,%p\n", presented, (unsigned long long)latest_pts, decoded,
                            (void*)latest_tex.p);
                    fflush(dl);
                }
            }
            if (!o.dump.empty() && presented + 1 == (long long)o.dump_after) {
                // one read-back so the picture can be checked against ffmpeg
                if (dump_backbuffer(dev.get(), ctx.get(), sc.get(), idx, o.dump.c_str(), nullptr, nullptr))
                    printf("dumped backbuffer -> %s\n", o.dump.c_str());
            }
            UINT pflags = (present_flags & DXGI_SWAP_CHAIN_FLAG_ALLOW_TEARING) ? DXGI_PRESENT_ALLOW_TEARING : 0;
            HRESULT pr = sc->Present(0, pflags);   // 0 = return at once, like a game client
            clk::time_point tp1 = clk::now();
            t_present_call.push_back(ms_between(tp0, tp1));
            if (pr == DXGI_ERROR_DEVICE_REMOVED || pr == DXGI_ERROR_DEVICE_RESET) {
                printf("Present lost device hr=0x%08lX\n", (unsigned long)pr);
                g_quit = true;
            }
            presented++;
            { clk::time_point now = clk::now();
              if (last_present_at != clk::time_point()) t_present_gap.push_back(ms_between(last_present_at, now));
              last_present_at = now; }
            sc->GetLastPresentCount(&last_present_count);
            if (new_video) t_arrive_to_present.push_back(ms_between(latest_arrive, tp1));
            if (g_mouse_dirty) {
                g_cursor_presents++;
                if (!new_video) g_cursor_without_new_video++;
                g_cursor_lat.push_back(ms_between(g_mouse_at, tp1));
                g_mouse_dirty = false;
            }
            new_video = false;
            if ((presented % 8) == 0) {
                DXGI_FRAME_STATISTICS fsn = {};
                fs_hr = sc->GetFrameStatistics(&fsn);
                if (SUCCEEDED(fs_hr)) {
                    if (fs_have) {
                        int dp = (int)(fsn.PresentCount - fs_prev.PresentCount);
                        int dr = (int)(fsn.PresentRefreshCount - fs_prev.PresentRefreshCount);
                        fs_present_sum += dp;
                        fs_refresh_sum += dr;
                        fs_samples++;
                        if (dr > 0) fs_max_ppr = std::max(fs_max_ppr, dp / dr);
                    }
                    fs_prev = fsn;
                    fs_have = true;
                }
            }
        } else {
            wait_idle++;
            Sleep(1);
        }
    }

    double wall = ms_between(t_start, clk::now()) / 1000.0;
    FILETIME c1, e1, k1, u1;
    GetProcessTimes(GetCurrentProcess(), &c1, &e1, &k1, &u1);
    auto ft2ms = [](const FILETIME& a, const FILETIME& b) {
        ULARGE_INTEGER x, y;
        x.LowPart = a.dwLowDateTime; x.HighPart = a.dwHighDateTime;
        y.LowPart = b.dwLowDateTime; y.HighPart = b.dwHighDateTime;
        return (double)(y.QuadPart - x.QuadPart) / 10000.0;
    };
    double cpu_ms = ft2ms(k0, k1) + ft2ms(u0, u1);
    double cpu_pct = cpu_ms / 10.0 / wall;  // % of one core

    printf("\n== result (%.1f s, %s)\n", wall, o.nopresent ? "decode only" : (o.tearing ? "present, tearing allowed" : "present, vsync"));
    printf("video %dx%d -> client %dx%d, surface pool %u\n", VW, VH, OUTW, OUTH, resp.NumFrameActual);
    auto line = [](const char* n, std::vector<double>& v) {
        if (v.empty()) return;
        printf("%-22s p50=%6.2f ms p95=%6.2f ms max=%7.2f ms n=%zu\n", n, pct(v, 0.5), pct(v, 0.95), pct(v, 1.0),
               v.size());
    };
    printf("wire: AUs=%d bad_start=%d nonmono_pts=%lld\n", src.aus, src.bad_start, pts_nonmono);
    printf("decode_mode:%s (sysmem samples=%lld)\n", g_decode_mode, sysmem_samples);
    printf("decoded=%lld presented=%lld  decode_fps=%.1f  present_fps=%.1f\n", decoded, presented,
           decoded / wall, presented / wall);
    line("decode_call", t_decode);
    if (!t_snap.empty()) line("snapshot_copy", t_snap);
    if (!t_hold.empty()) line("hold_bookkeeping", t_hold);
    if (!t_dump.empty()) line("capture_to_bmp", t_dump);
    if (!t_src_depth.empty()) {
        double dsum = 0; for (double d : t_src_depth) dsum += d;
        printf("%-22s p50=%6.1f p95=%6.1f max=%6.1f n=%zu\\n", "AU queue depth",
               pct(t_src_depth, 0.5), pct(t_src_depth, 0.95), pct(t_src_depth, 1.0), t_src_depth.size());
    }
    line("get_surface", t_getsurf);
    line("sync", t_sync);
    line("export", t_export);
    line("bgra>backbuffer blt", t_blt);
    line("present_call", t_present_call);
    line("present_gap", t_present_gap);
    line("AU_arrive->onscreen", t_arrive_to_present);
    line("cursor move->onscreen", g_cursor_lat);
    if (!o.nopresent) {
        printf("cursor: moves=%lld presents=%lld without_new_video=%lld\n", g_cursor_moves, g_cursor_presents,
               g_cursor_without_new_video);
        // Tear-free argument: one present per refresh interval, no present that failed to land on a vblank.
        printf("GetFrameStatistics hr=0x%08lX samples=%lld  presents_seen=%lld  refreshes_elapsed=%lld  max_presents_per_refresh=%d\n",
               (unsigned long)fs_hr, fs_samples, fs_present_sum, fs_refresh_sum, fs_max_ppr);
    }
    printf("cpu: %.0f ms over %.2f s = %.2f%% of one core\n", cpu_ms, wall, cpu_pct);

    FILE* jf = fopen(o.json.c_str(), "wb");
    if (jf) {
        fprintf(jf,
                "{\n \"mode\":\"%s\",\n \"tearing\":%s,\n \"wall_s\":%.3f,\n \"video\":[%d,%d],\n "
                "\"decode_mode\":\"%s\",\n "
                "\"client\":[%d,%d],\n \"pool\":%u,\n \"decoded\":%lld,\n \"presented\":%lld,\n "
                "\"decode_fps\":%.3f,\n \"present_fps\":%.3f,\n",
                o.nopresent ? "decode" : "present", o.tearing ? "true" : "false", wall, VW, VH, g_decode_mode, OUTW, OUTH,
                resp.NumFrameActual, decoded, presented, decoded / wall, presented / wall);
        auto stats = [&](const char* name, std::vector<double>& v, bool last) {
            fprintf(jf, " \"%s\":{\"p50\":%.3f,\"p95\":%.3f,\"max\":%.3f,\"n\":%zu}%s\n", name,
                    pct(v, 0.5), pct(v, 0.95), pct(v, 1.0), v.size(), last ? "" : ",");
        };
        stats("decode_ms", t_decode, false);
        stats("blt_ms", t_blt, false);
        stats("present_call_ms", t_present_call, false);
        stats("au_to_onscreen_ms", t_arrive_to_present, false);
        stats("present_gap_ms", t_present_gap, false);
        stats("cursor_lat_ms", g_cursor_lat, true);
        fprintf(jf,
                ",\n \"cursor\":{\"moves\":%lld,\"presents\":%lld,\"without_new_video\":%lld},\n "
                "\"cpu_ms\":%.1f,\n \"cpu_pct_one_core\":%.2f,\n "
                "\"last_present_count\":%u,\n \"framestats\":{\"hr\":%ld,\"samples\":%lld,\"presents\":%lld,\"refreshes\":%lld,\"max_presents_per_refresh\":%d}\n}\n",
                g_cursor_moves, g_cursor_presents, g_cursor_without_new_video, cpu_ms, cpu_pct, last_present_count, (long)fs_hr,
                fs_samples, fs_present_sum, fs_refresh_sum, fs_max_ppr);
        fclose(jf);
        printf("json -> %s\n", o.json.c_str());
    }

    p_DecClose(session);
    p_MFXClose(session);
    p_MFXUnload(loader);
    if (reader.joinable()) reader.join();
    if (hwnd) DestroyWindow(hwnd);
    return 0;
}
