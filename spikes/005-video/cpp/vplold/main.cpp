// S2.3 spike: NV12 D3D11 texture -> Intel oneVPL (libvpl 2.x) in-process H.264 encode.
// No CPU pixel copy on the hot path: DXGI dup -> CopyResource -> VideoProcessorBlt -> NV12
// texture owned by our mfxFrameAllocator -> MFXVideoENCODE_EncodeFrameAsync -> Annex B.
#define ONEVPL_EXPERIMENTAL  // mfxMemoryInterface / mfxSurfaceD3D11Tex2D live behind this
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <d3d11.h>
#include <d3d10.h>
#include <dxgi1_2.h>
#include <chrono>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <string>
#include <vector>
#include <algorithm>
#include <thread>
#include <mutex>
#include <condition_variable>
#include <deque>
#include <map>

#include <vpl/mfx.h>
#include <vpl/mfxmemory.h>

// ---------------------------------------------------------------- oneVPL API (loaded by hand)
typedef mfxLoader(MFX_CDECL* PFN_MFXLoad)(void);
typedef void(MFX_CDECL* PFN_MFXUnload)(mfxLoader);
typedef mfxConfig(MFX_CDECL* PFN_MFXCreateConfig)(mfxLoader);
typedef mfxStatus(MFX_CDECL* PFN_MFXSetConfigFilterProperty)(mfxConfig, const mfxU8*, mfxVariant);
typedef mfxStatus(MFX_CDECL* PFN_MFXCreateSession)(mfxLoader, mfxU32, mfxSession*);
typedef mfxStatus(MFX_CDECL* PFN_MFXClose)(mfxSession);
typedef mfxStatus(MFX_CDECL* PFN_MFXQueryVersion)(mfxSession, mfxVersion*);
typedef mfxStatus(MFX_CDECL* PFN_MFXVideoCORE_SetHandle)(mfxSession, mfxHandleType, mfxHDL);
typedef mfxStatus(MFX_CDECL* PFN_MFXVideoCORE_SetFrameAllocator)(mfxSession, mfxFrameAllocator*);
typedef mfxStatus(MFX_CDECL* PFN_MFXVideoCORE_SyncOperation)(mfxSession, mfxSyncPoint, mfxU32);
typedef mfxStatus(MFX_CDECL* PFN_MFXVideoENCODE_Query)(mfxSession, mfxVideoParam*, mfxVideoParam*);
typedef mfxStatus(MFX_CDECL* PFN_MFXVideoENCODE_QueryIOSurf)(mfxSession, mfxVideoParam*, mfxFrameAllocRequest*);
typedef mfxStatus(MFX_CDECL* PFN_MFXVideoENCODE_Init)(mfxSession, mfxVideoParam*);
typedef mfxStatus(MFX_CDECL* PFN_MFXVideoENCODE_EncodeFrameAsync)(mfxSession, mfxEncodeCtrl*, mfxFrameSurface1*,
                                                                  mfxBitstream*, mfxSyncPoint*);
typedef mfxStatus(MFX_CDECL* PFN_MFXVideoENCODE_Close)(mfxSession);
typedef mfxStatus(MFX_CDECL* PFN_MFXVideoCORE_GetHandle)(mfxSession, mfxHandleType, mfxHDL*);
typedef mfxStatus(MFX_CDECL* PFN_MFXEnumImplementations)(mfxLoader, mfxU32, mfxImplCapsDeliveryFormat, mfxHDL*);
typedef mfxStatus(MFX_CDECL* PFN_MFXDispReleaseImplDescription)(mfxLoader, mfxHDL);
typedef mfxStatus(MFX_CDECL* PFN_MFXMemory_GetSurfaceForEncode)(mfxSession, mfxFrameSurface1**);

static PFN_MFXLoad p_MFXLoad;
static PFN_MFXUnload p_MFXUnload;
static PFN_MFXCreateConfig p_MFXCreateConfig;
static PFN_MFXSetConfigFilterProperty p_MFXSetConfigFilterProperty;
static PFN_MFXCreateSession p_MFXCreateSession;
static PFN_MFXClose p_MFXClose;
static PFN_MFXQueryVersion p_MFXQueryVersion;
static PFN_MFXVideoCORE_SetHandle p_MFXVideoCORE_SetHandle;
static PFN_MFXVideoCORE_SetFrameAllocator p_MFXVideoCORE_SetFrameAllocator;
static PFN_MFXVideoCORE_SyncOperation p_MFXVideoCORE_SyncOperation;
static PFN_MFXVideoENCODE_Query p_MFXVideoENCODE_Query;
static PFN_MFXVideoENCODE_QueryIOSurf p_MFXVideoENCODE_QueryIOSurf;
static PFN_MFXVideoENCODE_Init p_MFXVideoENCODE_Init;
static PFN_MFXVideoENCODE_EncodeFrameAsync p_MFXVideoENCODE_EncodeFrameAsync;
static PFN_MFXVideoENCODE_Close p_MFXVideoENCODE_Close;
static PFN_MFXMemory_GetSurfaceForEncode p_MFXMemory_GetSurfaceForEncode;
static PFN_MFXVideoCORE_GetHandle p_MFXVideoCORE_GetHandle;
static PFN_MFXEnumImplementations p_MFXEnumImplementations;
static PFN_MFXDispReleaseImplDescription p_MFXDispReleaseImplDescription;

template <typename T>
static void need(HMODULE m, T& fn, const char* name) {
    fn = (T)GetProcAddress(m, name);
    if (!fn) {
        printf("FATAL: libvpl.dll missing export %s\n", name);
        exit(2);
    }
}

static bool LoadVpl() {
    HMODULE m = LoadLibraryW(L"libvpl.dll");
    if (!m) m = LoadLibraryW(L"libmfxhw64.dll");  // never expected, keeps error readable
    if (!m) {
        printf("FATAL: cannot load libvpl.dll (err %lu)\n", GetLastError());
        return false;
    }
    need(m, p_MFXLoad, "MFXLoad");
    need(m, p_MFXUnload, "MFXUnload");
    need(m, p_MFXCreateConfig, "MFXCreateConfig");
    need(m, p_MFXSetConfigFilterProperty, "MFXSetConfigFilterProperty");
    need(m, p_MFXCreateSession, "MFXCreateSession");
    need(m, p_MFXClose, "MFXClose");
    need(m, p_MFXQueryVersion, "MFXQueryVersion");
    need(m, p_MFXVideoCORE_SetHandle, "MFXVideoCORE_SetHandle");
    need(m, p_MFXVideoCORE_SetFrameAllocator, "MFXVideoCORE_SetFrameAllocator");
    need(m, p_MFXVideoCORE_SyncOperation, "MFXVideoCORE_SyncOperation");
    need(m, p_MFXVideoENCODE_Query, "MFXVideoENCODE_Query");
    need(m, p_MFXVideoENCODE_QueryIOSurf, "MFXVideoENCODE_QueryIOSurf");
    need(m, p_MFXVideoENCODE_Init, "MFXVideoENCODE_Init");
    need(m, p_MFXVideoENCODE_EncodeFrameAsync, "MFXVideoENCODE_EncodeFrameAsync");
    need(m, p_MFXVideoENCODE_Close, "MFXVideoENCODE_Close");
    need(m, p_MFXMemory_GetSurfaceForEncode, "MFXMemory_GetSurfaceForEncode");
    need(m, p_MFXVideoCORE_GetHandle, "MFXVideoCORE_GetHandle");
    need(m, p_MFXEnumImplementations, "MFXEnumImplementations");
    need(m, p_MFXDispReleaseImplDescription, "MFXDispReleaseImplDescription");
    return true;
}

// ---------------------------------------------------------------- helpers
using clk = std::chrono::steady_clock;
static double ms_since(clk::time_point t0) {
    return std::chrono::duration<double, std::milli>(clk::now() - t0).count();
}
static double pct(std::vector<double>& v, double p) {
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
    T** operator&() { return &p; }
    T* operator->() const { return p; }
    T* get() const { return p; }
    explicit operator bool() const { return p != nullptr; }
};

static const char* sts_name(mfxStatus s) {
    switch (s) {
        case MFX_ERR_NONE: return "NONE";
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
        case MFX_ERR_UNDEFINED_BEHAVIOR: return "UNDEFINED_BEHAVIOR";
        case MFX_ERR_DEVICE_FAILED: return "DEVICE_FAILED";
        case MFX_WRN_IN_EXECUTION: return "WRN_IN_EXECUTION";
        case MFX_WRN_DEVICE_BUSY: return "WRN_DEVICE_BUSY";
        case MFX_WRN_VIDEO_PARAM_CHANGED: return "WRN_VIDEO_PARAM_CHANGED";
        case MFX_WRN_PARTIAL_ACCELERATION: return "WRN_PARTIAL_ACCELERATION";
        case MFX_WRN_INCOMPATIBLE_VIDEO_PARAM: return "WRN_INCOMPATIBLE_VIDEO_PARAM";
        case MFX_WRN_VALUE_NOT_CHANGED: return "WRN_VALUE_NOT_CHANGED";
        default: return "?";
    }
}

// ---------------------------------------------------------------- D3D11 allocator for encoder surfaces
struct EncAlloc {
    ID3D11Device* dev = nullptr;
    UINT bindFlags = 0;
    UINT miscFlags = 0;
    struct Pool {
        std::vector<ID3D11Texture2D*> tex;
        std::vector<mfxMemId> mids;
    };
    std::vector<Pool*> pools;

    static mfxStatus MFX_CDECL Alloc(mfxHDL pthis, mfxFrameAllocRequest* req, mfxFrameAllocResponse* resp) {
        auto* a = (EncAlloc*)pthis;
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
            d.BindFlags = a->bindFlags;
            d.MiscFlags = a->miscFlags;
            ID3D11Texture2D* tex = nullptr;
            HRESULT hr = a->dev->CreateTexture2D(&d, nullptr, &tex);
            if (FAILED(hr)) {
                printf("alloc: CreateTexture2D NV12 %ux%u bind=0x%X misc=0x%X failed hr=0x%08lX\n",
                       d.Width, d.Height, d.BindFlags, d.MiscFlags, (unsigned long)hr);
                // retry minimal bind so we can still see the encoder work
                d.BindFlags = D3D11_BIND_RENDER_TARGET;
                d.MiscFlags = 0;
                hr = a->dev->CreateTexture2D(&d, nullptr, &tex);
                printf("alloc: retry bind=RENDER_TARGET hr=0x%08lX\n", (unsigned long)hr);
                if (FAILED(hr)) return MFX_ERR_MEMORY_ALLOC;
            }
            pool->tex.push_back(tex);
            pool->mids.push_back((mfxMemId)tex);
        }
        a->pools.push_back(pool);
        resp->mids = pool->mids.data();
        resp->NumFrameActual = (mfxU16)pool->tex.size();
        resp->mids = pool->mids.data();
        return MFX_ERR_NONE;
    }
    static mfxStatus MFX_CDECL Lock(mfxHDL, mfxMemId mid, mfxFrameData* ptr) {
        ptr->MemId = mid;
        ptr->Pitch = 0;  // video memory: pitch is the texture's business, not ours
        return MFX_ERR_NONE;
    }
    static mfxStatus MFX_CDECL Unlock(mfxHDL, mfxMemId, mfxFrameData*) { return MFX_ERR_NONE; }
    // the runtime asks the allocator for the real D3D11 texture by memid; without this it
    // has no way to interpret our memid and every EncodeFrameAsync fails with DEVICE_FAILED
    static mfxStatus MFX_CDECL GetHDL(mfxHDL, mfxMemId mid, mfxHDL* handle) {
        *handle = (mfxHDL)mid;
        return MFX_ERR_NONE;
    }
    static mfxStatus MFX_CDECL FreeCB(mfxHDL pthis, mfxFrameAllocResponse* resp) {
        auto* a = (EncAlloc*)pthis;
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

// ---------------------------------------------------------------- capture (DXGI duplication)
struct Duplicator {
    Com<IDXGIOutputDuplication> dup;
    Com<ID3D11Texture2D> acquired;
    LONGLONG present = 0; UINT accumulated = 0;

    bool init(ID3D11Device* dev, Com<IDXGIAdapter1>& adapter, int out_index) {
        Com<IDXGIOutput> out;
        if (FAILED(adapter->EnumOutputs(out_index, &out))) {
            printf("dup: EnumOutputs(%d) failed\n", out_index);
            return false;
        }
        DXGI_OUTPUT_DESC desc{}; if (SUCCEEDED(out->GetDesc(&desc))) printf("DXGI rect=%ld,%ld,%ld,%ld device=%ls\n",desc.DesktopCoordinates.left,desc.DesktopCoordinates.top,desc.DesktopCoordinates.right,desc.DesktopCoordinates.bottom,desc.DeviceName);
        Com<IDXGIOutput1> out1;
        if (FAILED(out->QueryInterface(__uuidof(IDXGIOutput1), (void**)&out1)) || !out1) {
            printf("dup: QI IDXGIOutput1 failed\n");
            return false;
        }
        HRESULT hr = out1->DuplicateOutput(dev, &dup);
        if (FAILED(hr)) {
            printf("dup: DuplicateOutput failed hr=0x%08lX\n", (unsigned long)hr);
            return false;
        }
        return true;
    }
    // returns 1 = new frame in `tex`, 0 = no new frame, -1 = error.
    // The frame stays acquired until release() — DXGI only guarantees the surface
    // contents between AcquireNextFrame and ReleaseFrame.
    int acquire(ID3D11Texture2D** tex, UINT timeout_ms) {
        DXGI_OUTDUPL_FRAME_INFO info = {};
        Com<IDXGIResource> res;
        if (acquired) acquired.reset();
        *tex = nullptr;
        HRESULT hr = dup->AcquireNextFrame(timeout_ms, &info, &res);
        if (hr == DXGI_ERROR_WAIT_TIMEOUT) return 0;
        if (FAILED(hr)) {
            printf("dup: AcquireNextFrame hr=0x%08lX\n", (unsigned long)hr);
            return -1;
        }
        present = info.LastPresentTime.QuadPart; accumulated = info.AccumulatedFrames;
                if (!present) { dup->ReleaseFrame(); return 0; }
                if (FAILED(res->QueryInterface(__uuidof(ID3D11Texture2D), (void**)&acquired))) {
                    dup->ReleaseFrame(); return -1;
                }
        *tex = acquired.get();
        return 1;
    }
    void release() {
        if (dup) dup->ReleaseFrame();
        acquired.reset();
    }
};

// ---------------------------------------------------------------- main
struct Opts {
    double seconds = 8.0;
    bool paced = true, threaded = false;
    int queue = 2, delay_ms = 0;
    bool pattern = false;
    int async = 4;
    UINT bind = D3D11_BIND_RENDER_TARGET | D3D11_BIND_VIDEO_ENCODER;
    UINT misc = 0;
    const char* out = "out/s23.h264";
    int output_index = 0;
    int kbps = 15000;
    int gop = 120;
    bool debug = false;
    bool probe_internal = false;
    bool internal = false;
    bool with_allocator = true;  // required: GetHDL is how the runtime gets the texture
    bool sysmem = false;
    bool lowpower = true;
    int import_mode = 0;  // 0=plain surfaces, 1=import auto, 2=import shared
    bool enum_impls = false;
};

#include <io.h>
#include <fcntl.h>
#include "threaded.hpp"

static UINT parse_bind(const std::string& s) {
    if (s == "rt") return D3D11_BIND_RENDER_TARGET;
    if (s == "rtve") return D3D11_BIND_RENDER_TARGET | D3D11_BIND_VIDEO_ENCODER;
    if (s == "rtvesr") return D3D11_BIND_RENDER_TARGET | D3D11_BIND_VIDEO_ENCODER | D3D11_BIND_SHADER_RESOURCE;
    if (s == "rtdecve") return D3D11_BIND_RENDER_TARGET | D3D11_BIND_DECODER | D3D11_BIND_VIDEO_ENCODER;
    return (UINT)strtoul(s.c_str(), nullptr, 0);
}

int main(int argc, char** argv) {
    Opts o;
    for (int i = 1; i < argc; i++) {
        std::string a = argv[i];
        auto next = [&]() { if (++i >= argc) { fprintf(stderr,"missing value for %s\n",a.c_str()); exit(1); } return std::string(argv[i]); };
        if (a == "--seconds") o.seconds = atof(next().c_str());
        else if (a == "--threaded") o.threaded = true;
        else if (a == "--queue") o.queue = atoi(next().c_str());
        else if (a == "--encode-delay-ms") o.delay_ms = atoi(next().c_str());
        else if (a == "--unpaced") o.paced = false;
        else if (a == "--pattern") o.pattern = true;
        else if (a == "--async") o.async = atoi(next().c_str());
        else if (a == "--bind") o.bind = parse_bind(next());
        else if (a == "--shared") o.misc = D3D11_RESOURCE_MISC_SHARED;
        else if (a == "--out") o.out = strdup(next().c_str());
        else if (a == "--output") o.output_index = atoi(next().c_str());
        else if (a == "--kbps") o.kbps = atoi(next().c_str());
        else if (a == "--gop") o.gop = atoi(next().c_str());
        else if (a == "--debug") o.debug = true;
        else if (a == "--probe-internal") o.probe_internal = true;
        else if (a == "--internal") o.internal = true;
        else if (a == "--with-allocator") o.with_allocator = true;
        else if (a == "--no-allocator") o.with_allocator = false;
        else if (a == "--sysmem") o.sysmem = true;
        else if (a == "--no-lowpower") o.lowpower = false;
        else if (a == "--import") o.import_mode = 1;
        else if (a == "--import-shared") o.import_mode = 2;
        else if (a == "--enum") o.enum_impls = true;
        else {
            printf("unknown arg %s\n", a.c_str());
            return 1;
        }
    }
    if (o.queue < 1 || o.queue > 32 || o.delay_ms < 0 || !(o.seconds > 0) ||
        (o.threaded && (o.pattern || o.import_mode))) return 1;
    if (o.async < 1) o.async = 1;

    const int W = 1920, H = 1080;
    printf("== S2.3 in-process oneVPL encode: %dx%d @60fps, %d kbps CBR, async=%d, bind=0x%X misc=0x%X src=%s paced=%d out=%s\n",
           W, H, o.kbps, o.async, o.bind, o.misc, o.pattern ? "pattern" : "dxgi-dup", (int)o.paced, o.out);

    // ---- device
    Com<IDXGIFactory1> factory;
    if (FAILED(CreateDXGIFactory1(__uuidof(IDXGIFactory1), (void**)&factory))) {
        printf("FATAL: CreateDXGIFactory1\n");
        return 2;
    }
    Com<IDXGIAdapter1> adapter;
    if (FAILED(factory->EnumAdapters1(0, &adapter))) {
        printf("FATAL: EnumAdapters1\n");
        return 2;
    }
    UINT flags = D3D11_CREATE_DEVICE_VIDEO_SUPPORT;  // required by the video encode path
    if (o.debug) flags |= D3D11_CREATE_DEVICE_DEBUG;
    D3D_FEATURE_LEVEL want[] = {D3D_FEATURE_LEVEL_11_1, D3D_FEATURE_LEVEL_11_0};
    Com<ID3D11Device> dev;
    Com<ID3D11DeviceContext> ctx;
    D3D_FEATURE_LEVEL got;
    HRESULT hr = D3D11CreateDevice(adapter.get(), D3D_DRIVER_TYPE_UNKNOWN, nullptr, flags, want, 2,
                                   D3D11_SDK_VERSION, &dev, &got, &ctx);
    if (FAILED(hr)) {
        printf("FATAL: D3D11CreateDevice hr=0x%08lX\n", (unsigned long)hr);
        return 2;
    }
    Com<ID3D11InfoQueue> iq;
    auto dump_iq = [&](const char* when) {
        if (!o.debug) return;
        if (!iq) {
            if (FAILED(dev->QueryInterface(__uuidof(ID3D11InfoQueue), (void**)&iq)) || !iq) return;
        }
        UINT64 n = iq->GetNumStoredMessages();
        if (!n) {
            printf("[d3d-debug %s] no stored messages\n", when);
            return;
        }
        printf("[d3d-debug %s] %llu messages\n", when, (unsigned long long)n);
        for (UINT64 i = 0; i < n; i++) {
            SIZE_T len = 0;
            iq->GetMessage(i, nullptr, &len);
            std::vector<char> buf(len);
            D3D11_MESSAGE* msg = (D3D11_MESSAGE*)buf.data();
            if (FAILED(iq->GetMessage(i, msg, &len))) continue;
            printf("   [%d] %.*s\n", (int)msg->Severity, (int)msg->DescriptionByteLength, msg->pDescription);
        }
        iq->ClearStoredMessages();
    };
    {   // let oneVPL touch the context from its own thread
        Com<ID3D10Multithread> mt;
        if (SUCCEEDED(ctx->QueryInterface(__uuidof(ID3D10Multithread), (void**)&mt)) && mt)
            mt->SetMultithreadProtected(TRUE);
        else if (o.threaded) return 2;
    }

    // ---- vpl session
    if (!LoadVpl()) return 2;
    mfxLoader loader = p_MFXLoad();
    if (!loader) {
        printf("FATAL: MFXLoad\n");
        return 2;
    }
    auto filter = [&](const char* name, mfxU32 val) {
        mfxConfig cfg = p_MFXCreateConfig(loader);
        mfxVariant v = {};
        v.Version.Minor = (mfxU8)(MFX_VARIANT_VERSION & 0xFF);
        v.Version.Major = (mfxU8)(MFX_VARIANT_VERSION >> 8);
        v.Type = MFX_VARIANT_TYPE_U32;
        v.Data.U32 = val;
        mfxStatus s = p_MFXSetConfigFilterProperty(cfg, (const mfxU8*)name, v);
        if (s != MFX_ERR_NONE) printf("filter %-70s = 0x%X -> %s\n", name, val, sts_name(s));
        return s;
    };
    filter("mfxImplDescription.Impl", MFX_IMPL_TYPE_HARDWARE);
    filter("mfxImplDescription.AccelerationMode", MFX_ACCEL_MODE_VIA_D3D11);
    filter("mfxImplDescription.ApiVersion.Version", MFX_STRUCT_VERSION(2, 0));
    filter("mfxImplDescription.mfxEncoderDescription.encoder.CodecID", MFX_CODEC_AVC);

    if (o.enum_impls) {
        for (mfxU32 i = 0;; i++) {
            mfxHDL h = nullptr;
            mfxStatus es = p_MFXEnumImplementations(loader, i, MFX_IMPLCAPS_IMPLDESCSTRUCTURE, &h);
            if (es != MFX_ERR_NONE || !h) break;
            mfxImplDescription* d = (mfxImplDescription*)h;
            printf("impl[%u] name=\"%s\" impl=%u accel=0x%X api=%u.%u vendor=0x%X\n", i, d->ImplName,
                   (unsigned)d->Impl, (unsigned)d->AccelerationMode, d->ApiVersion.Major, d->ApiVersion.Minor,
                   (unsigned)d->VendorID);
            mfxHDL p = nullptr;
            if (p_MFXEnumImplementations(loader, i, MFX_IMPLCAPS_IMPLPATH, &p) == MFX_ERR_NONE && p) {
                printf("        path=%s\n", (const char*)p);
                p_MFXDispReleaseImplDescription(loader, p);
            }
            mfxHDL st = nullptr;
            if (p_MFXEnumImplementations(loader, i, MFX_IMPLCAPS_SURFACE_TYPES, &st) == MFX_ERR_NONE && st) {
                mfxSurfaceTypesSupported* s = (mfxSurfaceTypesSupported*)st;
                printf("        surface types n=%u\n", s->NumSurfaceTypes);
                for (mfxU16 a = 0; a < s->NumSurfaceTypes; a++) {
                    auto& t = s->SurfaceTypes[a];
                    printf("          type=%u components=%u", (unsigned)t.SurfaceType, t.NumSurfaceComponents);
                    for (mfxU16 b = 0; b < t.NumSurfaceComponents; b++)
                        printf(" [comp=%u flags=0x%X]", (unsigned)t.SurfaceComponents[b].SurfaceComponent,
                               t.SurfaceComponents[b].SurfaceFlags);
                    printf("\n");
                }
                p_MFXDispReleaseImplDescription(loader, st);
            }
            p_MFXDispReleaseImplDescription(loader, h);
        }
        p_MFXUnload(loader);
        return 0;
    }

    mfxSession session = nullptr;
    mfxStatus sts = p_MFXCreateSession(loader, 0, &session);
    printf("MFXCreateSession -> %s (%d)\n", sts_name(sts), (int)sts);
    if (sts != MFX_ERR_NONE || !session) {
        printf("FATAL: no implementation met the filters (is libmfx64-gen.dll reachable?)\n");
        return 3;
    }
    mfxVersion ver = {};
    p_MFXQueryVersion(session, &ver);
    printf("impl API version %u.%u\n", ver.Major, ver.Minor);

    sts = p_MFXVideoCORE_SetHandle(session, MFX_HANDLE_D3D11_DEVICE, (mfxHDL)dev.get());
    printf("SetHandle(D3D11) -> %s\n", sts_name(sts));

    EncAlloc alloc;
    alloc.dev = dev.get();
    alloc.bindFlags = o.bind;
    alloc.miscFlags = o.misc;
    mfxFrameAllocator fa = {};
    fa.pthis = &alloc;
    fa.Alloc = EncAlloc::Alloc;
    fa.Lock = EncAlloc::Lock;
    fa.Unlock = EncAlloc::Unlock;
    fa.GetHDL = EncAlloc::GetHDL;
    fa.Free = EncAlloc::FreeCB;
    sts = p_MFXVideoCORE_SetFrameAllocator(session, &fa);
    printf("SetFrameAllocator -> %s\n", sts_name(sts));

    // ---- encode params
    mfxVideoParam par = {};
    par.AsyncDepth = (mfxU16)o.async;
    par.IOPattern = MFX_IOPATTERN_IN_VIDEO_MEMORY;
    par.mfx.CodecId = MFX_CODEC_AVC;
    par.mfx.CodecProfile = MFX_PROFILE_AVC_HIGH;
    par.mfx.CodecLevel = MFX_LEVEL_AVC_42;
    const char* fastEnv = getenv("S32_FAST_AVC");
    const bool gameFast = std::string(o.out)=="s32:pipe" && fastEnv && *fastEnv && fastEnv[0]!='0';
    par.mfx.TargetUsage = gameFast ? MFX_TARGETUSAGE_BEST_SPEED : MFX_TARGETUSAGE_BALANCED;
    printf("AVC target_usage=%u\n",par.mfx.TargetUsage);
    par.mfx.RateControlMethod = MFX_RATECONTROL_CBR;
    par.mfx.TargetKbps = (mfxU16)o.kbps;
    par.mfx.BufferSizeInKB = 0;
    const char* cqpEnv = getenv("S32_GAME_CQP");
    if (std::string(o.out)=="s32:pipe" && cqpEnv && *cqpEnv && cqpEnv[0]!='0') {
        par.mfx.RateControlMethod=MFX_RATECONTROL_CQP;
        par.mfx.QPI=23; par.mfx.QPP=25; par.mfx.QPB=27;
    }
    par.mfx.GopPicSize = (mfxU16)o.gop;
    par.mfx.GopRefDist = 1;      // no B frames
    par.mfx.IdrInterval = 0xFFFF;  // IDR on request only
    par.mfx.NumRefFrame = 3;
    par.mfx.LowPower = o.lowpower ? MFX_CODINGOPTION_ON : MFX_CODINGOPTION_OFF;
    par.mfx.FrameInfo.FourCC = MFX_FOURCC_NV12;
    par.mfx.FrameInfo.ChromaFormat = MFX_CHROMAFORMAT_YUV420;
    par.mfx.FrameInfo.PicStruct = MFX_PICSTRUCT_PROGRESSIVE;
    par.mfx.FrameInfo.FrameRateExtN = 60;
    par.mfx.FrameInfo.FrameRateExtD = 1;
    par.mfx.FrameInfo.CropX = 0;
    par.mfx.FrameInfo.CropY = 0;
    par.mfx.FrameInfo.CropW = W;
    par.mfx.FrameInfo.CropH = H;
    par.mfx.FrameInfo.Width = W;
    par.mfx.FrameInfo.Height = H;

    mfxVideoParam q = par;
    sts = p_MFXVideoENCODE_Query(session, &par, &q);
    printf("ENCODE_Query -> %s (profile=0x%X level=0x%X rc=%u gop=%u)\n", sts_name(sts), q.mfx.CodecProfile,
           q.mfx.CodecLevel, q.mfx.RateControlMethod, q.mfx.GopPicSize);

    mfxFrameAllocRequest req = {};
    sts = p_MFXVideoENCODE_QueryIOSurf(session, &q, &req);
    printf("ENCODE_QueryIOSurf -> %s  NumFrameMin=%u Suggested=%u Info=%ux%u\n", sts_name(sts), req.NumFrameMin,
           req.NumFrameSuggested, req.Info.Width, req.Info.Height);
    if (sts != MFX_ERR_NONE && sts != MFX_WRN_PARTIAL_ACCELERATION) {
        printf("FATAL: QueryIOSurf failed\n");
        return 3;
    }

    sts = p_MFXVideoENCODE_Init(session, &q);
    printf("ENCODE_Init -> %s\n", sts_name(sts));
    if (sts != MFX_ERR_NONE && sts != MFX_WRN_INCOMPATIBLE_VIDEO_PARAM) {
        printf("FATAL: Init failed\n");
        return 3;
    }
    par = q;

    mfxMemoryInterface* memIf = nullptr;
    if (o.import_mode) {
        mfxStatus gh = p_MFXVideoCORE_GetHandle(session, MFX_HANDLE_MEMORY_INTERFACE, (mfxHDL*)&memIf);
        printf("GetHandle(MEMORY_INTERFACE) -> %s iface=%p\n", sts_name(gh), (void*)memIf);
        if (gh != MFX_ERR_NONE || !memIf) {
            printf("FATAL: no memory interface (needs API 2.10+)\n");
            return 3;
        }
    }

    if (o.probe_internal) {
        for (int i = 0; i < 3; i++) {
            mfxFrameSurface1* s = nullptr;
            mfxStatus gs = p_MFXMemory_GetSurfaceForEncode(session, &s);
            printf("GetSurfaceForEncode[%d] -> %s surf=%p\n", i, sts_name(gs), (void*)s);
            if (!s) continue;
            printf("   info %ux%u crop %ux%u fourcc=0x%X memid=%p pitch=%u locked=%u\n", s->Info.Width,
                   s->Info.Height, s->Info.CropW, s->Info.CropH, s->Info.FourCC, (void*)s->Data.MemId,
                   s->Data.Pitch, s->Data.Locked);
            D3D11_TEXTURE2D_DESC d = {};
            auto* t = (ID3D11Texture2D*)s->Data.MemId;
            if (t) {
                t->AddRef();
                t->GetDesc(&d);
                printf("   memid-as-texture: %ux%u fmt=%d bind=0x%X misc=0x%X usage=%d\n", d.Width, d.Height,
                       (int)d.Format, d.BindFlags, d.MiscFlags, (int)d.Usage);
                t->Release();
            }
            if (s->FrameInterface && s->FrameInterface->Release) s->FrameInterface->Release(s);
        }
        p_MFXVideoENCODE_Close(session);
        p_MFXClose(session);
        p_MFXUnload(loader);
        return 0;
    }

    // ---- work surfaces: our own D3D11 NV12 textures (ffmpeg-style: surfaces carry MemId,
    //      the external-allocator callbacks are optional and are the part that failed above)
    mfxFrameAllocResponse resp = {};
    std::vector<ID3D11Texture2D*> own;
    mfxU32 nsurf = req.NumFrameSuggested ? req.NumFrameSuggested : req.NumFrameMin;
    if (nsurf < (mfxU32)o.async + 1) nsurf = (mfxU32)o.async + 1;
    for (mfxU32 i = 0; i < nsurf; i++) {
        D3D11_TEXTURE2D_DESC d = {};
        d.Width = req.Info.Width;
        d.Height = req.Info.Height;
        d.MipLevels = 1;
        d.ArraySize = 1;
        d.Format = DXGI_FORMAT_NV12;
        d.SampleDesc.Count = 1;
        d.Usage = D3D11_USAGE_DEFAULT;
        d.BindFlags = o.bind;
        d.MiscFlags = (o.import_mode == 2) ? D3D11_RESOURCE_MISC_SHARED : o.misc;
        ID3D11Texture2D* t = nullptr;
        HRESULT h2 = dev->CreateTexture2D(&d, nullptr, &t);
        if (FAILED(h2)) {
            printf("FATAL: NV12 surface texture bind=0x%X -> hr=0x%08lX\n", d.BindFlags, (unsigned long)h2);
            return 3;
        }
        D3D11_TEXTURE2D_DESC gd = {};
        t->GetDesc(&gd);
        if (i == 0) printf("surface texture: %ux%u fmt=%d bind=0x%X misc=0x%X usage=%d\n", gd.Width, gd.Height,
                           (int)gd.Format, gd.BindFlags, gd.MiscFlags, (int)gd.Usage);
        own.push_back(t);
    }
    std::vector<mfxMemId> mids;
    for (auto* t : own) mids.push_back((mfxMemId)t);
    resp.mids = mids.data();
    resp.NumFrameActual = (mfxU16)own.size();
    std::vector<mfxFrameSurface1> surfaces(own.size());
    for (size_t i = 0; i < own.size(); i++) {
        memset(&surfaces[i], 0, sizeof(mfxFrameSurface1));
        surfaces[i].Info = req.Info;
        surfaces[i].Data.MemId = (mfxMemId)own[i];
        surfaces[i].Data.Pitch = 0;
    }
    printf("work surfaces n=%u (bind=0x%X misc=0x%X)\n", resp.NumFrameActual, o.bind, o.misc);

    // ---- capture source
    Duplicator dup;
    bool use_dup = false;
    Com<ID3D11Texture2D> bounce;  // BGRA copy of the acquired frame
    if (!o.pattern) {
        use_dup = dup.init(dev.get(), adapter, o.output_index);
        if (!use_dup) {
            printf("FATAL: DXGI unavailable (no fallback)\n");
                        return 3;
        }
    }
    Com<ID3D11Texture2D> pattern_a, pattern_b;
    if (o.pattern) {
        auto make_pattern = [&](int shift, Com<ID3D11Texture2D>& dst) {
            uint32_t* px = (uint32_t*)malloc((size_t)W * H * 4);
            for (int y = 0; y < H; y++)
                for (int x = 0; x < W; x++) {
                    int gx = (x + shift) & 1023, gy = (y + shift / 2) & 1023;
                    uint8_t r = (uint8_t)(gx >> 2), g = (uint8_t)(gy >> 2), b = (uint8_t)((gx ^ gy) >> 2);
                    if (((x >> 5) + (y >> 5) + shift / 8) & 1) { r ^= 0x40; g ^= 0x20; }
                    px[(size_t)y * W + x] = (uint32_t)r | ((uint32_t)g << 8) | ((uint32_t)b << 16) | 0xFF000000u;
                }
            D3D11_TEXTURE2D_DESC d = {};
            d.Width = W;
            d.Height = H;
            d.MipLevels = 1;
            d.ArraySize = 1;
            d.Format = DXGI_FORMAT_B8G8R8A8_UNORM;
            d.SampleDesc.Count = 1;
            d.Usage = D3D11_USAGE_DEFAULT;
            d.BindFlags = D3D11_BIND_RENDER_TARGET | D3D11_BIND_SHADER_RESOURCE;
            D3D11_SUBRESOURCE_DATA sd = {};
            sd.pSysMem = px;
            sd.SysMemPitch = W * 4;
            HRESULT h = dev->CreateTexture2D(&d, &sd, &dst);
            free(px);
            return SUCCEEDED(h);
        };
        if (!make_pattern(0, pattern_a) || !make_pattern(37, pattern_b)) {
            printf("FATAL: pattern textures\n");
            return 3;
        }
        printf("pattern source ready (two static images, alternating)\n");
    } else {
        D3D11_TEXTURE2D_DESC d = {};
        d.Width = W;
        d.Height = H;
        d.MipLevels = 1;
        d.ArraySize = 1;
        d.Format = DXGI_FORMAT_B8G8R8A8_UNORM;
        d.SampleDesc.Count = 1;
        d.Usage = D3D11_USAGE_DEFAULT;
        d.BindFlags = D3D11_BIND_RENDER_TARGET | D3D11_BIND_SHADER_RESOURCE;
        if (FAILED(dev->CreateTexture2D(&d, nullptr, &bounce))) {
            printf("FATAL: bounce texture\n");
            return 3;
        }
        printf("capture source: DXGI duplication on output %d\n", o.output_index);
    }

    // ---- video processor BGRA -> NV12 (S2.2, proven constants)
    Com<ID3D11VideoDevice> video;
    Com<ID3D11VideoContext> vctx;
    Com<ID3D11VideoProcessorEnumerator> vpe;
    Com<ID3D11VideoProcessor> vp;
    dev->QueryInterface(__uuidof(ID3D11VideoDevice), (void**)&video);
    ctx->QueryInterface(__uuidof(ID3D11VideoContext), (void**)&vctx);
    {
        D3D11_VIDEO_PROCESSOR_CONTENT_DESC cd = {};
        cd.InputFrameFormat = D3D11_VIDEO_FRAME_FORMAT_PROGRESSIVE;
        cd.InputFrameRate.Numerator = 60;
        cd.InputFrameRate.Denominator = 1;
        cd.InputWidth = W;
        cd.InputHeight = H;
        cd.OutputFrameRate.Numerator = 60;
        cd.OutputFrameRate.Denominator = 1;
        cd.OutputWidth = W;
        cd.OutputHeight = H;
        cd.Usage = D3D11_VIDEO_USAGE_PLAYBACK_NORMAL;
        hr = video->CreateVideoProcessorEnumerator(&cd, &vpe);
        if (FAILED(hr)) {
            printf("FATAL: CreateVideoProcessorEnumerator hr=0x%08lX\n", (unsigned long)hr);
            return 3;
        }
        hr = video->CreateVideoProcessor(vpe.get(), 0, &vp);
        if (FAILED(hr)) {
            printf("FATAL: CreateVideoProcessor hr=0x%08lX\n", (unsigned long)hr);
            return 3;
        }
        RECT rc = {0, 0, W, H};
        vctx->VideoProcessorSetStreamSourceRect(vp.get(), 0, TRUE, &rc);
        vctx->VideoProcessorSetStreamDestRect(vp.get(), 0, TRUE, &rc);
        vctx->VideoProcessorSetOutputTargetRect(vp.get(), TRUE, &rc);
    }

    // one input view per source texture, one output view per NV12 surface texture
    auto make_input_view = [&](ID3D11Texture2D* t, Com<ID3D11VideoProcessorInputView>& v) {
        D3D11_VIDEO_PROCESSOR_INPUT_VIEW_DESC d = {};
        d.FourCC = 0;
        d.ViewDimension = D3D11_VPIV_DIMENSION_TEXTURE2D;  // 1, not 0
        d.Texture2D.MipSlice = 0;
        d.Texture2D.ArraySlice = 0;
        return video->CreateVideoProcessorInputView(t, vpe.get(), &d, &v);
    };
    Com<ID3D11VideoProcessorInputView> iv_a, iv_b, iv_dup;
    if (o.pattern) {
        if (FAILED(make_input_view(pattern_a.get(), iv_a)) || FAILED(make_input_view(pattern_b.get(), iv_b))) {
            printf("FATAL: input views (pattern)\n");
            return 3;
        }
    } else {
        if (FAILED(make_input_view(bounce.get(), iv_dup))) {
            printf("FATAL: input view (bounce)\n");
            return 3;
        }
    }
    // output views: desc has NO FourCC -> 8 bytes; Vortice wrapper fails here, so call the vtable directly
    typedef HRESULT(STDMETHODCALLTYPE* PFN_CreateOutputView)(ID3D11VideoDevice*, ID3D11Texture2D*,
                                                             ID3D11VideoProcessorEnumerator*,
                                                             const D3D11_VIDEO_PROCESSOR_OUTPUT_VIEW_DESC*,
                                                             ID3D11VideoProcessorOutputView**);
    void** vt = *(void***)video.get();
    PFN_CreateOutputView create_ov = (PFN_CreateOutputView)vt[9];
    std::vector<Com<ID3D11VideoProcessorOutputView>> ovs(resp.NumFrameActual);
    for (mfxU16 i = 0; i < resp.NumFrameActual; i++) {
        D3D11_VIDEO_PROCESSOR_OUTPUT_VIEW_DESC od = {};
        od.ViewDimension = D3D11_VPOV_DIMENSION_TEXTURE2D;  // 1
        od.Texture2D.MipSlice = 0;
        hr = create_ov(video.get(), (ID3D11Texture2D*)resp.mids[i], vpe.get(), &od, &ovs[i]);
        if (FAILED(hr)) {
            printf("FATAL: CreateVideoProcessorOutputView[%u] hr=0x%08lX\n", i, (unsigned long)hr);
            return 3;
        }
    }

    if (o.threaded) {
        int rc = run_threaded(o, dev.get(), ctx.get(), dup, bounce.get(), make_input_view,
                              vctx.get(), vp.get(), ovs, surfaces, session);
        p_MFXVideoENCODE_Close(session);
        p_MFXClose(session);
        p_MFXUnload(loader);
        for (auto* t : own) t->Release();
        return rc;
    }
    // ---- output bitstreams
    std::vector<std::vector<mfxU8>> bs_buf(o.async);
    std::vector<mfxBitstream> bs(o.async);
    std::vector<mfxSyncPoint> syncp(o.async);
    std::vector<bool> inflight(o.async, false);
    for (int i = 0; i < o.async; i++) {
        bs_buf[i].resize(4u << 20);
        memset(&bs[i], 0, sizeof(mfxBitstream));
        bs[i].MaxLength = (mfxU32)bs_buf[i].size();
        bs[i].Data = bs_buf[i].data();
    }

    FILE* out = fopen(o.out, "wb");
    if (!out) {
        printf("FATAL: cannot open %s\n", o.out);
        return 3;
    }

    // ---- run
    std::vector<double> t_capture, t_blt, t_enq, t_sync, t_frame;
    long long bytes = 0;
    int frames = 0, encoded = 0, no_new = 0;
    auto drain = [&](int slot) {
        if (!inflight[slot]) return;
        clk::time_point t0 = clk::now();
        mfxStatus s;
        do {
            s = p_MFXVideoCORE_SyncOperation(session, syncp[slot], 200);
        } while (s == MFX_WRN_IN_EXECUTION);
        if (s == MFX_ERR_NONE) {
            if (bs[slot].DataLength) {
                fwrite(bs[slot].Data + bs[slot].DataOffset, 1, bs[slot].DataLength, out);
                bytes += bs[slot].DataLength;
                encoded++;
            }
        } else {
            printf("sync[%d] -> %s\n", slot, sts_name(s));
        }
        t_sync.push_back(ms_since(t0));
        bs[slot].DataLength = 0;
        bs[slot].DataOffset = 0;
        inflight[slot] = false;
    };

    clk::time_point run0 = clk::now();
    FILETIME c0, e0, k0, u0, c1, e1, k1, u1;
    GetProcessTimes(GetCurrentProcess(), &c0, &e0, &k0, &u0);
    double cpu0 = 0;
    {
        ULARGE_INTEGER a, b;  // kernel + user, 100ns
        a.LowPart = k0.dwLowDateTime; a.HighPart = k0.dwHighDateTime;
        b.LowPart = u0.dwLowDateTime; b.HighPart = u0.dwHighDateTime;
        cpu0 = (double)(a.QuadPart + b.QuadPart) / 10000.0;
    }

    while (true) {
        double elapsed = ms_since(run0) / 1000.0;
        if (elapsed >= o.seconds) break;
        clk::time_point tf = clk::now();
        int slot = frames % o.async;
        drain(slot);

        // 1. get a source BGRA texture
        ID3D11Texture2D* src = nullptr;
        ID3D11VideoProcessorInputView* use_iv = nullptr;
        clk::time_point t0 = clk::now();
        if (o.pattern) {
            bool second = (frames & 1) != 0;
            src = second ? pattern_b.get() : pattern_a.get();
            use_iv = second ? iv_b.get() : iv_a.get();
            t_capture.push_back(ms_since(t0));
        } else {
            ID3D11Texture2D* got = nullptr;
            int r = dup.acquire(&got, o.paced ? 1 : 0);
            if (r < 0) {
                printf("capture error, stopping\n");
                break;
            }
            if (r == 0) { no_new++; continue; }
            if (got) {
                // copy while the frame is still acquired; dup texture bind flags are the driver's choice
                Com<ID3D11Texture2D> t;
                t.p = got;
                t.p->AddRef();
                ctx->CopyResource(bounce.get(), t.get());
                dup.release();
            }
            src = bounce.get();
            use_iv = iv_dup.get();
            t_capture.push_back(ms_since(t0));
        }
        if (!src) {
            printf("no source texture\n");
            break;
        }

        // 2. BGRA -> NV12 into the encoder surface's texture
        ID3D11Texture2D* dst = (ID3D11Texture2D*)resp.mids[slot];
        clk::time_point t1 = clk::now();
        D3D11_VIDEO_PROCESSOR_STREAM stream = {};
        stream.Enable = TRUE;
        stream.pInputSurface = use_iv;
        HRESULT bhr = vctx->VideoProcessorBlt(vp.get(), ovs[slot].get(), 0, 1, &stream);
        if (FAILED(bhr)) {
            printf("FATAL: VideoProcessorBlt hr=0x%08lX\n", (unsigned long)bhr);
            break;
        }
        t_blt.push_back(ms_since(t1));

        // 3. encode
        clk::time_point t2 = clk::now();
        mfxFrameSurface1* surf = nullptr;
        if (o.import_mode) {
            mfxSurfaceD3D11Tex2D ext = {};
            ext.SurfaceInterface.Header.StructSize = sizeof(mfxSurfaceD3D11Tex2D);
            ext.SurfaceInterface.Header.SurfaceType = MFX_SURFACE_TYPE_D3D11_TEX2D;
            ext.SurfaceInterface.Header.SurfaceFlags =
                (o.import_mode == 2) ? MFX_SURFACE_FLAG_IMPORT_SHARED : 0;
            ext.texture2D = (mfxHDL)dst;
            mfxStatus is = memIf->ImportFrameSurface(memIf, MFX_SURFACE_COMPONENT_ENCODE,
                                                     &ext.SurfaceInterface.Header, &surf);
            if (is != MFX_ERR_NONE || !surf) {
                printf("ImportFrameSurface -> %s surf=%p flags=0x%X\n", sts_name(is), (void*)surf,
                       ext.SurfaceInterface.Header.SurfaceFlags);
                break;
            }
            if (frames < 2)
                printf("import[%d] ok flags=0x%X surf->MemId=%p info=%ux%u fourcc=0x%X\n", frames,
                       ext.SurfaceInterface.Header.SurfaceFlags, (void*)surf->Data.MemId, surf->Info.Width,
                       surf->Info.Height, surf->Info.FourCC);
        } else {
            surf = &surfaces[slot];
            surf->Data.MemId = resp.mids[slot];
        }
        mfxStatus s = p_MFXVideoENCODE_EncodeFrameAsync(session, nullptr, surf, &bs[slot], &syncp[slot]);
        if (o.import_mode) surf->FrameInterface->Release(surf);
        t_enq.push_back(ms_since(t2));
        if (s != MFX_ERR_NONE && s != MFX_WRN_DEVICE_BUSY) {
            printf("EncodeFrameAsync[%d] -> %s (%d)\n", slot, sts_name(s), (int)s);
            if (s == MFX_ERR_DEVICE_LOST) break;
        } else if (syncp[slot]) {
            inflight[slot] = true;
        }
        frames++;
        t_frame.push_back(ms_since(tf));

        if (o.paced) {
            double target = frames / 60.0;
            double now = ms_since(run0) / 1000.0;
            if (now < target) Sleep((DWORD)((target - now) * 1000.0));
        }
    }

    for (int i = 0; i < o.async; i++) drain(i);
    double wall = ms_since(run0) / 1000.0;
    GetProcessTimes(GetCurrentProcess(), &c1, &e1, &k1, &u1);
    double cpu1 = 0;
    {
        ULARGE_INTEGER a, b;
        a.LowPart = k1.dwLowDateTime; a.HighPart = k1.dwHighDateTime;
        b.LowPart = u1.dwLowDateTime; b.HighPart = u1.dwHighDateTime;
        cpu1 = (double)(a.QuadPart + b.QuadPart) / 10000.0;
    }
    fclose(out);

    double cpu_ms = cpu1 - cpu0;
    printf("\n== result\n");
    printf("frames_in=%d encoded=%d no_new_frame=%d wall=%.2fs fps=%.2f\n", frames, encoded, no_new, wall,
           encoded / wall);
    printf("cpu_total=%.0fms  = %.2f%% of one core (%.2f%% of %d cores)\n", cpu_ms, cpu_ms / 10 / wall,
           cpu_ms / 10 / wall / (double)GetActiveProcessorCount(ALL_PROCESSOR_GROUPS),
           (int)GetActiveProcessorCount(ALL_PROCESSOR_GROUPS));
    printf("bytes=%lld  bitrate=%.2f Mbps\n", bytes, bytes * 8.0 / wall / 1e6);
    auto line = [](const char* n, std::vector<double>& v, const char* unit) {
        if (v.empty()) return;
        printf("%-10s p50=%.2f%s p95=%.2f%s max=%.2f%s n=%zu\n", n, pct(v, 0.50), unit, pct(v, 0.95), unit,
               pct(v, 1.0), unit, v.size());
    };
    line("capture", t_capture, "ms");
    line("bgra>nv12", t_blt, "ms");
    line("enqueue", t_enq, "ms");
    line("sync", t_sync, "ms");
    line("frame", t_frame, "ms");
    dump_iq("end");

    p_MFXVideoENCODE_Close(session);
    p_MFXClose(session);
    p_MFXUnload(loader);
    return 0;
}
