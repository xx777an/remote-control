// S4.2 client spike: H.264 AUs -> system H.264 MFT (D3D11VA) -> VideoProcessorBlt -> flip-model
// swapchain -> cursor sprite composited locally in the same backbuffer.
//
// The point of this binary is that presentation is ours: no canvas, no browser compositor, no CPU
// pixel copy between decode and scanout. Everything measurable is reported as JSON.
//
// Input wire format (vplenc --out s32:pipe, see cpp/vplenc/threaded.hpp:98):
//   u32 length | u64 pts (90 kHz) | H.264 access unit (Annex B)
// --annexb <file> reads raw Annex B instead (access units split on first_mb_in_slice == 0).
#define WIN32_LEAN_AND_MEAN
#include <winsock2.h>
#include <ws2tcpip.h>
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
#include <unordered_map>
#include <mutex>
#include <thread>
#include <condition_variable>
#include <algorithm>

#define ONEVPL_EXPERIMENTAL
#include <vpl/mfx.h>
#include <vpl/mfxmemory.h>

// Media Foundation: the system H.264 decoder MFT is the one path that works on Intel iGPU,
// NVIDIA and AMD alike (it drives DXVA/D3D11VA internally), so no vendor SDK is needed.
#include <initguid.h>
#include <mfapi.h>
#include <mfidl.h>
#include <mftransform.h>
#include <codecapi.h>
#include <mfobjects.h>
#include <mferror.h>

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
    uint32_t wall_us = 0;  // sender's clock (UDP path), 0 when unknown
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

static void reader_udp(Source* src, std::string addr, double seconds) {
    WSADATA wsa;
    if (WSAStartup(MAKEWORD(2, 2), &wsa) != 0) { printf("FATAL: WSAStartup\n"); src->finish(); return; }
    std::string host = addr;
    int port = 8861;
    auto colon = addr.rfind(':');
    if (colon != std::string::npos) { host = addr.substr(0, colon); port = atoi(addr.c_str() + colon + 1); }

    SOCKET sk = socket(AF_INET, SOCK_DGRAM, 0);
    if (sk == INVALID_SOCKET) { printf("FATAL: udp socket %d\n", WSAGetLastError()); src->finish(); return; }
    int rcv = 8 << 20;
    setsockopt(sk, SOL_SOCKET, SO_RCVBUF, (const char*)&rcv, sizeof(rcv));
    DWORD tv = 300;
    setsockopt(sk, SOL_SOCKET, SO_RCVTIMEO, (const char*)&tv, sizeof(tv));

    sockaddr_in sa = {};
    sa.sin_family = AF_INET;
    sa.sin_port = htons((u_short)port);
    if (inet_pton(AF_INET, host.c_str(), &sa.sin_addr) != 1) {
        printf("FATAL: bad udp address '%s'\n", host.c_str());
        src->finish(); return;
    }
    sendto(sk, "HELLO", 5, 0, (sockaddr*)&sa, sizeof(sa));
    printf("udp: %s:%d\n", host.c_str(), port);

    struct Frag { unsigned int n = 0; std::vector<std::vector<uint8_t>> parts; };
    std::unordered_map<unsigned int, Frag> re;
    std::vector<uint8_t> buf(65536);
    auto t0 = std::chrono::steady_clock::now();
    auto last_ctrl = t0;
    auto last_data = t0;
    bool have_newest = false;
    bool started = false;
    int pre_idr = 0;
    auto last_req = t0;
    unsigned int newest = 0;
    int pushed = 0, dropped_partial = 0, dropped_old = 0, requested = 0;
    std::vector<double> lat_ms; lat_ms.reserve(4096);

    while (true) {
        auto now = std::chrono::steady_clock::now();
        if (std::chrono::duration<double>(now - t0).count() > seconds) break;
        if (std::chrono::duration<double>(now - last_ctrl).count() > 1.0) {
            last_ctrl = now;
            sendto(sk, "HELLO", 5, 0, (sockaddr*)&sa, sizeof(sa));
        }
        int n = recv(sk, (char*)buf.data(), (int)buf.size(), 0);
        if (n < 20) {
            // the desktop went quiet (no new frames): a client that has nothing to
            // decode must be able to pull a fresh keyframe instead of waiting for the
            // next scheduled GOP, which on an idle desktop can be seconds away
            if (std::chrono::duration<double>(std::chrono::steady_clock::now() - last_data).count() > 0.25 &&
                std::chrono::duration<double>(std::chrono::steady_clock::now() - last_req).count() > 0.25) {
                last_req = std::chrono::steady_clock::now();
                sendto(sk, "REQIDR", 6, 0, (sockaddr*)&sa, sizeof(sa));
            }
            continue;
        }
        unsigned int magic = 0, fid = 0, pts = 0, wall_us = 0;
        unsigned short idx = 0, cnt = 0;
        memcpy(&magic, buf.data() + 0, 4);
        memcpy(&fid, buf.data() + 4, 4);
        memcpy(&idx, buf.data() + 8, 2);
        memcpy(&cnt, buf.data() + 10, 2);
        memcpy(&pts, buf.data() + 12, 4);
        memcpy(&wall_us, buf.data() + 16, 4);
        if (magic != 0x4F534D31u || cnt == 0 || idx >= cnt) continue;
        last_data = std::chrono::steady_clock::now();

        std::vector<uint8_t> full;
        if (cnt == 1) {
            full.assign(buf.begin() + 20, buf.begin() + n);
        } else {
            Frag& f = re[fid];
            if (f.parts.empty()) f.parts.resize(cnt);
            if (f.parts[idx].empty()) { f.parts[idx].assign(buf.begin() + 20, buf.begin() + n); f.n++; }
            bool complete = (f.n == cnt);
            if (complete) {
                size_t total = 0;
                for (auto& part : f.parts) total += part.size();
                full.reserve(total);
                for (auto& part : f.parts) full.insert(full.end(), part.begin(), part.end());
                re.erase(fid);
            }
        }
        if (full.empty()) {
            if (re.size() > 64) {
                for (auto it = re.begin(); it != re.end();) {
                    if (it->first + 4 < fid) it = re.erase(it); else ++it;
                }
            }
            continue;
        }
        // a decoder can only start on a keyframe: drop everything until one arrives,
        // asking for it every 200 ms (mature clients all gate on the first IDR)
        if (!started) {
            bool idr = false;
            for (size_t k = 0; k + 4 < full.size(); k++) {
                if (full[k] == 0 && full[k+1] == 0 && full[k+2] == 1 && (full[k+3] & 0x1f) == 5) { idr = true; break; }
            }
            if (!idr) {
                pre_idr++;
                if (std::chrono::duration<double>(std::chrono::steady_clock::now() - last_req).count() > 0.2) {
                    last_req = std::chrono::steady_clock::now();
                    sendto(sk, "REQIDR", 6, 0, (sockaddr*)&sa, sizeof(sa));
                    requested++;
                }
                continue;
            }
            started = true;
            printf("udp: first keyframe after %d dropped\n", pre_idr);
        }
        // order guard: never emit a frame older than the newest already emitted
        if (have_newest && fid <= newest) { dropped_old++; continue; }
        if (have_newest && fid > newest + 1) {
            // a frame was lost or arrived incomplete; ask for a keyframe instead of
            // decoding against a broken reference chain
            sendto(sk, "REQIDR", 6, 0, (sockaddr*)&sa, sizeof(sa));
            requested++;
        }
        newest = fid;
        have_newest = true;
        AU a;
        a.data = std::move(full);
        a.pts = pts;
        a.at = clk::now();
        a.wall_us = wall_us;
        {
            SYSTEMTIME st; GetSystemTime(&st);
            FILETIME ft; SystemTimeToFileTime(&st, &ft);
            unsigned long long now_us = ((unsigned long long)ft.dwHighDateTime << 32 | ft.dwLowDateTime) / 10ULL;
            // FILETIME counts from 1601, the sender's stamp from 1970
            unsigned int d = (unsigned int)(now_us - 11644473600000000ULL - wall_us);
            if (d < 5000000u) lat_ms.push_back(d / 1000.0);
        }
        src->push(std::move(a));
        pushed++;
        if (pushed % 30 == 0 && !lat_ms.empty()) {
            std::vector<double> v = lat_ms;
            std::sort(v.begin(), v.end());
            printf("udp: end-to-end latency p50=%.1f ms p95=%.1f ms n=%d\n",
                   v[v.size()/2], v[(size_t)(v.size()*0.95)], (int)v.size());
            fflush(stdout);
            lat_ms.clear();
        }
    }
    printf("udp: pushed=%d dropped_old=%d idr_requests=%d\n", pushed, dropped_old, requested);
    src->finish();
    closesocket(sk);
    WSACleanup();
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
            if (n == 0) { off += 12; continue; }   // header-only AU: the encoder had nothing to emit
            if (n > 8u << 20) {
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
    std::string udp;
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
    std::string input;       // host:port of the input sink on the host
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

// ---- input forwarding: the client is also the control surface (S5 spike)
static SOCKET g_in = INVALID_SOCKET;
static RECT g_dst = {0, 0, 1, 1};   // where the video is drawn inside the window
static long long g_in_events = 0;

static bool input_open(const char* hostport) {
    std::string hp = hostport;
    size_t c = hp.find(':');
    std::string host = c == std::string::npos ? hp : hp.substr(0, c);
    std::string port = c == std::string::npos ? "8850" : hp.substr(c + 1);
    WSADATA wsa = {};
    if (WSAStartup(MAKEWORD(2, 2), &wsa) != 0) return false;
    addrinfo hints = {}, *res = nullptr;
    hints.ai_family = AF_INET;
    hints.ai_socktype = SOCK_STREAM;
    if (getaddrinfo(host.c_str(), port.c_str(), &hints, &res) != 0 || !res) return false;
    SOCKET sk = socket(AF_INET, SOCK_STREAM, IPPROTO_TCP);
    bool ok = sk != INVALID_SOCKET && connect(sk, res->ai_addr, (int)res->ai_addrlen) == 0;
    freeaddrinfo(res);
    if (!ok) {
        if (sk != INVALID_SOCKET) closesocket(sk);
        return false;
    }
    { int one = 1; setsockopt(sk, IPPROTO_TCP, TCP_NODELAY, (const char*)&one, sizeof(one)); }
    g_in = sk;
    printf("input sink connected: %s:%s\n", host.c_str(), port.c_str());
    return true;
}

static void input_send(const char* line) {
    if (g_in == INVALID_SOCKET) return;
    g_in_events++;
    send(g_in, line, (int)strlen(line), 0);
}

static void input_pos(int x, int y) {
    int w = g_dst.right - g_dst.left, h = g_dst.bottom - g_dst.top;
    if (w <= 8 || h <= 8) return;   // not laid out yet: never send a garbage position
    int nx = (int)((long long)(x - g_dst.left) * 10000 / w);
    int ny = (int)((long long)(y - g_dst.top) * 10000 / h);
    if (nx < 0) nx = 0;
    if (nx > 10000) nx = 10000;
    if (ny < 0) ny = 0;
    if (ny > 10000) ny = 10000;
    char b[64];
    snprintf(b, sizeof(b), "p %d %d\n", nx, ny);
    input_send(b);
}
static bool g_resize_req = false;
static int g_resize_w = 0, g_resize_h = 0;
static bool g_sprite_ok = false;
static long long g_sprite_draws = 0;   // sprite really reached the backbuffer
static const char* g_decode_mode = "unknown";   // d3d11 | sysmem; set by the decoder path

static LRESULT CALLBACK WndProc(HWND h, UINT m, WPARAM wp, LPARAM lp) {
    switch (m) {
        case WM_MOUSEMOVE: {
            int x = (short)LOWORD(lp), y = (short)HIWORD(lp);
            input_pos(x, y);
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
        case WM_LBUTTONDOWN: case WM_LBUTTONUP:
        case WM_RBUTTONDOWN: case WM_RBUTTONUP:
        case WM_MBUTTONDOWN: case WM_MBUTTONUP: {
            int btn = (m == WM_LBUTTONDOWN || m == WM_LBUTTONUP) ? 0
                    : (m == WM_RBUTTONDOWN || m == WM_RBUTTONUP) ? 1 : 2;
            bool down = (m == WM_LBUTTONDOWN || m == WM_RBUTTONDOWN || m == WM_MBUTTONDOWN);
            SetCapture(h);
            if (!down) ReleaseCapture();
            if (down) {
                int mx = (short)LOWORD(lp), my = (short)HIWORD(lp);
                int dw = g_dst.right - g_dst.left, dh = g_dst.bottom - g_dst.top;
                int nx = dw > 0 ? (int)((long long)(mx - g_dst.left) * 10000 / dw) : 0;
                int ny = dh > 0 ? (int)((long long)(my - g_dst.top) * 10000 / dh) : 0;
                RECT cr = {}; GetClientRect(h, &cr);
                POINT sp = {mx, my}; ClientToScreen(h, &sp);
                printf("btn %d client=(%d,%d) screen=(%ld,%ld) clientarea=(%ldx%ld) dst=(%ld,%ld,%ld,%ld) norm=(%d,%d)\n",
                       btn, mx, my, sp.x, sp.y, cr.right, cr.bottom,
                       g_dst.left, g_dst.top, g_dst.right, g_dst.bottom, nx, ny);
            }
            char b[32];
            snprintf(b, sizeof(b), "b %d %c\n", btn, down ? 'd' : 'u');
            input_send(b);
            return 0;
        }
        case WM_MOUSEWHEEL: {
            int d = GET_WHEEL_DELTA_WPARAM(wp) / 120;
            char b[32];
            snprintf(b, sizeof(b), "w %d\n", d);
            input_send(b);
            return 0;
        }
        case WM_SYSKEYDOWN: case WM_SYSKEYUP:
        case WM_KEYDOWN: case WM_KEYUP: {
            if (wp == VK_ESCAPE && m == WM_KEYDOWN) {
                g_quit = true;
                return 0;
            }
            bool up = (m == WM_KEYUP || m == WM_SYSKEYUP);
            char b[32];
            snprintf(b, sizeof(b), "k %u %c\n", (unsigned)wp, up ? 'u' : 'd');
            input_send(b);
            break;
        }
        case WM_SETCURSOR:
            if (g_opt.sprite_cursor && g_sprite_ok) {
                SetCursor(NULL);
                return TRUE;
            }
            break;
        case WM_DESTROY:
            g_quit = true;
            return 0;
    }
    return DefWindowProcW(h, m, wp, lp);
}

// ------------------------------------------------------------------ main

static bool au_has_idr(const std::vector<uint8_t>& d) {
    // an IDR slice (NAL type 5) is the only place a decoder can restart without references
    for (size_t i = 0; i + 4 < d.size(); ++i) {
        if (d[i] == 0 && d[i + 1] == 0 && d[i + 2] == 1) {
            if ((d[i + 3] & 0x1F) == 5) return true;
        } else if (d[i] == 0 && d[i + 1] == 0 && d[i + 2] == 0 && d[i + 3] == 1) {
            if (i + 4 < d.size() && (d[i + 4] & 0x1F) == 5) return true;
        }
    }
    return false;
}

static bool request_idr(const std::string& url) {
    // url is .../live; the control endpoint sits next to it
    std::string base = url.substr(0, url.find_last_of('/'));
    std::string full = base + "/idr";
    std::wstring w(full.begin(), full.end());
    URL_COMPONENTS uc = {};
    uc.dwStructSize = sizeof(uc);
    wchar_t host[256] = {}, path[512] = {};
    uc.lpszHostName = host;
    uc.dwHostNameLength = 255;
    uc.lpszUrlPath = path;
    uc.dwUrlPathLength = 511;
    if (!WinHttpCrackUrl(w.c_str(), 0, 0, &uc)) return false;
    HINTERNET hs = WinHttpOpen(L"s42-idr/1.0", WINHTTP_ACCESS_TYPE_AUTOMATIC_PROXY,
                               WINHTTP_NO_PROXY_NAME, WINHTTP_NO_PROXY_BYPASS, 0);
    if (!hs) return false;
    HINTERNET hc = WinHttpConnect(hs, host, uc.nPort, 0);
    if (hc) {
        HINTERNET hr = WinHttpOpenRequest(hc, L"GET", path, nullptr, WINHTTP_NO_REFERER,
                                         WINHTTP_DEFAULT_ACCEPT_TYPES, 0);
        if (hr) {
            WinHttpSendRequest(hr, WINHTTP_NO_ADDITIONAL_HEADERS, 0, WINHTTP_NO_REQUEST_DATA, 0, 0, 0);
            bool ok = false;
            if (WinHttpReceiveResponse(hr, nullptr)) {
                DWORD code = 0, clen = sizeof(code);
                if (WinHttpQueryHeaders(hr, WINHTTP_QUERY_STATUS_CODE | WINHTTP_QUERY_FLAG_NUMBER,
                                        WINHTTP_HEADER_NAME_BY_INDEX, &code, &clen, WINHTTP_NO_HEADER_INDEX))
                    ok = (code == 200);
            }
            DWORD avail = 0;
            char buf[256];
            while (WinHttpQueryDataAvailable(hr, &avail) && avail > 0)
                WinHttpReadData(hr, buf, sizeof(buf), nullptr);
            WinHttpCloseHandle(hr);
            WinHttpCloseHandle(hc);
            WinHttpCloseHandle(hs);
            return ok;
        }
        WinHttpCloseHandle(hc);
    }
    WinHttpCloseHandle(hs);
    return false;
}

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
        else if (a == "--udp") o.udp = next();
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
        else if (a == "--input") o.input = next();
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
    if (!o.input.empty()) input_open(o.input.c_str());
    const int CW = o.w, CH = o.h;
    CoInitializeEx(nullptr, COINIT_MULTITHREADED);
    MFStartup(MF_VERSION);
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

    // ---- decoder: system H.264 MFT via D3D11VA (Intel iGPU / NVIDIA / AMD, one code path)
    Com<IMFDXGIDeviceManager> mgr;
    UINT mgr_token = 0;
    HRESULT hr0 = MFCreateDXGIDeviceManager(&mgr_token, &mgr);
    if (FAILED(hr0)) {
        printf("FATAL: MFCreateDXGIDeviceManager 0x%08lX\n", (unsigned long)hr0);
        return 3;
    }
    mgr->ResetDevice(dev.get(), mgr_token);
    Com<IMFTransform> mft;
    hr0 = CoCreateInstance(CLSID_MSH264DecoderMFT, nullptr, CLSCTX_INPROC_SERVER,
                           __uuidof(IMFTransform), (void**)&mft);
    printf("MSH264DecoderMFT -> 0x%08lX\n", (unsigned long)hr0);
    if (FAILED(hr0)) {
        printf("FATAL: no H.264 decoder MFT\n");
        return 3;
    }
    {
        Com<IMFAttributes> ma;
        if (SUCCEEDED(mft->GetAttributes(&ma)) && ma) {
            UINT32 d11 = 0;
            ma->GetUINT32(MF_SA_D3D11_AWARE, &d11);
            printf("decoder D3D11_AWARE=%u\n", d11);
            ma->SetUINT32(MF_SA_D3D11_BINDFLAGS, D3D11_BIND_DECODER | D3D11_BIND_SHADER_RESOURCE);
        }
    }
    hr0 = mft->ProcessMessage(MFT_MESSAGE_SET_D3D_MANAGER, (ULONG_PTR)mgr.get());
    printf("SET_D3D_MANAGER -> 0x%08lX\n", (unsigned long)hr0);

    // The system H.264 decoder buffers a handful of frames by default. Every stage of this
    // pipeline measures ~10 ms, yet the picture on screen was ~450 ms old, so the gap is the
    // decoder's internal queue. MF_LOW_LATENCY is the switch players set for live video
    // (mingw headers do not declare the symbol, hence the literal GUID).
    {
        static const GUID kMfLowLatency = {0x9c27891a, 0xed7a, 0x40e1,
                                           {0x88, 0xe8, 0xb2, 0x27, 0x27, 0xa0, 0x24, 0xee}};
        Com<IMFAttributes> la;
        if (SUCCEEDED(mft->GetAttributes(&la)) && la) {
            HRESULT ha = la->SetUINT32(kMfLowLatency, TRUE);
            printf("MF_LOW_LATENCY -> 0x%08lX\n", (unsigned long)ha);
        }
        // The real switch for the system H.264 decoder is ICodecAPI::SetValue on
        // CODECAPI_AVLowLatencyMode; the MF attribute above is ignored by this decoder.
        // mingw does not declare ICodecAPI, so the vtable is declared in its documented order.
        struct ICodecAPIMin : public IUnknown {
            virtual HRESULT STDMETHODCALLTYPE IsSupported(const GUID*) = 0;
            virtual HRESULT STDMETHODCALLTYPE IsModifiable(const GUID*) = 0;
            virtual HRESULT STDMETHODCALLTYPE GetParameterRange(const GUID*, VARIANT*, VARIANT*, VARIANT*) = 0;
            virtual HRESULT STDMETHODCALLTYPE GetParameterValues(const GUID*, VARIANT**) = 0;
            virtual HRESULT STDMETHODCALLTYPE GetDefaultValue(const GUID*, VARIANT*) = 0;
            virtual HRESULT STDMETHODCALLTYPE GetValue(const GUID*, VARIANT*) = 0;
            virtual HRESULT STDMETHODCALLTYPE SetValue(const GUID*, VARIANT*) = 0;
        };
        static const GUID kIIDCodecAPI = {0x901db4c7, 0x31ce, 0x41a2,
                                          {0x85, 0xdc, 0x8f, 0xa0, 0xbf, 0x41, 0xb8, 0xda}};
        static const GUID kLowLatencyMode = {0x36D1A2C1, 0x9C6C, 0x4E21,
                                             {0x9F, 0x47, 0xB3, 0x8B, 0x5E, 0x70, 0xE9, 0x9E}};
        ICodecAPIMin* capi = nullptr;
        if (SUCCEEDED(mft->QueryInterface(kIIDCodecAPI, (void**)&capi)) && capi) {
            VARIANT v; VariantInit(&v); v.vt = VT_BOOL; v.boolVal = VARIANT_TRUE;
            HRESULT hl = capi->SetValue(&kLowLatencyMode, &v);
            VARIANT chk; VariantInit(&chk);
            HRESULT hg = capi->GetValue(&kLowLatencyMode, &chk);
            printf("CODECAPI_AVLowLatencyMode set=0x%08lX get=0x%08lX value=%d\n",
                   (unsigned long)hl, (unsigned long)hg,
                   (hg == S_OK && chk.vt == VT_BOOL) ? (int)chk.boolVal : -1);
            capi->Release();
        } else {
            printf("ICodecAPI unavailable on this decoder\n");
        }
    }

    int VW = 1920, VH = 1080;                       // picture size, the letterbox reference
    int CROPX = 0, CROPY = 0, CROPW = 1920, CROPH = 1080;
    int TEXW = 0, TEXH = 0;                         // decoded texture size (1088 tall for 1080p)
    UINT latest_sub = 0;
    Com<IMFSample> latest_sample;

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

    {
        Com<IMFMediaType> it;
        MFCreateMediaType(&it);
        it->SetGUID(MF_MT_MAJOR_TYPE, MFMediaType_Video);
        it->SetGUID(MF_MT_SUBTYPE, MFVideoFormat_H264);
        hr0 = mft->SetInputType(0, it.get(), 0);
        printf("SetInputType -> 0x%08lX\n", (unsigned long)hr0);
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
            printf("output type NV12 %dx%d -> surface %dx%d picture %dx%d\n", fw, fh, TEXW, TEXH, CROPW, CROPH);
            return S_OK;
        }
    };
    hr0 = neg_out();
    if (FAILED(hr0)) {
        printf("FATAL: no NV12 output type\n");
        return 3;
    }
    mft->ProcessMessage(MFT_MESSAGE_NOTIFY_BEGIN_STREAMING, 0);
    mft->ProcessMessage(MFT_MESSAGE_NOTIFY_START_OF_STREAM, 0);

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

    // ---- video processor: NV12 decoded -> BGRA backbuffer. Created lazily on the first decoded
    // texture, because the MFT's real surface size (1088 tall) is only known after the first picture.
    Com<ID3D11VideoDevice> vdev;
    Com<ID3D11VideoContext> vctx;
    Com<ID3D11VideoProcessorEnumerator> vpe;
    Com<ID3D11VideoProcessor> vp;
    dev->QueryInterface(__uuidof(ID3D11VideoDevice), (void**)&vdev);
    ctx->QueryInterface(__uuidof(ID3D11VideoContext), (void**)&vctx);
    int OUTW = CW, OUTH = CH;
    int vp_in_w = 0, vp_in_h = 0;
    int vp_gen = 0;   // bumped whenever the enumerator is rebuilt
    auto ensure_vp = [&](int inw, int inh) -> bool {
        if (vpe && vp && vp_in_w == inw && vp_in_h == inh) return true;
        vp.reset();
        vpe.reset();
        vp_gen++;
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
            printf("FATAL: CreateVideoProcessorEnumerator(%dx%d) hr=0x%08lX\n", inw, inh, (unsigned long)hr);
            return false;
        }
        hr = vdev->CreateVideoProcessor(vpe.get(), 0, &vp);
        if (FAILED(hr)) {
            printf("FATAL: CreateVideoProcessor hr=0x%08lX\n", (unsigned long)hr);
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
        printf("video processor in %dx%d -> out %dx%d, colour %s\n", inw, inh, OUTW, OUTH,
               cs.YCbCr_Matrix ? "BT.709" : "BT.601");
        vp_in_w = inw;
        vp_in_h = inh;
        return true;
    };
    // input view per decoded texture, output view per backbuffer
    std::vector<Com<ID3D11VideoProcessorOutputView>> ovs(4);
    int last_vp_gen = -1;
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
        if (rtv[idx] && ovs[idx]) return true;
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
    std::deque<IMFSample*> held_smp;   // decoded surfaces the GPU may still be reading
    size_t hold_smp_n = 3;          // decoded frames to hold before handing a surface back
    if (const char* hv0 = getenv("S42_HOLD")) hold_smp_n = (size_t)std::max(0, atoi(hv0));
    int snap_w = 0, snap_h = 0;
    // S42_SNAP=1 copies every picture into a private texture (fallback path); the
    // default presents the decoded slice itself and relies on the sample hold
    bool use_snap = false;
    if (const char* sv = getenv("S42_SNAP")) use_snap = atoi(sv) != 0;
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

    long long loop_iters = 0, feed_empty = 0, surf_null = 0, dropped_au = 0;
    std::vector<double> present_age, real_age;
    std::unordered_map<uint64_t, uint32_t> fed_wall;
    long long idr_requests = 0, idr_resyncs = 0, idr_timeouts = 0;
    bool want_idr_resync = false, idr_unsupported = false, got_first_idr = false;
    clk::time_point stream_t0 = clk::now();
    clk::time_point last_idr_req;
    uint64_t last_pts = 0; long long pts_nonmono = 0;
    // Presenting is a callable: one present per decoded picture instead of one per batch.
    // Rebuild the swapchain when the window changes size: the video-processor output
    // views and the mouse mapping rectangle both derive from the client area, so a
    // maximised window used to send clicks to the wrong place.
    auto do_resize = [&]() {
        if (!g_resize_req) return;
        g_resize_req = false;
        int nw = g_resize_w, nh = g_resize_h;
        if (nw <= 0 || nh <= 0 || (nw == OUTW && nh == OUTH)) return;
        ctx->OMSetRenderTargets(0, nullptr, nullptr);
        for (auto& r : rtv) r.reset();
        for (auto& o : ovs) o.reset();
        ++vp_gen;
        HRESULT hr = sc->ResizeBuffers(0, (UINT)nw, (UINT)nh, DXGI_FORMAT_UNKNOWN, present_flags);
        if (FAILED(hr)) { printf("ResizeBuffers hr=0x%08lX\n", (unsigned long)hr); return; }
        OUTW = nw; OUTH = nh;
        g_dst = {0, 0, nw, nh};   // sane mapping until the next present recomputes the letterbox
        printf("resized -> %dx%d\n", OUTW, OUTH);
    };

    auto present_now = [&]() {
        do_resize();
        if (!latest_tex) return;

            if (!ensure_vp(TEXW, TEXH)) { g_quit = true; return; }
            if (vp_gen != last_vp_gen) {
                // the enumerator was rebuilt: every output view made from the old one is stale
                for (auto& v : ovs) v.reset();
                last_vp_gen = vp_gen;
            }
            UINT idx = sc3->GetCurrentBackBufferIndex();
            if (!ensure_target(idx)) {
                g_quit = true;
                return;
            }
            clk::time_point tp0 = clk::now();
            const float black[4] = {0, 0, 0, 1};
            ctx->ClearRenderTargetView(rtv[idx].get(), black);
            // letterbox
            float sx = (float)OUTW / CROPW, sy = (float)OUTH / CROPH;
            float k = std::min(sx, sy);
            LONG dw = (LONG)(CROPW * k), dh = (LONG)(CROPH * k);
            RECT dst = {(OUTW - dw) / 2, (OUTH - dh) / 2, (OUTW + dw) / 2, (OUTH + dh) / 2};
            g_dst = dst;   // mouse mapping needs the letterboxed rectangle
            RECT srcr = {CROPX, CROPY, CROPX + CROPW, CROPY + CROPH};
            vctx->VideoProcessorSetStreamSourceRect(vp.get(), 0, TRUE, &srcr);
            vctx->VideoProcessorSetStreamDestRect(vp.get(), 0, TRUE, &dst);
            vctx->VideoProcessorSetOutputTargetRect(vp.get(), TRUE, nullptr);
            D3D11_VIDEO_PROCESSOR_INPUT_VIEW_DESC ivd = {};
            ivd.FourCC = 0;
            ivd.ViewDimension = D3D11_VPIV_DIMENSION_TEXTURE2D;  // 1, not 0
            ivd.Texture2D.MipSlice = 0;
            ivd.Texture2D.ArraySlice = latest_sub;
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
                g_sprite_ok = true;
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
            latest_sample.reset();   // the MFT may reuse that surface now that it is on screen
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
    };

    while (!g_quit) {
        loop_iters++;
        MSG msg;
        while (PeekMessageW(&msg, nullptr, 0, 0, PM_REMOVE)) {
            TranslateMessage(&msg);
            DispatchMessageW(&msg);
        }
        if (ms_between(t_start, clk::now()) > o.seconds * 1000.0) break;

        // 1. feed every access unit that is already waiting (bounded), so presenting cannot
        // throttle decoding; the loop presents once per iteration with the newest picture
        int fed = 0;
        int want = (int)src.depth();
        if (want < 1) want = 1;
        if (want > 4) want = 4;
        t_src_depth.push_back((double)src.depth());
        while (fed < want) {
            if (!have_pending) {
                // Behind real time? Ask the encoder for a keyframe and jump straight to it.
                // Discarding plain P frames breaks every later reference, an IDR does not.
                size_t depth = src.depth();
                double head_age = 0.0;
                {
                    std::lock_guard<std::mutex> lk(src.m);
                    if (!src.q.empty()) head_age = ms_between(src.q.front().at, clk::now());
                }
                bool from_skip = false;
                long long depth_now = (long long)src.depth();
                double head_age_now = 0.0;
                {
                    std::lock_guard<std::mutex> lk(src.m);
                    if (!src.q.empty()) head_age_now = ms_between(src.q.front().at, clk::now());
                }
                if (!got_first_idr || depth_now > 60 || head_age_now > 250.0) {
                    // behind (or nothing decoded yet): jump to the next keyframe
                    while (src.pop(pending)) {
                        if (au_has_idr(pending.data)) {
                            from_skip = true;
                            got_first_idr = true;
                            break;
                        }
                        dropped_au++;
                    }
                    if (!from_skip && (last_idr_req == clk::time_point() ||
                                       ms_between(last_idr_req, clk::now()) > 500.0)) {
                        if (request_idr(o.url)) { last_idr_req = clk::now(); idr_requests++; }
                        else idr_unsupported = true;
                    }
                }
                if (!from_skip && !src.pop(pending)) {
                    feed_empty++;
                    break;
                }
                have_pending = true;
                if (au_has_idr(pending.data)) got_first_idr = true;   // feed marks the first keyframe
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
            smp->SetSampleTime((LONGLONG)pending.pts * 10);
            smp->SetSampleDuration(10000000LL / 60);

            fed_wall[pending.pts] = pending.wall_us;
            while (fed_wall.size() > 600) fed_wall.erase(fed_wall.begin());
            clk::time_point t0 = clk::now();
            HRESULT pin = mft->ProcessInput(0, smp.get(), 0);
            t_decode.push_back(ms_between(t0, clk::now()));
            if (pin == S_OK) {
                have_pending = false;
                fed++;
                if (pending.pts <= last_pts) pts_nonmono++;
                else last_pts = pending.pts;
                continue;
            }
            if (pin != MF_E_NOTACCEPTING) {
                printf("ProcessInput -> 0x%08lX\n", (unsigned long)pin);
                if (pin == (HRESULT)0xC00D3704) {
                    g_quit = true;
                    break;
                }
                have_pending = false;
                continue;
            }
            // queue full: take what is ready, then retry the same AU
            MFT_OUTPUT_DATA_BUFFER ob = {};
            DWORD st = 0;
            HRESULT r = mft->ProcessOutput(0, 1, &ob, &st);
            if (r == MF_E_TRANSFORM_STREAM_CHANGE) {
                HRESULT rr = neg_out();
                printf("stream change -> 0x%08lX surface %dx%d\n", (unsigned long)rr, TEXW, TEXH);
                if (ob.pSample) ob.pSample->Release();
                if (ob.pEvents) ob.pEvents->Release();
                if (FAILED(rr)) {
                    g_quit = true;
                    break;
                }
                continue;
            }
            if (r == MF_E_TRANSFORM_NEED_MORE_INPUT) continue;
            if (FAILED(r)) {
                printf("ProcessOutput -> 0x%08lX\n", (unsigned long)r);
                have_pending = false;
                continue;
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
                        if (g_decode_mode[0] == 'u') {
                            g_decode_mode = "d3d11";   // IMFDXGIBuffer + ID3D11Texture2D: hardware
                            printf("decode_mode=d3d11 (IMFDXGIBuffer, %ux%u texture array)\n", td.Width, td.Height);
                        }
                        TEXW = (int)td.Width;
                        TEXH = (int)td.Height;
                        // Snapshot the decoded picture into a texture this process owns. The MFT
                        // hands out one slice of its own DXGI array texture and AddRef'ing that
                        // texture is not ownership: its pool recycles the slice for a later picture
                        // as soon as the sample is released, which is before our VideoProcessorBlt
                        // has executed (Present only queues it). The blit then samples whatever the
                        // decoder has written there since, so the screen alternates between the
                        // frame we think we are showing and one from ~0.2 s earlier.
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
                            nd.BindFlags = D3D11_BIND_DECODER;
                            if (FAILED(dev->CreateTexture2D(&nd, nullptr, &own_nv12[snap_idx])))
                                printf("snapshot texture %ux%u failed\n", td.Width, td.Height);
                        }
                        if (use_snap && own_nv12[snap_idx]) {
                            clk::time_point tsnap = clk::now();
                            ctx->CopySubresourceRegion(own_nv12[snap_idx].get(), 0, 0, 0, 0, tex.get(), sub, nullptr);
                            t_snap.push_back(ms_between(tsnap, clk::now()));
                            latest_tex.p = own_nv12[snap_idx].p;
                            latest_tex.p->AddRef();
                            latest_sub = 0;
                            snap_idx = (snap_idx + 1) & 3;
                        } else {
                            // direct: the decoded slice goes straight into VideoProcessorBlt. The
                            // sample owns the surface, so keeping it until the presents that read it
                            // are done is the whole lifetime rule; no copy and no fence needed.
                            latest_tex.reset();
                            latest_tex.p = tex.p;
                            latest_tex.p->AddRef();
                            latest_sub = sub;
                        }
                        clk::time_point thold = clk::now();
                        held_smp.push_back(ob.pSample);
                        ob.pSample->AddRef();
                        while (held_smp.size() > hold_smp_n) {
                            held_smp.front()->Release();
                            held_smp.pop_front();
                        }
                        t_hold.push_back(ms_between(thold, clk::now()));
                        latest_sample.reset();
                        latest_sample.p = ob.pSample;
                        latest_sample.p->AddRef();
                        LONGLONG stime = 0;
                        if (SUCCEEDED(ob.pSample->GetSampleTime(&stime))) latest_pts = (uint64_t)(stime / 10);
                        latest_arrive = pending.at;
                        decoded++;
                        new_video = true;
                        if (!o.nopresent) present_now();
                        // the sample the decoder just handed back may correspond to an access
                        // unit fed much earlier: measure the age of what is actually shown,
                        // using the sample's own timestamp, not the AU we just pushed in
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
                    }
                }
                if (g_decode_mode[0] == 'u' && ob.pSample && !dxb) {
                    sysmem_samples++;
                    g_decode_mode = "sysmem";   // CPU decode: the sample carries raw bytes, no DXGI texture
                    printf("decode_mode=sysmem (sample has no IMFDXGIBuffer)\n");
                }
                ob.pSample->Release();
            }
            if (ob.pEvents) ob.pEvents->Release();
        }

        if (!o.nopresent && (new_video || g_mouse_dirty)) present_now();
        else if (fed == 0) {   // truly idle: wait for the reader, never spin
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
    printf("picture %dx%d (surface %dx%d) -> client %dx%d\n", CROPW, CROPH, TEXW, TEXH, OUTW, OUTH);
    auto line = [](const char* n, std::vector<double>& v) {
        if (v.empty()) return;
        printf("%-22s p50=%6.2f ms p95=%6.2f ms max=%7.2f ms n=%zu\n", n, pct(v, 0.5), pct(v, 0.95), pct(v, 1.0),
               v.size());
    };
    printf("wire: AUs=%d bad_start=%d nonmono_pts=%lld\n", src.aus, src.bad_start, pts_nonmono);
    printf("decode_mode:%s (sysmem samples=%lld)\n", g_decode_mode, sysmem_samples);
    printf("decoded=%lld presented=%lld dropped_au=%lld idr_requests=%lld idr_resyncs=%lld idr_timeouts=%lld  decode_fps=%.1f  present_fps=%.1f\n",
           decoded, presented, dropped_au, idr_requests, idr_resyncs, idr_timeouts, decoded / wall, presented / wall);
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
    if (g_in != INVALID_SOCKET) printf("input events sent: %lld\n", g_in_events);

    FILE* jf = fopen(o.json.c_str(), "wb");
    if (jf) {
        fprintf(jf,
                "{\n \"mode\":\"%s\",\n \"tearing\":%s,\n \"wall_s\":%.3f,\n \"video\":[%d,%d],\n "
                "\"decode_mode\":\"%s\",\n "
                "\"client\":[%d,%d],\n \"pool\":%u,\n \"decoded\":%lld,\n \"presented\":%lld,\n "
                "\"decode_fps\":%.3f,\n \"present_fps\":%.3f,\n",
                o.nopresent ? "decode" : "present", o.tearing ? "true" : "false", wall, VW, VH, g_decode_mode, OUTW, OUTH,
                0, decoded, presented, decoded / wall, presented / wall);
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

    while (!held_smp.empty()) {
        held_smp.front()->Release();
        held_smp.pop_front();
    }
    latest_sample.reset();
    mft.reset();
    mgr.reset();
    MFShutdown();
    CoUninitialize();
    if (reader.joinable()) reader.join();
    if (hwnd) DestroyWindow(hwnd);
    return 0;
}
