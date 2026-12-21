// S4.2 client spike: H.264 AUs -> FFmpeg h264 + D3D11VA -> VideoProcessorBlt -> flip-model
// swapchain -> cursor sprite composited locally in the same backbuffer. Same file as main_mf.cpp
// with only the decode stage replaced (Media Foundation MFT -> libavcodec).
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
#include <imm.h>   // 本地输入法必须不参与：Shift 只许切换被控端
#include <d3d11.h>
#include <d3d11_1.h>
#include <dwmapi.h>
#include <d3d10.h>
#include <dxgi1_4.h>
#include <dxgi1_6.h>
#include <d3dcompiler.h>
#include "remote_cursor_overlay.hpp"
#include "file_drop.hpp"
#include "audio_menu.h"
#include "latency_hud.hpp"
#include <winhttp.h>
#include <chrono>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <string>
#include <sstream>
#include <vector>
#include <deque>
#include <unordered_map>
#include <mutex>
#include <thread>
#include <atomic>
#include <condition_variable>
#include <functional>
#include <algorithm>
#include <cmath>

#define ONEVPL_EXPERIMENTAL
#include <vpl/mfx.h>
#include <vpl/mfxmemory.h>

// FFmpeg's h264 decoder on D3D11VA. The system H.264 MFT queues ~14 pictures internally and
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
#include <libswscale/swscale.h>
}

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

#include "hdr_tonemap.hpp"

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

// ------------------------------------------------------------------ FFmpeg hardware format
// Only AV_PIX_FMT_D3D11 is acceptable: anything else (d3d11va copy-back, yuv420p) would make the
// decoder hand us system memory and force a CPU upload before the video processor could see it.
static enum AVPixelFormat ff_get_format(AVCodecContext*, const enum AVPixelFormat* fmts) {
    for (const enum AVPixelFormat* p = fmts; *p != AV_PIX_FMT_NONE; ++p)
        if (*p == AV_PIX_FMT_D3D11) return *p;
    for (auto p=fmts; *p!=AV_PIX_FMT_NONE; ++p) if (sws_isSupportedInput(*p)>0) return *p;
    puts("decoder: no supported pixel format");
    return AV_PIX_FMT_NONE;
}

// ------------------------------------------------------------------ access unit source
struct AU {
    std::vector<uint8_t> data;
    uint64_t pts = 0;  // 90 kHz, from the stream
    clk::time_point at;
    uint64_t encode_us = 0;   // host: capture -> packet written
    uint64_t queue_us = 0;    // host: reached the engine -> written to us
};

struct Source {
    std::deque<AU> q;
    std::mutex m;
    std::condition_variable cv;
    bool eof = false;
    long long bytes = 0;
    int aus = 0;
    int bad_start = 0;
    std::atomic<int> gen{0};   // bumped by a reader on (re)connect / new sender epoch
    std::atomic<int> codec{0}; // 0 = H.264, 1 = HEVC Main10 HDR10
    std::atomic<long long> udp_frames_ok{0}, udp_frames_lost{0};
    std::atomic<long long> udp_frags_expected{0}, udp_frags_ok{0}, udp_nacks{0};
    std::atomic<bool> udp_fallback{false};
    std::atomic<bool> stop_udp{false};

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

// UDP video: 24-byte header per datagram, no retransmission
//   u32 magic 0x4F534D32 | u32 epoch | u32 frame_id | u16 frag | u16 frag_count | u32 pts | u32 wall_us
// The epoch identifies one streamer run: when it changes, everything the reassembler and the
// order guard remember belongs to a stream that no longer exists.
#include "udp_crypto.hpp"
#define UDP_MAGIC 0x4F534D32u
#define UDP_MAGIC_HEVC 0x4F534D33u
#define UDP_HDR 24
#define FEC_K 10
#define UDP_FRAG 1200

static void udp_stamp(char* b, size_t n) {
    SYSTEMTIME st; GetLocalTime(&st);
    snprintf(b, n, "%02d:%02d:%02d.%03d", st.wHour, st.wMinute, st.wSecond, st.wMilliseconds);
}

static bool annexb_has_idr(const std::vector<uint8_t>& d, bool hevc) {
    for (size_t i = 0; i + 4 < d.size(); ++i) {
        size_t h = 0;
        if (d[i] == 0 && d[i + 1] == 0 && d[i + 2] == 1) h = i + 3;
        else if (i + 5 < d.size() && d[i] == 0 && d[i + 1] == 0 && d[i + 2] == 0 && d[i + 3] == 1) h = i + 4;
        else continue;
        if (h >= d.size()) break;
        if (hevc) {
            int t = (d[h] >> 1) & 0x3F;
            if (t == 19 || t == 20 || t == 21) return true;
        } else if ((d[h] & 0x1F) == 5) return true;
        i = h;
    }
    return false;
}

static int display_hdr_active(HWND hwnd, IDXGIFactory2* factory) {
    if (!hwnd || !factory) return 0;
    HMONITOR mon = MonitorFromWindow(hwnd, MONITOR_DEFAULTTONEAREST);
    Com<IDXGIAdapter1> ad;
    for (UINT i = 0; factory->EnumAdapters1(i, &ad) == S_OK; ++i) {
        Com<IDXGIOutput> out;
        for (UINT j = 0; ad->EnumOutputs(j, &out) == S_OK; ++j) {
            DXGI_OUTPUT_DESC od{};
            if (SUCCEEDED(out->GetDesc(&od)) && od.Monitor == mon) {
                Com<IDXGIOutput6> o6;
                if (SUCCEEDED(out->QueryInterface(__uuidof(IDXGIOutput6), (void**)&o6)) && o6) {
                    DXGI_OUTPUT_DESC1 d1{};
                    if (SUCCEEDED(o6->GetDesc1(&d1))) {
                        int hdr = d1.ColorSpace != DXGI_COLOR_SPACE_RGB_FULL_G22_NONE_P709;
                        printf("display: hdr=%d colourSpace=%d maxLum=%.0f maxFALL=%.0f\n",
                               hdr, (int)d1.ColorSpace, d1.MaxLuminance, d1.MaxFullFrameLuminance);
                        return hdr;
                    }
                }
            }
        }
    }
    return 0;
}

static void apply_swapchain_colorspace(IDXGISwapChain3* sc3, bool hdr) {
    if (!sc3) return;
    DXGI_COLOR_SPACE_TYPE cs = hdr ? DXGI_COLOR_SPACE_RGB_FULL_G2084_NONE_P2020
                                   : DXGI_COLOR_SPACE_RGB_FULL_G22_NONE_P709;
    UINT support = 0;
    if (SUCCEEDED(sc3->CheckColorSpaceSupport(cs, &support)) &&
        (support & DXGI_SWAP_CHAIN_COLOR_SPACE_SUPPORT_FLAG_PRESENT)) {
        HRESULT hr = sc3->SetColorSpace1(cs);
        printf("hdr: swapchain colourspace %s hr=0x%08lX\n", hdr ? "HDR10 PQ/BT2020" : "SDR sRGB", (unsigned long)hr);
    } else {
        printf("hdr: swapchain colourspace %d unsupported support=0x%X\n", (int)cs, support);
    }
}

static std::atomic<double> g_udp_queue_ms{0.0};
static std::atomic<double> g_udp_est_kbps{0.0};

static void reader_udp(Source* src, std::string addr, double seconds, int output, std::string token) {
    WSADATA wsa;
    if (WSAStartup(MAKEWORD(2, 2), &wsa) != 0) { printf("FATAL: WSAStartup\n"); src->finish(); return; }
    std::string host = addr;
    int port = 8861;
    if (!addr.empty() && addr.front() == '[') {
        auto close = addr.find(']');
        if (close == std::string::npos || close + 1 >= addr.size() || addr[close + 1] != ':') {
            printf("FATAL: bad udp address '%s'\n", addr.c_str()); src->finish(); return;
        }
        host = addr.substr(1, close - 1);
        port = atoi(addr.c_str() + close + 2);
    } else {
        auto colon = addr.rfind(':');
        if (colon != std::string::npos) { host = addr.substr(0, colon); port = atoi(addr.c_str() + colon + 1); }
    }
    if (port <= 0 || port > 65535) {
        printf("FATAL: bad udp port '%s'\n", addr.c_str()); src->finish(); return;
    }
    sockaddr_storage ss = {};
    int sslen = 0, family = AF_INET;
    bool v6 = host.find(':') != std::string::npos;
    if (v6) {
        auto* sa6 = (sockaddr_in6*)&ss;
        sa6->sin6_family = AF_INET6;
        sa6->sin6_port = htons((u_short)port);
        if (inet_pton(AF_INET6, host.c_str(), &sa6->sin6_addr) != 1) {
            printf("FATAL: bad udp address '%s'\n", host.c_str());
            src->finish(); return;
        }
        sslen = sizeof(sockaddr_in6);
        family = AF_INET6;
    } else {
        auto* sa4 = (sockaddr_in*)&ss;
        sa4->sin_family = AF_INET;
        sa4->sin_port = htons((u_short)port);
        if (inet_pton(AF_INET, host.c_str(), &sa4->sin_addr) != 1) {
            printf("FATAL: bad udp address '%s'\n", host.c_str());
            src->finish(); return;
        }
        sslen = sizeof(sockaddr_in);
    }

    SOCKET sk = socket(family, SOCK_DGRAM, IPPROTO_UDP);
    if (sk == INVALID_SOCKET) { printf("FATAL: udp socket %d\n", WSAGetLastError()); src->finish(); return; }
    int rcv = 8 << 20;
    setsockopt(sk, SOL_SOCKET, SO_RCVBUF, (const char*)&rcv, sizeof(rcv));
    DWORD tv = 200;   // poll often: silence has to be detected, not waited for
    setsockopt(sk, SOL_SOCKET, SO_RCVTIMEO, (const char*)&tv, sizeof(tv));
    const auto suffix = output >= 0 ? " " + std::to_string(output) : std::string{};
    const auto hello = "HELLO" + suffix, idr_request = "REQIDR" + suffix;
    const auto auth = token.empty() ? std::string{} : "AUTH " + token;
    ucrypto::UdpCrypto uc;
    bool want_sec = false;
    if (!token.empty()) {
        want_sec = uc.init(token);
        if (!want_sec) { printf("udp: crypto init failed, using legacy auth\n"); fflush(stdout); }
    }
    auto send_raw = [&](const std::string& msg) {
        sendto(sk, msg.data(), (int)msg.size(), 0, (sockaddr*)&ss, sslen);
    };
    auto send_ctl = [&](const std::string& msg) {
        if (want_sec) {
            if (!uc.have_session) return;
            std::string wrapped = uc.wrap_control(msg);
            if (!wrapped.empty()) send_raw(wrapped);
        } else {
            if (!auth.empty()) send_raw(auth);
            send_raw(msg);
        }
    };
    std::string hsa_msg;
    bool have_hsa = false;
    if (want_sec) {
        if (uc.make_hsa(hsa_msg)) { send_raw(hsa_msg); have_hsa = true; }
    } else {
        send_ctl(hello);
    }
    printf("udp: %s%s%s:%d (header %d bytes, magic 0x%08X, auth=%d secure=%d)\n", v6 ? "[" : "", host.c_str(), v6 ? "]" : "", port, UDP_HDR, UDP_MAGIC, auth.empty() ? 0 : 1, want_sec ? 1 : 0);
    fflush(stdout);
    bool drop_udp_test = false;
    if (getenv("RTC_DROP_UDP")) drop_udp_test = true;
    if (!drop_udp_test) {
        FILE* df = fopen("dropudp.flag", "rb");
        if (!df) df = fopen("C:\\rtc-numeric\\RemoteClientLanTrial\\dropudp.flag", "rb");
        if (df) { drop_udp_test = true; fclose(df); }
    }
    if (drop_udp_test) { printf("udp: drop test enabled\n"); fflush(stdout); }

    struct GfTables {
        uint8_t exp[512]{};
        uint8_t logt[256]{};
        uint8_t inv[256]{};
        uint8_t mul[256][256]{};
        GfTables() {
            int x = 1;
            for (int i = 0; i < 255; ++i) {
                exp[i] = (uint8_t)x;
                logt[x] = (uint8_t)i;
                x <<= 1;
                if (x & 0x100) x ^= 0x11D;
            }
            for (int i = 255; i < 512; ++i) exp[i] = exp[i - 255];
            for (int a = 0; a < 256; ++a) {
                for (int b = 0; b < 256; ++b) {
                    mul[a][b] = (a == 0 || b == 0) ? 0 : exp[logt[a] + logt[b]];
                }
            }
            inv[0] = 0;
            for (int a = 1; a < 256; ++a) inv[a] = exp[255 - logt[a]];
        }
    };
    static const GfTables G;
    struct ParPair { std::vector<uint8_t> p[2]; };
    struct Frag {
        unsigned short cnt = 0; unsigned int n = 0;
        std::vector<std::vector<uint8_t>> parts;
        std::vector<ParPair> parity;
        uint32_t total_len = 0; bool has_total_len = false;
    };
    struct ReadyAU { AU au; unsigned short cnt = 0, got = 0; };
    std::unordered_map<unsigned int, Frag> re;
    std::unordered_map<unsigned int, ReadyAU> ready;
    std::unordered_map<unsigned int, clk::time_point> nack_at, missing_since, hole_since;
    std::unordered_map<unsigned int, int> nack_tries;
    unsigned int expected_fid = 0, max_seen_fid = 0;
    bool have_expected = false;
    std::vector<uint8_t> buf(65536);
    auto t0 = clk::now();
    auto last_ctrl = t0, last_au = t0, last_req = t0, last_beat = t0, last_quiet_log = t0, last_hs = t0;
    double req_backoff = 500.0;
    char ts[32];
    bool started = false, stalled = false, have_epoch = false;
    unsigned int cur_epoch = 0, prev_epoch = 0;
    int pre_idr = 0;
    long long pushed = 0, dropped_old = 0, requested = 0, nacks_sent = 0;
    int epochs = 0, silent_reqs = 0, stalls = 0, resumes = 0;
    std::vector<double> lat_ms; lat_ms.reserve(4096);
    double jitter_ms = 0.0, last_transit = 0.0;
    bool have_transit = false;
    auto last_stats = clk::now();
    long long stats_rx_bytes = 0, stats_exp = 0, stats_ok = 0;
    struct PendingAU { ReadyAU au; clk::time_point due; };
    std::deque<PendingAU> jitter_q;
    std::mutex jitter_m;
    std::condition_variable jitter_cv;
    bool jitter_done = false;
    clk::time_point tq_bucket_start = t0;
    double tq_bucket_min = 1e30;
    std::deque<double> tq_mins;
    double queue_ms_ewma = 0.0;
    auto enqueue_au = [&](ReadyAU&& r) {
        double delay_ms = std::min(40.0, std::max(0.0, jitter_ms * 1.5));
        if (delay_ms < 0.5 || src->stop_udp.load()) {
            src->bytes += (long long)r.au.data.size();
            src->push(std::move(r.au));
            return;
        }
        PendingAU p;
        p.au = std::move(r);
        p.due = clk::now() + std::chrono::milliseconds((long long)std::llround(delay_ms));
        {
            std::lock_guard<std::mutex> lk(jitter_m);
            jitter_q.push_back(std::move(p));
        }
        jitter_cv.notify_one();
    };
    std::thread jitter_thread([&] {
        while (true) {
            PendingAU p;
            {
                std::unique_lock<std::mutex> lk(jitter_m);
                jitter_cv.wait(lk, [&] { return jitter_done || !jitter_q.empty(); });
                if (jitter_done) break;
                auto due = jitter_q.front().due;
                if (clk::now() < due) {
                    jitter_cv.wait_until(lk, due, [&] { return jitter_done; });
                    if (jitter_done) break;
                }
                p = std::move(jitter_q.front());
                jitter_q.pop_front();
            }
            src->bytes += (long long)p.au.au.data.size();
            src->push(std::move(p.au.au));
        }
    });

    auto reset_stream_state = [&]() {
        re.clear(); ready.clear(); nack_at.clear(); nack_tries.clear(); missing_since.clear(); hole_since.clear();
        {
            std::lock_guard<std::mutex> lk(jitter_m);
            jitter_q.clear();
        }
        have_expected = false; expected_fid = 0; max_seen_fid = 0;
        started = false; pre_idr = 0;
    };
    auto emit_ready = [&]() {
        while (have_expected) {
            auto it = ready.find(expected_fid);
            if (it == ready.end()) break;
            ReadyAU r = std::move(it->second);
            ready.erase(it);
            nack_at.erase(expected_fid); nack_tries.erase(expected_fid); missing_since.erase(expected_fid); hole_since.erase(expected_fid);
            src->udp_frags_expected += r.cnt;
            src->udp_frags_ok += r.got;
            src->udp_frames_ok++;
            pushed++;
            enqueue_au(std::move(r));
            expected_fid++;
        }
    };
    auto service_missing = [&]() {
        if (!started || !have_expected) return;
        auto now = clk::now();
        if (ready.count(expected_fid)) { emit_ready(); }
        if (ready.count(expected_fid)) return;
        // expected frame missing/incomplete (or a hole behind max_seen_fid): ask for RTX
        // Only a NEWER frame id proves expected_fid is a real hole.  A 1 fps idle desktop
        // simply has no next frame for a second; never NACK or time out on silence alone.
        if (max_seen_fid <= expected_fid) return;
        if (!hole_since.count(expected_fid)) hole_since[expected_fid] = now;
        double waited = ms_between(hole_since[expected_fid], now);
        const double grace_ms = std::min(30.0, std::max(3.0, jitter_ms * 1.5));
        if (waited >= grace_ms) {
            auto& la = nack_at[expected_fid];
            int tr = nack_tries[expected_fid];
            if (tr < 5 && (la == clk::time_point() || ms_between(la, now) >= 8.0)) {
                la = now; nack_tries[expected_fid] = tr + 1; nacks_sent++; src->udp_nacks++;
                send_ctl("NACK " + std::to_string(cur_epoch) + " " + std::to_string(expected_fid));
            }
        }
        if (waited > 250.0 && nack_tries[expected_fid] >= 2) {
            // Reference chain cannot wait forever: drop this frame and restart on a keyframe.
            src->udp_frames_lost++; src->udp_frags_expected += 1;
            udp_stamp(ts, sizeof(ts));
            printf("[%s] udp: fid %u missing after %.0f ms (nack tries=%d), keyframe resync\n",
                   ts, expected_fid, waited, nack_tries[expected_fid]);
            fflush(stdout);
            re.clear(); ready.clear(); nack_at.clear(); nack_tries.clear(); missing_since.clear(); hole_since.clear();
            started = false; have_expected = false; pre_idr = 0;
            last_req = now; send_ctl(hello); send_ctl(idr_request); requested++;
        }
    };
    auto try_recover = [&](Frag& f) -> bool {
        if (f.cnt == 0) return false;
        auto trim_last = [&](std::vector<uint8_t>& part, int index) {
            if (index == (int)f.cnt - 1 && f.has_total_len) {
                size_t off = (size_t)index * UDP_FRAG;
                size_t rl = f.total_len > off ? std::min<size_t>(UDP_FRAG, f.total_len - off) : 0;
                if (rl > 0 && part.size() > rl) part.resize(rl);
                return rl;
            }
            return (size_t)UDP_FRAG;
        };
        for (size_t g = 0; g < f.parity.size(); ++g) {
            size_t lo = g * FEC_K, hi = std::min<size_t>(f.cnt, lo + FEC_K);
            if (hi <= lo) continue;
            const bool has0 = f.parity[g].p[0].size() >= UDP_FRAG;
            const bool has1 = f.parity[g].p[1].size() >= UDP_FRAG;
            if (!has0 && !has1) continue;
            int miss[2] = {-1, -1}, mc = 0;
            for (size_t i = lo; i < hi; ++i) {
                if (f.parts[i].empty()) {
                    if (mc < 2) miss[mc] = (int)i;
                    ++mc;
                }
            }
            if (mc == 0 || mc > 2) continue;
            if (mc == 1 && has0) {
                std::vector<uint8_t> par(f.parity[g].p[0].begin(), f.parity[g].p[0].begin() + UDP_FRAG);
                for (size_t i = lo; i < hi; ++i) {
                    if ((int)i == miss[0]) continue;
                    const auto& c = f.parts[i];
                    size_t L = std::min<size_t>(UDP_FRAG, c.size());
                    for (size_t k = 0; k < L; ++k) par[k] ^= c[k];
                }
                size_t rl = trim_last(par, miss[0]);
                if (rl > 0) { par.resize(rl); f.parts[miss[0]] = std::move(par); f.n++; }
            } else if (mc == 2 && has0 && has1) {
                std::vector<uint8_t> s0(f.parity[g].p[0].begin(), f.parity[g].p[0].begin() + UDP_FRAG);
                std::vector<uint8_t> s1(f.parity[g].p[1].begin(), f.parity[g].p[1].begin() + UDP_FRAG);
                for (size_t i = lo; i < hi; ++i) {
                    if (f.parts[i].empty()) continue;
                    const int j = (int)(i - lo);
                    const uint8_t coeff = G.exp[j];
                    const auto& c = f.parts[i];
                    size_t L = std::min<size_t>(UDP_FRAG, c.size());
                    for (size_t k = 0; k < L; ++k) {
                        s0[k] ^= c[k];
                        s1[k] ^= G.mul[coeff][c[k]];
                    }
                }
                const int i0 = miss[0] - (int)lo, i1 = miss[1] - (int)lo;
                const uint8_t a0 = G.exp[i0], a1 = G.exp[i1];
                const uint8_t den = a0 ^ a1;
                const uint8_t invden = G.inv[den];
                std::vector<uint8_t> c0(UDP_FRAG), c1(UDP_FRAG);
                for (size_t k = 0; k < UDP_FRAG; ++k) {
                    const uint8_t x = s1[k] ^ G.mul[a1][s0[k]];
                    c0[k] = G.mul[invden][x];
                    c1[k] = s0[k] ^ c0[k];
                }
                size_t rl0 = trim_last(c0, miss[0]);
                size_t rl1 = trim_last(c1, miss[1]);
                if (rl0 > 0 && rl1 > 0) {
                    c0.resize(rl0); c1.resize(rl1);
                    f.parts[miss[0]] = std::move(c0);
                    f.parts[miss[1]] = std::move(c1);
                    f.n += 2;
                }
            }
        }
        return f.n == f.cnt;
    };
    auto flatten_frag = [&](Frag& f, std::vector<uint8_t>& out, unsigned short& got) {
        size_t total = 0;
        for (auto& part : f.parts) total += part.size();
        out.reserve(total);
        for (auto& part : f.parts) out.insert(out.end(), part.begin(), part.end());
        if (f.has_total_len && out.size() > f.total_len) out.resize(f.total_len);
        got = (unsigned short)f.n;
    };

    while (!src->stop_udp.load()) {
        auto now = clk::now();
        if (ms_between(t0, now) > seconds * 1000.0) break;
        if (want_sec && !uc.have_session && ms_between(last_hs, now) > 1000.0) {
            last_hs = now;
            if (uc.make_hsa(hsa_msg)) send_raw(hsa_msg);
        }
        if (ms_between(last_ctrl, now) > 1.0 * 1000.0) { last_ctrl = now; send_ctl(hello); }
        if (ms_between(last_beat, now) > 5000.0) {
            last_beat = now;
            printf("udp: t=%.1f s pushed=%lld epoch=0x%08X started=%d loss=%.2f%% nacks=%lld\n",
                   ms_between(t0, now) / 1000.0, pushed, cur_epoch, started ? 1 : 0,
                   src->udp_frags_expected.load() > 0
                     ? 100.0 * (double)(src->udp_frags_expected.load() - src->udp_frags_ok.load()) /
                       (double)src->udp_frags_expected.load() : 0.0, nacks_sent);
            fflush(stdout);
        }
        double quiet = ms_between(last_au, now);
        if (quiet > 1500.0) {
            if (ms_between(last_quiet_log, now) > 3000.0) {
                last_quiet_log = now; udp_stamp(ts, sizeof(ts));
                printf("[%s] udp: no data for %.0f ms, re-requesting\n", ts, quiet);
                fflush(stdout);
            }
            if (ms_between(last_req, now) > req_backoff) {
                last_req = now; req_backoff = std::min(req_backoff * 2.0, 4000.0);
                send_ctl(hello); send_ctl(idr_request); silent_reqs++;
            }
            if (quiet > 5000.0 && !stalled) {
                stalled = true; stalls++; udp_stamp(ts, sizeof(ts));
                printf("[%s] udp: stalled (no complete AU for %.0f ms), still retrying\n", ts, quiet);
                fflush(stdout);
            }
        }
        if (ms_between(last_stats, now) >= 500.0) {
            double dt = ms_between(last_stats, now) / 1000.0;
            long long ce = src->udp_frags_expected.load(), cok = src->udp_frags_ok.load();
            long long de = ce - stats_exp, dok = cok - stats_ok;
            int loss_perm = de > 0 ? (int)std::lround(1000.0 * (double)(de - dok) / (double)de) : 0;
            if (loss_perm < 0) loss_perm = 0;
            if (loss_perm > 1000) loss_perm = 1000;
            int kbps = dt > 0.001 ? (int)std::lround(stats_rx_bytes * 8.0 / 1000.0 / dt) : 0;
            int jd = (int)std::lround(std::max(0.0, jitter_ms) * 10.0);
            if (!want_sec || uc.have_session)
                send_ctl("STATS " + std::to_string(cur_epoch) + " " + std::to_string(loss_perm) +
                         " " + std::to_string(jd) + " " + std::to_string(kbps));
            if (have_transit) {
                double tmin = tq_bucket_min;
                for (double v : tq_mins) tmin = std::min(tmin, v);
                double qd = std::max(0.0, last_transit - tmin);
                queue_ms_ewma += (qd - queue_ms_ewma) / 4.0;
                g_udp_queue_ms.store(queue_ms_ewma);
            }
            if (kbps > 0) {
                double prev = g_udp_est_kbps.load();
                g_udp_est_kbps.store(prev <= 0.0 ? (double)kbps : prev * 0.7 + (double)kbps * 0.3);
            }
            last_stats = now; stats_exp = ce; stats_ok = cok; stats_rx_bytes = 0;
        }
        int n = recv(sk, (char*)buf.data(), (int)buf.size(), 0);
        if (drop_udp_test) continue;
        if (want_sec && !uc.have_session && n >= 4 && memcmp(buf.data(), "HSB ", 4) == 0) {
            std::string msg((char*)buf.data(), n), hsc, err;
            if (uc.handle_hsb(msg, hsc, err)) {
                send_raw(hsc);
                send_ctl(hello);
                send_ctl(idr_request);
                last_ctrl = clk::now();
                udp_stamp(ts, sizeof(ts));
                printf("[%s] udp: secure session established (ECDHE P-256 + AES-GCM)\n", ts);
                fflush(stdout);
            } else {
                udp_stamp(ts, sizeof(ts));
                printf("[%s] udp: handshake failed: %s\n", ts, err.c_str());
                fflush(stdout);
            }
            continue;
        }
        if (n < UDP_HDR) { service_missing(); continue; }
        unsigned int magic = 0, epoch = 0, fid = 0, pts = 0, wall_us = 0;
        unsigned short idx_raw = 0, cnt = 0;
        memcpy(&magic,  buf.data() + 0, 4);
        memcpy(&epoch,  buf.data() + 4, 4);
        memcpy(&fid,    buf.data() + 8, 4);
        memcpy(&idx_raw,buf.data() + 12, 2);
        memcpy(&cnt,    buf.data() + 14, 2);
        memcpy(&pts,    buf.data() + 16, 4);
        memcpy(&wall_us,buf.data() + 20, 4);
        bool is_parity = (idx_raw & 0x8000) != 0;
        unsigned short idx = idx_raw & 0x7FFF;
        if ((magic != UDP_MAGIC && magic != UDP_MAGIC_HEVC) || cnt == 0) continue;
        if (!is_parity) { if (idx >= cnt) continue; }
        else {
            unsigned short pg = idx >> 1;
            if (idx >= cnt * 2 || pg >= (cnt + FEC_K - 1) / FEC_K ||
                n < (int)(UDP_HDR + 4 + UDP_FRAG)) continue;
        }
        stats_rx_bytes += n;
        {
            double transit = ms_between(t0, clk::now()) - (double)wall_us / 1000.0;
            if (have_transit) {
                double delta = transit - last_transit;
                if (delta > -10000.0 && delta < 10000.0) jitter_ms += (std::fabs(delta) - jitter_ms) / 16.0;
                last_transit = transit;
            } else { have_transit = true; last_transit = transit; }
            auto tnow = clk::now();
            if (ms_between(tq_bucket_start, tnow) >= 200.0) {
                tq_mins.push_back(tq_bucket_min);
                if (tq_mins.size() > 16) tq_mins.pop_front();
                tq_bucket_min = transit;
                tq_bucket_start = tnow;
            } else {
                tq_bucket_min = std::min(tq_bucket_min, transit);
            }
        }
        {
            int cnow = (magic == UDP_MAGIC_HEVC) ? 1 : 0;
            int cold = src->codec.load();
            if (cnow != cold) {
                src->codec.store(cnow);
                if (cold >= 0 && have_epoch) {
                    reset_stream_state();
                    src->gen++;
                    udp_stamp(ts, sizeof(ts));
                    printf("[%s] udp: codec -> %s, reset decoder\n", ts, cnow ? "HEVC" : "H.264");
                    fflush(stdout);
                }
            }
        }
        if (!have_epoch) {
            have_epoch = true; cur_epoch = epoch;
        } else if (epoch != cur_epoch) {
            if (epoch == prev_epoch) continue;
            prev_epoch = cur_epoch; cur_epoch = epoch;
            reset_stream_state();
            epochs++; src->gen++;
            udp_stamp(ts, sizeof(ts));
            printf("[%s] udp: epoch 0x%08X -> 0x%08X after %.0f ms quiet, reset reassembler + keyframe gate\n",
                   ts, prev_epoch, cur_epoch, ms_between(last_au, now));
            fflush(stdout);
            last_req = now; send_ctl(hello); send_ctl(idr_request);
        }
        if (have_expected && fid < expected_fid) { dropped_old++; continue; }
        if (fid > max_seen_fid) max_seen_fid = fid;
        if (have_expected && fid > expected_fid + 120) {
            // Far ahead: do not buffer a huge reorder window; ask for a fresh keyframe.
            send_ctl(idr_request); requested++;
            continue;
        }
        if (ready.count(fid)) continue;

        std::vector<uint8_t> full;
        unsigned short got = 1;
        if (is_parity) {
            Frag& f = re[fid];
            if (f.cnt == 0) f.cnt = cnt;
            if (f.parts.size() != cnt) f.parts.resize(cnt);
            unsigned short pg = idx >> 1, slot = idx & 1;
            if (f.parity.size() <= pg) f.parity.resize(pg + 1);
            if (f.parity[pg].p[slot].empty())
                f.parity[pg].p[slot].assign(buf.begin() + UDP_HDR + 4, buf.begin() + UDP_HDR + 4 + UDP_FRAG);
            if (!f.has_total_len) {
                uint32_t tl = 0; memcpy(&tl, buf.data() + UDP_HDR, 4);
                f.total_len = tl; f.has_total_len = true;
            }
            if (try_recover(f)) {
                flatten_frag(f, full, got);
                re.erase(fid);
            }
        } else if (cnt == 1) {
            full.assign(buf.begin() + UDP_HDR, buf.begin() + n);
        } else {
            Frag& f = re[fid];
            if (f.cnt == 0) f.cnt = cnt;
            if (f.parts.size() != cnt) f.parts.resize(cnt);
            if (f.parts[idx].empty()) { f.parts[idx].assign(buf.begin() + UDP_HDR, buf.begin() + n); f.n++; }
            if (try_recover(f)) {
                flatten_frag(f, full, got);
                re.erase(fid);
            }
        }
        if (full.empty()) {
            if (re.size() > 96) {
                for (auto it = re.begin(); it != re.end();) {
                    if (it->first + 8 < expected_fid) it = re.erase(it); else ++it;
                }
            }
            service_missing();
            continue;
        }
        if (want_sec) {
            std::vector<uint8_t> plain;
            if (!uc.have_session || !uc.decrypt_frame(full, magic, epoch, fid, pts, plain)) {
                static long long dec_fail = 0;
                dec_fail++;
                if (dec_fail <= 3 || dec_fail % 100 == 0) {
                    udp_stamp(ts, sizeof(ts));
                    printf("[%s] udp: decrypt failed (count=%lld) fid=%u\n", ts, dec_fail, fid);
                    fflush(stdout);
                }
                send_ctl(idr_request); requested++;
                continue;
            }
            full.swap(plain);
        }
        {
            double gap = ms_between(last_au, clk::now());
            if (gap > 1000.0) {
                resumes++; udp_stamp(ts, sizeof(ts));
                printf("[%s] udp: data resumed after %.0f ms (epoch 0x%08X)\n", ts, gap, cur_epoch);
                fflush(stdout);
            }
        }
        stalled = false;
        last_au = clk::now();
        req_backoff = 500.0;
        if (!started) {
            bool idr = annexb_has_idr(full, src->codec.load() != 0);
            if (!idr) {
                pre_idr++;
                if (ms_between(last_req, clk::now()) > 200.0) {
                    last_req = clk::now(); send_ctl(idr_request); requested++;
                }
                continue;
            }
            started = true;
            have_expected = true;
            expected_fid = fid;
            max_seen_fid = std::max(max_seen_fid, fid);
            printf("udp: first keyframe after %d dropped\n", pre_idr);
        }
        if (ready.count(fid)) { service_missing(); continue; }
        ReadyAU ra;
        ra.au.data = std::move(full);
        ra.au.pts = pts;
        ra.au.at = clk::now();
        ra.cnt = cnt; ra.got = got;
        ready[fid] = std::move(ra);
        emit_ready();
        service_missing();
        if (pushed % 30 == 0 && pushed > 0 && !lat_ms.empty()) {
            std::vector<double> v = lat_ms;
            std::sort(v.begin(), v.end());
            printf("udp: end-to-end latency p50=%.1f ms p95=%.1f ms n=%d\n",
                   v[v.size()/2], v[(size_t)(v.size()*0.95)], (int)v.size());
            fflush(stdout);
            lat_ms.clear();
        }
    }
    {
        std::lock_guard<std::mutex> lk(jitter_m);
        jitter_done = true;
        jitter_q.clear();
    }
    jitter_cv.notify_all();
    if (jitter_thread.joinable()) jitter_thread.join();
    printf("udp: pushed=%lld dropped_old=%lld idr_requests=%lld nacks=%lld epochs=%d resumes=%d silent_requests=%d stalls=%d\n",
           pushed, dropped_old, requested, nacks_sent, epochs, resumes, silent_reqs, stalls);
    fflush(stdout);
    if (!src->udp_fallback.load()) src->finish();
    send_ctl("BYE");
    closesocket(sk);
    WSACleanup();
}

// HTTP /live: 12-byte framing (u32 len | u64 pts | AU). If the stream ends or a read fails
// (streamer restarted, network hiccup), reconnect with 1 s / 2 s / 5 s backoff and ask for a
// keyframe right after, so the session survives a host restart without a relaunch.
static bool g_quit = false;
static bool request_idr(const std::string& url);   // defined below
static unsigned long long wall_us_now();

// Session stats panel (see latency_hud.hpp).  F7 toggles it; it never leaves this machine.
static Hud g_hud;
static bool g_hud_on = true;
static double g_hud_rtt_ms = 0.0;
struct HudSample { double t, total, enc, queue, net, dec, show; };
static std::deque<HudSample> g_hud_ages;
static long long g_lost_frames = 0, g_seen_frames = 0;   // pts gaps since the last panel tick
static uint64_t g_hud_prev_pts = 0;
static double g_hud_step = 0.0;   // 90 kHz ticks per frame, learned from the stream   // (when, ms) for the last second
static long long g_hud_presents = 0;
static long long g_hud_bytes_base = 0;
static double g_hud_tick = 0.0;
static clk::time_point g_hud_start{};
static double g_hud_best_delta = 1e18;
static double g_hud_skew_us = 0.0;      // host clock minus ours, from the ping
static double g_hud_best_rtt = 1e9;
static bool g_hud_skew_known = false;
static double g_hud_frame_ms = 0.0;   // last median, kept across the idle gaps
static double g_hud_parts[5] = {0, 0, 0, 0, 0};   // enc, queue, net, dec, show
static double g_hud_raw_last = 0.0;   // last sample, for the log only
static double g_hud_rel_last = 0.0;
static int g_hud_w = 0, g_hud_h = 0;

static void reader_url(Source* src, std::string url, double seconds) {
    // http://host:port/path
    std::wstring w(url.begin(), url.end());
    URL_COMPONENTS uc = {};
    uc.dwStructSize = sizeof(uc);
    wchar_t host[256] = {}, path[1024] = {}, extra[1024] = {};
    uc.lpszHostName = host; uc.dwHostNameLength = 256;
    uc.lpszUrlPath = path; uc.dwUrlPathLength = 1024;
    uc.lpszExtraInfo = extra; uc.dwExtraInfoLength = 1024;
    if (!WinHttpCrackUrl(w.c_str(), 0, 0, &uc)) {
        printf("FATAL: bad url\n");
        src->finish();
        return;
    }
    std::wstring target(path, uc.dwUrlPathLength);
    std::wstring suffix(extra, uc.dwExtraInfoLength);
    target += suffix.substr(0, suffix.find(L'#'));
    // Ask the streamer to stamp each access unit with its send time, so the viewer can
    // report capture-to-screen latency instead of guessing. Harnesses that speak the
    // 12-byte header keep working because they never send this flag.
    if (target.find(L"t=1") == std::wstring::npos) {
        target += (target.find(L'?') == std::wstring::npos) ? L"?t=1" : L"&t=1";
    }
    bool stamped = false;          // set from the response header, never assumed
    size_t head_bytes = 12;
    auto t0 = clk::now();
    auto limit_ms = [&]() { return !src->stop_udp.load() && ms_between(t0, clk::now()) < seconds * 1000.0; };
    int attempt = 0, connects = 0;
    bool clean_end = false;
    bool refused = false;
    auto refused_since = clk::now();
    char ts[32];

    while (limit_ms()) {
        HINTERNET ses = WinHttpOpen(L"s42-vpldec/1.0", WINHTTP_ACCESS_TYPE_NO_PROXY, NULL, NULL, 0);
        if (!ses) { printf("FATAL: WinHttpOpen %lu\n", GetLastError()); break; }
        HINTERNET con = WinHttpConnect(ses, host, uc.nPort, 0);
        HINTERNET req = con ? WinHttpOpenRequest(con, L"GET", target.c_str(), NULL, NULL, NULL, 0) : nullptr;
        bool up = false;
        if (req) {
            WinHttpSetTimeouts(req, 3000, 3000, 10000, 10000);
            up = WinHttpSendRequest(req, NULL, 0, NULL, 0, 0, 0) && WinHttpReceiveResponse(req, NULL);
        }
        if (!up) {
            const DWORD why = GetLastError();
            printf("http: connect failed (winhttp %lu)\n", why);
            fflush(stdout);
            if (why == ERROR_WINHTTP_CANNOT_CONNECT) {
                // The host's engine is gone (session ended, not a slow network): close the
                // remote window instead of sitting on a dead picture forever.
                if (!refused) { refused = true; refused_since = clk::now(); }
                else if (ms_between(refused_since, clk::now()) > 2500.0) {
                    udp_stamp(ts, sizeof(ts));
                    printf("[%s] http: host unreachable, closing window\n", ts);
                    fflush(stdout);
                    src->stop_udp.store(true);
                    g_quit = true;
                    break;
                }
            } else {
                refused = false;
            }
        } else {
            refused = false;
            {   // The streamer answers X-Stamp: 1 when it appends its send time to the AU header.
                wchar_t probe[32] = {};
                DWORD got = sizeof(probe);
                stamped = WinHttpQueryHeaders(req, WINHTTP_QUERY_CUSTOM, L"X-Stamp", probe,
                                              &got, WINHTTP_NO_HEADER_INDEX) && got > 0 && probe[0] == L'1';
                head_bytes = stamped ? 20 : 12;
                wchar_t cx[16] = {};
                DWORD gx = sizeof(cx);
                bool hh = WinHttpQueryHeaders(req, WINHTTP_QUERY_CUSTOM, L"X-Codec", cx,
                                              &gx, WINHTTP_NO_HEADER_INDEX) && gx > 0 && _wcsicmp(cx, L"hevc") == 0;
                if ((src->codec.load() != 0) != hh) {
                    // The decode loop reopens the decoder/parser on this flag; keep the first
                    // AU (and its VPS/SPS/PPS) instead of bumping the generation and dropping it.
                    src->codec.store(hh ? 1 : 0);
                    printf("http: codec -> %s\n", hh ? "HEVC" : "H.264");
                    fflush(stdout);
                }
            }
            connects++;
            clean_end = false;
            double at = ms_between(t0, clk::now()) / 1000.0;
            if (connects > 1) {
                udp_stamp(ts, sizeof(ts));
                printf("[%s] http: reconnected at t=%.1f s (#%d), requesting keyframe\n", ts, at, connects);
                fflush(stdout);
                {
                    std::lock_guard<std::mutex> lk(src->m);
                    src->q.clear();       // Never pair the old screen's queued frames with the new screen's input route.
                    src->gen++;
                }
                request_idr(url);
            }
            std::vector<uint8_t> acc;
            std::vector<uint8_t> chunk(65536);
            while (limit_ms()) {
                DWORD available = 0;
                DWORD got = 0;
                if (!WinHttpQueryDataAvailable(req, &available) ||
                    (available && !WinHttpReadData(req, chunk.data(), std::min(available, (DWORD)chunk.size()), &got))) {
                    udp_stamp(ts, sizeof(ts));
                    printf("[%s] http: read failed (winhttp %lu) after %.1f s, reconnecting\n",
                           ts, GetLastError(), ms_between(t0, clk::now()) / 1000.0);
                    fflush(stdout);
                    break;
                }
                if (!got) {
                    clean_end = true;
                    udp_stamp(ts, sizeof(ts));
                    printf("[%s] http: stream ended after %.1f s, reconnecting\n",
                           ts, ms_between(t0, clk::now()) / 1000.0);
                    fflush(stdout);
                    break;
                }
                attempt = 0;   // real data arrived: this connection was healthy
                src->bytes += got;
                acc.insert(acc.end(), chunk.begin(), chunk.begin() + got);
                size_t off = 0;
                while (acc.size() - off >= 12) {
                    uint32_t n_raw = 0;
                    uint64_t pts = 0;
                    uint64_t wall = 0;
                    uint64_t q_us = 0;
                    memcpy(&n_raw, acc.data() + off, 4);
                    memcpy(&pts, acc.data() + off + 4, 8);
                    // The streamer sets the top bit of the length when it appends its send
                    // time: per-AU, so a relay that rewrites the URL cannot hide it.
                    const bool stamped_au = (n_raw & 0x80000000u) != 0;
                    const uint32_t n = n_raw & 0x7FFFFFFFu;
                    const size_t head_now = stamped_au ? 28 : 12;
                    if (stamped_au) {
                        if (acc.size() - off < 28) break;
                        memcpy(&wall, acc.data() + off + 12, 8);
                        memcpy(&q_us, acc.data() + off + 20, 8);
                    }
                    if (n == 0) { off += head_now; continue; }   // header-only AU: nothing to emit
                    if (n > 8u << 20) {
                        // Joining a live stream lands mid-header: re-sync byte by byte instead of
                        // clearing everything, otherwise the whole session stays misaligned.
                        off++;
                        src->bad_start++;
                        continue;
                    }
                    if (acc.size() - off < (size_t)n + head_now) break;
                    {
                        const uint8_t* h = acc.data() + off + head_now;
                        bool sc = (n >= 5) && (h[0] == 0 && h[1] == 0 && (h[2] == 1 || (h[2] == 0 && h[3] == 1)));
                        if (!sc) {
                            off++;
                            src->bad_start++;
                            continue;
                        }
                    }
                    AU a;
                    a.data.assign(acc.begin() + off + head_now, acc.begin() + off + head_now + n);
                    a.pts = pts;
                    a.at = clk::now();
                    a.encode_us = wall;
                    a.queue_us = q_us;
                    // Loss: frames are numbered on a fixed 90 kHz step, so a jump in pts means
                    // frames did not arrive at all (encoder drop, queue overflow, relay).
                    if (g_hud_prev_pts && pts > g_hud_prev_pts) {
                        const double d = (double)(pts - g_hud_prev_pts);
                        if (g_hud_step <= 0.0) {
                            g_hud_step = d;
                        } else {
                            const double k = d / g_hud_step;
                            const double kr = double((long long)(k + 0.5));
                            const double err = d - kr * g_hud_step;
                            if (kr >= 1.0 && kr <= 600.0 && (err < 0 ? -err : err) < 0.1 * g_hud_step) {
                                if (kr > 1.0) g_lost_frames += (long long)kr - 1;
                            } else {
                                g_hud_step = d;   // frame rate changed, or a new stream
                            }
                        }
                    }
                    g_hud_prev_pts = pts;
                    g_seen_frames++;
                    src->push(std::move(a));
                    off += head_now + n;
                }
                if (off) acc.erase(acc.begin(), acc.begin() + off);
            }
        }
        if (req) WinHttpCloseHandle(req);
        if (con) WinHttpCloseHandle(con);
        WinHttpCloseHandle(ses);
        if (!limit_ms()) break;
        // A display switch deliberately ends the old /live response cleanly; reconnect
        // immediately instead of sleeping a full second.  Real connect/read failures keep
        // the bounded backoff.
        double pause = clean_end && attempt == 0 ? 0.02
                     : (attempt == 0 ? 0.25 : (attempt == 1 ? 0.5 : 1.0));
        attempt++;
        printf("http: reconnect in %.2f s\n", pause);
        fflush(stdout);
        auto until = clk::now() + std::chrono::milliseconds((long long)(pause * 1000.0));
        while (clk::now() < until && limit_ms()) Sleep(5);
    }
    src->finish();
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

// ------------------------------------------------------------------ host cursor channel (CURS)
// 位置取主控端（零延迟），形状取被控端（可以慢）. The shape travels from the host (a few
// hundred bytes, only when it changes) and is rendered here at the LOCAL pointer position,
// so the cursor moves exactly as fast as the local mouse while still looking like the host's
// arrow / I-beam / resize arrows. Wire format: see cpp/vplenc/cursor.hpp.
#define CURS_MAGIC 0x43555253u
#define CURS_SHAPE 1
#define CURS_POS 2
#define CURS_DEFAULT 4          // "pointer default": the host cursor IS the system arrow

static bool g_hc_host_shape = true;     // --cursor-shape host|video
static std::string g_hc_addr;           // --cursor-host host:port (empty = no channel)
static std::string g_hc_dump_dir;       // --dump-shapes DIR
static std::string g_hc_desc_addr;      // what to print in the hint

struct HostShape {
    uint32_t id = 0, type = 0;
    int w = 0, h = 0, pitch = 0, hx = 0, hy = 0;
    std::vector<uint8_t> bytes;
    clk::time_point at;
};
static std::mutex g_hs_m;
static HostShape g_hs;               // the shape currently in force
static uint32_t g_hs_seq = 0;        // bumped for every new shape_id
static bool g_hs_have = false;
static int16_t g_hs_px = 0, g_hs_py = 0;   // host top-left of the shape, output coords
static uint8_t g_hs_vis = 0;
static uint32_t g_hs_psid = 0;
static clk::time_point g_hs_pos_at;
static bool g_hs_have_pos = false;
static long long g_hs_shapes = 0, g_hs_pos_pkts = 0, g_hs_connects = 0, g_hs_reconnects = 0;
static bool g_hs_ready = false;      // a shape has been turned into a texture we can draw
static bool g_hs_default = false;    // host said "pointer default": use the OS arrow, draw nothing
static bool g_hs_suppress = false;   // the OS cursor is currently replaced by our drawing
static long long g_hs_defaults = 0;
static std::atomic<bool> g_hs_stop{false};

// ---- PNG writer: 8-bit RGBA, filter 0, zlib "stored" blocks. No dependency, byte-exact.
static uint32_t png_crc(const uint8_t* p, size_t n) {
    static uint32_t tbl[256];
    static bool init = false;
    if (!init) {
        for (uint32_t i = 0; i < 256; i++) {
            uint32_t c = i;
            for (int k = 0; k < 8; k++) c = (c & 1) ? 0xEDB88320u ^ (c >> 1) : c >> 1;
            tbl[i] = c;
        }
        init = true;
    }
    uint32_t c = 0xFFFFFFFFu;
    for (size_t i = 0; i < n; i++) c = tbl[(c ^ p[i]) & 0xFF] ^ (c >> 8);
    return c ^ 0xFFFFFFFFu;
}
static void png_chunk(FILE* f, const char* type, const uint8_t* data, uint32_t n) {
    uint8_t len[4] = {(uint8_t)(n >> 24), (uint8_t)(n >> 16), (uint8_t)(n >> 8), (uint8_t)n};
    fwrite(len, 1, 4, f);
    fwrite(type, 1, 4, f);
    if (n) fwrite(data, 1, n, f);
    std::vector<uint8_t> crcbuf(4 + n);
    memcpy(crcbuf.data(), type, 4);
    if (n) memcpy(crcbuf.data() + 4, data, n);
    uint32_t c = png_crc(crcbuf.data(), crcbuf.size());
    uint8_t cb[4] = {(uint8_t)(c >> 24), (uint8_t)(c >> 16), (uint8_t)(c >> 8), (uint8_t)c};
    fwrite(cb, 1, 4, f);
}
static bool save_png_rgba(const char* path, int w, int h, const std::vector<uint8_t>& rgba) {
    FILE* f = fopen(path, "wb");
    if (!f) return false;
    static const uint8_t sig[8] = {137, 80, 78, 71, 13, 10, 26, 10};
    fwrite(sig, 1, 8, f);
    uint8_t ihdr[13] = {(uint8_t)(w >> 24), (uint8_t)(w >> 16), (uint8_t)(w >> 8), (uint8_t)w,
                        (uint8_t)(h >> 24), (uint8_t)(h >> 16), (uint8_t)(h >> 8), (uint8_t)h,
                        8, 6, 0, 0, 0};
    png_chunk(f, "IHDR", ihdr, 13);
    std::vector<uint8_t> raw;
    raw.reserve((size_t)(w * 4 + 1) * h);
    for (int y = 0; y < h; y++) {
        raw.push_back(0);
        raw.insert(raw.end(), rgba.begin() + (size_t)y * w * 4, rgba.begin() + (size_t)(y + 1) * w * 4);
    }
    std::vector<uint8_t> z;
    z.push_back(0x78);   // zlib header, no preset dictionary, fastest
    z.push_back(0x01);
    size_t off = 0;
    while (off < raw.size()) {
        size_t n = std::min<size_t>(65535, raw.size() - off);
        z.push_back(off + n >= raw.size() ? 1 : 0);   // final block?
        z.push_back((uint8_t)(n & 0xFF));
        z.push_back((uint8_t)(n >> 8));
        z.push_back((uint8_t)(~n & 0xFF));
        z.push_back((uint8_t)((~n >> 8) & 0xFF));
        z.insert(z.end(), raw.begin() + off, raw.begin() + off + n);
        off += n;
    }
    uint32_t a = 1, b = 0;
    for (uint8_t v : raw) {
        a = (a + v) % 65521;
        b = (b + a) % 65521;
    }
    uint32_t ad = (b << 16) | a;
    z.push_back((uint8_t)(ad >> 24)); z.push_back((uint8_t)(ad >> 16));
    z.push_back((uint8_t)(ad >> 8));  z.push_back((uint8_t)ad);
    png_chunk(f, "IDAT", z.data(), (uint32_t)z.size());
    png_chunk(f, "IEND", nullptr, 0);
    fclose(f);
    return true;
}

// ---- shape bytes -> straight-alpha BGRA, exactly what the shader blends with ------------
// COLOR / MASKED_COLOR: 32bpp BGRA already (MASKED_COLOR keeps its alpha as-is).
// MONOCHROME: two 1bpp planes, AND first then XOR. AND bit 1 = transparent, 0 = opaque;
// the colour comes from the XOR bit (0 = black, 1 = white) -- the classic cursor mask.
static bool shape_to_bgra(const HostShape& s, std::vector<uint8_t>& out) {
    if (s.w <= 0 || s.h <= 0 || s.w > 512 || s.h > 512 || s.pitch <= 0) return false;
    out.assign((size_t)s.w * s.h * 4, 0);
    if (s.type == 1 || s.type == 3) {   // COLOR / MASKED_COLOR
        if (s.bytes.size() < (size_t)s.pitch * s.h) return false;
        bool any_alpha = false;
        for (int y = 0; y < s.h; y++) {
            const uint8_t* src = s.bytes.data() + (size_t)y * s.pitch;
            uint8_t* dst = out.data() + (size_t)y * s.w * 4;
            memcpy(dst, src, (size_t)s.w * 4);
            for (int x = 0; x < s.w; x++)
                if (dst[x * 4 + 3]) any_alpha = true;
        }
        if (!any_alpha)   // a colour cursor that forgot its alpha channel: draw it opaque
            for (size_t i = 3; i < out.size(); i += 4) out[i] = 0xFF;
        return true;
    }
    if (s.type == 2) {   // MONOCHROME
        if (s.bytes.size() < (size_t)s.pitch * s.h * 2) return false;
        const int rowbytes = (s.w + 7) / 8;
        for (int y = 0; y < s.h; y++) {
            const uint8_t* andr = s.bytes.data() + (size_t)y * s.pitch;
            const uint8_t* xorr = s.bytes.data() + (size_t)(s.h + y) * s.pitch;
            uint8_t* dst = out.data() + (size_t)y * s.w * 4;
            for (int x = 0; x < s.w; x++) {
                const int bi = x >> 3, bit = 7 - (x & 7);
                const bool transparent = bi < rowbytes && ((andr[bi] >> bit) & 1);
                const bool white = bi < rowbytes && ((xorr[bi] >> bit) & 1);
                const uint8_t v = white ? 0xFF : 0x00;
                dst[x * 4 + 0] = v; dst[x * 4 + 1] = v; dst[x * 4 + 2] = v;
                dst[x * 4 + 3] = transparent ? 0x00 : 0xFF;
            }
        }
        return true;
    }
    return false;
}

// ---- one real HCURSOR per shape_id ------------------------------------------------------
// The shape is turned into an actual cursor with CreateIconIndirect (the same object Windows
// would hand the desktop), then rasterised with DrawIconEx into a 32bpp DIB that becomes the
// sprite texture. Rendering through the cursor API is what makes MONOCHROME shapes come out
// right without re-implementing the AND/XOR rule in the shader.
static HBITMAP hc_dib32(int w, int h, void** bits) {
    BITMAPINFO bi = {};
    bi.bmiHeader.biSize = sizeof(BITMAPINFOHEADER);
    bi.bmiHeader.biWidth = w;
    bi.bmiHeader.biHeight = -h;   // top-down
    bi.bmiHeader.biPlanes = 1;
    bi.bmiHeader.biBitCount = 32;
    bi.bmiHeader.biCompression = BI_RGB;
    HDC dc = CreateCompatibleDC(nullptr);
    HBITMAP bm = CreateDIBSection(dc, &bi, DIB_RGB_COLORS, bits, nullptr, 0);
    DeleteDC(dc);
    return bm;
}

// The client shows a 1920-wide picture in a window that is usually smaller, so the host cursor
// must be resampled by the same factor the video is: a 48 px arrow drawn 1:1 looks twice the
// size of the pointer inside the picture. Colours are averaged weighted by alpha so the
// transparent surround cannot darken the edge.
static void scale_bgra(const HostShape& s, int w2, int h2, std::vector<uint8_t>& out) {
    out.assign((size_t)w2 * h2 * 4, 0);
    for (int y = 0; y < h2; y++) {
        int sy0 = (int)((long long)y * s.h / h2), sy1 = (int)((long long)(y + 1) * s.h / h2);
        if (sy1 <= sy0) sy1 = sy0 + 1;
        for (int x = 0; x < w2; x++) {
            int sx0 = (int)((long long)x * s.w / w2), sx1 = (int)((long long)(x + 1) * s.w / w2);
            if (sx1 <= sx0) sx1 = sx0 + 1;
            unsigned long long aa = 0, ar = 0, ag = 0, ab = 0, n = 0;
            for (int sy = sy0; sy < sy1 && sy < s.h; sy++) {
                const uint8_t* row = s.bytes.data() + (size_t)sy * s.pitch;
                for (int sx = sx0; sx < sx1 && sx < s.w; sx++) {
                    const uint8_t* q = row + (size_t)sx * 4;
                    const unsigned a = q[3];
                    aa += a; ar += (unsigned)a * q[2]; ag += (unsigned)a * q[1]; ab += (unsigned)a * q[0];
                    ++n;
                }
            }
            if (!n) continue;
            uint8_t* d = &out[((size_t)y * w2 + x) * 4];
            d[3] = (uint8_t)(aa / n);
            if (aa) { d[2] = (uint8_t)(ar / aa); d[1] = (uint8_t)(ag / aa); d[0] = (uint8_t)(ab / aa); }
        }
    }
}
static HCURSOR build_hcursor(const HostShape& s, double scale) {
    if (s.w <= 0 || s.h <= 0 || s.w > 512 || s.h > 512) return nullptr;
    if (s.type == 3) {   // DXGI MASKED_COLOR: (desktop & AND) XOR RGB, not BGRA alpha
        if (s.pitch < s.w * 4 || s.bytes.size() < (size_t)s.pitch * s.h) return nullptr;
        const bool resize = scale > 0.0 && (scale < 0.99 || scale > 1.01);
        const int w = resize ? std::max(1, int(s.w * scale + 0.5)) : s.w;
        const int h = resize ? std::max(1, int(s.h * scale + 0.5)) : s.h;
        if (w > 1024 || h > 1024) return nullptr;
        const int stride = ((w + 15) / 16) * 2;  // CreateBitmap aligns each 1bpp row to a WORD
        std::vector<uint8_t> andm((size_t)stride * h, 0);
        void* bits = nullptr;
        auto color = hc_dib32(w, h, &bits);
        if (!color || !bits) { if (color) DeleteObject(color); return nullptr; }
        auto dst = static_cast<uint8_t*>(bits);
        for (int y = 0; y < h; ++y) {
            const auto row = s.bytes.data() + (size_t)(y * s.h / h) * s.pitch;
            for (int x = 0; x < w; ++x, dst += 4) {
                const auto q = row + (x * s.w / w) * 4;
                memcpy(dst, q, 3);
                dst[3] = 0;  // force Windows to use AND/XOR rather than alpha blending
                if (q[3] == 255) andm[(size_t)y * stride + x / 8] |= uint8_t(0x80 >> (x % 8));
            }
        }
        auto mask = CreateBitmap(w, h, 1, 1, andm.data());
        ICONINFO ii = {};
        ii.xHotspot = (DWORD)std::clamp(int((double)s.hx * w / s.w + 0.5), 0, w - 1);
        ii.yHotspot = (DWORD)std::clamp(int((double)s.hy * h / s.h + 0.5), 0, h - 1);
        ii.hbmMask = mask;
        ii.hbmColor = color;
        auto cur = mask ? (HCURSOR)CreateIconIndirect(&ii) : nullptr;
        if (mask) DeleteObject(mask);
        DeleteObject(color);
        return cur;
    }
    HostShape sc = s;
    std::vector<uint8_t> scaled;
    if (scale > 0.0 && (scale < 0.99 || scale > 1.01)) {
        const int w2 = std::max(1, (int)(s.w * scale + 0.5));
        const int h2 = std::max(1, (int)(s.h * scale + 0.5));
        if (s.type == 2) {   // MONOCHROME: nearest neighbour on the two 1bpp masks
            const int rowb = (w2 + 7) / 8, srcb = (s.w + 7) / 8;
            scaled.assign((size_t)rowb * h2 * 2, 0);
            for (int y = 0; y < h2; y++) {
                const int sy = (int)((long long)y * s.h / h2);
                for (int x = 0; x < w2; x++) {
                    const int sx = (int)((long long)x * s.w / w2);
                    for (int m = 0; m < 2; m++) {
                        const uint8_t* src = sc.bytes.data() + (size_t)(m * s.h + sy) * sc.pitch;
                        const bool bit = (src[sx >> 3] >> (7 - (sx & 7))) & 1;
                        if (bit) scaled[(size_t)(m * h2 + y) * rowb + (x >> 3)] |= (uint8_t)(0x80 >> (x & 7));
                    }
                }
            }
            sc.bytes = scaled; sc.w = w2; sc.h = h2; sc.pitch = (uint16_t)rowb;
            (void)srcb;
        } else {
            scale_bgra(s, w2, h2, scaled);
            sc.bytes = scaled; sc.w = w2; sc.h = h2; sc.pitch = (uint16_t)(w2 * 4);
        }
        sc.hx = (int16_t)((double)s.hx * w2 / s.w + 0.5);
        sc.hy = (int16_t)((double)s.hy * h2 / s.h + 0.5);
    }
    const int w = sc.w, h = sc.h;
    HCURSOR cur = nullptr;
    if (s.type == 2) {   // MONOCHROME: 1bpp AND mask + 1bpp XOR "colour" bitmap
        if (sc.bytes.size() < (size_t)sc.pitch * h * 2) return nullptr;
        const int rowbytes = (w + 7) / 8;
        std::vector<uint8_t> andm((size_t)rowbytes * h, 0xFF), xorm((size_t)rowbytes * h, 0);
        for (int y = 0; y < h; y++) {
            const uint8_t* a = sc.bytes.data() + (size_t)y * sc.pitch;
            const uint8_t* x = sc.bytes.data() + (size_t)(h + y) * sc.pitch;
            const size_t n = std::min((size_t)rowbytes, (size_t)sc.pitch);
            memcpy(&andm[(size_t)y * rowbytes], a, n);
            memcpy(&xorm[(size_t)y * rowbytes], x, n);
        }
        HBITMAP mask = CreateBitmap(w, h, 1, 1, andm.data());
        HBITMAP color = CreateBitmap(w, h, 1, 1, xorm.data());
        ICONINFO ii = {};
        ii.fIcon = FALSE;
        ii.xHotspot = (DWORD)std::max(0, std::min(sc.hx, w - 1));
        ii.yHotspot = (DWORD)std::max(0, std::min(sc.hy, h - 1));
        ii.hbmMask = mask;
        ii.hbmColor = color;
        cur = (HCURSOR)CreateIconIndirect(&ii);
        if (mask) DeleteObject(mask);
        if (color) DeleteObject(color);
    } else {   // COLOR / MASKED_COLOR: 32bpp BGRA + 1bpp AND mask (alpha > 0 => opaque)
        if (sc.bytes.size() < (size_t)sc.pitch * h) return nullptr;
        void* cbits = nullptr;
        HBITMAP color = hc_dib32(w, h, &cbits);
        if (!color || !cbits) {
            if (color) DeleteObject(color);
            printf("cursor: CreateDIBSection(color) failed err=%lu\n", GetLastError());
            return nullptr;
        }
        const int rowbytes = (w + 7) / 8;
        std::vector<uint8_t> andm((size_t)rowbytes * h, 0xFF);
        for (int y = 0; y < h; y++) {
            memcpy((uint8_t*)cbits + (size_t)y * w * 4, sc.bytes.data() + (size_t)y * sc.pitch,
                   (size_t)w * 4);
            for (int x = 0; x < w; x++)
                if (((const uint8_t*)cbits)[(size_t)y * w * 4 + x * 4 + 3])
                    andm[(size_t)y * rowbytes + (x >> 3)] &= (uint8_t)~(0x80 >> (x & 7));
        }
        HBITMAP mask = CreateBitmap(w, h, 1, 1, andm.data());
        ICONINFO ii = {};
        ii.fIcon = FALSE;
        ii.xHotspot = (DWORD)std::max(0, std::min(sc.hx, w - 1));
        ii.yHotspot = (DWORD)std::max(0, std::min(sc.hy, h - 1));
        ii.hbmMask = mask;
        ii.hbmColor = color;
        cur = (HCURSOR)CreateIconIndirect(&ii);
        if (mask) DeleteObject(mask);
        DeleteObject(color);
    }
    if (!cur) printf("cursor: CreateIconIndirect failed id=%08X type=%u %dx%d err=%lu\n", s.id,
                     s.type, w, h, GetLastError());
    return cur;
}

// Rasterise the cursor into BGRA. DrawIconEx is the reference renderer; the MONOCHROME
// alpha fix-up exists because a mono XOR blit leaves the destination alpha at 0, which would
// make the opaque parts of a black-on-white cursor invisible under src-alpha blending.
static bool rasterize_cursor(HCURSOR cur, const HostShape& s, std::vector<uint8_t>& out) {
    // Straight from the DXGI shape bytes: a live probe of this host showed the buffer is clean
    // BGRA with real alpha (0 where transparent, 255 where opaque). DrawIconEx was the wrong
    // tool: GDI ignores the 32bpp alpha channel of a cursor, so it either produced a solid
    // black box or, via the dual-background trick, coloured garbage.
    const int w = s.w, h = s.h;
    if (w <= 0 || h <= 0) return false;
    out.assign((size_t)w * h * 4, 0);
    if (s.type == 2) {
        const size_t need = (size_t)s.pitch * h * 2;
        if (s.bytes.size() < need) return false;
        const uint8_t* andm = s.bytes.data();
        const uint8_t* xorm = s.bytes.data() + (size_t)s.pitch * h;
        for (int y = 0; y < h; y++) {
            for (int x = 0; x < w; x++) {
                const int bi = x >> 3, bit = 7 - (x & 7);
                const bool transp = ((andm[(size_t)y * s.pitch + bi] >> bit) & 1) != 0;
                const bool white = ((xorm[(size_t)y * s.pitch + bi] >> bit) & 1) != 0;
                uint8_t* d = &out[((size_t)y * w + x) * 4];
                d[0] = d[1] = d[2] = white ? 0xFF : 0x00;
                d[3] = transp ? 0x00 : 0xFF;
            }
        }
        return true;
    }
    const size_t rowbytes = (size_t)w * 4;
    if (s.bytes.size() < (size_t)s.pitch * h) return false;
    if ((size_t)s.pitch < rowbytes) return false;
    for (int y = 0; y < h; y++) {
        memcpy(&out[(size_t)y * rowbytes], s.bytes.data() + (size_t)y * s.pitch, rowbytes);
    }
    (void)cur;
    return true;
}

// ---- reader: TCP, one connection, reconnect with the video reader's 1/2/5 s backoff ------
static void reader_cursor(std::string addr, double seconds, int output) {
    std::string host = addr;
    int port = 8851;
    auto colon = addr.rfind(':');
    if (colon != std::string::npos) {
        host = addr.substr(0, colon);
        port = atoi(addr.c_str() + colon + 1);
    }
    WSADATA wsa = {};
    if (WSAStartup(MAKEWORD(2, 2), &wsa) != 0) {
        printf("cursor: WSAStartup failed, shape channel off\n");
        return;
    }
    sockaddr_in sa = {};
    sa.sin_family = AF_INET;
    sa.sin_port = htons((u_short)port);
    if (inet_pton(AF_INET, host.c_str(), &sa.sin_addr) != 1) {
        printf("cursor: bad address '%s'\n", addr.c_str());
        WSACleanup();
        return;
    }
    auto t0 = clk::now();
    int attempt = 0;
    char ts[32];
    std::vector<uint8_t> acc;
    while (!g_hs_stop && ms_between(t0, clk::now()) < seconds * 1000.0) {
        SOCKET s = socket(AF_INET, SOCK_STREAM, IPPROTO_TCP);
        bool up = false;
        if (s != INVALID_SOCKET) {
            u_long nb = 1;
            ioctlsocket(s, FIONBIO, &nb);
            int rc = connect(s, (sockaddr*)&sa, sizeof(sa));
            if (rc != 0 && WSAGetLastError() == WSAEWOULDBLOCK) {
                fd_set wr;
                FD_ZERO(&wr);
                FD_SET(s, &wr);
                timeval tv = {2, 0};
                if (select(0, nullptr, &wr, nullptr, &tv) > 0) {
                    int err = 0, len = sizeof(err);
                    getsockopt(s, SOL_SOCKET, SO_ERROR, (char*)&err, &len);
                    up = (err == 0);
                }
            } else {
                up = (rc == 0);
            }
            if (up) {
                nb = 0;
                ioctlsocket(s, FIONBIO, &nb);
                DWORD rto = 200;   // poll often: the stop flag and the deadline must be seen
                setsockopt(s, SOL_SOCKET, SO_RCVTIMEO, (const char*)&rto, sizeof(rto));
                int one = 1;
                setsockopt(s, IPPROTO_TCP, TCP_NODELAY, (const char*)&one, sizeof(one));
                if (output >= 0) {
                    auto route = "o " + std::to_string(output) + char(10);
                    if (send(s, route.data(), (int)route.size(), 0) != (int)route.size()) {
                        closesocket(s);
                        std::this_thread::sleep_for(std::chrono::milliseconds(150));
                        continue;
                    }
                }
                if (g_hs_connects) {
                    ++g_hs_reconnects;
                    udp_stamp(ts, sizeof(ts));
                    printf("[%s] cursor: reconnected to %s (attempt %d)\n", ts, addr.c_str(), attempt);
                } else {
                    printf("cursor: connected to %s (SHAPE=1 POS=2)\n", addr.c_str());
                }
                fflush(stdout);
                ++g_hs_connects;
                attempt = 0;
                acc.clear();
                std::vector<uint8_t> buf(4096);
                while (!g_hs_stop && ms_between(t0, clk::now()) < seconds * 1000.0) {
                    int n = recv(s, (char*)buf.data(), (int)buf.size(), 0);
                    if (n == 0) break;
                    if (n < 0) {
                        int e = WSAGetLastError();
                        if (e == WSAETIMEDOUT || e == WSAEWOULDBLOCK) continue;
                        break;
                    }
                    acc.insert(acc.end(), buf.begin(), buf.begin() + n);
                    size_t off = 0;
                    while (acc.size() - off >= 5) {
                        uint32_t magic = 0;
                        memcpy(&magic, acc.data() + off, 4);
                        if (magic != CURS_MAGIC) {   // resync byte by byte
                            off++;
                            continue;
                        }
                        uint8_t type = acc.data()[off + 4];
                        if (type == CURS_POS) {
                            if (acc.size() - off < 14) break;
                            int16_t x, y;
                            uint8_t vis;
                            uint32_t sid;
                            memcpy(&x, acc.data() + off + 5, 2);
                            memcpy(&y, acc.data() + off + 7, 2);
                            vis = acc.data()[off + 9];
                            memcpy(&sid, acc.data() + off + 10, 4);
                            off += 14;
                            {
                                std::lock_guard<std::mutex> lk(g_hs_m);
                                g_hs_px = x; g_hs_py = y; g_hs_vis = vis; g_hs_psid = sid;
                                g_hs_pos_at = clk::now();
                                g_hs_have_pos = true;
                            }
                            ++g_hs_pos_pkts;
                        } else if (type == CURS_DEFAULT) {
                            if (acc.size() - off < 13) break;
                            uint32_t did;
                            memcpy(&did, acc.data() + off + 5, 4);
                            off += 13;
                            {
                                std::lock_guard<std::mutex> lk(g_hs_m);
                                g_hs_default = true;
                                ++g_hs_seq;
                            }
                            ++g_hs_defaults;
                            printf("cursor shape #%lld id=%08X DEFAULT - host uses the system arrow, "
                                   "client falls back to its own\n", g_hs_defaults, did);
                            fflush(stdout);
                        } else if (type == CURS_SHAPE) {
                            constexpr size_t shape_header = 23 + sizeof(uint32_t);
                            if (acc.size() - off < shape_header) break;
                            HostShape sh;
                            memcpy(&sh.id, acc.data() + off + 5, 4);
                            memcpy(&sh.type, acc.data() + off + 9, 4);
                            uint16_t w, h, pitch;
                            int16_t hx, hy;
                            uint32_t len;
                            memcpy(&w, acc.data() + off + 13, 2);
                            memcpy(&h, acc.data() + off + 15, 2);
                            memcpy(&pitch, acc.data() + off + 17, 2);
                            memcpy(&hx, acc.data() + off + 19, 2);
                            memcpy(&hy, acc.data() + off + 21, 2);
                            memcpy(&len, acc.data() + off + 23, 4);
                            if (len > 2u * 1024u * 1024u) { ++off; continue; }
                            if (acc.size() - off - shape_header < len) break;
                            sh.w = w; sh.h = h; sh.pitch = pitch; sh.hx = hx; sh.hy = hy;
                            // DXGI packs a monochrome shape as AND mask rows then XOR mask
                            // rows, and reports Height as the SUM of both halves. Everything
                            // downstream (HCURSOR build, texture, PNG) wants the real height.
                            if (sh.type == 2 && sh.h > 1 && (sh.h % 2) == 0) sh.h /= 2;
                            const auto pixels = acc.begin() + off + shape_header;
                            sh.bytes.assign(pixels, pixels + len);
                            sh.at = clk::now();
                            off += shape_header + len;
                            {
                                std::lock_guard<std::mutex> lk(g_hs_m);
                                bool same = g_hs_have && g_hs.id == sh.id && !g_hs_default;
                                if (!same) {
                                    g_hs = sh;
                                    g_hs_have = true;
                                    g_hs_default = false;
                                    ++g_hs_seq;
                                }
                            }
                            ++g_hs_shapes;
                            const char* tn = sh.type == 1 ? "COLOR" : sh.type == 2 ? "MONOCHROME"
                                             : sh.type == 3 ? "MASKED_COLOR" : "?";
                            printf("cursor shape #%lld id=%08X %s %dx%d pitch=%d hotspot=%d,%d bytes=%u\n",
                                   g_hs_shapes, sh.id, tn, sh.w, sh.h, sh.pitch, sh.hx, sh.hy,
                                   (unsigned)sh.bytes.size());
                            fflush(stdout);
                            if (!g_hc_dump_dir.empty()) {
                                std::vector<uint8_t> rgba;
                                if (shape_to_bgra(sh, rgba)) {
                                    for (size_t i = 0; i < rgba.size(); i += 4)
                                        std::swap(rgba[i], rgba[i + 2]);   // BGRA -> RGBA
                                    char p[600];
                                    snprintf(p, sizeof(p), "%s/shape_%08X_%s_%dx%d_hot%d_%d.png",
                                             g_hc_dump_dir.c_str(), sh.id, tn, sh.w, sh.h, sh.hx, sh.hy);
                                    if (save_png_rgba(p, sh.w, sh.h, rgba)) printf("   dumped %s\n", p);
                                    else printf("   dump failed %s\n", p);
                                }
                            }
                        } else {
                            off++;
                        }
                    }
                    if (off) acc.erase(acc.begin(), acc.begin() + off);
                }
                closesocket(s);
                { std::lock_guard<std::mutex> lk(g_hs_m); g_hs_have_pos = false; g_hs_vis=0; }
                udp_stamp(ts, sizeof(ts));
                printf("[%s] cursor: connection dropped, reconnecting\n", ts);
                fflush(stdout);
            } else {
                closesocket(s);
            }
        }
        if (g_hs_stop) break;
        double pause = attempt == 0 ? 1.0 : (attempt == 1 ? 2.0 : 5.0);
        attempt++;
        auto until = clk::now() + std::chrono::milliseconds((long long)(pause * 1000.0));
        while (clk::now() < until && !g_hs_stop && ms_between(t0, clk::now()) < seconds * 1000.0)
            Sleep(50);
    }
    WSACleanup();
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
    std::string udp_token;
    std::string annexb;
    double seconds = 20.0;
    int x = INT_MIN, y = INT_MIN, w = 1280, h = 720;   // INT_MIN = let the viewer place itself
    bool tearing = false;
    bool nopresent = false;
    bool sprite_cursor = false;  // the host-shape pointer above replaces the legacy client arrow
    std::string cursor_mode = "local";  // local = 主控端 (our cursor), remote = 被控端 (pointer in the video)
    std::string cursor_shape = "host";  // host = draw the host's real shape here, video = the pointer baked into the video
    std::string cursor_host;            // host:port of the CURS channel (vplenc --cursor-port)
    std::string dump_shapes;            // directory: write every received shape as a PNG
    std::string mouse_mode = "absolute";  // absolute = 点击即用; relative = 游戏模式 (F9 switches)
    std::string control;        // host:port of the streamer's HTTP control (pointer compositing)
    std::string json = "out/s42.json";
    std::string dump;        // write the presented backbuffer to a 32-bit BMP once
    int dump_after = 30;
    int dump_every = 0;      // >0: write every Nth presented backbuffer to dump_dir
    std::string dump_dir = "out/seq";
    bool borderless = false;
    std::string input;       // host:port of the input sink on the host
    int output = -1;         // pinned detached view; -1 follows the legacy dock
    DWORD dock_pid = 0;
};

// ------------------------------------------------------------------ globals shared with wndproc
static Opts g_opt;
static int g_mouse_x = -1, g_mouse_y = -1;
static bool g_mouse_dirty = false;
static bool g_resize_repaint = false;   // WM_SIZE asked for one more present at the new size
static clk::time_point g_mouse_at;
static long long g_cursor_moves = 0, g_cursor_presents = 0;
static std::vector<double> g_cursor_lat;
static long long g_cursor_without_new_video = 0;

// ---- cursor mode: local shows our own pointer and asks the host not to composite; remote
// hides ours and lets the pointer baked into the video be the only one on screen.
static bool g_cursor_remote = false;   // true = 被控端光标
static std::string g_control_addr;     // streamer HTTP control host:port, empty = local half only
static void cursor_apply();
static void cursor_toggle();
static bool hs_want_suppress();        // defined with the cursor-channel helpers below
static HCURSOR hs_current_cursor();    // HCURSOR for the newest host shape (OS draws it)

// ---- input forwarding: the client is also the control surface (S5 spike)
static SOCKET g_in = INVALID_SOCKET;
static uint64_t g_input_epoch = 0;
enum class ReverseOwner { remote, pending, local, released, discard };
static ReverseOwner reverse_owner = ReverseOwner::remote;
static std::string g_input_addr;
static clk::time_point g_in_retry_at = clk::now();
static clk::time_point g_in_last_send = clk::now();
static clk::time_point g_in_t0 = clk::now();   // viewer clock carried in every move
static RECT g_dst = {0, 0, 1, 1};   // where the video is drawn inside the window
static double g_video_scale = 1.0;  // picture pixels -> window pixels, for the cursor sprite
static int g_zoom_pct = 100;          // viewer zoom: 100% fits the window, larger enlarges/crops
static long long g_in_events = 0;

// ---- game (relative) mouse mode -------------------------------------------------------
// Absolute input (p ...) lands the host cursor wherever we say: perfect for a desktop, useless
// for a game, because SetCursorPos produces no WM_INPUT. In relative mode the local cursor is
// hidden and clipped to the window; every move is turned into a delta around the window centre,
// the cursor is re-centred, and the delta is flushed once per frame as `r dx dy`, which the host
// injects with SendInput(MOUSEEVENTF_MOVE). With acceleration off (`g 1`) that is 1:1.
static bool g_mouse_rel = false;      // mode selected (F9 / --mouse-mode relative)
static bool g_rel_live = false;       // engaging right now (window focused: clipped + sending)
static int g_rel_ax = 0, g_rel_ay = 0; // client-pixel deltas accumulated since the last flush
static bool g_pos_pending = false;     // an absolute position is waiting for the next frame
static int g_pos_x = 0, g_pos_y = 0;
static long long g_rel_moves = 0, g_rel_events_sent = 0;
static int g_vid_w = 1920, g_vid_h = 1080;  // source dimensions for video and absolute coordinates
static HWND g_wnd = nullptr;
static bool g_frame_ready = false, g_wait_generation = false;
static bool g_drop_geometry_ready = false;
static ULONGLONG g_drop_frame_tick = 0;
static void mouse_mode_apply();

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
    {   // Expedited forwarding: pointer data must not queue behind video bursts on Wi-Fi.
        int tos = 0xB8;
        setsockopt(sk, IPPROTO_IP, IP_TOS, (const char*)&tos, sizeof(tos));
    }
    if (g_opt.output >= 0) {
        auto route = "o " + std::to_string(g_opt.output) + char(10);
        if (send(sk, route.data(), (int)route.size(), 0) != (int)route.size()) {
            closesocket(sk);
            return false;
        }
    }
    g_in = sk;
    ++g_input_epoch;
    g_input_addr = hostport;
    g_in_last_send = clk::now();
    printf("input sink connected: %s:%s\n", host.c_str(), port.c_str());
    return true;
}

// The host used to close the sink after 30 s of silence and this side never noticed: every
// later `p`/`b`/`k` went into a dead socket, the host pointer froze, and because the encoder is
// content-driven the picture stalled at ~1 fps while the local cursor still moved.  So the sink
// is now kept alive (heartbeat) and reopened on demand.
static bool input_send(const char* line) {
    if (reverse_owner == ReverseOwner::local || g_input_addr.empty()) return false;
    if (g_in == INVALID_SOCKET) {
        if (ms_between(g_in_retry_at, clk::now()) < 1000.0) return false;   // at most 1 try/s
        g_in_retry_at = clk::now();
        if (!input_open(g_input_addr.c_str())) return false;
        { char ts[32]; udp_stamp(ts, sizeof(ts));
          printf("[%s] input: reconnected to %s\n", ts, g_input_addr.c_str()); }
        fflush(stdout);
        if (g_rel_live) { const char g1[] = "g 1\n"; send(g_in, g1, 4, 0); }   // accel off again
    }
    g_in_events++;
    g_in_last_send = clk::now();
    const int length = (int)strlen(line);
    if (send(g_in, line, length, 0) != length) {
        int e = WSAGetLastError();
        closesocket(g_in);
        g_in = INVALID_SOCKET;
        if (e != WSAECONNRESET && e != WSAECONNABORTED && e != WSAENOTCONN) {
            char ts[32]; udp_stamp(ts, sizeof(ts));
            printf("[%s] input: send failed err=%d, reopening\n", ts, e);
            fflush(stdout);
        }
        return false;
    }
    return true;
}

// Round-trip probe for the stats panel: the input sink echoes the line verbatim, so the
// number measured is the same path the pointer takes, not a separate internet echo.
static long long g_ping_seq = 0;
static unsigned long long wall_us_now() {
    SYSTEMTIME st;
    GetSystemTime(&st);
    FILETIME ft;
    SystemTimeToFileTime(&st, &ft);
    return (((unsigned long long)ft.dwHighDateTime << 32) | ft.dwLowDateTime) / 10ULL -
           11644473600000000ULL;
}

// Epoch microseconds in, host reply out: the round trip also carries the clock offset
// between the two boxes, which the frame-latency figure needs (they were 3.4 s apart).
static void hud_ping() {
    if (g_in == INVALID_SOCKET) return;
    char line[64];
    snprintf(line, sizeof(line), "y %lld %llu\n", ++g_ping_seq, wall_us_now());
    input_send(line);
}

static void input_echo_reader() {
    char buf[512];
    while (!g_quit) {
        SOCKET sk = g_in;
        if (sk == INVALID_SOCKET) { Sleep(100); continue; }
        int n = recv(sk, buf, sizeof(buf) - 1, 0);
        if (n <= 0) {
            const int e = WSAGetLastError();
            if (e == WSAENOTSOCK || e == WSAECONNRESET || e == WSAENOTCONN) { Sleep(100); continue; }
            Sleep(20);
            continue;
        }
        buf[n] = 0;
        const unsigned long long t3 = wall_us_now();
        for (char* line = strtok(buf, "\r\n"); line; line = strtok(nullptr, "\r\n")) {
            if (line[0] != 'y') continue;
            int seq = 0;
            unsigned long long t0 = 0, t1 = 0, t2 = 0;
            if (sscanf(line, "y %d %llu %llu %llu", &seq, &t0, &t1, &t2) == 4) {
                const double rtt = ((double)(t3 - t0) - (double)(t2 - t1)) / 1000.0;
                if (rtt <= 0 || rtt >= 5000.0) continue;
                g_hud_rtt_ms = rtt;
                // Keep the offset from the fastest round trip: its path was least queued.
                if (rtt < g_hud_best_rtt) {
                    g_hud_best_rtt = rtt;
                    g_hud_skew_us = ((double)t1 - (double)t0 + (double)t2 - (double)t3) / 2.0;
                    g_hud_skew_known = true;
                }
            }
        }
    }
}

// Called from the main loop: 2 s of silence still proves the sink is alive.
static void input_keepalive() {
    if (g_input_addr.empty()) return;
    if (ms_between(g_in_last_send, clk::now()) < 2000.0) return;
    input_send("n\n");
}

static bool input_pos(int x, int y) {
    int w = g_dst.right - g_dst.left, h = g_dst.bottom - g_dst.top;
    if (w <= 8 || h <= 8) return false;   // not laid out yet: never send a garbage position
    int nx = (int)((long long)(x - g_dst.left) * 10000 / w);
    int ny = (int)((long long)(y - g_dst.top) * 10000 / h);
    if (nx < 0) nx = 0;
    if (nx > 10000) nx = 10000;
    if (ny < 0) ny = 0;
    if (ny > 10000) ny = 10000;
    char b[64];
    // The trailing millisecond stamp lets the host put a number on one-way input
    // delay instead of guessing from arrival gaps (which include the user's pauses).
    snprintf(b, sizeof(b), "p %d %d %d\n", nx, ny, int(ms_between(g_in_t0, clk::now())));
    return input_send(b);
}

// Called once per frame: send at most one absolute position, so a fast mouse can
// never build a backlog in front of the click that follows it.
static void pos_flush() {
    if (!g_pos_pending) return;
    g_pos_pending = false;
    input_pos(g_pos_x, g_pos_y);
}

// ------------------------------------------------------------------ game (relative) mode
static void cursor_shape() {
    SetCursor(g_cursor_remote ? NULL : LoadCursor(NULL, IDC_ARROW));
}

static void rel_clip(bool on) {
    if (!g_wnd) return;
    if (!on) { ClipCursor(nullptr); return; }
    RECT cr = {};
    if (!GetClientRect(g_wnd, &cr)) return;
    POINT tl = {cr.left, cr.top}, br = {cr.right, cr.bottom};
    ClientToScreen(g_wnd, &tl);
    ClientToScreen(g_wnd, &br);
    RECT r = {tl.x, tl.y, br.x, br.y};
    ClipCursor(&r);
}

static void rel_center() {
    if (!g_wnd) return;
    RECT cr = {};
    if (!GetClientRect(g_wnd, &cr)) return;
    POINT p = {(cr.right - cr.left) / 2, (cr.bottom - cr.top) / 2};
    ClientToScreen(g_wnd, &p);
    SetCursorPos(p.x, p.y);
}

static void mouse_mode_apply() {
    printf("鼠标: %s - 控制中心可切到%s\n",
           g_mouse_rel ? "游戏模式（相对移动，指针锁定）"
                       : "绝对模式（点击即用）",
           g_mouse_rel ? "绝对模式" : "游戏模式");
    fflush(stdout);
}

// Enter: clip to the window, park the cursor in the middle, tell the host acceleration is off.
// Nothing is clipped unless we are the foreground window, so a launch in the background can
// never trap the pointer on the desktop.
static void rel_enter() {
    if (!g_wnd || g_rel_live || !g_frame_ready) return;
    if (GetForegroundWindow() != g_wnd) {
        printf("鼠标: 游戏模式等待窗口获得焦点（点一下窗口）\n");
        fflush(stdout);
        return;
    }
    g_rel_live = true;
    g_rel_ax = g_rel_ay = 0;
    rel_clip(true);
    rel_center();
    SetCursor(NULL);
    input_send("g 1\n");   // host: pointer acceleration off, so injection is 1:1
    printf("鼠标: 游戏模式已激活 (指针锁定在窗口内)\n");
    fflush(stdout);
}

// Leave: unclip, give the pointer back, and always tell the host to restore acceleration --
// even if we were not live (e.g. focus was lost while the mode was still selected).
static void rel_leave() {
    bool was = g_rel_live;
    g_rel_live = false;
    g_rel_ax = g_rel_ay = 0;
    if (was) {
        rel_clip(false);
        cursor_shape();
    }
    if (g_in != INVALID_SOCKET) input_send("g 0\n");
}

static void mouse_mode_toggle() {
    g_mouse_rel = !g_mouse_rel;
    if (g_mouse_rel) rel_enter();
    else rel_leave();
    mouse_mode_apply();
}

// One flush per frame: a 1000 Hz mouse would otherwise mean 1000 tiny TCP lines per second,
// and the host would inject each one separately instead of one sum.
static void rel_flush() {
    if (!g_rel_live || (g_rel_ax == 0 && g_rel_ay == 0)) return;
    int dx = g_rel_ax, dy = g_rel_ay;
    g_rel_ax = g_rel_ay = 0;
    // Relative game input is 1:1 in desktop pixels, independent of viewer size.
    // Only absolute pointer positions use the video/letterbox transform.
    if (dx > 10000) dx = 10000; else if (dx < -10000) dx = -10000;
    if (dy > 10000) dy = 10000; else if (dy < -10000) dy = -10000;
    if (dx == 0 && dy == 0) return;
    char b[48];
    snprintf(b, sizeof(b), "r %d %d\n", dx, dy);
    input_send(b);
    g_rel_events_sent++;
}

// Every exit path: hand the pointer back and let the host restore acceleration. atexit covers
// the early returns (decoder init failures) that happen after the socket is up.
static void input_cleanup() {
    if (g_rel_live) { g_rel_live = false; ClipCursor(nullptr); }
    if (g_in != INVALID_SOCKET) {
        if (g_mouse_rel) { const char g0[] = "g 0\n"; send(g_in, g0, 4, 0); }
        closesocket(g_in);
        g_in = INVALID_SOCKET;
    }
    ClipCursor(nullptr);
}
static bool g_resize_req = false;
static int g_resize_tries = 0;   // DXGI can refuse a resize for a frame or two after a display switch
static std::chrono::steady_clock::time_point g_resize_next_try;
static bool g_in_size_move = false, g_minimized = false;
// Bound only while the renderer's resources are live; called on the same UI thread.
static std::function<void()> g_redraw_sizing;
static std::function<void(HDC)> g_cpu_paint;
static bool g_cpu_active=false;
static constexpr UINT wm_sizing_redraw = WM_APP + 72;
static int g_resize_w = 0, g_resize_h = 0;
static bool g_sprite_ok = false;
static long long g_sprite_draws = 0;   // sprite really reached the backbuffer
static int g_sprite_rect[4] = {-1, -1, 0, 0};   // last drawn sprite box, window pixels
static const char* g_decode_mode = "unknown";   // d3d11 | sysmem; set by the decoder path

// ---- host pointer control -------------------------------------------------------------
// The streamer exposes GET /pointer?on=1 (bake the host pointer into the video) and ?on=0.
// It writes the control file vplenc polls, so the switch costs the encoder nothing.
static bool http_get_status(const std::string& hostport, const std::string& path, DWORD* code_out, std::string* body = nullptr) {
    std::string host = hostport;
    int port = 80;
    auto c = hostport.rfind(':');
    if (c != std::string::npos) { port = atoi(hostport.c_str() + c + 1); host = hostport.substr(0, c); }
    std::wstring wh(host.begin(), host.end()), wp(path.begin(), path.end());
    HINTERNET hs = WinHttpOpen(L"s42-ctl/1.0", WINHTTP_ACCESS_TYPE_NO_PROXY, NULL, NULL, 0);
    if (!hs) return false;
    HINTERNET hc = WinHttpConnect(hs, wh.c_str(), (INTERNET_PORT)port, 0);
    if (!hc) { WinHttpCloseHandle(hs); return false; }
    HINTERNET hr = WinHttpOpenRequest(hc, L"GET", wp.c_str(), nullptr, WINHTTP_NO_REFERER,
                                      WINHTTP_DEFAULT_ACCEPT_TYPES, 0);
    if (!hr) { WinHttpCloseHandle(hc); WinHttpCloseHandle(hs); return false; }
    WinHttpSetTimeouts(hr, 1500, 1500, 1500, 1500);
    bool ok = WinHttpSendRequest(hr, WINHTTP_NO_ADDITIONAL_HEADERS, 0, WINHTTP_NO_REQUEST_DATA, 0, 0, 0) &&
              WinHttpReceiveResponse(hr, nullptr);
    if (ok && code_out) {
        DWORD code = 0, clen = sizeof(code);
        if (WinHttpQueryHeaders(hr, WINHTTP_QUERY_STATUS_CODE | WINHTTP_QUERY_FLAG_NUMBER,
                                WINHTTP_HEADER_NAME_BY_INDEX, &code, &clen, WINHTTP_NO_HEADER_INDEX))
            *code_out = code;
    }
    if (ok && body) {
        char block[1024]; DWORD n = 0;
        while (WinHttpReadData(hr, block, sizeof(block), &n) && n) {
            body->append(block, n);
            if (body->size() >= 16384) break;   // /display-modes can list a lot of modes
        }
        ok = true;
    }
    WinHttpCloseHandle(hr);
    WinHttpCloseHandle(hc);
    WinHttpCloseHandle(hs);
    return ok;
}

static bool host_set_pointer(bool on) {
    if (g_control_addr.empty()) return false;
    DWORD code = 0;
    auto path = std::string("/pointer?on=") + (on ? "1" : "0");
    if (g_opt.output >= 0) path += "&n=" + std::to_string(g_opt.output);
    bool ok = http_get_status(g_control_addr, path, &code);
    printf("host pointer composite -> %s (http %lu)%s\n", on ? "on" : "off", (unsigned long)code,
           ok ? "" : " [control request failed]");
    fflush(stdout);
    return ok && code == 200;
}

static bool separate_cursor() { return g_hc_host_shape && !g_hc_addr.empty(); }
static bool g_cursor_overlay_live = false;
static bool cursor_over_video() {
    POINT p{};
    return g_wnd && GetCursorPos(&p) && WindowFromPoint(p) == g_wnd &&
           ScreenToClient(g_wnd, &p) && PtInRect(&g_dst, p);
}
static bool want_baked_cursor() { return g_cursor_remote && !separate_cursor(); }

static void cursor_apply() {
    if (g_rel_live || (cursor_over_video() &&
                        (g_cursor_remote || g_cursor_overlay_live ||
                         (g_opt.sprite_cursor && g_sprite_ok))))
        SetCursor(NULL);
    else if (hs_want_suppress()) SetCursor(hs_current_cursor());  // OS draws the host's cursor
    else SetCursor(LoadCursor(NULL, IDC_ARROW));
    const char* src = g_cursor_remote ? (separate_cursor() ? "被控端光标 - 使用被控端位置和原始尺寸" : "被控端光标 - 指针画在视频里")
                      : (!g_hc_host_shape || g_hc_addr.empty())
                            ? "主控端光标 - 本机箭头（形状通道关闭）"
                            : "主控端光标 - 位置本地、形状取主机（形状通道 host:port 已接）";
    printf("鼠标模式: %s%s\n", src,
           g_control_addr.empty() ? " [未连接主机控制端口，仅切换本机]" : "");
    fflush(stdout);
}

// The IME context we detached (see ImmAssociateContext above), restored when the window dies.
static HIMC g_himc_prev = nullptr;

// F11: cover the current monitor without replacing the HWND or its swapchain.
// WM_SIZE redraws the cached picture at the new size even if the stream is idle.
static bool g_fullscreen = false;
static RECT g_fs_rect = {};
static LONG_PTR g_fs_style = 0;
static void toggle_fullscreen() {
    if (!g_wnd) return;
    if (!g_fullscreen) {
        GetWindowRect(g_wnd, &g_fs_rect);
        g_fs_style = GetWindowLongPtrW(g_wnd, GWL_STYLE);
        MONITORINFO mi = {sizeof(MONITORINFO)};
        if (!GetMonitorInfoW(MonitorFromWindow(g_wnd, MONITOR_DEFAULTTONEAREST), &mi)) return;
        g_fullscreen = true; // WM_SIZE is synchronous with SetWindowPos
        SetWindowLongPtrW(g_wnd, GWL_STYLE, WS_POPUP | WS_VISIBLE | WS_CLIPCHILDREN);
        SetWindowPos(g_wnd, HWND_TOP, mi.rcMonitor.left, mi.rcMonitor.top,
                     mi.rcMonitor.right - mi.rcMonitor.left,
                     mi.rcMonitor.bottom - mi.rcMonitor.top,
                     SWP_FRAMECHANGED | SWP_SHOWWINDOW);
        printf("窗口: 全屏 %ldx%ld（F11 退回窗口）\n",
               mi.rcMonitor.right - mi.rcMonitor.left, mi.rcMonitor.bottom - mi.rcMonitor.top);
    } else {
        g_fullscreen = false;
        SetWindowLongPtrW(g_wnd, GWL_STYLE, g_fs_style);
        SetWindowPos(g_wnd, HWND_TOP, g_fs_rect.left, g_fs_rect.top,
                     g_fs_rect.right - g_fs_rect.left, g_fs_rect.bottom - g_fs_rect.top,
                     SWP_FRAMECHANGED | SWP_SHOWWINDOW);
        printf("窗口: 恢复 %ldx%ld\n", g_fs_rect.right - g_fs_rect.left,
               g_fs_rect.bottom - g_fs_rect.top);
    }
    fflush(stdout);
}
static void cursor_toggle() {
    g_cursor_remote = !g_cursor_remote;
    cursor_apply();
    g_mouse_dirty = true;
    // A configured independent channel keeps the host compositor off in both modes.
    if (!g_control_addr.empty() && !separate_cursor()) {
        bool want = want_baked_cursor();
        std::thread([want] { host_set_pointer(want); }).detach();
    }
}

// ---- host-shape cursor: one HCURSOR per shape_id, drawn at OUR pointer position ----------
// 位置取主控端（零延迟），形状取被控端（可以慢）：the pixels come from the host's real
// cursor, the position comes from the local mouse, so movement never waits for the network.
static std::unordered_map<uint64_t, HCURSOR> g_cur_map;   // key = shape id | scale
static std::deque<uint64_t> g_cur_order;
static float g_corr_x = 0, g_corr_y = 0;     // px currently added to the drawn position
static float g_corr_fx = 0, g_corr_fy = 0;   // ease start
static float g_corr_tx = 0, g_corr_ty = 0;   // ease target
static int g_corr_lhx = -1, g_corr_lhy = -1; // last corrected host position
static int g_corr_lcx = -1, g_corr_lcy = -1; // ... and the local position it was measured at
static clk::time_point g_corr_t0;
static bool g_corr_active = false;
static clk::time_point g_last_move_at;
static long long g_drift_checks = 0, g_drift_corrections = 0;
static bool g_small_window_noted = false;
static bool g_hs_drawn_once = false;
static clk::time_point g_hs_draw_first;
static std::vector<double> g_drawn_diff, g_pos_age, g_shape_lat, g_corr_mag;

static HCURSOR curs_cache_put(uint64_t id, HCURSOR c) {
    g_cur_map[id] = c;
    g_cur_order.push_back(id);
    while (g_cur_order.size() > 32) {
        uint64_t old = g_cur_order.front();
        g_cur_order.pop_front();
        auto it = g_cur_map.find(old);
        if (it != g_cur_map.end()) {
            if (it->second) DestroyIcon((HICON)it->second);
            g_cur_map.erase(it);
        }
    }
    return c;
}

static uint64_t cursor_cache_key(uint32_t id, double scale) {
    const uint64_t q = (uint64_t)(scale * 1000.0 + 0.5);
    return (q << 32) | id;
}
// Where the local pointer is, in client pixels. False when it is outside the client area:
// outside we draw nothing, so the real Windows cursor (which we only suppress inside) shows.
static int tab_height();   // defined with the title strip
static bool local_cursor_pt(int& x, int& y) {
    if (!g_wnd) return false;
    POINT p;
    if (!GetCursorPos(&p)) return false;
    if (!ScreenToClient(g_wnd, &p)) return false;
    RECT cr = {};
    if (!GetClientRect(g_wnd, &cr)) return false;
    if (p.x < 0 || p.y < 0 || p.x >= cr.right || p.y >= cr.bottom) return false;
    // The title strip and the letterbox bars keep the local Windows cursor: the host-shaped
    // cursor belongs to the remote picture only.
    if (p.y < tab_height()) return false;
    if (!PtInRect(&g_dst, p)) return false;
    // Only when the pointer really hits the picture window: the control centre popup (or any
    // other window lying over the video) is a local surface and keeps the local cursor.
    POINT screen = p;
    ClientToScreen(g_wnd, &screen);
    if (WindowFromPoint(screen) != g_wnd) return false;
    x = p.x;
    y = p.y;
    return true;
}

// Local-position mode needs a shape, not a visible remote position. During a switch the
// POS channel can disappear or report the other output; retain the last valid host shape.
static bool hs_want_suppress() {
    if (!g_hc_host_shape || g_hc_addr.empty() || g_cursor_remote || g_rel_live) return false;
    std::lock_guard<std::mutex> lk(g_hs_m);
    return g_hs_have && !g_hs_default;
}
// The HCURSOR for the newest host shape, or the default arrow. Building it is cheap and
// cached by shape id; the OS does the actual drawing.
static HCURSOR hs_current_cursor() {
    std::lock_guard<std::mutex> lk(g_hs_m);
    if (!g_hs_have || g_hs_default) return LoadCursor(NULL, IDC_ARROW);
    const double k = g_video_scale;
    const uint64_t key = cursor_cache_key(g_hs.id, k);
    auto it = g_cur_map.find(key);
    if (it != g_cur_map.end() && it->second) return it->second;
    HCURSOR c = build_hcursor(g_hs, k);
    if (!c) return LoadCursor(NULL, IDC_ARROW);
    curs_cache_put(key, c);
    printf("cursor: built HCURSOR id=%08X type=%u %dx%d hotspot=%d,%d scale=%.3f (cache %zu)\n",
           g_hs.id, g_hs.type, (int)(g_hs.w * k + 0.5), (int)(g_hs.h * k + 0.5),
           (int)(g_hs.hx * k + 0.5), (int)(g_hs.hy * k + 0.5), k, g_cur_map.size());
    fflush(stdout);
    return c;
}

static void host_cursor_apply_suppress() {
    if (!g_wnd) return;
    if (separate_cursor() && !g_rel_live) {
        // Local mode: the shape channel only replaces the WINDOW's arrow with the host's own
        // bitmap and Windows draws it. One pointer source only -- compositing the same shape
        // into the picture as well put a second, differently scaled arrow on screen whenever
        // the picture is shrunk to fit the window (a 4K screen shown 1294 px wide).
        if (g_cursor_remote) {
            if (cursor_over_video()) SetCursor(nullptr);
            return;
        }
        g_cursor_overlay_live = false;
        int sx = 0, sy = 0;
        if (!local_cursor_pt(sx, sy)) return;   // outside: the OS handles its own cursor
        // Re-assert on every present: the fit factor and the host shape can both change while
        // the pointer stands still, and WM_SETCURSOR alone would keep the old bitmap.
        SetCursor(hs_current_cursor());
        return;
    }
    if (g_rel_live || g_cursor_remote) {
        // game mode / 被控端光标: the visible pointer is the one inside the video. This runs on
        // every present, and without it the LOCAL arrow came back a frame after WM_SETCURSOR
        // hid it (hs_want_suppress() is false in these modes, so the old else-branch restored it).
        // Only inside the client area: over the frame the OS must keep the resize arrows.
        int gx = 0, gy = 0;
        if (local_cursor_pt(gx, gy)) SetCursor(NULL);
        return;
    }
    bool want = hs_want_suppress();
    int x, y;
    bool inside = local_cursor_pt(x, y);
    if (getenv("S32_CURSOR_SPRITE")) {
        // The sprite path paints the host shape into the backbuffer itself, so the OS cursor must
        // stay hidden or it would show up twice (and with whatever channel order the GPU cursor
        // plane uses, which is exactly the bug this path exists to avoid). Until the sprite has
        // actually drawn once the OS cursor stays visible, so a broken sprite never leaves the
        // window without a pointer.
        if (inside && g_sprite_ok) SetCursor(NULL);
        return;
    }
    if (want == g_hs_suppress && !inside) return;
    g_hs_suppress = want;
    if (!inside) return;                  // outside the client area: the OS handles the cursor
    SetCursor(want ? hs_current_cursor() : LoadCursor(NULL, IDC_ARROW));
}

static constexpr UINT wm_ctrl_toggle = WM_APP + 73;
static HWND ctrl_panel = nullptr;
#include "display_tabs.hpp"
#include "control_center.hpp"

static bool surface_active(HWND h) {
    return g_frame_ready && GetForegroundWindow() == h;
}

// Remember where the viewer was last closed and put it back there; on a first run (or when the
// saved spot is no longer on any monitor) open it in the middle of the screen under the pointer.
static std::wstring viewer_layout_path() {
    wchar_t base[MAX_PATH]{};
    if (!GetEnvironmentVariableW(L"LOCALAPPDATA", base, MAX_PATH)) return {};
    std::wstring dir = std::wstring(base) + L"\\HermesRtcViewer";
    CreateDirectoryW(dir.c_str(), nullptr);
    return dir + L"\\window.layout";
}

static bool viewer_rect_on_screen(const RECT& r) {
    if (r.right - r.left < 320 || r.bottom - r.top < 200) return false;
    MONITORINFO mi{sizeof(mi)};
    return GetMonitorInfoW(MonitorFromRect(&r, MONITOR_DEFAULTTONULL), &mi) != FALSE;
}

static bool load_viewer_rect(RECT& out) {
    const std::wstring path = viewer_layout_path();
    if (path.empty()) return false;
    FILE* f = _wfopen(path.c_str(), L"rb");
    if (!f) return false;
    int x = 0, y = 0, w = 0, h = 0;
    const int n = fscanf(f, "%d %d %d %d", &x, &y, &w, &h);
    fclose(f);
    if (n != 4) return false;
    out = {x, y, x + w, y + h};
    return viewer_rect_on_screen(out);
}

static void save_viewer_rect(HWND h) {
    if (!h || !IsWindow(h) || IsIconic(h) || IsZoomed(h)) return;
    RECT r{};
    if (!GetWindowRect(h, &r)) return;
    const std::wstring path = viewer_layout_path();
    if (path.empty()) return;
    FILE* f = _wfopen(path.c_str(), L"wb");
    if (!f) return;
    fprintf(f, "%ld %ld %ld %ld", (long)r.left, (long)r.top, (long)(r.right - r.left), (long)(r.bottom - r.top));
    fclose(f);
}

static RECT centered_window_rect(int w, int h) {
    POINT p{};
    GetCursorPos(&p);
    MONITORINFO mi{sizeof(mi)};
    if (!GetMonitorInfoW(MonitorFromPoint(p, MONITOR_DEFAULTTOPRIMARY), &mi)) {
        mi.rcWork = {0, 0, GetSystemMetrics(SM_CXSCREEN), GetSystemMetrics(SM_CYSCREEN)};
    }
    const RECT& wa = mi.rcWork;
    const int ww = w > wa.right - wa.left ? wa.right - wa.left : w;
    const int wh = h > wa.bottom - wa.top ? wa.bottom - wa.top : h;
    RECT out{wa.left + (wa.right - wa.left - ww) / 2, wa.top + (wa.bottom - wa.top - wh) / 2, 0, 0};
    out.right = out.left + ww;
    out.bottom = out.top + wh;
    return out;
}

static void request_viewer_resize(int width, int height) {
    g_drop_geometry_ready = false;
    g_dst = {};
    g_resize_req = !g_minimized && width > 0 && height > 0;
    if (!g_resize_req) return;
    g_resize_w = width;
    g_resize_h = height;
    layout_tabs();
    // The system pumps this WndProc, not the decode/render loop, while the border is held.
    if (g_in_size_move && g_redraw_sizing) g_redraw_sizing();
}

#include "win_shortcuts.hpp"
static WinShortcuts win_shortcuts;
static HHOOK win_key_hook = nullptr;          // owned by the hook thread (kept for compatibility)
static DWORD win_key_hook_tid = 0;
static HANDLE win_key_hook_ready = nullptr;
static std::atomic<bool> win_key_hook_want{false};
static constexpr UINT wm_win_key_edge = WM_APP + 71;
static constexpr UINT wm_hook_sync = WM_APP + 90;
#include "reverse_drag_handoff.hpp"

// Keep the OS callback bounded: no network I/O, logging, or input injection here.
static LRESULT CALLBACK WinKeyHook(int code, WPARAM msg, LPARAM data) {
    if (code == HC_ACTION && (msg == WM_KEYDOWN || msg == WM_KEYUP ||
                               msg == WM_SYSKEYDOWN || msg == WM_SYSKEYUP)) {
        const auto& key = *reinterpret_cast<const KBDLLHOOKSTRUCT*>(data);
        const bool up = (key.flags & LLKHF_UP) != 0;
        const bool focused = reverse_owner != ReverseOwner::local && g_wnd && surface_active(g_wnd) && g_in != INVALID_SOCKET;
        if (win_shortcuts.route(key.vkCode, up, focused, [](unsigned vk, bool release, bool repeat) {
            const WPARAM edge = vk | (release ? 0x100u : 0u) | (repeat ? 0x200u : 0u);
            return PostMessageW(g_wnd, wm_win_key_edge, edge, win_shortcuts.generation) != 0;
        })) return 1;
    }
    return CallNextHookEx(nullptr, code, msg, data);
}

// WH_KEYBOARD_LL is global: Windows sends every desktop keystroke through the hook callback
// on the installing thread. That thread must never be blocked by video presentation or UI
// work, so the hook lives on its own message-loop thread and is armed only while our window
// is the foreground one (the only time Win-key shortcuts are routed to the host). UU does the
// same: its viewer calls SetWindowsHookExW(WH_KEYBOARD_LL=13) and WH_MOUSE_LL=14 next to Raw
// Input, instead of running a hook on its render thread.
static DWORD WINAPI WinKeyHookThread(LPVOID) {
    win_key_hook_tid = GetCurrentThreadId();
    MSG msg;
    PeekMessageW(&msg, nullptr, 0, 0, PM_NOREMOVE);
    if (win_key_hook_ready) SetEvent(win_key_hook_ready);
    while (GetMessageW(&msg, nullptr, 0, 0) > 0) {
        if (msg.message == wm_hook_sync) {
            const bool want = msg.wParam != 0;
            if (want && !win_key_hook)
                win_key_hook = SetWindowsHookExW(WH_KEYBOARD_LL, WinKeyHook, GetModuleHandleW(nullptr), 0);
            else if (!want && win_key_hook) {
                UnhookWindowsHookEx(win_key_hook);
                win_key_hook = nullptr;
            }
        }
    }
    if (win_key_hook) { UnhookWindowsHookEx(win_key_hook); win_key_hook = nullptr; }
    return 0;
}
static void win_key_hook_update() {
    if (!win_key_hook_tid) {
        if (!win_key_hook_ready) win_key_hook_ready = CreateEventW(nullptr, TRUE, FALSE, nullptr);
        HANDLE th = CreateThread(nullptr, 0, WinKeyHookThread, nullptr, 0, nullptr);
        if (th) CloseHandle(th);
        if (win_key_hook_ready) WaitForSingleObject(win_key_hook_ready, 1000);
    }
    const bool want = !g_input_addr.empty() && g_wnd && GetForegroundWindow() == g_wnd;
    if (want != win_key_hook_want.exchange(want) && win_key_hook_tid)
        PostThreadMessageW(win_key_hook_tid, wm_hook_sync, want ? 1 : 0, 0);
}

// The display strip doubles as the title bar: the native caption is removed and the
// strip draws the window title, the tabs and the window buttons on one row.
static bool g_custom_chrome = true;

static LRESULT CALLBACK WndProc(HWND h, UINT m, WPARAM wp, LPARAM lp) {
    if(g_cpu_active && g_cpu_paint && (m==WM_PRINTCLIENT || m==WM_PRINT)){g_cpu_paint((HDC)wp);return 0;}
    if(g_cpu_active && g_cpu_paint && m==WM_PAINT){PAINTSTRUCT paint{};HDC dc=BeginPaint(h,&paint);g_cpu_paint(dc);EndPaint(h,&paint);return 0;}
    const bool key_down = m == WM_KEYDOWN || m == WM_SYSKEYDOWN;
    const bool key_up = m == WM_KEYUP || m == WM_SYSKEYUP;
    if (reverse_eat_enter_up && wp == VK_RETURN && (key_down || key_up)) {
        if (key_up) { reverse_eat_enter_up = false; return 0; }
        if (lp & (1L << 30)) return 0;
        reverse_eat_enter_up = false;
    }
    if (reverse_eat_escape_up && wp == VK_ESCAPE && (key_down || key_up)) {
        if (key_up) { reverse_eat_escape_up = false; return 0; }
        if (lp & (1L << 30)) return 0;
        reverse_eat_escape_up = false;  // a fresh press, after the old up went elsewhere
    }
    // Keep pumping/presenting; only the captured local gesture owns input.
    if (reverse_owner == ReverseOwner::local) {
        if (reverse_pinned && key_down && wp == VK_RETURN) {
            if (!(lp & (1L << 30))) {
                reverse_eat_enter_up = true;
                if (m == WM_KEYDOWN && GetKeyState(VK_SHIFT) >= 0 && GetKeyState(VK_CONTROL) >= 0 &&
                    GetKeyState(VK_MENU) >= 0 && GetKeyState(VK_LWIN) >= 0 && GetKeyState(VK_RWIN) >= 0)
                    reverse_confirm(h);
            }
            return 0;
        }
        if (m == WM_LBUTTONUP) {
            reverse_release(h, {short(LOWORD(lp)), short(HIWORD(lp))});
            return 0;
        }
        if (key_down && wp == VK_ESCAPE) {
            reverse_eat_escape_up = !(lp & (1L << 30));
            reverse_clear();
            return 0;
        }
        if (m == WM_SETCURSOR) return DefWindowProcW(h, m, wp, lp);
        if (m == WM_DROPFILES) { DragFinish(reinterpret_cast<HDROP>(wp)); return 0; }
        if ((m >= WM_MOUSEFIRST && m <= WM_MOUSELAST) ||
            (m >= WM_KEYFIRST && m <= WM_KEYLAST) || m == wm_win_key_edge || m == WM_SETFOCUS) return 0;
    }
    if (reverse_owner == ReverseOwner::pending) {
        if (m == WM_MOUSEMOVE) return 0;
        if (m == WM_LBUTTONUP) {
            const POINT point{short(LOWORD(lp)), short(HIWORD(lp))};
            reverse_replay(h, &point, true);
            return 0;
        }
        if ((key_down || key_up) && (wp == VK_F9 || wp == VK_F11 || wp == VK_F12)) reverse_clear();
        else if (key_down || key_up || m == WM_MOUSEWHEEL || m == WM_MOUSEHWHEEL ||
                 m == WM_RBUTTONDOWN || m == WM_MBUTTONDOWN || m == WM_XBUTTONDOWN)
            reverse_replay_at_cursor(h);
    }
    switch (m) {
        case WM_COMMAND:
            if (!lp && !HIWORD(wp) && audio_command(LOWORD(wp))) return 0;
            if (!lp && !HIWORD(wp) && ctrl_command(LOWORD(wp))) return 0;
            break;
        case wm_ctrl_toggle:
            ctrl_toggle_panel();
            return 0;
        case WM_NCRBUTTONUP:
            if (wp == HTCAPTION && audio_menu(h, lp)) return 0;
            break;
        case WM_NCCALCSIZE:
            if (g_custom_chrome && !g_fullscreen && wp == FALSE) {
                // Creation-time pass: let the client area take the whole window.
                auto* rect = reinterpret_cast<RECT*>(lp);
                RECT wr{};
                if (rect && GetWindowRect(h, &wr)) {
                    POINT origin{wr.left, wr.top};
                    ScreenToClient(h, &origin);
                    rect->left = origin.x; rect->top = origin.y;
                    rect->right = origin.x + (wr.right - wr.left);
                    rect->bottom = origin.y + (wr.bottom - wr.top);
                }
                return 0;
            }
            if (g_custom_chrome && wp == TRUE && !g_fullscreen) {
                auto* params = reinterpret_cast<NCCALCSIZE_PARAMS*>(lp);
                if (IsZoomed(h)) {
                    // Maximised client area == the monitor work area, exactly. The old version
                    // shrank it by SM_CXPADDEDBORDER+SM_CYSIZEFRAME on every side, which left a
                    // visible gap between the picture and the screen edges once maximised.
                    MONITORINFO mi{sizeof(mi)};
                    if (GetMonitorInfoW(MonitorFromWindow(h, MONITOR_DEFAULTTONEAREST), &mi))
                        params->rgrc[0] = mi.rcWork;
                }
                return 0;
            }
            break;
        case WM_NCHITTEST: {
            LRESULT hit = DefWindowProcW(h, m, wp, lp);
            if (!g_custom_chrome || g_fullscreen) return hit;
            const int px = (short)LOWORD(lp), py = (short)HIWORD(lp);
            RECT wr{};
            GetWindowRect(h, &wr);
            const int border = GetSystemMetrics(SM_CXSIZEFRAME) + GetSystemMetrics(SM_CXPADDEDBORDER);
            if (!IsZoomed(h)) {
                const bool left = px < wr.left + border, right = px >= wr.right - border;
                const bool top = py < wr.top + border, bottom = py >= wr.bottom - border;
                if (top && left) return HTTOPLEFT;
                if (top && right) return HTTOPRIGHT;
                if (bottom && left) return HTBOTTOMLEFT;
                if (bottom && right) return HTBOTTOMRIGHT;
                if (left) return HTLEFT;
                if (right) return HTRIGHT;
                if (top) return HTTOP;
                if (bottom) return HTBOTTOM;
            }
            // The strip is a child window: it owns the tabs, the window buttons and the drag.
            // Returning HTCAPTION here stole every click from it, so the title bar could not be
            // dragged (DefWindowProc's caption move loop is a no-op on a caption-less popup) and
            // the tabs only reacted when the click happened to fall outside this rectangle.
            // Only the strip's own body: the band above it belongs to the resize border.
            if (py >= wr.top + border && py < wr.top + border + tab_height()) return HTCLIENT;
            return hit;
        }
        case WM_SYSCOMMAND:
            if (display_system_command(h, wp)) return 0;
            break;
        case WM_ENTERMENULOOP:
            reverse_clear();
            win_shortcuts.blur();
            if (g_rel_live) rel_leave();
            if (g_in != INVALID_SOCKET) input_send("z\n");
            break;
        case WM_ENTERSIZEMOVE:
            g_in_size_move = true;
            return 0;
        case WM_EXITSIZEMOVE:
            g_in_size_move = false;
            save_viewer_rect(h);
            {
                RECT rc{};
                if (GetClientRect(h, &rc)) request_viewer_resize(rc.right, rc.bottom);
            }
            return 0;
        case WM_GETMINMAXINFO: {
            // Borderless + WM_NCCALCSIZE makes the default maximised rect hang 7 px off every
            // edge; pin it to the monitor work area instead.
            auto* mmi = reinterpret_cast<MINMAXINFO*>(lp);
            MONITORINFO mi{sizeof(mi)};
            if (mmi && GetMonitorInfoW(MonitorFromWindow(h, MONITOR_DEFAULTTONEAREST), &mi)) {
                const RECT& wa = mi.rcWork;
                const RECT& mon = mi.rcMonitor;
                mmi->ptMaxPosition.x = wa.left - mon.left;
                mmi->ptMaxPosition.y = wa.top - mon.top;
                mmi->ptMaxSize.x = wa.right - wa.left;
                mmi->ptMaxSize.y = wa.bottom - wa.top;
            }
            return 0;
        }
        case WM_MOUSEACTIVATE:
            // Clicking the picture must raise the window even when another app owns the
            // foreground; the default already activates, but capture must not eat it.
            return MA_ACTIVATE;
        case wm_sizing_redraw:
            if (g_in_size_move && g_resize_req && g_redraw_sizing) g_redraw_sizing();
            return 0;
        case wm_win_key_edge:
            if (static_cast<std::uint32_t>(lp) != win_shortcuts.generation || !surface_active(h)) return 0;
            return WndProc(h, (wp & 0x100u) ? WM_KEYUP : WM_KEYDOWN,
                           wp & 0xffu, (wp & 0x200u) ? (1L << 30) : 0);
        case WM_TIMER:
            if (wp == tab_timer) { tabs_ensure(h); tab_prune(); return 0; }
            break;
        case WM_LBUTTONDBLCLK:
            if (!g_rel_live && (short)HIWORD(lp) < tab_height()) {
                RECT cr{};
                GetClientRect(h, &cr);
                const int x = (short)LOWORD(lp);
                bool on_button = false;
                for (int i = 0; i < bar_button_count; i++) {
                    RECT b = bar_button_rect(h, cr.right, i);
                    if (x >= b.left && x < b.right) { on_button = true; break; }
                }
                if (!on_button) {
                    if (!IsZoomed(h)) ShowWindow(h, SW_MAXIMIZE);
                    else ShowWindow(h, SW_RESTORE);
                }
                return 0;
            }
            // The window class has CS_DBLCLKS, so the second press of a fast double click in the
            // picture arrives as this message instead of WM_LBUTTONDOWN. Falling through to the
            // default lost it and the host only ever saw one click.
            if (!g_rel_live && surface_active(h)) input_send("b 0 d\n");
            return 0;
        case WM_MOUSEMOVE: {
            if (bar_mouse(h, m, lp)) return 0;
            if (!surface_active(h)) return 0;
            if (reverse_owner == ReverseOwner::discard && (wp & MK_LBUTTON)) return 0;
            if (g_rel_live) {
                // game mode: the absolute position is meaningless, only the travel since the
                // last re-centre is. Re-centre immediately so the pointer never reaches an edge.
                RECT cr = {};
                GetClientRect(h, &cr);
                int cx = (cr.right - cr.left) / 2, cy = (cr.bottom - cr.top) / 2;
                int dx = (short)LOWORD(lp) - cx, dy = (short)HIWORD(lp) - cy;
                if (dx || dy) {
                    g_rel_ax += dx;
                    g_rel_ay += dy;
                    g_rel_moves++;
                    rel_center();   // its own WM_MOUSEMOVE lands on dx=dy=0 and stops here
                }
                return 0;
            }
            int x = (short)LOWORD(lp), y = (short)HIWORD(lp);
            // One move per frame is all the host can inject at screen rate.  Forwarding
            // every WM_MOUSEMOVE produced ~240 lines/s, more than the relay and sink
            // drain, so the queue behind the pointer grew to hundreds of milliseconds.
            g_pos_pending = true;
            g_pos_x = x;
            g_pos_y = y;
            g_last_move_at = clk::now();
            {   // a fresh local move takes over again: bleed any drift correction away
                g_corr_active = false;
                g_corr_fx = g_corr_x; g_corr_fy = g_corr_y;
                g_corr_tx = 0; g_corr_ty = 0;
                g_corr_t0 = clk::now();
            }
            if (x != g_mouse_x || y != g_mouse_y) {
                g_mouse_x = x;
                g_mouse_y = y;
                // In separate-cursor local mode the OS cursor moves by itself; no backbuffer
                // redraw is needed, so do not schedule a present per mouse move.
                if (!separate_cursor()) g_mouse_dirty = true;
                g_mouse_at = clk::now();
                g_cursor_moves++;
            }
            return 0;
        }
        case WM_DPICHANGED: {
            reverse_clear();
            const RECT& r = *reinterpret_cast<const RECT*>(lp);
            if (!g_fullscreen && !IsZoomed(h)) {
                SetWindowPos(h,nullptr,r.left,r.top,r.right-r.left,r.bottom-r.top,SWP_NOZORDER|SWP_NOACTIVATE);
            }
            // The height of the display strip can change even if the client size does not.
            RECT client{};
            if (GetClientRect(h, &client)) request_viewer_resize(client.right, client.bottom);
            return 0;
        }
        case WM_SIZE:
            reverse_clear();
            printf("resize client=%dx%d tab=%d scale=%.3f\n", (int)LOWORD(lp), (int)HIWORD(lp), tab_height(), g_video_scale);
            fflush(stdout);
            g_minimized = wp == SIZE_MINIMIZED;
            // The strip is the title bar: it must always match the client width, or the
            // right-hand window buttons end up outside the window after a resize.
            if (tab_bar) layout_tabs();
            // Not while the user is dragging the window: a synchronous round trip to the host on
            // every intermediate size kept the window behind the mouse. Sent once on release.
            if (!g_in_size_move) request_viewer_resize(LOWORD(lp), HIWORD(lp));
            // Present the frame we already have at the new size instead of waiting for the
            // next one: on a static desktop the picture otherwise kept its old scale.
            g_mouse_dirty = true;
            g_resize_repaint = true;
            if (wp == SIZE_MAXIMIZED) {
                // Borderless windows maximise a few pixels inside the work area; snap to it.
                RECT cur{}, wa{};
                MONITORINFO mi{sizeof(mi)};
                if (GetWindowRect(h, &cur) && GetMonitorInfoW(MonitorFromWindow(h, MONITOR_DEFAULTTONEAREST), &mi))
                    wa = mi.rcWork;
                else
                    wa = {0, 0, GetSystemMetrics(SM_CXSCREEN), GetSystemMetrics(SM_CYSCREEN)};
                if (!EqualRect(&cur, &wa))
                    SetWindowPos(h, nullptr, wa.left, wa.top, wa.right - wa.left, wa.bottom - wa.top,
                                 SWP_NOZORDER | SWP_NOACTIVATE);
            }
            if (!g_minimized && g_rel_live) { rel_clip(true); rel_center(); }
            return 0;
        case WM_LBUTTONDOWN: case WM_LBUTTONUP:
        case WM_RBUTTONDOWN: case WM_RBUTTONUP:
        case WM_MBUTTONDOWN: case WM_MBUTTONUP: {
            int btn = (m == WM_LBUTTONDOWN || m == WM_LBUTTONUP) ? 0
                    : (m == WM_RBUTTONDOWN || m == WM_RBUTTONUP) ? 1 : 2;
            bool down = (m == WM_LBUTTONDOWN || m == WM_RBUTTONDOWN || m == WM_MBUTTONDOWN);
            if ((btn == 0 || btn == 1) && !g_rel_live &&
                bar_mouse(h, m, lp)) return 0;
            if (m == WM_LBUTTONDOWN && GetForegroundWindow() != h) SetForegroundWindow(h);
            if (btn == 0 && m == WM_LBUTTONUP) {
                if (reverse_owner == ReverseOwner::discard) {
                    reverse_owner = ReverseOwner::remote;
                    return 0;
                }
                reverse_clear();
            }
            if (!surface_active(h)) return 0;
            if (m == WM_LBUTTONDOWN) {
                reverse_clear();
                reverse_owner = ReverseOwner::remote;
            }
            SetCapture(h);
            if (!down) ReleaseCapture();
            if (down) {
                int mx = (short)LOWORD(lp), my = (short)HIWORD(lp);
                if (m == WM_LBUTTONDOWN && reverse_arm(h, {mx, my}, wp)) return 0;
                if (!g_rel_live) { g_pos_pending = false; input_pos(mx, my); }
                int dw = g_dst.right - g_dst.left, dh = g_dst.bottom - g_dst.top;
                int nx = dw > 0 ? (int)((long long)(mx - g_dst.left) * 10000 / dw) : 0;
                int ny = dh > 0 ? (int)((long long)(my - g_dst.top) * 10000 / dh) : 0;
                // the click itself carries no position (moves do), so this is only the diagnostic
                // line; clamp it so a click on the letterbox cannot look like a mapping bug
                nx = nx < 0 ? 0 : (nx > 10000 ? 10000 : nx);
                ny = ny < 0 ? 0 : (ny > 10000 ? 10000 : ny);
                RECT cr = {}; GetClientRect(h, &cr);
                POINT sp = {mx, my}; ClientToScreen(h, &sp);
                printf("btn %d client=(%d,%d) screen=(%ld,%ld) clientarea=(%ldx%ld) dst=(%ld,%ld,%ld,%ld) norm=(%d,%d)\n",
                       btn, mx, my, sp.x, sp.y, cr.right, cr.bottom,
                       g_dst.left, g_dst.top, g_dst.right, g_dst.bottom, nx, ny);
            }
            char b[32];
            snprintf(b, sizeof(b), "b %d %c\n", btn, down ? 'd' : 'u');
            const bool click_sent = input_send(b);
            printf("btn wire=%d sent=%d events=%lld\n", btn, click_sent ? 1 : 0, g_in_events);
            fflush(stdout);
            return 0;
        }
        case WM_MOUSEWHEEL: {
            if (!surface_active(h)) return 0;
            if (!g_rel_live) {
                // Wheel coordinates are signed screen pixels, not WM_MOUSEMOVE client pixels.
                POINT at{(short)LOWORD(lp), (short)HIWORD(lp)};
                if (!ScreenToClient(h, &at) || !PtInRect(&g_dst, at) || !input_pos(at.x, at.y)) return 0;
            }
            int d = GET_WHEEL_DELTA_WPARAM(wp) / 120;
            char b[32];
            snprintf(b, sizeof(b), "w %d\n", d);
            input_send(b);
            return 0;
        }
        case WM_SYSKEYDOWN: case WM_SYSKEYUP:
        case WM_KEYDOWN: case WM_KEYUP: {
            // Let Windows open its accessible system menu; don't also type Space remotely.
            if ((m == WM_SYSKEYDOWN || m == WM_SYSKEYUP) && wp == VK_SPACE && (lp & (1L << 29)))
                return DefWindowProcW(h, m, wp, lp);

            // Ctrl+Alt+F toggles fullscreen (also listed in the control centre); never forwarded.
            {
                static bool swallow_f_up = false;
                const bool combo = (GetKeyState(VK_CONTROL) & 0x8000) && (GetKeyState(VK_MENU) & 0x8000);
                if (m == WM_KEYDOWN && wp == 'F' && combo) {
                    swallow_f_up = true;
                    ctrl_close_all();
                    toggle_fullscreen();
                    return 0;
                }
                if (m == WM_KEYUP && wp == 'F' && swallow_f_up) {
                    swallow_f_up = false;
                    return 0;
                }
            }
            if (wp == VK_F12) {   // switch which screen the host captures (cycles outputs)
                reverse_clear();
                if (m == WM_KEYDOWN && !(lp & (1 << 30))) {
                    if (g_opt.output >= 0) return 0;
                    if (!tab_outputs.empty()) {
                        cycle_display();
                        return 0;
                    }
                    DWORD code = 0;
                    bool ok = !g_control_addr.empty() &&
                              http_get_status(g_control_addr, "/output?next=1", &code);
                    printf("采集屏: 切到下一块 (http %lu)%s\n", (unsigned long)code,
                           ok ? "" : " [控制端口不可用]");
                    fflush(stdout);
                }
                return 0;
            }
            if (!surface_active(h)) return 0;
            bool up = (m == WM_KEYUP || m == WM_SYSKEYUP);
            // Physical Escape outside the local drag is an ordinary remote key.
            char b[32];
            snprintf(b, sizeof(b), "k %u %c\n", (unsigned)wp, up ? 'u' : 'd');
            input_send(b);
            break;
        }
        case WM_KILLFOCUS:
            win_shortcuts.blur();
            reverse_clear();
            bar_cancel_drag();
            if (GetCapture() == h) ReleaseCapture();
            if (g_rel_live) rel_leave();
            if (g_in != INVALID_SOCKET) input_send("z\n");
            return 0;
        case WM_SETFOCUS:
            win_key_hook_update();
            if (g_mouse_rel && !g_rel_live) rel_enter();
            return 0;
        case WM_CANCELMODE:
            reverse_clear();
            break;
        case WM_ACTIVATE:
            if (LOWORD(wp) == WA_INACTIVE) { reverse_clear(); win_key_hook_update(); }
            else win_key_hook_update();
            break;
        case WM_CAPTURECHANGED:
            if (lp && (HWND)lp != h) bar_cancel_drag();
            if (reverse_owner != ReverseOwner::released) reverse_clear();
            break;
        case WM_IME_SETCONTEXT:      // no local candidate window, no local composition
            return 0;
        case WM_INPUTLANGCHANGEREQUEST:   // Alt+Shift / language switch: not ours to handle
            return 0;
        case WM_SETCURSOR:
            // Non-client areas (the sizing frame, the title bar) must keep the system cursors,
            // otherwise the window can be resized but shows no double arrow: we used to answer
            // every WM_SETCURSOR with our own cursor, whatever the hit test code was.
            if (LOWORD(lp) != HTCLIENT) return DefWindowProcW(h, m, wp, lp);
            if (g_rel_live) {               // game mode: no local pointer at all
                SetCursor(NULL);
                return TRUE;
            }
            if (separate_cursor()) {
                if (!cursor_over_video()) return DefWindowProcW(h,m,wp,lp);
                SetCursor((g_cursor_remote || g_cursor_overlay_live) ? nullptr : hs_current_cursor());
                return TRUE;
            }
            if (g_cursor_remote) {          // remote: only the pointer inside the video is visible
                SetCursor(NULL);
                return TRUE;
            }
            if (g_opt.sprite_cursor && g_sprite_ok) {
                SetCursor(NULL);
                return TRUE;
            }
            // host shape: our own rendering replaces the OS cursor inside the client area only.
            // Guarded by "a shape is actually ready, visible and not the default arrow", so a
            // dead channel can never leave the user without a pointer: outside this window the
            // arrow comes back by itself.
            if (hs_want_suppress()) {
                // Give Windows the HOST's cursor bitmap instead of drawing it ourselves: the
                // OS composites cursors with the correct alpha, sharp at any DPI, at zero
                // latency, and stops showing the host cursor the moment the pointer leaves
                // the window. Same idea as RDP's mouse-cursor extension.
                SetCursor(hs_current_cursor());
                return TRUE;
            }
            SetCursor(LoadCursor(NULL, IDC_ARROW));   // local: the real OS cursor, zero latency
            return TRUE;
        case WM_DROPFILES: {
            const auto drop = reinterpret_cast<HDROP>(wp);
            if (!g_frame_ready || !g_drop_geometry_ready || g_wait_generation || g_mouse_rel ||
                g_input_addr.empty() || GetTickCount64() - g_drop_frame_tick > 2000) {
                DragFinish(drop);
                return 0;
            }
            const int output = g_opt.output >= 0 ? g_opt.output : tab_current;
            puts(queue_file_drop(drop, g_dst, output, g_vid_w, g_vid_h)
                 ? "file drop: queued" : "file drop: not accepted");
            fflush(stdout);
            return 0;
        }
        case WM_DESTROY:
            save_viewer_rect(h);
            audio_end();
            reverse_clear();
            DragAcceptFiles(h, FALSE);
            if (win_key_hook_tid) PostThreadMessageW(win_key_hook_tid, WM_QUIT, 0, 0);
            end_tabs(h);
            if (g_himc_prev) { ImmAssociateContext(h, g_himc_prev); g_himc_prev = nullptr; }
            g_quit = true;
            return 0;
    }
    return DefWindowProcW(h, m, wp, lp);
}

// ------------------------------------------------------------------ main

static bool au_has_idr(const std::vector<uint8_t>& d, bool hevc = false) {
    return annexb_has_idr(d, hevc);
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
    // Per-monitor physical client pixels: do not let DWM bitmap-scale the swapchain.
    using SetDpi = BOOL (WINAPI*)(HANDLE);
    auto set_dpi = reinterpret_cast<SetDpi>(GetProcAddress(GetModuleHandleW(L"user32.dll"), "SetProcessDpiAwarenessContext"));
    if (!set_dpi || !set_dpi(reinterpret_cast<HANDLE>(static_cast<INT_PTR>(-4)))) SetProcessDPIAware();

    SetConsoleOutputCP(65001);   // the startup hint is in Chinese

    setvbuf(stdout, nullptr, _IONBF, 0);
    Opts o;
    for (int i = 1; i < argc; i++) {
        std::string a = argv[i];
        auto next = [&]() { return std::string(argv[++i]); };
        if (a == "--url") o.url = next();
        else if (a == "--udp") o.udp = next();
        else if (a == "--udp-token") o.udp_token = next();
        else if (a == "--annexb") o.annexb = next();
        else if (a == "--seconds") o.seconds = atof(next().c_str());
        else if (a == "--x") o.x = atoi(next().c_str());
        else if (a == "--y") o.y = atoi(next().c_str());
        else if (a == "--w") o.w = atoi(next().c_str());
        else if (a == "--h") o.h = atoi(next().c_str());
        else if (a == "--tearing") o.tearing = true;
        else if (a == "--nopresent") o.nopresent = true;
        else if (a == "--os-cursor") o.sprite_cursor = false;
        else if (a == "--sprite-cursor") o.sprite_cursor = true;
        else if (a == "--cursor-mode") o.cursor_mode = next();
        else if (a == "--cursor-shape") o.cursor_shape = next();
        else if (a == "--cursor-host") o.cursor_host = next();
        else if (a == "--dump-shapes") o.dump_shapes = next();
        else if (a == "--mouse-mode") o.mouse_mode = next();
        else if (a == "--control") o.control = next();
        else if (a == "--json") o.json = next();
        else if (a == "--borderless") o.borderless = true;
        else if (a == "--input") o.input = next();
        else if (a == "--display-output" && i + 1 < argc) {
            auto value = next();
            if (value.empty() || value.size() > 2 || value.find_first_not_of("0123456789") != std::string::npos) return 1;
            o.output = atoi(value.c_str());
        }
        else if (a == "--dock-pid" && i + 1 < argc) o.dock_pid = strtoul(next().c_str(), nullptr, 10);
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
    if (o.cursor_mode != "local" && o.cursor_mode != "remote") {
        printf("unknown --cursor-mode %s (local|remote)\n", o.cursor_mode.c_str());
        return 1;
    }
    if (o.mouse_mode != "absolute" && o.mouse_mode != "relative") {
        printf("unknown --mouse-mode %s (absolute|relative)\n", o.mouse_mode.c_str());
        return 1;
    }
    if (o.cursor_shape != "host" && o.cursor_shape != "video") {
        printf("unknown --cursor-shape %s (host|video)\n", o.cursor_shape.c_str());
        return 1;
    }
    if (o.cursor_shape == "host" && o.cursor_host.empty()) {
        printf("cursor: --cursor-shape host needs --cursor-host host:port; falling back to the "
               "pointer baked into the video\n");
        o.cursor_shape = "video";
    }
    g_opt = o;
    HANDLE dock = o.dock_pid ? OpenProcess(SYNCHRONIZE, FALSE, o.dock_pid) : nullptr;
    if (o.dock_pid && !dock) return 1;
    g_hc_host_shape = (o.cursor_shape == "host");
    g_hc_addr = o.cursor_host;
    g_hc_dump_dir = o.dump_shapes;
    if (!g_hc_dump_dir.empty()) CreateDirectoryA(g_hc_dump_dir.c_str(), nullptr);
    g_cursor_remote = (o.cursor_mode == "remote");
    g_control_addr = o.control;
    g_mouse_rel = (o.mouse_mode == "relative");
    if (!o.input.empty()) input_open(o.input.c_str());
    atexit(input_cleanup);   // every exit path gives the pointer and the host's acceleration back
    mouse_mode_apply();
    const int CW = o.w, CH = o.h;
    const HRESULT com_init = CoInitializeEx(nullptr, COINIT_APARTMENTTHREADED);
    if (o.dump_every > 0) CreateDirectoryA(o.dump_dir.c_str(), nullptr);

    // ---- D3D11 device
    Com<IDXGIFactory2> factory;
    Com<IDXGIAdapter1> adapter;
    Com<ID3D11Device> dev;
    Com<ID3D11DeviceContext> ctx;
    bool software = getenv("RTC_TEST_SOFTWARE_VIDEO") != nullptr;
    if (!software && SUCCEEDED(CreateDXGIFactory2(0, __uuidof(IDXGIFactory2), (void**)&factory))) {
        D3D_FEATURE_LEVEL levels[]={D3D_FEATURE_LEVEL_11_1,D3D_FEATURE_LEVEL_11_0};
        for(UINT i=0; SUCCEEDED(factory->EnumAdapters1(i,&adapter)); ++i) {
            DXGI_ADAPTER_DESC1 d{}; adapter->GetDesc1(&d);
            HRESULT hr=D3D11CreateDevice(adapter.get(),D3D_DRIVER_TYPE_UNKNOWN,nullptr,
                D3D11_CREATE_DEVICE_VIDEO_SUPPORT|D3D11_CREATE_DEVICE_BGRA_SUPPORT,levels,2,D3D11_SDK_VERSION,&dev,nullptr,&ctx);
            if(SUCCEEDED(hr)) {printf("decode adapter vendor=%04x device=%04x\n",d.VendorId,d.DeviceId);break;}
            adapter.reset();
        }
    }
    software = software || !dev;
    if(dev) {
        // one frame in flight: the default queue of up to three frames is 50 ms at 60 Hz
        Com<IDXGIDevice1> d1;
        if (SUCCEEDED(dev->QueryInterface(__uuidof(IDXGIDevice1), (void**)&d1)) && d1)
            d1->SetMaximumFrameLatency(1);
    }
    if(ctx) {
        Com<ID3D10Multithread> mt;
        if (SUCCEEDED(ctx->QueryInterface(__uuidof(ID3D10Multithread), (void**)&mt)) && mt)
            mt->SetMultithreadProtected(TRUE);
    }

    // ---- decoder: FFmpeg h264 + D3D11VA on OUR ID3D11Device
    // Everything after this block is untouched: the decoded picture still goes
    // VideoProcessorBlt -> flip-model Present, so the present path is bit-for-bit the same.
    int VW = 1920, VH = 1080;                       // picture size, the letterbox reference
    int CROPX = 0, CROPY = 0, CROPW = 1920, CROPH = 1080;
    int TEXW = 0, TEXH = 0;                         // decoded texture size (1088 tall for 1080p)
    UINT latest_sub = 0;

    bool want_hevc = false;
    auto find_dec = [&]() -> const AVCodec* {
        return avcodec_find_decoder(want_hevc ? AV_CODEC_ID_HEVC : AV_CODEC_ID_H264);
    };
    if (!find_dec()) {
        printf("FATAL: avcodec_find_decoder\n");
        return 3;
    }
    AVBufferRef* hwref = software ? nullptr : av_hwdevice_ctx_alloc(AV_HWDEVICE_TYPE_D3D11VA);
    if (hwref) {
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
            printf("decode: D3D11VA unavailable (%d), using CPU\n", dh);
            av_buffer_unref(&hwref);
        }
    }

    AVCodecContext* dec=nullptr;
    auto open_decoder=[&](bool cpu) {
        const AVCodec* codec = find_dec();
        if (!codec) return false;
        avcodec_free_context(&dec);dec=avcodec_alloc_context3(codec);if(!dec)return false;
        dec->flags |= AV_CODEC_FLAG_LOW_DELAY;dec->thread_count=1;dec->thread_type=0;
        if(!cpu){dec->get_format=ff_get_format;dec->hw_device_ctx=av_buffer_ref(hwref);if(!dec->hw_device_ctx)return false;}
        return avcodec_open2(dec,codec,nullptr)>=0;
    };
    software=!hwref;
    if(!open_decoder(software)){if(software || !open_decoder(true))return 3;software=true;}
    printf("decoder H.264: %s\n",software?"CPU":"D3D11VA");

    // One pushed access unit is already exactly one packet. PARSER_FLAG_COMPLETE_FRAMES tells the
    // parser not to wait for the next AU before emitting this one (which would add a frame).
    AVCodecParserContext* parser = nullptr;
    auto open_parser = [&]() -> bool {
        if (parser) { av_parser_close(parser); parser = nullptr; }
        parser = av_parser_init(want_hevc ? AV_CODEC_ID_HEVC : AV_CODEC_ID_H264);
        if (!parser) return false;
        parser->flags |= PARSER_FLAG_COMPLETE_FRAMES;
        return true;
    };
    if (!open_parser()) {
        printf("FATAL: av_parser_init\n");
        return 3;
    }
    AVPacket* pkt = av_packet_alloc();
    AVFrame* fr = av_frame_alloc();

    // ---- window + swapchain
    HWND hwnd = nullptr;
    Com<IDXGISwapChain1> sc;      // created here; used for GetBuffer/Present
    Com<IDXGISwapChain3> sc3;     // only for GetCurrentBackBufferIndex
    Com<ID3D11RenderTargetView> rtv[4];
    DXGI_FORMAT sc_format = DXGI_FORMAT_B8G8R8A8_UNORM;
    DXGI_FORMAT sc_active_format = sc_format;
    bool hdr_display = false, hdr_output = false;
    // Always ask for the tearing-capable swapchain: windowed presents still stay vsynced
    // (no ALLOW_TEARING flag below), fullscreen presents use it so the display no longer
    // back-pressures Present() and the fullscreen refresh/latency matches the windowed case.
    UINT present_flags = DXGI_SWAP_CHAIN_FLAG_ALLOW_TEARING;
    if (!o.nopresent) {
        WNDCLASSEXW wc = {};
        wc.cbSize = sizeof(wc);
        wc.lpfnWndProc = WndProc;
        wc.hInstance = GetModuleHandleW(nullptr);
        wc.hCursor = LoadCursor(NULL, IDC_ARROW);
        wc.hbrBackground=(HBRUSH)GetStockObject(BLACK_BRUSH);
        wc.lpszClassName = L"vpldec-s42";
        wc.style = CS_HREDRAW | CS_VREDRAW | CS_DBLCLKS;
        RegisterClassExW(&wc);
        // No native caption: the display strip is the title bar, so the tabs, the title and
        // the window buttons share one row. THICKFRAME keeps edge resizing and snap.
        DWORD style = (o.borderless ? WS_POPUP
                                    : (WS_POPUP | WS_THICKFRAME | WS_MINIMIZEBOX | WS_MAXIMIZEBOX | WS_SYSMENU)) |
                      WS_VISIBLE | WS_CLIPCHILDREN;
        RECT r = {0, 0, CW, CH};
        const DWORD ex_style = 0;
        AdjustWindowRectEx(&r, style, FALSE, ex_style);
        const auto title = display_name(o.output);
        int ww = (int)(r.right - r.left), wh = (int)(r.bottom - r.top);
        RECT place{};
        bool placed = false;
        if (o.x == INT_MIN && o.y == INT_MIN) {   // no --x/--y: saved spot or the screen centre
            RECT saved{};
            if (load_viewer_rect(saved)) {
                place = {saved.left, saved.top, saved.left + ww, saved.top + wh};
                placed = true;
            } else {
                place = centered_window_rect(ww, wh);
                ww = place.right - place.left;
                wh = place.bottom - place.top;
                placed = true;
            }
        }
        const int cx = placed ? place.left : (o.x == INT_MIN ? 0 : o.x);
        const int cy = placed ? place.top : (o.y == INT_MIN ? 0 : o.y);
        hwnd = CreateWindowExW(ex_style, wc.lpszClassName, title.c_str(), style,
                               cx, cy, ww, wh,
                               nullptr, nullptr, wc.hInstance, nullptr);
        if (!hwnd) {
            printf("FATAL: CreateWindow\n");
            return 3;
        }
        if (getenv("RTC_TEST_EXCLUDE_VIEWER") && !SetWindowDisplayAffinity(hwnd, 0x11)) return 3;
        {   // Slightly rounded corners on Windows 11; a harmless no-op elsewhere.
            const DWORD corner = 3;   // DWMWCP_ROUNDSMALL
            DwmSetWindowAttribute(hwnd, 33 /* DWMWA_WINDOW_CORNER_PREFERENCE */, &corner, sizeof(corner));
        }
        audio_init(o.output);
        ShowWindow(hwnd, SW_SHOW);
        g_wnd = hwnd;              // game mode needs the handle to clip and re-centre
        win_key_hook_update();
        if (!drop_mailbox().empty()) DragAcceptFiles(hwnd, TRUE);
        // While this window has focus the LOCAL input method must stay out of the way: UU's
        // behaviour is that Shift (and Ctrl+Space) switch 中/英 on the CONTROLLED machine only,
        // and pressing them here must not change the controller's own IME. Detaching the IME
        // context is what stops the local IME from consuming those keys.
        g_himc_prev = ImmAssociateContext(hwnd, nullptr);
        printf("输入法: 已摘除本窗口的本地 IME（Shift 只切换被控端中英文）\n");
        fflush(stdout);
        if (g_mouse_rel) rel_enter();   // no-op unless we are already the foreground window
        if (hwnd && factory) hdr_display = display_hdr_active(hwnd, factory.get()) > 0;
        if (getenv("RTC_NO_HDR_OUTPUT")) hdr_display = false;
        if(!software) {
        DXGI_SWAP_CHAIN_DESC1 sd = {};
        sd.Width = CW;
        sd.Height = CH;
        sd.Format = sc_format;
        sd.SampleDesc.Count = 1;
        sd.BufferUsage = DXGI_USAGE_RENDER_TARGET_OUTPUT;
        // BitBlt-model swapchain: the flip model refused ResizeBuffers (DXGI_ERROR_INVALID_CALL)
        // and even a fresh CreateSwapChainForHwnd (E_ACCESSDENIED) once a second stream had been
        // presented on this window. A DISCARD swapchain resizes every time; the extra copy is
        // nothing at the 30-60 fps this client runs at.
        // Three flip buffers: Present(0, tearing) still blocks when both queued
        // buffers are held by the compositor, and each blocked call drops the
        // frames decoded meanwhile (measured 118 decoded -> 97 presented).
        sd.BufferCount = 3;
        sd.SwapEffect = DXGI_SWAP_EFFECT_FLIP_DISCARD;
        sd.Scaling = DXGI_SCALING_STRETCH;
        sd.Flags = present_flags;
        Com<IDXGISwapChain1> local;
        HRESULT hr = factory->CreateSwapChainForHwnd(dev.get(), hwnd, &sd, nullptr, nullptr, &local);
        if (FAILED(hr) && (present_flags & DXGI_SWAP_CHAIN_FLAG_ALLOW_TEARING)) {
            // Tearing not supported here: drop the flag and stay on the vsynced path.
            present_flags = 0;
            sd.Flags = 0;
            hr = factory->CreateSwapChainForHwnd(dev.get(), hwnd, &sd, nullptr, nullptr, &local);
        }
        if (SUCCEEDED(hr) && SUCCEEDED(local->QueryInterface(__uuidof(IDXGISwapChain3), (void**)&sc3))) {
            sc.p=local.p;sc.p->AddRef();
        } else {
            puts("display: DXGI swapchain unavailable, switching to CPU/GDI");
            if(!open_decoder(true))return 3;
            software=true;
        }
        DXGI_SWAP_CHAIN_DESC1 got = {};
        if (sc && SUCCEEDED(sc->GetDesc1(&got)))
            printf("swapchain desc: %ux%u fmt=%u buffers=%u effect=%u flags=0x%X\n", got.Width, got.Height,
                   got.Format, got.BufferCount, got.SwapEffect, got.Flags);
        }
    }

    if (!o.nopresent) {
        cursor_apply();                                   // one-line hint, and sets the local cursor
    } else {
        printf("mouse-mode=%s (no window)\n", g_cursor_remote ? "remote" : "local");
    }

    Source src;
    g_hud.create(hwnd);
    std::thread echo_reader(input_echo_reader);
    std::thread reader;
    if (!o.annexb.empty()) reader = std::thread(reader_file, &src, o.annexb);
    else if (!o.udp.empty()) reader = std::thread(reader_udp, &src, o.udp, o.seconds + 30.0, o.output, o.udp_token);
    else reader = std::thread(reader_url, &src, o.url, o.seconds + 30.0);
    std::atomic<bool> fallback_started{false};
    auto switch_to_http = [&]() {
        if (fallback_started.exchange(true)) return;
        if (o.url.empty()) return;
        printf("udp: switching to TCP/HTTP fallback\n"); fflush(stdout);
        src.udp_fallback.store(true);
        src.stop_udp.store(true);
        if (reader.joinable()) reader.join();
        src.stop_udp.store(false);
        reader = std::thread(reader_url, &src, o.url, o.seconds + 30.0);
    };
    // The cursor channel does not share the video's fate.
    std::thread cursor_reader;
    if (g_hc_host_shape && !g_hc_addr.empty())
        cursor_reader = std::thread(reader_cursor, g_hc_addr, o.seconds + 30.0, o.output);

    auto pump_messages = [&] {
        MSG msg;
        while (PeekMessageW(&msg, nullptr, 0, 0, PM_REMOVE)) {
            if (msg.message == WM_QUIT) { g_quit = true; break; }
            TranslateMessage(&msg);
            DispatchMessageW(&msg);
        }
    };
    // An admitted LAN session can park all three sockets until this window
    // has finished local graphics setup and answers WM_NULL. Never wait for
    // media (or a synchronous HTTP control reply) before pumping messages.
    AU first;
    bool got_first = false;
    auto first_by = clk::now() + std::chrono::seconds(10);
    const auto udp_wait_start = clk::now();
    bool first_extended = false;
    while (!g_quit) {
        if (!o.nopresent) pump_messages();
        if (g_quit) break;
        if ((got_first = src.pop(first))) break;
        if (!o.udp.empty() && !src.udp_fallback.load() && !o.url.empty() &&
            ms_between(udp_wait_start, clk::now()) > 6000.0 && src.udp_frames_ok.load() == 0) {
            switch_to_http();
            if (!first_extended) { first_by = clk::now() + std::chrono::seconds(10); first_extended = true; }
            continue;
        }
        std::unique_lock<std::mutex> lk(src.m);
        if ((src.eof && src.q.empty()) || clk::now() >= first_by) break;
        const auto step = o.nopresent ? first_by : std::min(first_by, clk::now() + std::chrono::milliseconds(8));
        src.cv.wait_until(lk, step, [&] { return !src.q.empty() || src.eof; });
    }
    if (!got_first) {
        const int status = g_quit ? 0 : 3;
        if (status != 0) puts("FATAL: no access unit received");
        src.stop_udp = true;
        g_hs_stop = true;
        g_hud.destroy();
        if (echo_reader.joinable()) echo_reader.detach();   // blocked in recv; the process is leaving
        if (hwnd && IsWindow(hwnd)) DestroyWindow(hwnd);
        if (cursor_reader.joinable()) cursor_reader.join();
        if (reader.joinable()) reader.join();
        return status;
    }
    if (!o.nopresent) {
        // Display discovery and pointer settings use the committed HTTP
        // channel. Doing either during local setup stalls window readiness.
        init_tabs(hwnd);
        if (!g_control_addr.empty()) host_set_pointer(want_baked_cursor());
    }

    // ---- video processor: NV12 decoded -> BGRA backbuffer. Created lazily on the first decoded
    // texture, because the MFT's real surface size (1088 tall) is only known after the first picture.
    Com<ID3D11VideoDevice> vdev;
    Com<ID3D11VideoContext> vctx;
    Com<ID3D11DeviceContext1> ctx1;   // ClearView: hairline window border
    if(ctx) ctx->QueryInterface(__uuidof(ID3D11DeviceContext1), (void**)&ctx1);
    Com<ID3D11VideoProcessorEnumerator> vpe;
    Com<ID3D11VideoProcessor> vp;
    if(dev) dev->QueryInterface(__uuidof(ID3D11VideoDevice), (void**)&vdev);
    if(ctx) ctx->QueryInterface(__uuidof(ID3D11VideoContext), (void**)&vctx);
    int OUTW = CW, OUTH = CH;
    int vp_in_w = 0, vp_in_h = 0, vp_out_w = 0, vp_out_h = 0;
    bool vp_in_rgb = false;
    int vp_gen = 0;   // bumped whenever the enumerator is rebuilt
    auto ensure_vp = [&](int inw, int inh, bool rgb_in = false) -> bool {
        if (!vdev || !vctx) return false;
        if (vpe && vp && vp_in_w == inw && vp_in_h == inh && vp_out_w == OUTW && vp_out_h == OUTH &&
            vp_in_rgb == rgb_in) return true;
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
        cs.RGB_Range = 0;   // full range
        if (rgb_in) {
            cs.YCbCr_Matrix = 1;
            cs.Nominal_Range = D3D11_VIDEO_PROCESSOR_NOMINAL_RANGE_0_255;
        } else {
            cs.YCbCr_Matrix = (CROPH >= 720) ? 1 : 0;   // 1 = BT.709
            cs.Nominal_Range = D3D11_VIDEO_PROCESSOR_NOMINAL_RANGE_16_235;
        }
        vctx->VideoProcessorSetStreamColorSpace(vp.get(), 0, &cs);
        D3D11_VIDEO_PROCESSOR_COLOR_SPACE oc = {};
        oc.Usage = 0;
        oc.RGB_Range = 0;
        oc.YCbCr_Matrix = 1;
        oc.Nominal_Range = D3D11_VIDEO_PROCESSOR_NOMINAL_RANGE_0_255;
        vctx->VideoProcessorSetOutputColorSpace(vp.get(), &oc);
        printf("video processor in %dx%d -> out %dx%d, colour %s\n", inw, inh, OUTW, OUTH,
               rgb_in ? "RGB full (tone-mapped)" : (cs.YCbCr_Matrix ? "BT.709" : "BT.601"));
        vp_in_w = inw;
        vp_in_h = inh;
        vp_out_w = OUTW;
        vp_out_h = OUTH;
        vp_in_rgb = rgb_in;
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
        // A new source size invalidates the VP output view, not this buffer's RTV.
        // Com::operator& does not release: overwriting a live RTV pins the backbuffer.
        if (!rtv[idx] && FAILED(dev->CreateRenderTargetView(bb.get(), nullptr, &rtv[idx]))) {
            printf("CreateRenderTargetView(%u) failed\n", idx);
            return false;
        }
        if (!ovs[idx] && FAILED(make_output_view(bb.get(), ovs[idx]))) {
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
    const bool cursor_pipeline = o.sprite_cursor || (g_hc_host_shape && !g_hc_addr.empty());
    struct HostSprite {
        Com<ID3D11Texture2D> tex;
        Com<ID3D11ShaderResourceView> srv;
        int w = 0, h = 0, hx = 0, hy = 0;
        uint32_t id = 0;
    } hspr;
    if (!software && !o.nopresent && cursor_pipeline) {
        if (o.sprite_cursor) emit_cursor_texture(dev.get(), cur);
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
            "float4 PSMain(VSOut i) : SV_Target { return tex.Sample(s, i.uv); }\n";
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

    // One sprite draw, in window pixels, straight-alpha blended. Used for both the legacy
    // generated arrow and the host's cursor shape.
    // The video path reaches the backbuffer through the video processor's output view, not
    // through the output-merger stage, so the RTV is never bound and a plain Draw would be
    // discarded. Bind it here, draw, unbind again (flip-model requires it unbound for Present).
    auto draw_sprite = [&](ID3D11RenderTargetView* rt, ID3D11ShaderResourceView* srv, int x0,
                           int y0, int w, int h, int ow, int oh) -> bool {
        if (!rt || !srv || !vs || !ps || !cbuf || !smp || !blend || ow <= 0 || oh <= 0) return false;
        float x1 = (float)x0 + w, y1 = (float)y0 + h;
        float rect[4] = {(float)x0 / ow * 2.0f - 1.0f, 1.0f - (float)y0 / oh * 2.0f,
                         x1 / ow * 2.0f - 1.0f, 1.0f - y1 / oh * 2.0f};
        D3D11_MAPPED_SUBRESOURCE map;
        if (FAILED(ctx->Map(cbuf.get(), 0, D3D11_MAP_WRITE_DISCARD, 0, &map))) return false;
        memcpy(map.pData, rect, sizeof(rect));
        ctx->Unmap(cbuf.get(), 0);
        ctx->IASetInputLayout(nullptr);
        ctx->IASetPrimitiveTopology(D3D11_PRIMITIVE_TOPOLOGY_TRIANGLELIST);
        // D3D11 has no implicit viewport: without this the Draw is clipped to nothing and the
        // sprite silently never appears (the video-processor blit does not need one)
        D3D11_VIEWPORT vp = {0, 0, (float)ow, (float)oh, 0.0f, 1.0f};
        ctx->RSSetViewports(1, &vp);
        ctx->OMSetRenderTargets(1, &rt, nullptr);
        ctx->VSSetShader(vs.get(), nullptr, 0);
        ctx->VSSetConstantBuffers(0, 1, &cbuf.p);
        ctx->PSSetShader(ps.get(), nullptr, 0);
        ctx->PSSetShaderResources(0, 1, &srv);
        ctx->PSSetSamplers(0, 1, &smp.p);
        float bf[4] = {0, 0, 0, 0};
        ctx->OMSetBlendState(blend.get(), bf, 0xffffffff);
        ctx->Draw(6, 0);
        ID3D11ShaderResourceView* none = nullptr;
        ctx->PSSetShaderResources(0, 1, &none);
        ID3D11RenderTargetView* nort = nullptr;
        ctx->OMSetRenderTargets(1, &nort, nullptr);
        ctx->OMSetBlendState(nullptr, nullptr, 0xffffffff);
        return true;
    };

    // Shape bytes -> HCURSOR (cached by id, 32 deep) -> sprite texture for the current id.
    auto ensure_host_sprite = [&]() -> bool {
        uint32_t seq;
        bool have;
        HostShape sh;
        {
            std::lock_guard<std::mutex> lk(g_hs_m);
            seq = g_hs_seq;
            have = g_hs_have;
            if (have) sh = g_hs;
        }
        if (!have) return false;
        if (hspr.id == sh.id && hspr.srv) return true;
        HCURSOR cur_h = nullptr;
        const double k = g_video_scale;
        const uint64_t ckey = cursor_cache_key(sh.id, k);
        auto it = g_cur_map.find(ckey);
        if (it != g_cur_map.end()) {
            cur_h = it->second;
        } else {
            cur_h = build_hcursor(sh, k);
            if (!cur_h) return false;
            curs_cache_put(ckey, cur_h);
            printf("cursor: built HCURSOR id=%08X type=%u %dx%d hotspot=%d,%d (cache %zu)\n", sh.id,
                   sh.type, sh.w, sh.h, sh.hx, sh.hy, g_cur_map.size());
            fflush(stdout);
        }
        std::vector<uint8_t> bgra;
        if (!rasterize_cursor(cur_h, sh, bgra)) {
            printf("cursor: DrawIconEx failed id=%08X err=%lu\n", sh.id, GetLastError());
            return false;
        }
        if (getenv("S32_DUMPCUR")) {
            // write the rasterized BGRA once so the sprite pixels can be inspected directly
            static uint32_t dumped = 0;
            if (dumped != sh.id) {
                dumped = sh.id;
                char path[512];
                snprintf(path, sizeof(path), "out/cur_%08X.bmp", sh.id);
                write_bgra_bmp(path, bgra.data(), sh.w, sh.h, sh.w * 4);
                printf("cursor: dumped sprite %s (%dx%d)\n", path, sh.w, sh.h);
                fflush(stdout);
            }
        }
        // upload: recreate when the size changed, otherwise WRITE_DISCARD
        if (!hspr.tex || hspr.w != sh.w || hspr.h != sh.h) {
            hspr.tex.reset();
            hspr.srv.reset();
            D3D11_TEXTURE2D_DESC td = {};
            td.Width = (UINT)sh.w;
            td.Height = (UINT)sh.h;
            td.MipLevels = 1;
            td.ArraySize = 1;
            td.Format = DXGI_FORMAT_B8G8R8A8_UNORM;
            td.SampleDesc.Count = 1;
            td.Usage = D3D11_USAGE_DYNAMIC;
            td.BindFlags = D3D11_BIND_SHADER_RESOURCE;
            td.CPUAccessFlags = D3D11_CPU_ACCESS_WRITE;
            HRESULT hr = dev->CreateTexture2D(&td, nullptr, &hspr.tex);
            if (FAILED(hr)) {
                printf("cursor: CreateTexture2D(%dx%d) hr=0x%08lX\n", sh.w, sh.h, (unsigned long)hr);
                return false;
            }
            D3D11_SHADER_RESOURCE_VIEW_DESC vd = {};
            vd.Format = td.Format;
            vd.ViewDimension = D3D11_SRV_DIMENSION_TEXTURE2D;
            vd.Texture2D.MipLevels = 1;
            hr = dev->CreateShaderResourceView(hspr.tex.get(), &vd, &hspr.srv);
            if (FAILED(hr)) {
                printf("cursor: CreateShaderResourceView hr=0x%08lX\n", (unsigned long)hr);
                return false;
            }
            hspr.w = sh.w;
            hspr.h = sh.h;
        }
        D3D11_MAPPED_SUBRESOURCE m = {};
        HRESULT hr = ctx->Map(hspr.tex.get(), 0, D3D11_MAP_WRITE_DISCARD, 0, &m);
        if (FAILED(hr)) {
            printf("cursor: Map(sprite) hr=0x%08lX\n", (unsigned long)hr);
            return false;
        }
        for (int y = 0; y < sh.h; y++)
            memcpy((uint8_t*)m.pData + (size_t)y * m.RowPitch, bgra.data() + (size_t)y * sh.w * 4,
                   (size_t)sh.w * 4);
        ctx->Unmap(hspr.tex.get(), 0);
        hspr.id = sh.id;
        hspr.w = sh.w;
        hspr.h = sh.h;
        hspr.hx = sh.hx;
        hspr.hy = sh.hy;
        g_shape_lat.push_back(ms_between(sh.at, clk::now()));   // arrival -> first draw
        (void)seq;
        return true;
    };

    // ---- run
    std::vector<double> t_decode, t_arrive_to_present, t_present_call, t_blt, t_getsurf, t_sync, t_export;
    std::vector<double> t_recv;   // avcodec_receive_frame + present for one picture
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
    // Each decoded AVFrame pins its d3d11va slice: Present() only queues the blt, so the pool
    // must not hand the slice out again while the GPU still reads it.
    std::deque<AVFrame*> held_frames;
    size_t hold_frames_n = 3;
    if (const char* hv0 = getenv("S42_HOLD")) hold_frames_n = (size_t)std::max(1, atoi(hv0));
    bool snap_fallback_logged = false;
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
    bool latest_bgra = false;   // latest_tex is our tone-mapped RGBA/BGRA surface
    HdrToneMap tonemap;
    tonemap.dev = dev.get();
    tonemap.ctx = ctx.get();
    uint64_t latest_pts = 0;
    clk::time_point latest_arrive;
    bool new_video = false;
    FILETIME c0, e0, k0, u0;
    GetProcessTimes(GetCurrentProcess(), &c0, &e0, &k0, &u0);
    auto t_start = clk::now();

    long long loop_iters = 0, feed_empty = 0, surf_null = 0, dropped_au = 0;
    std::vector<double> present_age, real_age;
    std::vector<double> all_pic_age, all_present_age;   // every sample, for the final p95
    std::unordered_map<uint64_t, uint64_t> fed_wall;
    std::deque<uint64_t> fed_order;   // feed order: the decoder need not echo our pts
    std::unordered_map<uint64_t, clk::time_point> fed_arrive;   // when each AU landed here
    std::unordered_map<uint64_t, uint64_t> fed_queue;           // host: packet -> socket
    long long idr_requests = 0, idr_resyncs = 0, idr_timeouts = 0;
    // The first live AU is preloaded into pending before this loop. It bypasses
    // the queue-pop path that recognizes IDRs on all later packets.
    bool want_idr_resync = false, idr_unsupported = false,
         got_first_idr = au_has_idr(pending.data, src.codec.load() != 0);
    bool wait_keyframe = false;   // dropped non-IDR frames: never feed trailing P frames
    int seen_gen = 0;   // src.gen the decoder is currently set up for
    clk::time_point stream_t0 = clk::now();
    clk::time_point last_idr_req;
    uint64_t last_pts = 0; long long pts_nonmono = 0;
    // Presenting is a callable: one present per decoded picture instead of one per batch.
    // Rebuild the swapchain when the window changes size: the video-processor output
    // views and the mouse mapping rectangle both derive from the client area, so a
    // maximised window used to send clicks to the wrong place.
    auto do_resize = [&]() -> bool {
        if (!g_resize_req) return true;
        if (g_resize_tries > 0 && clk::now() < g_resize_next_try) return true;
        g_resize_req = false;
        const int nw = g_resize_w, nh = g_resize_h;
        if (nw == OUTW && nh == OUTH && sc_format == sc_active_format) { g_resize_tries = 0; return true; }
        ctx->OMSetRenderTargets(0, nullptr, nullptr);
        for (auto& r : rtv) r.reset();
        for (auto& o : ovs) o.reset();
        // The display strip is a WS_CHILD window lying on top of the client area; while it covers
        // the swapchain DWM will not hand the redirection surface back, which is what turned every
        // resize after a display switch into DXGI_ERROR_INVALID_CALL.
        if (tab_bar) ShowWindow(tab_bar, SW_HIDE);
        // Cloaking asks DWM to drop and rebuild this window's composition surface, which is what
        // makes DXGI hand the back buffers back after a display switch.
        BOOLEAN cloak = TRUE;
        DwmSetWindowAttribute(hwnd, 13 /* DWMWA_CLOAK */, &cloak, sizeof(cloak));
        // The video processor keeps its Blt output view bound inside the video context even after
        // our own reference is gone: drop the processor itself and clear the context state.
        ctx->ClearState();
        vp.reset();
        vpe.reset();
        ctx->Flush();
        ++vp_gen;
        // DXGI reports DXGI_ERROR_INVALID_CALL on a swapchain it still believes is fullscreen
        // (a borderless window that covers the monitor counts), and then refuses to create a new
        // one for the same window at all. Make sure it is windowed before touching it.
        sc->SetFullscreenState(FALSE, nullptr);
        HRESULT hr = sc->ResizeBuffers(0, (UINT)nw, (UINT)nh, sc_format, present_flags);
        if (FAILED(hr)) hr = sc->ResizeBuffers(2, (UINT)nw, (UINT)nh, sc_format, present_flags);
        if (FAILED(hr)) hr = sc3->ResizeBuffers1(2, (UINT)nw, (UINT)nh, sc_format, present_flags, nullptr, nullptr);
        BOOLEAN uncloak = FALSE;
        DwmSetWindowAttribute(hwnd, 13 /* DWMWA_CLOAK */, &uncloak, sizeof(uncloak));
        const bool removed = hr == DXGI_ERROR_DEVICE_REMOVED || hr == DXGI_ERROR_DEVICE_RESET;
        // Right after a display switch DXGI/DWM often refuse for a frame or two and accept the
        // very same request a moment later, so retry before rebuilding anything.
        if (FAILED(hr) && !removed && ++g_resize_tries <= 8) {
            if (tab_bar && !g_fullscreen) ShowWindow(tab_bar, SW_SHOW);
            g_resize_w = nw;
            g_resize_h = nh;
            g_resize_next_try = clk::now() + std::chrono::milliseconds(250);
            g_resize_req = true;
            g_dst = {};
            return true;
        }
        if (FAILED(hr) && !removed) {
            // Last resort: a brand-new swapchain on a hidden window. Costs one present and only
            // runs when DXGI keeps refusing to resize the existing buffers.
            g_dst = {};
            ShowWindow(hwnd, SW_HIDE);
            sc3.reset();
            sc.reset();
            DXGI_SWAP_CHAIN_DESC1 sd2 = {};
            sd2.Width = (UINT)nw;
            sd2.Height = (UINT)nh;
            sd2.Format = sc_format;
            sd2.SampleDesc.Count = 1;
            sd2.BufferUsage = DXGI_USAGE_RENDER_TARGET_OUTPUT;
            sd2.BufferCount = 2;
            sd2.SwapEffect = DXGI_SWAP_EFFECT_FLIP_DISCARD;
            sd2.Scaling = DXGI_SCALING_STRETCH;
            sd2.Flags = present_flags;
            Com<IDXGISwapChain1> fresh;
            HRESULT ch = E_FAIL;
            for (int attempt = 0; attempt < 8; ++attempt) {
                fresh.reset();
                sc3.reset();
                ch = factory->CreateSwapChainForHwnd(dev.get(), hwnd, &sd2, nullptr, nullptr, &fresh);
                if (SUCCEEDED(ch) && fresh && SUCCEEDED(fresh->QueryInterface(__uuidof(IDXGISwapChain3), (void**)&sc3))) {
                    sc.p = fresh.p;
                    sc.p->AddRef();
                    hr = S_OK;
                    break;
                }
                Sleep(30);
            }
            ShowWindow(hwnd, SW_SHOW);
            if (SUCCEEDED(hr)) printf("swapchain rebuilt at %dx%d%c", nw, nh, 10);
        }
        if (tab_bar && !g_fullscreen) ShowWindow(tab_bar, SW_SHOW);
        if (g_fullscreen && tab_bar) layout_tabs();
        if (FAILED(hr)) {
            printf("ResizeBuffers gave up hr=0x%08lX after %d attempt(s)%c", (unsigned long)hr, g_resize_tries, 10);
            if (removed) g_quit = true;
            g_resize_tries = 0;
            g_dst = {};
            return false;
        }
        OUTW = nw;
        OUTH = nh;
        sc_active_format = sc_format;
        apply_swapchain_colorspace(sc3.get(), hdr_output);
        g_resize_tries = 0;
        printf("resized -> %dx%d fmt=%u hdr=%d%c", OUTW, OUTH, (unsigned)sc_format, hdr_output ? 1 : 0, 10);
        return true;
    };

    // Host-shape cursor: the shape is the host's, the position is the LOCAL pointer, so the
    // cursor follows the mouse with zero latency while still looking like the host's arrow /
    // I-beam / resize arrows. Drift correction only nudges when the two really disagree.
    auto host_cursor_draw = [&](ID3D11RenderTargetView* rtv_cur, int ow, int oh) -> bool {
        host_cursor_apply_suppress();
        if (!g_hc_host_shape || g_hc_addr.empty() || g_cursor_remote || g_rel_live) return false;
        if (g_hs_default) return false;   // host said "pointer default": the window's own arrow
        int cx, cy;
        if (!local_cursor_pt(cx, cy)) return false;
        if (!ensure_host_sprite()) return false;
        if (!g_hs_ready) {
            g_hs_ready = true;
            host_cursor_apply_suppress();
            printf("cursor: host shape ready (%dx%d), drawing at the local pointer\n", hspr.w, hspr.h);
            fflush(stdout);
        }
        if (!g_small_window_noted && (double)ow < 0.8 * (double)CROPW) {
            g_small_window_noted = true;
            printf("cursor: window %dx%d is much smaller than the %dx%d picture; the host cursor "
                   "keeps its native size (not scaled)\n", ow, oh, CROPW, CROPH);
            fflush(stdout);
        }
        int16_t hx = 0, hy = 0;
        uint8_t vis = 0;
        uint32_t psid = 0;
        clk::time_point pat;
        bool have_pos;
        {
            std::lock_guard<std::mutex> lk(g_hs_m);
            hx = g_hs_px; hy = g_hs_py; vis = g_hs_vis; psid = g_hs_psid; pat = g_hs_pos_at;
            have_pos = g_hs_have_pos;
        }
        // host pointer hidden (e.g. a video app hid it): draw nothing and let the window's own
        // cursor show, rather than leaving a stale arrow frozen on screen
        if (!vis) return false;
        // ---- ease the correction in / out (never jump)
        if (g_corr_active) {
            double t = ms_between(g_corr_t0, clk::now()) / 150.0;
            if (t >= 1.0) {
                g_corr_x = g_corr_tx;
                g_corr_y = g_corr_ty;
                g_corr_active = false;
            } else {
                g_corr_x = g_corr_fx + (g_corr_tx - g_corr_fx) * (float)t;
                g_corr_y = g_corr_fy + (g_corr_ty - g_corr_fy) * (float)t;
            }
        }
        // ---- drift: only when the local pointer is still (otherwise a moving host position is
        // simply a few ms behind, not a drift) and the host position is fresh
        const bool still = (g_last_move_at == clk::time_point()) ||
                           ms_between(g_last_move_at, clk::now()) > 200.0;
        const bool fresh = have_pos && ms_between(pat, clk::now()) < 300.0;
        // One correction per distinct (host position, local position) pair: once eased, the same
        // disagreement is not a new drift, and re-firing every frame would just re-run the easing.
        const bool moved_on = (hx != g_corr_lhx) || (hy != g_corr_lhy) || std::abs(cx - g_corr_lcx) > 2 ||
                              std::abs(cy - g_corr_lcy) > 2;
        if (still && fresh && vis && psid == hspr.id && !g_corr_active && moved_on) {
            ++g_drift_checks;
            const double kx = (double)(g_dst.right - g_dst.left) / (CROPW > 0 ? CROPW : 1);
            const double ky = (double)(g_dst.bottom - g_dst.top) / (CROPH > 0 ? CROPH : 1);
            // POS carries the pointer's own position (DXGI_OUTDUPL_POINTER_POSITION), i.e. the
            // hotspot, so it maps straight onto a client coordinate with no hotspot correction
            const double tx = g_dst.left + hx * kx - cx;
            const double ty = g_dst.top + hy * ky - cy;
            const double d = std::hypot(tx, ty);
            if (d > 8.0) {
                ++g_drift_corrections;
                g_corr_fx = g_corr_x;
                g_corr_fy = g_corr_y;
                g_corr_tx = (float)tx;
                g_corr_ty = (float)ty;
                g_corr_t0 = clk::now();
                g_corr_active = true;
                g_corr_lhx = hx;
                g_corr_lhy = hy;
                g_corr_lcx = cx;
                g_corr_lcy = cy;
                printf("cursor: drift %.1f px (host %u,%u -> client %.0f,%.0f vs local %d,%d), "
                       "easing over 150 ms\n", d, hx, hy, g_dst.left + hx * kx,
                       g_dst.top + hy * ky, cx, cy);
                fflush(stdout);
            }
        }
        const int dx = cx - hspr.hx + (int)std::lround(g_corr_x);
        const int dy = cy - hspr.hy + (int)std::lround(g_corr_y);
        // The OS draws this cursor (SetCursor), nothing is composited into the backbuffer.
        // Keep the position bookkeeping for the drift metric only.
        if (getenv("S32_CURSOR_SPRITE")) {
        if (!draw_sprite(rtv_cur, hspr.srv.get(), dx, dy, hspr.w, hspr.h, ow, oh)) return false;
        }
        ++g_sprite_draws;
        g_sprite_ok = true;
        g_sprite_rect[0] = dx; g_sprite_rect[1] = dy; g_sprite_rect[2] = hspr.w; g_sprite_rect[3] = hspr.h;
        // evidence: the drawn tip vs the real Windows cursor, both known in this process
        g_drawn_diff.push_back(std::hypot((double)(dx + hspr.hx - cx), (double)(dy + hspr.hy - cy)));
        if (have_pos) g_pos_age.push_back(ms_between(pat, clk::now()));
        return true;
    };

    RemoteCursorOverlay remote_overlay;
    struct RemotePointerState { uint32_t seq=0, id=0; int x=0,y=0; bool vis=false;
        bool operator==(const RemotePointerState&) const = default;
    } remote_drawn;
    auto pointer_locked = [](RECT dst) -> RemotePointerState {
        if (!g_cursor_remote) {
            POINT p{};
            const bool visible = !g_rel_live && g_hs_have && !g_hs_default && g_wnd &&
                GetCursorPos(&p) && WindowFromPoint(p) == g_wnd && ScreenToClient(g_wnd,&p) && PtInRect(&dst,p);
            return {g_hs_seq,g_hs.id,p.x,p.y,visible};
        }
        const bool matching = g_hs_have && g_hs_have_pos && !g_hs_default && g_hs.id == g_hs_psid;
        return {g_hs_seq,g_hs_psid,g_hs_px,g_hs_py,matching && g_hs_vis!=0};
    };
    auto remote_changed = [&]() {
        // Only the 被控端光标 mode draws a host-position cursor into the backbuffer.
        // In local-cursor mode Windows draws the pointer itself; reporting a change here
        // made the main loop re-blit and re-present the whole window every 2 ms, which at
        // a 4K window saturated DWM and cut the visible refresh rate.
        if (!separate_cursor() || !g_cursor_remote) return false;
        std::lock_guard<std::mutex> lock(g_hs_m);
        auto state = pointer_locked(g_dst);
        return state.vis != remote_drawn.vis || (state.vis && !(remote_drawn == state));
    };
    bool remote_uploaded = false;
    uint32_t remote_seq = 0;
    auto draw_remote = [&](ID3D11RenderTargetView* target,RECT dst) {
        HostShape shape;
        g_cursor_overlay_live = false;
        {
            std::lock_guard<std::mutex> lock(g_hs_m);
            remote_drawn=pointer_locked(dst);
            if (!remote_drawn.vis) return;
            if (!remote_uploaded || remote_seq!=remote_drawn.seq) shape=g_hs;
            else { shape.hx=g_hs.hx; shape.hy=g_hs.hy; }
        }
        if (!remote_uploaded || remote_seq!=remote_drawn.seq) {
            remote_seq=remote_drawn.seq;
            remote_uploaded=remote_overlay.upload(dev.get(), shape.type, shape.w, shape.h,
                                                   shape.pitch, shape.bytes);
            if (!remote_uploaded) return;
        }
        const POINT orig = g_cursor_remote ?
            remote_cursor_origin(dst,CROPW,CROPH,remote_drawn.x,remote_drawn.y,shape.hx,shape.hy) :
            POINT{remote_drawn.x-shape.hx,remote_drawn.y-shape.hy};
        g_cursor_overlay_live = remote_overlay.draw(dev.get(),ctx.get(),target,orig.x,orig.y,dst);
    };

    SwsContext* cpu_sws=nullptr;
    std::vector<uint8_t> cpu_pixels;
    g_cpu_paint = [&](HDC dc) {
        if (!software || cpu_pixels.empty() || g_wait_generation || !hwnd) return;
            RECT cr{};GetClientRect(hwnd,&cr);OUTW=cr.right;OUTH=cr.bottom;
            const int top=tab_height(), ah=OUTH-top;
            if(OUTW<=0 || ah<=0 || VW<=0 || VH<=0) return;
            const int dw=std::min<int64_t>(OUTW,int64_t(ah)*VW/VH),dh=std::min<int64_t>(ah,int64_t(OUTW)*VH/VW);
            if(!dw || !dh)return;
            const int x=(OUTW-dw)/2,y=top+(ah-dh)/2;
            BITMAPINFO bi{}; bi.bmiHeader.biSize=sizeof(BITMAPINFOHEADER); bi.bmiHeader.biWidth=VW;
            bi.bmiHeader.biHeight=-VH;bi.bmiHeader.biPlanes=1;bi.bmiHeader.biBitCount=32;bi.bmiHeader.biCompression=BI_RGB;
            if(!dc)return;
            RECT picture{x,y,x+dw,y+dh};
            for(RECT band : {RECT{0,top,x,OUTH},RECT{x+dw,top,OUTW,OUTH},RECT{x,top,x+dw,y},RECT{x,y+dh,x+dw,OUTH}})
                FillRect(dc,&band,(HBRUSH)GetStockObject(BLACK_BRUSH));
            int rows=StretchDIBits(dc,x,y,dw,dh,0,0,VW,VH,cpu_pixels.data(),&bi,DIB_RGB_COLORS,SRCCOPY);
            g_frame_ready=g_drop_geometry_ready=(rows!=GDI_ERROR && rows!=0);g_dst=g_frame_ready?picture:RECT{};
    };
    bool g_need_cpu=false;int decode_errors=0;
    bool presenting = false;
    auto present_now = [&]() {
        if (presenting || g_quit || g_minimized) return;
        presenting = true;
        struct FinishPresent {
            bool& presenting;
            HWND window;
            ~FinishPresent() {
                presenting = false;
                // A WM_SIZE re-entering from DXGI must not touch the live backbuffer.
                if (g_resize_req && g_in_size_move && !g_quit)
                    PostMessageW(window, wm_sizing_redraw, 0, 0);
            }
        } finish{presenting, hwnd};
        if (software) {
            g_resize_req=false;
            if (o.nopresent || !hwnd || cpu_pixels.empty() || g_wait_generation) return;
            HDC dc=GetDC(hwnd);if(!dc)return;g_cpu_paint(dc);ReleaseDC(hwnd,dc);
            if(g_frame_ready){++presented;g_video_scale=double(g_dst.right-g_dst.left)/VW;g_drop_frame_tick=GetTickCount64();}
            new_video=g_mouse_dirty=g_resize_repaint=false;
            return;
        }
        if (!do_resize() || !latest_tex || g_wait_generation) return;

            if (!ensure_vp(TEXW, TEXH, latest_bgra)) {
                // Reopen only after receive_frame returns; request a new independently decodable frame.
                g_frame_ready=false; g_drop_geometry_ready=false; g_dst={}; g_need_cpu=true;return;
            }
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
            const int top = tab_height(), height = OUTH - top;
            if (height <= 0) { g_dst = {}; return; }
            const auto scaled_h = int64_t(OUTW) * CROPH;
            const auto scaled_w = int64_t(height) * CROPW;
            const LONG dw = scaled_h < scaled_w ? OUTW : LONG(scaled_w / CROPH);
            const LONG dh = scaled_h < scaled_w ? LONG(scaled_h / CROPW) : height;
            const double zoom = g_zoom_pct / 100.0;
            const LONG zw = std::max(1L, (LONG)std::lround(dw * zoom));
            const LONG zh = std::max(1L, (LONG)std::lround(dh * zoom));
            const LONG x = (OUTW - zw) / 2, y = top + (height - zh) / 2;
            if (zw <= 0 || zh <= 0) { g_dst = {}; return; }
            const RECT dst{x, y, x + zw, y + zh};   // may exceed the client when zoomed; the blit is clipped
            // Both displays must show the same pointer size: the sprite is drawn 1:1 in
            // picture pixels, so it has to shrink by exactly the factor the video shrank.
            g_video_scale = CROPW > 0 ? (double)zw / (double)CROPW : 1.0;
            RECT srcr = {CROPX, CROPY, CROPX + CROPW, CROPY + CROPH};
            // VideoProcessorBlt rejects a destination rectangle outside the output
            // (E_INVALIDARG 0x80070057), which made every zoom other than 100% black.
            // Clip the destination to the picture area and crop the source rect by the
            // same fraction, keeping the full logical dst for input/cursor mapping.
            RECT blt_dst = dst;
            const RECT blt_bounds{0, top, OUTW, OUTH};
            if (dst.left < 0 || dst.top < top || dst.right > OUTW || dst.bottom > OUTH) {
                RECT clipped{};
                if (!IntersectRect(&clipped, &dst, &blt_bounds)) {
                    g_dst = {};
                    return;
                }
                auto src_x = [&](LONG dx) {
                    const double v = (double)(dx - dst.left) * (double)CROPW / (double)zw;
                    LONG r = CROPX + (LONG)std::llround(v);
                    return std::clamp(r, (LONG)CROPX, (LONG)(CROPX + CROPW));
                };
                auto src_y = [&](LONG dy) {
                    const double v = (double)(dy - dst.top) * (double)CROPH / (double)zh;
                    LONG r = CROPY + (LONG)std::llround(v);
                    return std::clamp(r, (LONG)CROPY, (LONG)(CROPY + CROPH));
                };
                srcr = {src_x(clipped.left), src_y(clipped.top), src_x(clipped.right), src_y(clipped.bottom)};
                blt_dst = clipped;
            }
            vctx->VideoProcessorSetStreamSourceRect(vp.get(), 0, TRUE, &srcr);
            vctx->VideoProcessorSetStreamDestRect(vp.get(), 0, TRUE, &blt_dst);
            vctx->VideoProcessorSetOutputTargetRect(vp.get(), TRUE, nullptr);
            D3D11_VIDEO_PROCESSOR_INPUT_VIEW_DESC ivd = {};
            ivd.FourCC = 0;
            ivd.ViewDimension = D3D11_VPIV_DIMENSION_TEXTURE2D;  // 1, not 0
            ivd.Texture2D.MipSlice = 0;
            ivd.Texture2D.ArraySlice = latest_sub;
            Com<ID3D11VideoProcessorInputView> iv;
            HRESULT hr = vdev->CreateVideoProcessorInputView(latest_tex.get(), vpe.get(), &ivd, &iv);
            bool picture_drawn = false;
            if (FAILED(hr)) {
                printf("input view hr=0x%08lX\n", (unsigned long)hr);
                if (!use_snap) {
                    use_snap = true;   // decoded slices not bindable: own the picture first
                    printf("falling back to snapshot copies of the decoded slice\n");
                }
            } else {
                D3D11_VIDEO_PROCESSOR_STREAM st = {};
                st.Enable = TRUE;
                st.pInputSurface = iv.get();
                clk::time_point tb = clk::now();
                HRESULT bh = vctx->VideoProcessorBlt(vp.get(), ovs[idx].get(), 0, 1, &st);
                picture_drawn = SUCCEEDED(bh);
                t_blt.push_back(ms_between(tb, clk::now()));
                if (FAILED(bh)) printf("VideoProcessorBlt hr=0x%08lX\n", (unsigned long)bh);
            }
            // One rectangle for video, cursors, remote input and file drops. Never mark
            // stale geometry valid again if WM_SIZE arrived during the blit.
            g_dst = picture_drawn && !g_resize_req && !g_minimized ? dst : RECT{};
            // cursor on top, in window pixels
            if (!separate_cursor() && o.sprite_cursor && !g_cursor_remote && cur.srv && g_mouse_x >= 0) {
                if (draw_sprite(rtv[idx].get(), cur.srv.get(), g_mouse_x - 1, g_mouse_y - 1, cur.w,
                                cur.h, OUTW, OUTH)) {
                    ++g_sprite_draws;
                    g_sprite_ok = true;
                }
            }
            // host-shape cursor: shape from the host, position from the local mouse
            if (separate_cursor()) {
                // Local mode draws the pointer through Windows (SetCursor); only the
                // 被控端光标 mode puts a sprite inside the picture.
                if (g_cursor_remote && !IsRectEmpty(&g_dst)) draw_remote(rtv[idx].get(), g_dst);
                else g_cursor_overlay_live = false;
                host_cursor_apply_suppress();
            } else host_cursor_draw(rtv[idx].get(), OUTW, OUTH);
            // Hairline border on the client edge: a white remote desktop would otherwise make
            // the window itself invisible. Drawn into the backbuffer so flip-model present keeps it.
            if (!g_fullscreen && ctx1) {
                const D3D11_RECT edge[4] = {
                    {0, 0, OUTW, 1},
                    {0, OUTH - 1, OUTW, OUTH},
                    {0, 1, 1, OUTH - 1},
                    {OUTW - 1, 1, OUTW, OUTH - 1},
                };
                ctx1->ClearView(rtv[idx].get(), black, edge, 4);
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
                    printf("dumped backbuffer -> %s (sprite %d,%d %dx%d)\n", o.dump.c_str(),
                           g_sprite_rect[0], g_sprite_rect[1], g_sprite_rect[2], g_sprite_rect[3]);
            }
            // A present also happens when only the local cursor sprite moved; the panel's
            // fps must follow decoded video frames, not cursor redraws (that read 1900+).
            if (new_video) g_hud_presents++;
            UINT pflags = ((present_flags & DXGI_SWAP_CHAIN_FLAG_ALLOW_TEARING) && (o.tearing || g_fullscreen))
                              ? DXGI_PRESENT_ALLOW_TEARING : 0;
            HRESULT pr = sc->Present(0, pflags);   // 0 = return at once, like a game client
            clk::time_point tp1 = clk::now();
            t_present_call.push_back(ms_between(tp0, tp1));
            if (pr == DXGI_ERROR_DEVICE_REMOVED || pr == DXGI_ERROR_DEVICE_RESET) {
                printf("Present lost device hr=0x%08lX\n", (unsigned long)pr);
                g_quit = true;
            }
            g_drop_geometry_ready = pr == S_OK && picture_drawn && !g_wait_generation && !g_resize_req && !g_minimized;
            if (g_drop_geometry_ready) {
                if (new_video) {
                    g_frame_ready = true;
                    g_drop_frame_tick = GetTickCount64();
                }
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
            // The first present after a resize can still land in the old buffers, so ask for one
            // more pass: without it a static desktop stayed at its previous scale.
            if (g_resize_repaint) { g_resize_repaint = false; g_mouse_dirty = true; }
    };

    if (!o.nopresent) g_redraw_sizing = present_now;

    // A decoded picture arrives as an ID3D11Texture2D (array) plus the slice index, exactly the
    // two numbers CreateVideoProcessorInputView wants - so the same present code runs unchanged.
    auto on_frame = [&](AVFrame* f) {
        if (f->format != AV_PIX_FMT_D3D11) {
            if(f->width<1||f->height<1||f->width>8192||f->height>8192) return;
            if (!software) {for(auto& x:rtv)x.reset();for(auto& x:ovs)x.reset();sc3.reset();sc.reset();}
            g_cpu_active=software=true;
            if(!sysmem_samples) puts("decode_mode=software renderer=GDI");
            g_decode_mode="software";
            cpu_sws=sws_getCachedContext(cpu_sws,f->width,f->height,(AVPixelFormat)f->format,f->width,f->height,AV_PIX_FMT_BGRA,SWS_BILINEAR,nullptr,nullptr,nullptr);
            if(!cpu_sws){g_frame_ready=false;return;}
            cpu_pixels.resize(size_t(f->width)*f->height*4);
            uint8_t* dst[]={cpu_pixels.data(),nullptr,nullptr,nullptr};int stride[]={f->width*4,0,0,0};
            if(sws_scale(cpu_sws,f->data,f->linesize,0,f->height,dst,stride)!=f->height){cpu_pixels.clear();g_frame_ready=false;return;}
            g_vid_w=VW=CROPW=f->width; g_vid_h=VH=CROPH=f->height;
            ++sysmem_samples;++decoded;new_video=true;
            if(!o.nopresent)present_now();return;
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
            g_vid_w = CROPW;   // relative mode: client pixels -> picture pixels
            g_vid_h = CROPH;
            printf("picture %dx%d (surface %dx%d)\n", CROPW, CROPH, TEXW, TEXH);
            // A display switch changes the stream size; re-assert the window geometry so the
            // swapchain is rebuilt against the current client area, not the previous stream's.
            if (!o.nopresent && hwnd && !g_minimized) {
                RECT cr{};
                if (GetClientRect(hwnd, &cr) && cr.right > 0 && cr.bottom > 0)
                    PostMessageW(hwnd, WM_SIZE, SIZE_RESTORED, MAKELPARAM(cr.right, cr.bottom));
            }
        }
        bool tone_done = false;
        bool want_hdr = (td.Format == DXGI_FORMAT_P010) && hdr_display && !getenv("RTC_NO_HDR_OUTPUT");
        if (want_hdr != hdr_output) {
            hdr_output = want_hdr;
            sc_format = hdr_output ? DXGI_FORMAT_R10G10B10A2_UNORM : DXGI_FORMAT_B8G8R8A8_UNORM;
            printf("hdr output: %s (swapchain fmt=%u)\n", hdr_output ? "on" : "off", (unsigned)sc_format);
            fflush(stdout);
            if (!o.nopresent && hwnd) {
                RECT cr{};
                if (GetClientRect(hwnd, &cr) && cr.right > 0 && cr.bottom > 0) {
                    g_resize_w = cr.right; g_resize_h = cr.bottom; g_resize_req = true;
                }
            }
        }
        if (td.Format == DXGI_FORMAT_P010) {
            ID3D11Texture2D* tm = tonemap.convert(tex, sub, TEXW, TEXH, 240.0f, hdr_output);
            if (tm) {
                latest_tex.reset();
                latest_tex.p = tm;
                latest_tex.p->AddRef();
                latest_sub = 0;
                latest_bgra = true;
                tone_done = true;
            } else {
                printf("tonemap: P010 frame could not be converted\n");
            }
        }
        if (tone_done) {
            // handled above: latest_tex is now the SDR BGRA surface
        } else if (use_snap) {
            latest_bgra = false;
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
            latest_bgra = false;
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
        // Statistics key: the AU we fed for this frame. The decoder may hand back
        // AV_NOPTS_VALUE or its own numbering, and keying on that never matched.
        uint64_t stat_pts = latest_pts;
        if (!fed_order.empty()) {
            stat_pts = fed_order.front();
            fed_order.pop_front();
        }
        decoded++;
        new_video = true;
        const auto decode_done = clk::now();   // this frame is out of the decoder
        const bool fresh_frame = true;   // present_now() clears new_video before we get here
        if (!o.nopresent) present_now();
        // The wall stamp belongs to the frame being presented, which is latest_pts, not
        // whatever AU happened to be popped this iteration: pending is cleared once it is
        // fed to the decoder, so reading pending.wall_us here measured nothing.
        if (fresh_frame) if (auto wit = fed_wall.find(stat_pts); wit != fed_wall.end()) {
            // Five parts, each timed on the machine that owns it, so a wrong wall clock on
            // either side cannot move the number: host capture->packet, host packet->socket,
            // half the round trip, our arrival->decoded, our decoded->on screen.
            const double enc_ms = (double)wit->second / 1000.0;
            double queue_ms = 0.0;
            if (auto q = fed_queue.find(stat_pts); q != fed_queue.end()) {
                queue_ms = (double)q->second / 1000.0;
                fed_queue.erase(q);
            }
            const double net_ms = g_hud_rtt_ms > 0.0 ? g_hud_rtt_ms / 2.0 : 0.0;
            clk::time_point arrive = latest_arrive;
            if (auto at = fed_arrive.find(stat_pts); at != fed_arrive.end()) {
                arrive = at->second;
                fed_arrive.erase(at);
            }
            const double dec_ms = ms_between(arrive, decode_done);
            const double show_ms = ms_between(decode_done, clk::now());
            const double rel = enc_ms + queue_ms + net_ms + dec_ms + show_ms;
            if (rel >= 0.0 && rel < 5000.0) {
                g_hud_raw_last = rel;
                present_age.push_back(rel);
                all_present_age.push_back(rel);
                g_hud_ages.push_back({ms_between(g_hud_start, clk::now()), rel, enc_ms,
                                      queue_ms, net_ms, dec_ms, show_ms});
                while (g_hud_ages.size() > 900) g_hud_ages.pop_front();
                if (present_age.size() >= 30) {
                    std::vector<double> v = present_age;
                    std::sort(v.begin(), v.end());
                    printf("age-at-present p50=%.1f ms (enc %.1f queue %.1f net %.1f dec %.1f show %.1f)\n",
                           v[v.size() / 2], enc_ms, queue_ms, net_ms, dec_ms, show_ms);
                    fflush(stdout);
                    present_age.clear();
                }
            }
        }
    };

        auto udp_last_ok = clk::now();
    long long udp_last_count = src.udp_frames_ok.load();
    while (!g_quit) {
        if (!o.udp.empty() && !src.udp_fallback.load() && !o.url.empty()) {
            long long oc = src.udp_frames_ok.load();
            if (oc != udp_last_count) { udp_last_count = oc; udp_last_ok = clk::now(); }
            else if (ms_between(udp_last_ok, clk::now()) > 4000.0) {
                switch_to_http();
                udp_last_ok = clk::now();
            }
        }
        loop_iters++;
        pump_messages();
        if (g_quit) break;
        rel_flush();   // game mode: one `r dx dy` per frame, not per mouse message
        pos_flush();   // absolute mode: one `p x y` per frame, not per mouse message
        {   // cheap: only repositions when the window moved or was resized
            RECT client{};
            GetClientRect(hwnd, &client);
            g_hud.follow(client, g_hud_on);
        }
        if (dock && WaitForSingleObject(dock, 0) != WAIT_TIMEOUT) break;
        win_key_hook_update();
        input_keepalive();   // idle is not death: the host closes silent sinks
        {   // Stats panel: one refresh per second, always drawn over the picture itself.
            if (g_hud_start == clk::time_point{}) {
                g_hud_start = clk::now();
                g_hud_tick = 0.0;
                g_hud_bytes_base = src.bytes;
            }
            const double t_ms = ms_between(g_hud_start, clk::now());
            if (t_ms >= g_hud_tick) {
                const double span = g_hud_tick == 0.0 ? 1000.0 : (t_ms - (g_hud_tick - 1000.0));
                HudMetrics hm;
                hm.seconds = t_ms / 1000.0;
                hm.transport = o.udp.empty() ? L"TCP LAN" : (src.udp_fallback.load() ? L"TCP 回退" : L"UDP LAN");
                hm.codec = want_hevc ? L"HEVC" : L"H264";
                hm.fps = g_hud_presents * 1000.0 / (span > 1.0 ? span : 1000.0);
                const long long got = src.bytes - g_hud_bytes_base;
                hm.kbps = got * 8.0 / (span > 1.0 ? span : 1000.0);
                hm.rtt_ms = g_hud_rtt_ms;
                hm.width = dec ? dec->width : 0;
                hm.height = dec ? dec->height : 0;
                // A still desktop emits about one frame per second, and such a frame really
                // did wait in the encoder until the next one arrived. Showing that as the
                // frame latency reads like a fault, so only refresh the figures while the
                // stream is busy and hold the last live ones otherwise.
                while (!g_hud_ages.empty() && t_ms - g_hud_ages.front().t > 3000.0)
                    g_hud_ages.pop_front();
                const size_t n_samples = g_hud_ages.size();
                // Idle/static frames wait ~500 ms in the encoder for the next desktop change;
                // updating the HUD from them makes a healthy link look like 500 ms latency.
                // Only sample while the stream is active; otherwise keep the last live values.
                if (n_samples >= 5 && hm.fps >= 10.0) {
                    std::vector<double> v[6];
                    for (auto& a : g_hud_ages) {
                        v[0].push_back(a.total);
                        v[1].push_back(a.enc);
                        v[2].push_back(a.queue);
                        v[3].push_back(a.net);
                        v[4].push_back(a.dec);
                        v[5].push_back(a.show);
                    }
                    double med[6];
                    for (int i = 0; i < 6; ++i) {
                        std::sort(v[i].begin(), v[i].end());
                        med[i] = v[i][v[i].size() / 2];
                    }
                    g_hud_frame_ms = med[0];
                    for (int i = 1; i < 6; ++i) g_hud_parts[i - 1] = med[i];
                }
                hm.frame_ms = g_hud_frame_ms;
                hm.enc_ms = g_hud_parts[0];
                hm.queue_ms = g_hud_parts[1];
                hm.net_ms = g_hud_parts[2];
                hm.dec_ms = g_hud_parts[3];
                hm.show_ms = g_hud_parts[4];
                {
                    static long long prev_e = 0, prev_ok = 0;
                    long long ce = src.udp_frags_expected.load();
                    long long cok = src.udp_frags_ok.load();
                    if (!o.udp.empty() && ce > prev_e) {
                        hm.loss_pct = 100.0 * (double)((ce - prev_e) - (cok - prev_ok)) /
                                          (double)(ce - prev_e);
                        if (hm.loss_pct < 0.0) hm.loss_pct = 0.0;
                    } else {
                        hm.loss_pct = (g_lost_frames + g_seen_frames) > 0
                                          ? 100.0 * (double)g_lost_frames /
                                                (double)(g_lost_frames + g_seen_frames)
                                          : 0.0;
                    }
                    prev_e = ce; prev_ok = cok;
                }
                if (!o.udp.empty() && got > 0) ctrl_adaptive_tick(hm.loss_pct, hm.rtt_ms, g_udp_queue_ms.load(), g_udp_est_kbps.load());
                g_lost_frames = 0;
                g_seen_frames = 0;
                // Anchor to the window's own corner, not to the letterboxed picture: the
                // panel belongs to the remote window, wherever the video happens to sit.
                RECT client{};
                GetClientRect(hwnd, &client);
                printf("hud: rtt=%.1f ms frm=%.1f (enc %.1f q %.1f net %.1f dec %.1f show %.1f) "
                       "fps=%.0f kbps=%.0f loss=%.2f%% samples=%d\n",
                       hm.rtt_ms, hm.frame_ms, hm.enc_ms, hm.queue_ms, hm.net_ms, hm.dec_ms,
                       hm.show_ms, hm.fps, hm.kbps, hm.loss_pct, (int)n_samples);
                fflush(stdout);
                g_hud.update(hm, client, g_hud_on);
                g_hud.follow(client, g_hud_on);
                g_hud_presents = 0;
                g_hud_bytes_base = src.bytes;
                g_hud_tick = t_ms + 1000.0;
                hud_ping();
            }
        }
        // self-healing engage: the window can become the foreground one without a WM_SETFOCUS we
        // see (topmost window activated by someone else), so retry cheaply instead of trusting it
        if (g_mouse_rel && !g_rel_live && g_wnd && GetForegroundWindow() == g_wnd) rel_enter();
        if (ms_between(t_start, clk::now()) > o.seconds * 1000.0) break;

        // A reader that reconnected (new UDP epoch or new HTTP stream) leaves the decoder full
        // of references that no longer exist: drop that state and start again on a keyframe.
        // The window, swapchain and video processor are untouched.
        int gen_now = src.gen.load();
        if (gen_now != seen_gen) {
            reverse_clear();
            seen_gen = gen_now;
            g_frame_ready = false;
            g_wait_generation = false;
            latest_tex.reset();cpu_pixels.clear();
            avcodec_flush_buffers(dec);
            got_first_idr = false;
            wait_keyframe = false;
            have_pending = false;
            pending.data.clear();
            fed_wall.clear();   // pts restarts with the sender's run, old stamps mean nothing now
            last_pts = 0;
            { char ts2[32]; udp_stamp(ts2, sizeof(ts2));
              printf("[%s] stream: generation %d, decoder flushed, waiting for a keyframe\n", ts2, gen_now); }
            // the streamer came back with its default pointer state: re-assert our cursor mode
            if (!g_control_addr.empty()) {
                bool want = want_baked_cursor();
                std::thread([want] { host_set_pointer(want); }).detach();
            }
            // ... and its default acceleration: a reconnected host has to be told again
            if (g_rel_live) input_send("g 1\n");
            fflush(stdout);
        }

        reverse_poll(src.gen, seen_gen, dock);
        if (g_quit) break;

        // Decoder codec follows the stream: hosts encode SDR displays as H.264 and HDR10
        // displays as HEVC Main10. Reopen the decoder/parser when the stream says so.
        {
            int cnow = src.codec.load();
            if (cnow != (want_hevc ? 1 : 0)) {
                want_hevc = cnow != 0;
                bool keep_pending = have_pending && au_has_idr(pending.data, want_hevc);
                got_first_idr = keep_pending;
                wait_keyframe = !keep_pending;
                if (!keep_pending) { have_pending = false; pending.data.clear(); }
                latest_tex.reset();
                cpu_pixels.clear();
                avcodec_free_context(&dec);
                software = !hwref;
                if (!open_decoder(software)) {
                    if (software || !open_decoder(true)) { g_quit = true; break; }
                    software = true;
                }
                if (!open_parser()) { g_quit = true; break; }
                printf("decoder switched to %s (%s)\n", want_hevc ? "HEVC Main10" : "H.264",
                       software ? "CPU" : "D3D11VA");
                fflush(stdout);
                if (last_idr_req == clk::time_point() || ms_between(last_idr_req, clk::now()) > 500.0) {
                    if (request_idr(o.url)) { last_idr_req = clk::now(); idr_requests++; }
                }
            }
        }

        // 1. feed every access unit that is already waiting (bounded), so presenting cannot
        // throttle decoding; the loop presents once per iteration with the newest picture
        int fed = 0;
        int want = (int)src.depth();
        if (want < 1) want = 1;
        if (want > 4) want = 4;
        t_src_depth.push_back((double)src.depth());
        while (fed < want) {
            if (!have_pending) {
                auto ask_idr = [&]() {
                    if (last_idr_req == clk::time_point() ||
                        ms_between(last_idr_req, clk::now()) > 500.0) {
                        if (request_idr(o.url)) { last_idr_req = clk::now(); idr_requests++; }
                        else idr_unsupported = true;
                    }
                };
                if (wait_keyframe) {
                    // A previous skip discarded P frames: never feed anything but an IDR again.
                    bool found = false;
                    while (src.pop(pending)) {
                        if (au_has_idr(pending.data, want_hevc)) { found = true; break; }
                        dropped_au++;
                    }
                    if (!found) { ask_idr(); feed_empty++; break; }
                    wait_keyframe = false;
                    got_first_idr = true;
                    have_pending = true;
                } else {
                    // Behind real time? Ask the encoder for a keyframe and jump straight to it.
                    // Discarding plain P frames breaks every later reference, an IDR does not.
                    long long depth_now = (long long)src.depth();
                    double head_age_now = 0.0;
                    {
                        std::lock_guard<std::mutex> lk(src.m);
                        if (!src.q.empty()) head_age_now = ms_between(src.q.front().at, clk::now());
                    }
                    bool from_skip = false;
                    if (!got_first_idr || depth_now > 60 || head_age_now > 250.0) {
                        // behind (or nothing decoded yet): jump to the next keyframe
                        while (src.pop(pending)) {
                            if (au_has_idr(pending.data, want_hevc)) {
                                from_skip = true;
                                got_first_idr = true;
                                break;
                            }
                            dropped_au++;
                        }
                        if (!from_skip) {
                            wait_keyframe = true;
                            ask_idr();
                            feed_empty++;
                            break;
                        }
                    }
                    if (!from_skip && !src.pop(pending)) {
                        feed_empty++;
                        break;
                    }
                    have_pending = true;
                    if (au_has_idr(pending.data, want_hevc)) got_first_idr = true;
                }
            }
            // one access unit in -> one packet out, pts = the AU's own pts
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
            fed_wall[pending.pts] = pending.encode_us;
            fed_queue[pending.pts] = pending.queue_us;
            fed_arrive[pending.pts] = clk::now();
            if (fed_arrive.size() > 600) fed_arrive.erase(fed_arrive.begin());
            fed_order.push_back(pending.pts);
            while (fed_order.size() > 600) fed_order.pop_front();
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
                    if(!software && !decoded && ++decode_errors>=2)g_need_cpu=true;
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
            if(g_need_cpu && !software){
                g_need_cpu=false;g_frame_ready=g_drop_geometry_ready=false;g_dst={};
                for(auto& x:rtv)x.reset();for(auto& x:ovs)x.reset();sc3.reset();sc.reset();latest_tex.reset();
                if(!open_decoder(true)){g_quit=true;break;}
                software=true;got_first_idr=false;request_idr(o.url);
            }
            t_recv.push_back(ms_between(tr0, clk::now()));
            if (rr != AVERROR(EAGAIN) && rr != AVERROR_EOF) printf("avcodec_receive_frame -> %d\n", rr);
        }

        if (!o.nopresent && !g_minimized && (g_resize_req ||
            ((latest_tex || !cpu_pixels.empty()) && (new_video || g_mouse_dirty || (!software && remote_changed()))))) present_now();
        else if (fed == 0) {
            ++wait_idle;
            // push() notifies this condition after adding an AU. Check under
            // the same lock to avoid missing a frame between pop and wait.
            // Bound the wait to keep window and cursor messages responsive.
            std::unique_lock<std::mutex> hold(src.m);
            src.cv.wait_for(hold, std::chrono::milliseconds(2), [&] { return !src.q.empty(); });
        }
    }

    g_cpu_active=false;g_cpu_paint=nullptr;
    g_redraw_sizing = nullptr;
    src.stop_udp = true;
    g_hs_stop = true;
    if (!o.udp.empty() && reader.joinable()) reader.join();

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
    line("picture-age", all_pic_age);
    line("age-at-present", all_present_age);
    line("decode_recv+hand", t_recv);
    line("cursor move->onscreen", g_cursor_lat);
    if (!o.nopresent) {
        printf("cursor: moves=%lld presents=%lld without_new_video=%lld\n", g_cursor_moves, g_cursor_presents,
               g_cursor_without_new_video);
        // Tear-free argument: one present per refresh interval, no present that failed to land on a vblank.
        printf("GetFrameStatistics hr=0x%08lX samples=%lld  presents_seen=%lld  refreshes_elapsed=%lld  max_presents_per_refresh=%d\n",
               (unsigned long)fs_hr, fs_samples, fs_present_sum, fs_refresh_sum, fs_max_ppr);
    }
    printf("cpu: %.0f ms over %.2f s = %.2f%% of one core\n", cpu_ms, wall, cpu_pct);
    if (!g_hc_addr.empty()) {
        printf("cursor: channel %s  shapes=%lld defaults=%lld pos_pkts=%lld connects=%lld reconnects=%lld\n",
               g_hc_addr.c_str(), g_hs_shapes, g_hs_defaults, g_hs_pos_pkts, g_hs_connects,
               g_hs_reconnects);
        printf("cursor: drawn-vs-real p50=%.2f px p95=%.2f px n=%zu  (0 = drawn at the local pointer)\n",
               pct(g_drawn_diff, 0.5), pct(g_drawn_diff, 0.95), g_drawn_diff.size());
        printf("cursor: pos-packet age p50=%.1f ms p95=%.1f ms; shape arrival->first draw p50=%.1f ms p95=%.1f ms n=%zu\n",
               pct(g_pos_age, 0.5), pct(g_pos_age, 0.95), pct(g_shape_lat, 0.5), pct(g_shape_lat, 0.95),
               g_shape_lat.size());
        printf("cursor: drift checks=%lld corrections=%lld, host-shape draws=%lld\n", g_drift_checks,
               g_drift_corrections, g_sprite_draws);
    }
    if (g_in != INVALID_SOCKET) printf("input events sent: %lld\n", g_in_events);
    printf("game mouse: moves=%lld flushes=%lld live=%d\n", g_rel_moves, g_rel_events_sent, (int)g_rel_live);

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
        stats("picture_age_ms", all_pic_age, false);
        stats("age_at_present_ms", all_present_age, false);
        stats("present_gap_ms", t_present_gap, false);
        stats("cursor_lat_ms", g_cursor_lat, true);
        if (!g_hc_addr.empty()) {
            fprintf(jf,
                    ",\n \"cursor_host\":{\"shapes\":%lld,\"defaults\":%lld,\"pos_pkts\":%lld,"
                    "\"connects\":%lld,\"reconnects\":%lld,\"drift_checks\":%lld,"
                    "\"drift_corrections\":%lld,\"sprite_draws\":%lld,"
                    "\"drawn_diff_px\":{\"p50\":%.3f,\"p95\":%.3f,\"n\":%zu},"
                    "\"pos_age_ms\":{\"p50\":%.3f,\"p95\":%.3f,\"n\":%zu},"
                    "\"shape_lat_ms\":{\"p50\":%.3f,\"p95\":%.3f,\"n\":%zu}}",
                    g_hs_shapes, g_hs_defaults, g_hs_pos_pkts, g_hs_connects, g_hs_reconnects,
                    g_drift_checks, g_drift_corrections, g_sprite_draws, pct(g_drawn_diff, 0.5),
                    pct(g_drawn_diff, 0.95), g_drawn_diff.size(), pct(g_pos_age, 0.5),
                    pct(g_pos_age, 0.95), g_pos_age.size(), pct(g_shape_lat, 0.5),
                    pct(g_shape_lat, 0.95), g_shape_lat.size());
        }
        fprintf(jf,
                ",\n \"cursor\":{\"moves\":%lld,\"presents\":%lld,\"without_new_video\":%lld},\n "
                "\"cpu_ms\":%.1f,\n \"cpu_pct_one_core\":%.2f,\n "
                "\"last_present_count\":%u,\n \"framestats\":{\"hr\":%ld,\"samples\":%lld,\"presents\":%lld,\"refreshes\":%lld,\"max_presents_per_refresh\":%d}\n}\n",
                g_cursor_moves, g_cursor_presents, g_cursor_without_new_video, cpu_ms, cpu_pct, last_present_count, (long)fs_hr,
                fs_samples, fs_present_sum, fs_refresh_sum, fs_max_ppr);
        fclose(jf);
        printf("json -> %s\n", o.json.c_str());
    }

    while (!held_frames.empty()) {
        av_frame_free(&held_frames.front());
        held_frames.pop_front();
    }
    sws_freeContext(cpu_sws);
    av_frame_free(&fr);
    av_packet_free(&pkt);
    av_parser_close(parser);
    avcodec_free_context(&dec);
    av_buffer_unref(&hwref);
    reverse_clear();
    if (SUCCEEDED(com_init)) CoUninitialize();
    g_hs_stop = true;
    g_hud.destroy();
    if (echo_reader.joinable()) echo_reader.detach();
    if (cursor_reader.joinable()) cursor_reader.join();
    for (auto& kv : g_cur_map)
        if (kv.second) DestroyIcon((HICON)kv.second);
    g_cur_map.clear();
    if (reader.joinable()) reader.join();
    if (hwnd) DestroyWindow(hwnd);
    return 0;
}
