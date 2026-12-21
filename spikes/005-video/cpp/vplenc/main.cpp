// S2.3 spike: NV12 D3D11 texture -> Intel oneVPL (libvpl 2.x) in-process H.264 encode.
// No CPU pixel copy on the hot path: DXGI dup -> CopyResource -> VideoProcessorBlt -> NV12
// texture owned by our mfxFrameAllocator -> MFXVideoENCODE_EncodeFrameAsync -> Annex B.
#define ONEVPL_EXPERIMENTAL  // mfxMemoryInterface / mfxSurfaceD3D11Tex2D live behind this
#define WIN32_LEAN_AND_MEAN
#include <winsock2.h>   // before windows.h: the cursor channel needs winsock2, not winsock1
#include <ws2tcpip.h>
#include <windows.h>
#include <d3d11.h>
#include <d3d10.h>
#include <dxgi1_2.h>
#include <dxgi1_6.h>
#include <wingdi.h>
#include "wgc_capture.hpp"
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
typedef mfxStatus(MFX_CDECL* PFN_MFXVideoENCODE_Reset)(mfxSession, mfxVideoParam*);
static PFN_MFXVideoENCODE_Reset p_MFXVideoENCODE_Reset;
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
    need(m, p_MFXVideoENCODE_Reset, "MFXVideoENCODE_Reset");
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

// ---------------------------------------------------------------- cursor channel (CURS)
// Independent of the video: shapes on change, positions at ~120 Hz. The capture code below
// only fills the slot; a separate thread owns the sockets.
#include "cursor.hpp"

// ---------------------------------------------------------------- capture (DXGI duplication)
static bool adapter_is_virtual(const DXGI_ADAPTER_DESC1& d) {
    const wchar_t* names[] = {L"virtual", L"gameviewer", L"basic render", L"indirect", L"remote"};
    wchar_t low[160];
    size_t n = 0;
    for (; d.Description[n] && n < 159; ++n) low[n] = towlower(d.Description[n]);
    low[n] = 0;
    for (const wchar_t* s : names)
        if (wcsstr(low, s)) return true;
    return false;
}

// Private child/supervisor protocol. Ordinary capture errors are not restart requests.
constexpr int kCaptureResizeExit = 73;

// Query the display's HDR/advanced-colour state and SDR white level by GDI device name.
static bool query_display_hdr(const wchar_t* gdi_name, bool& hdr, float& sdr_white_nits) {
    hdr = false; sdr_white_nits = 240.0f;
    UINT32 np = 0, nm = 0;
    if (GetDisplayConfigBufferSizes(QDC_ONLY_ACTIVE_PATHS, &np, &nm) != ERROR_SUCCESS) return false;
    std::vector<DISPLAYCONFIG_PATH_INFO> paths(np);
    std::vector<DISPLAYCONFIG_MODE_INFO> modes(nm);
    if (QueryDisplayConfig(QDC_ONLY_ACTIVE_PATHS, &np, paths.data(), &nm, modes.data(), nullptr) != ERROR_SUCCESS)
        return false;
    for (const auto& p : paths) {
        DISPLAYCONFIG_SOURCE_DEVICE_NAME sn = {};
        sn.header.type = DISPLAYCONFIG_DEVICE_INFO_GET_SOURCE_NAME;
        sn.header.size = sizeof(sn);
        sn.header.adapterId = p.sourceInfo.adapterId;
        sn.header.id = p.sourceInfo.id;
        if (DisplayConfigGetDeviceInfo(&sn.header) != ERROR_SUCCESS) continue;
        if (_wcsicmp(sn.viewGdiDeviceName, gdi_name) != 0) continue;
        DISPLAYCONFIG_GET_ADVANCED_COLOR_INFO ac = {};
        ac.header.type = DISPLAYCONFIG_DEVICE_INFO_GET_ADVANCED_COLOR_INFO;
        ac.header.size = sizeof(ac);
        ac.header.adapterId = p.targetInfo.adapterId;
        ac.header.id = p.targetInfo.id;
        if (DisplayConfigGetDeviceInfo(&ac.header) == ERROR_SUCCESS) {
            hdr = ac.advancedColorEnabled != 0;
        }
        DISPLAYCONFIG_SDR_WHITE_LEVEL sw = {};
        sw.header.type = DISPLAYCONFIG_DEVICE_INFO_GET_SDR_WHITE_LEVEL;
        sw.header.size = sizeof(sw);
        sw.header.adapterId = p.targetInfo.adapterId;
        sw.header.id = p.targetInfo.id;
        if (DisplayConfigGetDeviceInfo(&sw.header) == ERROR_SUCCESS && sw.SDRWhiteLevel > 0)
            sdr_white_nits = (float)sw.SDRWhiteLevel / 1000.0f * 80.0f;
        return true;
    }
    return false;
}

static bool input_desktop_is_default() {
    // Headless service hosts run in the user's session but as SYSTEM; GDI works on the
    // secure desktop, DXGI/WGC is fast only on Default. Poll the active input desktop
    // so the hybrid GDI path can use the fast capture on Default and GDI on Winlogon/UAC.
    constexpr DWORD access = 0x0001 | 0x0100 | 0x0040 | 0x0080 | 0x0020 | 0x0008 | 0x0010;
    HDESK h = OpenInputDesktop(0, FALSE, access);
    if (!h) return false;
    wchar_t name[128] = {};
    DWORD need = 0;
    const bool got = GetUserObjectInformationW(h, 2, name, sizeof(name), &need) != FALSE;
    CloseDesktop(h);
    return got && _wcsicmp(name, L"Default") == 0;
}

struct Duplicator {
    const bool watch_resize = std::getenv("RTC_RESTART_ON_RESIZE") != nullptr;
    bool resize_pending = false;
    Com<IDXGIOutputDuplication> dup;
    WgcCapture wgc;
    bool cursorless = false;
    Com<ID3D11Texture2D> acquired;
    Com<IDXGIAdapter1> adapter_;
    ID3D11Device* dev_ = nullptr;
    int idx_ = 0, recreates = 0, mode_ = 0;
    int rotation_ = 0;   // DXGI_MODE_ROTATION value; WGC already returns display-oriented pixels
    bool hdr_ = false;   // advanced colour (HDR) enabled on this output
    float sdr_white_ = 240.0f;                 // nits of scRGB 1.0 (SDR white)
    float hdr_min_ = 0.05f, hdr_max_ = 1000.0f, hdr_max_full_ = 400.0f;
    float prim_r_[2] = {0.708f, 0.292f}, prim_g_[2] = {0.170f, 0.797f},
          prim_b_[2] = {0.131f, 0.046f}, white_[2] = {0.3127f, 0.3290f};
    bool hdr() const { return !cursorless && hdr_; }
    float sdr_white() const { return sdr_white_; }
    float hdr_min() const { return hdr_min_; }
    float hdr_max() const { return hdr_max_; }
    float hdr_max_full() const { return hdr_max_full_; }
    const float* prim_r() const { return prim_r_; }
    const float* prim_g() const { return prim_g_; }
    const float* prim_b() const { return prim_b_; }
    const float* white() const { return white_; }
    HMONITOR forced_mon_ = nullptr;
    LONGLONG present = 0; UINT accumulated = 0;
    int refresh_hz = 0;   // desktop mode refresh; caps pointer-only frames to the display rate

    // The hardware cursor is never part of the duplicated image, and a pointer move is
    // not a desktop "present" (LastPresentTime == 0). Both are handled here: a pointer
    // move is promoted to a frame, and the shape is cached for the compositor.
    struct Pointer {
        bool valid = false;        // shape bytes have been read at least once
        bool visible = false;      // PointerPosition.Visible of the latest update
        UINT x = 0, y = 0;         // top-left of the shape, in output coords
        DXGI_OUTDUPL_POINTER_SHAPE_INFO si = {};
        std::vector<BYTE> shape;   // shape bytes from GetFramePointerShape
        bool moved = false;        // position/visibility changed in this acquire
        bool fresh_shape = false;  // shape bytes refreshed in this acquire
    } ptr;
    bool tracked = false;
    UINT last_x = 0, last_y = 0;
    bool last_vis = false;
    // DXGI reports nothing about the cursor until the user moves it, so a stream that
    // starts with a still cursor would have no pointer at all. Until the duplication
    // hands us a shape we take position+shape from the system cursor (GDI).
    bool dxgi_ptr = false;
    HCURSOR sys_cursor = nullptr;
    UINT sys_w = 0, sys_h = 0;
    RECT output_rect{};
    Pointer wire_cursor;
    HCURSOR wire_handle = nullptr;
    ULONGLONG wire_sample_at = 0;
    unsigned long long sys_fallbacks = 0;
    int sys_dbg = 0;
    unsigned long long ptr_only_frames = 0, ptr_frames = 0, shape_fetches = 0;
    unsigned long long ptr_updates = 0, ptr_hidden_updates = 0;

    ~Duplicator() {
        if (gdi_mem_) {
            if (gdi_old_) SelectObject(gdi_mem_, gdi_old_);
            DeleteDC(gdi_mem_);
        }
        if (gdi_dib_) DeleteObject(gdi_dib_);
        if (gdi_desk_) CloseDesktop(gdi_desk_);
    }
    // Capture a monitor directly. Used when the screen lives on an adapter whose D3D device
    // cannot be created (virtual/headless displays): the device comes from a real GPU and WGC
    // still grabs the monitor.
    bool init_monitor(ID3D11Device* dev, HMONITOR mon, RECT rect) {
        dev_ = dev;
        idx_ = -1;
        cursorless = true;
        forced_mon_ = mon;
        output_rect = rect;
        HRESULT hr = wgc.start(dev_, mon);
        printf("WGC monitor rect=%ld,%ld %ldx%ld start=0x%08lX\n", (long)rect.left, (long)rect.top,
               (long)(rect.right - rect.left), (long)(rect.bottom - rect.top), (unsigned long)hr);
        return SUCCEEDED(hr);
    }
    bool wgc_active() const { return cursorless && !gdi_mode_; }
    int rotation() const { return cursorless ? 0 : rotation_; }
    // Capture backends, chosen at start and demoted at runtime:
    //   mode 0 = auto (DXGI duplication first, WGC if it is refused)
    //   mode 1 = DXGI duplication only     mode 2 = WGC only
    bool init(ID3D11Device* dev, Com<IDXGIAdapter1>& adapter, int out_index, int mode) {
        dev_ = dev; idx_ = out_index; mode_ = mode;
        gdi_mode_ = false; fast_active_ = true;
        adapter_.reset(); adapter_.p = adapter.get();
        if (adapter_.p) adapter_.p->AddRef();
        if (mode == 2) { cursorless = true; return create(); }
        cursorless = false;
        if (mode == 1) return create();
        if (create()) return true;
        // Duplication gets refused outright on some sessions/adapters; WGC captures by monitor.
        printf("capture: DXGI duplication unavailable, trying WGC\n");
        wgc.stop();
        dup.reset();
        cursorless = true;
        rotation_ = 0;
        return create();
    }
    // Some GPU/driver combinations create DXGI duplication successfully but never deliver
    // a single frame (seen on the AMD 880M laptop: AcquireNextFrame times out forever while
    // WGC on the same monitor works). Fall back to WGC instead of staying without video.
    bool switch_to_wgc(const char* why) {
        if (cursorless || gdi_mode_) return false;
        printf("capture: %s, switching to WGC\n", why);
        dup.reset();
        acquired.reset();
        cursorless = true;
        return create();
    }
    // WGC may hand back a surface that does not match the encode target (16-bit desktop, scaled
    // virtual monitor, rotated output described differently). DXGI duplication always yields the
    // output's own BGRA8 back buffer, so a live session can demote to it instead of ending.
    bool switch_to_dxgi(const char* why) {
        if (!cursorless || forced_mon_ || gdi_mode_) return false;
        printf("capture: WGC unusable (%s), switching to DXGI duplication\n", why);
        wgc.stop();
        acquired.reset();
        dup.reset();
        cursorless = false;
        return create();
    }
    // (Re)create the duplication. Desktop duplication is invalidated by mode changes,
    // secure-desktop switches and display resets; a long session must recover instead of dying.
    bool create() {
        if (forced_mon_) {
            HRESULT hr = wgc.start(dev_, forced_mon_);
            printf("WGC recreate start=0x%08lX\n", (unsigned long)hr);
            return SUCCEEDED(hr);
        }
        Com<IDXGIOutput> out;
        if (FAILED(adapter_->EnumOutputs(idx_, &out))) {
            printf("dup: EnumOutputs(%d) failed\n", idx_);
            return false;
        }
        DXGI_OUTPUT_DESC desc{};
        if (FAILED(out->GetDesc(&desc))) return false;
        output_rect = desc.DesktopCoordinates;
        printf("DXGI rect=%ld,%ld,%ld,%ld device=%ls\n",output_rect.left,output_rect.top,output_rect.right,output_rect.bottom,desc.DeviceName);
        if (cursorless) {
            rotation_ = 0;
            HRESULT hr = wgc.start(dev_, desc.Monitor);
            printf("WGC output=%d cursor_capture=off start=0x%08lX\n", idx_, (unsigned long)hr);
            return SUCCEEDED(hr);
        }
        rotation_ = (desc.Rotation == DXGI_MODE_ROTATION_ROTATE90 ||
                     desc.Rotation == DXGI_MODE_ROTATION_ROTATE180 ||
                     desc.Rotation == DXGI_MODE_ROTATION_ROTATE270) ? (int)desc.Rotation : 0;
        // Advanced colour state first (from the display config), then ask Duplication for
        // the scRGB 16F surface when HDR is active; DuplicateOutput1 falls back through the
        // list, and plain DuplicateOutput is the last resort on older drivers.
        hdr_ = false; sdr_white_ = 240.0f;
        query_display_hdr(desc.DeviceName, hdr_, sdr_white_);
        Com<IDXGIOutput6> out6;
        if (SUCCEEDED(out->QueryInterface(__uuidof(IDXGIOutput6), (void**)&out6)) && out6) {
            DXGI_OUTPUT_DESC1 d1 = {};
            if (SUCCEEDED(out6->GetDesc1(&d1))) {
                if (d1.MaxLuminance > 0) hdr_max_ = d1.MaxLuminance;
                if (d1.MaxFullFrameLuminance > 0) hdr_max_full_ = d1.MaxFullFrameLuminance;
                if (d1.MinLuminance > 0) hdr_min_ = d1.MinLuminance;
                for (int i = 0; i < 2; ++i) {
                    prim_r_[i] = d1.RedPrimary[i]; prim_g_[i] = d1.GreenPrimary[i];
                    prim_b_[i] = d1.BluePrimary[i]; white_[i] = d1.WhitePoint[i];
                }
            }
        }
        printf("display: gdi=%ls hdr=%d sdr_white=%.1f max_lum=%.0f min_lum=%.3f max_full=%.0f\n",
               desc.DeviceName, hdr_ ? 1 : 0, sdr_white_, hdr_max_, hdr_min_, hdr_max_full_);
        HRESULT hr = E_FAIL;
        Com<IDXGIOutput5> out5;
        if (SUCCEEDED(out->QueryInterface(__uuidof(IDXGIOutput5), (void**)&out5)) && out5) {
            const DXGI_FORMAT want[] = {DXGI_FORMAT_R16G16B16A16_FLOAT,
                                        DXGI_FORMAT_B8G8R8A8_UNORM};
            hr = out5->DuplicateOutput1(dev_, 0, 2, want, &dup);
            if (FAILED(hr)) printf("dup: DuplicateOutput1 failed hr=0x%08lX, trying legacy\n", (unsigned long)hr);
        }
        if (FAILED(hr)) {
            Com<IDXGIOutput1> out1;
            if (FAILED(out->QueryInterface(__uuidof(IDXGIOutput1), (void**)&out1)) || !out1) {
                printf("dup: QI IDXGIOutput1 failed\n");
                return false;
            }
            hr = out1->DuplicateOutput(dev_, &dup);
            if (FAILED(hr)) {
                printf("dup: DuplicateOutput failed hr=0x%08lX\n", (unsigned long)hr);
                return false;
            }
        }
        {
            DXGI_OUTDUPL_DESC dd{};
            dup->GetDesc(&dd);
            const auto& rr = dd.ModeDesc.RefreshRate;
            refresh_hz = rr.Denominator ? (int)((double)rr.Numerator / (double)rr.Denominator + 0.5) : 0;
        }
        return true;
    }
    // Fallback supplier for the compositor: screen position + shape bytes of the real
    // system cursor, only used until DXGI reports the pointer itself.
    bool poll_system_cursor() {
        CURSORINFO ci = {sizeof(CURSORINFO)};
        const BOOL gotc = GetCursorInfo(&ci);
        if (getenv("S32_PTR_DEBUG") && sys_fallbacks == 0 && ++sys_dbg < 4)
            printf("pointer: fallback GetCursorInfo=%d flags=0x%lX hcur=%p pos=%ld,%ld\n",
                   (int)gotc, ci.flags, (void*)ci.hCursor, ci.ptScreenPos.x, ci.ptScreenPos.y);
        if (!gotc || !(ci.flags & CURSOR_SHOWING) || !ci.hCursor) return false;
        ptr.x = (UINT)std::max<LONG>(0, ci.ptScreenPos.x);
        ptr.y = (UINT)std::max<LONG>(0, ci.ptScreenPos.y);
        ptr.visible = true;
        if (!tracked || ptr.x != last_x || ptr.y != last_y || !last_vis) {
            ptr.moved = true;
            tracked = true; last_x = ptr.x; last_y = ptr.y; last_vis = true;
        }
        if (ci.hCursor != sys_cursor || !ptr.valid) {
            if (read_system_shape(ci.hCursor, ptr)) {
                ptr.fresh_shape = true;
                sys_w = ptr.si.Width; sys_h = ptr.si.Height; sys_cursor = ci.hCursor;
                ++sys_fallbacks;
            }
        }
        return ptr.valid;
    }

    static bool read_system_shape(HCURSOR cursor, Pointer& result, bool exact_mask = false) {
            ICONINFO ii = {};
            if (!GetIconInfo(cursor, &ii)) return false;
            bool valid = false;
            BITMAP bm = {};
            HBITMAP col = ii.hbmColor, mask = ii.hbmMask;
            // GDI's DrawIconEx composes with AND/XOR: it drops the 32 bpp alpha channel and
            // mangles the colours (a blue busy ring came out green/yellow). Read the bitmap
            // itself instead - the alpha is in there for every modern cursor.
            if ((col || (exact_mask && mask)) && GetObject(col ? col : mask, sizeof(bm), &bm)) {
                const int w = (int)bm.bmWidth, h = (int)bm.bmHeight / (col ? 1 : 2);
                if (w > 0 && h > 0 && w <= 256 && h <= 256) {
                    BITMAPINFO bi = {};
                    bi.bmiHeader.biSize = sizeof(BITMAPINFOHEADER);
                    bi.bmiHeader.biWidth = w;
                    bi.bmiHeader.biHeight = -h;   // top-down
                    bi.bmiHeader.biPlanes = 1;
                    bi.bmiHeader.biBitCount = 32;
                    bi.bmiHeader.biCompression = BI_RGB;
                    std::vector<BYTE> px((size_t)w * h * 4, 0);
                    HDC hdc = CreateCompatibleDC(nullptr);
                    bool got = false, have_mask = false;
                    if (hdc && col && bm.bmBitsPixel == 32 &&
                        GetDIBits(hdc, col, 0, (UINT)h, px.data(), &bi, DIB_RGB_COLORS)) {
                        unsigned long long asum = 0;
                        for (size_t i = 3; i < px.size(); i += 4) asum += px[i];
                        if (asum) got = true;      // real per-pixel alpha: use it as is
                    }
                    if (!got && hdc) {
                        // legacy cursor: no alpha channel, the AND mask decides transparency.
                        // Two renders (black / white background) recover colour and mask.
                        std::vector<BYTE> onb((size_t)w * h * 4, 0), onw((size_t)w * h * 4, 0);
                        void* pb = nullptr; void* pw = nullptr;
                        HBITMAP dbb = hdc ? CreateDIBSection(hdc, &bi, DIB_RGB_COLORS, &pb, nullptr, 0) : nullptr;
                        HBITMAP dbw = hdc ? CreateDIBSection(hdc, &bi, DIB_RGB_COLORS, &pw, nullptr, 0) : nullptr;
                        if (dbb && dbw && pb && pw) {
                            memset(pb, 0x00, (size_t)w * h * 4);
                            memset(pw, 0xFF, (size_t)w * h * 4);
                            HGDIOBJ old = SelectObject(hdc, dbb);
                            const BOOL black = DrawIconEx(hdc, 0, 0, cursor, w, h, 0, nullptr, DI_NORMAL);
                            SelectObject(hdc, dbw);
                            const BOOL white = DrawIconEx(hdc, 0, 0, cursor, w, h, 0, nullptr, DI_NORMAL);
                            SelectObject(hdc, old);
                            memcpy(onb.data(), pb, (size_t)w * h * 4);
                            memcpy(onw.data(), pw, (size_t)w * h * 4);
                            for (size_t i = 0; i < px.size(); i += 4) {
                                const bool masked = (onb[i] ^ onw[i]) || (onb[i + 1] ^ onw[i + 1]) ||
                                                    (onb[i + 2] ^ onw[i + 2]);
                                px[i] = onb[i]; px[i + 1] = onb[i + 1]; px[i + 2] = onb[i + 2];
                                // On black gives XOR bits; a different RGB on white means AND=1.
                                px[i + 3] = (exact_mask ? masked : !masked) ? 0xFF : 0x00;
                            }
                            got = black && white;
                            have_mask = exact_mask;
                        }
                        if (dbb) DeleteObject(dbb);
                        if (dbw) DeleteObject(dbw);
                    }
                    if (hdc) DeleteDC(hdc);
                    if (got) {
                        result.shape.swap(px);
                        result.si.Type = have_mask ? DXGI_OUTDUPL_POINTER_SHAPE_TYPE_MASKED_COLOR
                                                   : DXGI_OUTDUPL_POINTER_SHAPE_TYPE_COLOR;
                        result.si.Width = (UINT)w;
                        result.si.Height = (UINT)h;
                        result.si.Pitch = (UINT)w * 4;
                        result.si.HotSpot = {(LONG)ii.xHotspot, (LONG)ii.yHotspot};
                        valid = result.valid = true;
                    }
                }
            }
            if (col) DeleteObject(col);
            if (mask) DeleteObject(mask);
            return valid;
    }

    // Publish the live pointer into the CURS slot. Cheap: a mutex and a few words. The shape
    // bytes are hashed and copied only when the shape itself changed, so the common case is a
    // position update and nothing else.
    void publish_cursor() {
        // Use the same Windows desktop cursor on each output, independent of DXGI.
        // DXGI pointer updates still drive the legacy compositor and pointer-only frames.
        if (!g_curs_enabled) return;
        const auto now = GetTickCount64();
        if (now - wire_sample_at < 8) return;
        wire_sample_at = now;
        CURSORINFO ci{sizeof(ci)};
        const bool has_cursor = GetCursorInfo(&ci) && (ci.flags & CURSOR_SHOWING) && ci.hCursor;
        const bool on_output = has_cursor && PtInRect(&output_rect, ci.ptScreenPos);
        const bool is_default = has_cursor && g_curs_send_default && ci.hCursor == LoadCursor(NULL, IDC_ARROW);
        bool with_shape = false;
        if (has_cursor && ci.hCursor != wire_handle && (is_default || read_system_shape(ci.hCursor, wire_cursor, true))) {
            wire_handle = ci.hCursor;
            with_shape = true;
        }
        const auto& src = wire_cursor;
        const bool visible = on_output && ci.hCursor == wire_handle && (is_default || src.valid);
        std::lock_guard<std::mutex> lk(g_cpub.m);
        if (with_shape && (is_default || src.valid)) {
            const uint32_t h = is_default ? CURS_DEFAULT_ID
                                          : curs_hash(src.si.Type, src.si.Width, src.si.Height,
                                                      src.si.Pitch, src.si.HotSpot.x, src.si.HotSpot.y,
                                                      src.shape.data(), src.shape.size());
            if (!g_cpub.have_shape || g_cpub.sid != h || g_cpub.sdef != is_default) {
                if (g_cpub.have_shape)
                    printf("cursor: shape %08X -> %08X%s (dxgi_type=%u %ux%u pitch=%u hotspot=%d,%d bytes=%u)\n",
                           g_cpub.sid, h, is_default ? " DEFAULT" : "", src.si.Type, src.si.Width,
                           src.si.Height, src.si.Pitch, (int)src.si.HotSpot.x,
                           (int)src.si.HotSpot.y, is_default ? 0u : (unsigned)src.shape.size());
                g_cpub.sid = h;
                g_cpub.sdef = is_default;
                g_cpub.stype = is_default ? 0 : curs_wire_type(src.si.Type);
                g_cpub.sw = is_default ? 0 : (uint16_t)src.si.Width;
                g_cpub.sh = is_default ? 0 : (uint16_t)src.si.Height;
                g_cpub.spitch = is_default ? 0 : (uint16_t)src.si.Pitch;
                g_cpub.shx = is_default ? 0 : (int16_t)src.si.HotSpot.x;
                g_cpub.shy = is_default ? 0 : (int16_t)src.si.HotSpot.y;
                if (is_default) g_cpub.sbytes.clear(); else g_cpub.sbytes = src.shape;
                g_cpub.have_shape = true;
                ++g_cpub.shape_seq;
                fflush(stdout);
            }
        }
        const LONG x = visible ? ci.ptScreenPos.x - output_rect.left - (is_default ? 0 : src.si.HotSpot.x) : 0;
        const LONG y = visible ? ci.ptScreenPos.y - output_rect.top - (is_default ? 0 : src.si.HotSpot.y) : 0;
        if (g_cpub.have_pos && !with_shape && g_cpub.px == x && g_cpub.py == y && g_cpub.pvis == visible) return;
        g_cpub.px = (int16_t)std::clamp<LONG>(x, INT16_MIN, INT16_MAX);
        g_cpub.py = (int16_t)std::clamp<LONG>(y, INT16_MIN, INT16_MAX);
        g_cpub.pvis = visible ? 1 : 0;
        g_cpub.have_pos = true;
        ++g_cpub.pos_seq;
    }

    // ---- GDI capture for the secure/login desktop (Winlogon) ----
    // DXGI duplication yields no frames on Winlogon and WGC is refused for SYSTEM
    // without a user session, but GDI BitBlt on the active input desktop works.
    // Frames are uploaded to a BGRA texture and then use the normal GPU pipeline.
    bool gdi_mode_ = false;
    HDESK gdi_desk_ = nullptr;
    std::wstring gdi_desk_name_;
    HDC gdi_mem_ = nullptr;
    HBITMAP gdi_dib_ = nullptr;
    HGDIOBJ gdi_old_ = nullptr;
    void* gdi_bits_ = nullptr;
    int gdi_w_ = 0, gdi_h_ = 0;
    RECT gdi_rect_{};
    Com<ID3D11Texture2D> gdi_tex_;
    Com<ID3D11DeviceContext> gdi_ctx_;
    unsigned long long gdi_frames_ = 0;
    bool gdi_active() const { return gdi_mode_; }
    bool hybrid_ = false;       // GDI mode that upgrades to DXGI/WGC on Default desktop
    bool fast_active_ = false;  // currently capturing with DXGI/WGC inside hybrid mode
    std::chrono::steady_clock::time_point hybrid_next_{};

    bool attach_input_desktop(bool force) {
        constexpr DWORD access = 0x0001 | 0x0100 | 0x0040 | 0x0080 | 0x0020 | 0x0008 | 0x0010;
        HDESK h = OpenInputDesktop(0, FALSE, access);
        if (!h) return false;
        wchar_t name[128] = {};
        DWORD need = 0;
        if (!GetUserObjectInformationW(h, 2, name, sizeof(name), &need)) name[0] = 0;
        // If the thread is already attached to this desktop (the normal Default case),
        // do not call SetThreadDesktop with a fresh handle: WGC's WinRT capture session
        // hangs when started after the thread desktop handle was replaced.
        HDESK cur = GetThreadDesktop(GetCurrentThreadId());
        wchar_t curname[128] = {};
        DWORD cneed = 0;
        if (cur && GetUserObjectInformationW(cur, 2, curname, sizeof(curname), &cneed) &&
            _wcsicmp(name, curname) == 0) {
            if (gdi_desk_) CloseDesktop(gdi_desk_);
            gdi_desk_ = h;
            gdi_desk_name_ = name;
            return true;
        }
        if (!force && gdi_desk_ && _wcsicmp(name, gdi_desk_name_.c_str()) == 0) {
            CloseDesktop(h);
            return true;
        }
        if (!SetThreadDesktop(h)) {
            DWORD e = GetLastError();
            CloseDesktop(h);
            printf("gdi: SetThreadDesktop(%ls) failed err=%lu\n", name, (unsigned long)e);
            return false;
        }
        if (gdi_desk_) CloseDesktop(gdi_desk_);
        gdi_desk_ = h;
        gdi_desk_name_ = name;
        printf("gdi: thread desktop -> %ls\n", name);
        return true;
    }

    bool switch_to_fast_capture() {
        if (!adapter_.p) return false;
        attach_input_desktop(false);  // SetThreadDesktop back to the current Default desktop
        Com<IDXGIAdapter1> a;
        a.p = adapter_.p;
        a.p->AddRef();
        const bool ok = init(dev_, a, idx_, 0);
        if (ok) {
            printf("capture: Default desktop -> DXGI/WGC high-fps (GDI kept for secure desktop)\n");
            fflush(stdout);
            return true;
        }
        gdi_mode_ = true;
        fast_active_ = false;
        cursorless = true;
        attach_input_desktop(false);
        printf("capture: fast capture refused on Default, staying on GDI\n");
        fflush(stdout);
        return false;
    }
    void switch_to_gdi_capture() {
        dup.reset();
        wgc.stop();
        acquired.reset();
        cursorless = true;
        gdi_mode_ = true;
        fast_active_ = false;
        rotation_ = 0;
        hdr_ = false;
        attach_input_desktop(false);
        printf("capture: secure desktop -> GDI fallback\n");
        fflush(stdout);
    }
    bool init_gdi(ID3D11Device* dev, int w, int h, Com<IDXGIAdapter1>& adapter, int out_index, RECT rect) {
        dev_ = dev;
        idx_ = out_index;
        adapter_.reset();
        adapter_.p = adapter.get();
        if (adapter_.p) adapter_.p->AddRef();
        hybrid_ = std::getenv("RTC_GDI_ONLY") == nullptr;
        fast_active_ = false;
        gdi_mode_ = true;
        cursorless = true;
        rotation_ = 0;
        hdr_ = false;
        mode_ = 3;
        if (w < 16 || h < 16) { printf("gdi: invalid size %dx%d\n", w, h); return false; }
        gdi_w_ = w; gdi_h_ = h;
        gdi_rect_ = rect;
        if (adapter.get() && out_index >= 0) {
            Com<IDXGIOutput> out;
            if (SUCCEEDED(adapter.get()->EnumOutputs((UINT)out_index, &out)) && out) {
                DXGI_OUTPUT_DESC od{};
                if (SUCCEEDED(out->GetDesc(&od))) output_rect = od.DesktopCoordinates;
            }
        }
        attach_input_desktop(true);
        // Session-0 DXGI reports every output of the active desktop at 0,0, so BitBlt on the
        // secondary screen copied the top-left of the primary one.  The attached desktop's own
        // EnumDisplayMonitors rects have the real positions; match by DXGI device name.
        if (adapter.get() && out_index >= 0) {
            Com<IDXGIOutput> out;
            if (SUCCEEDED(adapter.get()->EnumOutputs((UINT)out_index, &out)) && out) {
                DXGI_OUTPUT_DESC od{};
                if (SUCCEEDED(out->GetDesc(&od))) {
                    struct MonCtx { const wchar_t* dev; RECT rc; };
                    MonCtx ctx{od.DeviceName, RECT{0, 0, 0, 0}};
                    EnumDisplayMonitors(nullptr, nullptr, [](HMONITOR hm, HDC, LPRECT, LPARAM lp) -> BOOL {
                        auto* c = reinterpret_cast<MonCtx*>(lp);
                        MONITORINFOEXW mi{}; mi.cbSize = sizeof(mi);
                        if (GetMonitorInfoW(hm, reinterpret_cast<MONITORINFO*>(&mi)) && _wcsicmp(mi.szDevice, c->dev) == 0) {
                            c->rc = mi.rcMonitor; return FALSE;
                        }
                        return TRUE;
                    }, reinterpret_cast<LPARAM>(&ctx));
                    printf("gdi: monitor dev=%ls found=%d rect=%ld,%ld,%ld,%ld\n", od.DeviceName,
                           (int)(ctx.rc.right > ctx.rc.left), (long)ctx.rc.left, (long)ctx.rc.top,
                           (long)ctx.rc.right, (long)ctx.rc.bottom);
                    if (ctx.rc.right - ctx.rc.left == w && ctx.rc.bottom - ctx.rc.top == h) {
                        gdi_rect_ = ctx.rc; output_rect = ctx.rc;
                    }
                }
            }
        }
        if (gdi_rect_.right - gdi_rect_.left != w || gdi_rect_.bottom - gdi_rect_.top != h) {
            gdi_rect_.left = 0; gdi_rect_.top = 0; gdi_rect_.right = w; gdi_rect_.bottom = h;
        }
        if (!output_rect.right) { output_rect = gdi_rect_; }
        dev->GetImmediateContext(&gdi_ctx_);
        HDC screen = GetDC(nullptr);
        if (!screen) { printf("gdi: GetDC failed err=%lu\n", (unsigned long)GetLastError()); return false; }
        gdi_mem_ = CreateCompatibleDC(screen);
        BITMAPINFO bi = {};
        bi.bmiHeader.biSize = sizeof(BITMAPINFOHEADER);
        bi.bmiHeader.biWidth = gdi_w_;
        bi.bmiHeader.biHeight = -gdi_h_;
        bi.bmiHeader.biPlanes = 1;
        bi.bmiHeader.biBitCount = 32;
        bi.bmiHeader.biCompression = BI_RGB;
        gdi_bits_ = nullptr;
        gdi_dib_ = CreateDIBSection(screen, &bi, DIB_RGB_COLORS, &gdi_bits_, nullptr, 0);
        ReleaseDC(nullptr, screen);
        if (!gdi_mem_ || !gdi_dib_ || !gdi_bits_) {
            printf("gdi: DIB init failed err=%lu\n", (unsigned long)GetLastError());
            return false;
        }
        gdi_old_ = SelectObject(gdi_mem_, gdi_dib_);
        D3D11_TEXTURE2D_DESC td = {};
        td.Width = (UINT)gdi_w_;
        td.Height = (UINT)gdi_h_;
        td.MipLevels = 1;
        td.ArraySize = 1;
        td.Format = DXGI_FORMAT_B8G8R8A8_UNORM;
        td.SampleDesc.Count = 1;
        td.Usage = D3D11_USAGE_DEFAULT;
        td.BindFlags = 0;
        HRESULT hr = dev->CreateTexture2D(&td, nullptr, &gdi_tex_);
        printf("gdi: capture desktop=%ls %dx%d rect=%ld,%ld,%ld,%ld texture hr=0x%08lX\n",
               gdi_desk_name_.c_str(), gdi_w_, gdi_h_, gdi_rect_.left, gdi_rect_.top,
               gdi_rect_.right, gdi_rect_.bottom, (unsigned long)hr);
        if (!SUCCEEDED(hr) || !gdi_tex_) return false;
        hybrid_next_ = std::chrono::steady_clock::now() + std::chrono::milliseconds(200);
        if (hybrid_ && input_desktop_is_default()) switch_to_fast_capture();
        return true;
    }

    int acquire_gdi(ID3D11Texture2D** tex, UINT timeout_ms) {
        publish_cursor();
        // Check the active input desktop every few frames instead of only on frame 0, and
        // retry after a desktop change: GetDC/BitBlt on the old desktop fails once the
        // input desktop has been switched (Default <-> Winlogon / another desktop).
        if ((gdi_frames_ % 5) == 0) attach_input_desktop(false);
        if (!gdi_mem_ || !gdi_bits_ || !gdi_tex_ || !gdi_ctx_) return -1;
        for (int attempt = 0; attempt < 2; ++attempt) {
            if (attempt > 0) attach_input_desktop(false);
            HDC screen = GetDC(nullptr);
            if (!screen) {
                DWORD err = GetLastError();
                if (attempt == 0) continue;
                ++gdi_frames_;
                if (gdi_frames_ == 1 || (gdi_frames_ % 60) == 0)
                    printf("gdi: GetDC failed err=%lu\n", (unsigned long)err);
                return -1;
            }
            BOOL ok = BitBlt(gdi_mem_, 0, 0, gdi_w_, gdi_h_, screen, gdi_rect_.left, gdi_rect_.top,
                             SRCCOPY | CAPTUREBLT);
            DWORD lastErr = ok ? 0 : GetLastError();
            if (ok) {
                ReleaseDC(nullptr, screen);
                ++gdi_frames_;
                gdi_ctx_->UpdateSubresource(gdi_tex_.get(), 0, nullptr, gdi_bits_, (UINT)gdi_w_ * 4, 0);
                gdi_ctx_->Flush();
                *tex = gdi_tex_.get();
                return 1;
            }
            ReleaseDC(nullptr, screen);
            if (attempt == 0) continue;
            ++gdi_frames_;
            if (gdi_frames_ == 1 || (gdi_frames_ % 60) == 0)
                printf("gdi: BitBlt failed err=%lu\n", (unsigned long)lastErr);
            return -1;
        }
        return -1;
    }

    // returns 1 = new frame in `tex`, 0 = no new frame, -1 = error.
    // The frame stays acquired until release() — DXGI only guarantees the surface
    // contents between AcquireNextFrame and ReleaseFrame.
    int acquire(ID3D11Texture2D** tex, UINT timeout_ms) {
        if (resize_pending) return -1;  // sticky even if detected while coalescing
        if (hybrid_) {
            const auto now = std::chrono::steady_clock::now();
            if (now >= hybrid_next_) {
                hybrid_next_ = now + std::chrono::milliseconds(200);
                const bool is_default = input_desktop_is_default();
                if (fast_active_ && !is_default) switch_to_gdi_capture();
                else if (!fast_active_ && is_default) switch_to_fast_capture();
            }
        }
        if (gdi_mode_) return acquire_gdi(tex, timeout_ms);
        if (cursorless) {
            publish_cursor();
            LONGLONG timestamp = 0;
            const HRESULT hr = wgc.acquire(&acquired, &timestamp, watch_resize);
            if (watch_resize && hr == DXGI_ERROR_MODE_CHANGE_IN_PROGRESS) resize_pending = true;
            if (FAILED(hr)) { printf("WGC read hr=0x%08lX\n", (unsigned long)hr); release(); return -1; }
            if (hr == S_FALSE) { if (timeout_ms) Sleep(timeout_ms); return 0; }
            LARGE_INTEGER freq{};
            QueryPerformanceFrequency(&freq);
            present = (LONGLONG)(timestamp * (freq.QuadPart / 10000000.0));
            accumulated = 1;
            *tex = acquired.get();
            return 1;
        }
        DXGI_OUTDUPL_FRAME_INFO info = {};
        Com<IDXGIResource> res;
        if (acquired) acquired.reset();
        *tex = nullptr;
        HRESULT hr = dup->AcquireNextFrame(timeout_ms, &info, &res);
        if (hr == DXGI_ERROR_ACCESS_LOST) {
            DXGI_OUTDUPL_DESC before{};
            if (watch_resize) dup->GetDesc(&before);
            if (acquired) acquired.reset();
            dup.reset();
            recreates++;
            printf("dup: access lost, re-creating duplication #%d\n", recreates);
            const RECT old = output_rect;
            bool ok = false;
            for (int i = 0; i < 60 && !ok; i++) { ok = create(); if (!ok) Sleep(50); }
            if (!ok) { printf("dup: re-create failed\n"); return -1; }
            DXGI_OUTDUPL_DESC after{};
            if (watch_resize) dup->GetDesc(&after);
            if (watch_resize && (before.ModeDesc.Width != after.ModeDesc.Width ||
                                 before.ModeDesc.Height != after.ModeDesc.Height ||
                                 old.right-old.left != output_rect.right-output_rect.left ||
                                 old.bottom-old.top != output_rect.bottom-output_rect.top)) {
                printf("DXGI resize after access lost: %ldx%ld -> %ldx%ld\n", old.right-old.left, old.bottom-old.top,
                       output_rect.right-output_rect.left, output_rect.bottom-output_rect.top);
                resize_pending = true;
                return -1;
            }
            hr = dup->AcquireNextFrame(timeout_ms, &info, &res);
        }
        publish_cursor();
        if (hr == DXGI_ERROR_WAIT_TIMEOUT) return 0;
        if (FAILED(hr)) {
            printf("dup: AcquireNextFrame hr=0x%08lX\n", (unsigned long)hr);
            return -1;
        }
        present = info.LastPresentTime.QuadPart; accumulated = info.AccumulatedFrames;
        // Pointer bookkeeping has to happen before ReleaseFrame: GetFramePointerShape only
        // answers for the frame that is currently acquired. LastPresentTime == 0 means the
        // desktop image did not change and DXGI only reports pointer movement.
        // PointerPosition is only valid when LastMouseUpdateTime is set -- in every other
        // frame DXGI leaves it zeroed, so reading it unconditionally makes the pointer
        // flicker off (and generates bogus "moved" events).
        // A shape update also carries a valid pointer position (that is how the very first
        // frame of a session tells us where the cursor is before the user moves it).
        const bool mouse_update = info.LastMouseUpdateTime.QuadPart != 0 || info.PointerShapeBufferSize != 0;
        ptr.moved = false; ptr.fresh_shape = false;
        if (mouse_update) {
            const DXGI_OUTDUPL_POINTER_POSITION pp = info.PointerPosition;
            ptr.visible = pp.Visible != FALSE;
            ++ptr_updates; if (!ptr.visible) ++ptr_hidden_updates;
            ptr.x = (UINT)std::max<LONG>(0, pp.Position.x);
            ptr.y = (UINT)std::max<LONG>(0, pp.Position.y);
            if (!tracked || ptr.x != last_x || ptr.y != last_y || ptr.visible != last_vis) {
                ptr.moved = true;
                tracked = true; last_x = ptr.x; last_y = ptr.y; last_vis = ptr.visible;
            }

        }
        if (info.PointerShapeBufferSize) {
            if (ptr.shape.size() < info.PointerShapeBufferSize) ptr.shape.resize(info.PointerShapeBufferSize);
            UINT need = (UINT)ptr.shape.size();
            DXGI_OUTDUPL_POINTER_SHAPE_INFO si = {};
            HRESULT sh = dup->GetFramePointerShape(need, ptr.shape.data(), &need, &si);
            if (FAILED(sh) && need && need != ptr.shape.size()) {  // buffer was too small: resize and retry once
                ptr.shape.resize(need);
                sh = dup->GetFramePointerShape(need, ptr.shape.data(), &need, &si);
            }
            if (SUCCEEDED(sh)) {
                ptr.si = si; ptr.valid = true; ptr.fresh_shape = true; ptr.shape.resize(need); ++shape_fetches;
                dxgi_ptr = true;

            } else if (!ptr.valid) {
                printf("dup: GetFramePointerShape hr=0x%08lX need=%u\n", (unsigned long)sh, need);
            }
        }
        if (!dxgi_ptr) poll_system_cursor();
        if (present) {
            if (FAILED(res->QueryInterface(__uuidof(ID3D11Texture2D), (void**)&acquired))) {
                dup->ReleaseFrame(); return -1;
            }
            if (ptr.visible) ++ptr_frames;
            *tex = acquired.get();
            return 1;
        }
        // Pointer-only update: no desktop present, but the acquired surface still holds the
        // current desktop image, so treat the move as a new frame (this is the whole point:
        // ~23 fps -> display refresh rate while the user is moving the mouse).
        if ((mouse_update && (ptr.moved || ptr.fresh_shape)) ||
            (!dxgi_ptr && ptr.moved)) {
            if (FAILED(res->QueryInterface(__uuidof(ID3D11Texture2D), (void**)&acquired))) {
                dup->ReleaseFrame(); return -1;
            }
            ++ptr_only_frames;
            if (ptr.visible) ++ptr_frames;
            *tex = acquired.get();
            return 1;
        }
        dup->ReleaseFrame();
        return 0;
    }
    void release() {
        if (gdi_mode_) return;
        if (cursorless) wgc.release();
        if (dup) dup->ReleaseFrame();
        acquired.reset();
    }
};

// ---------------------------------------------------------------- main
struct Opts {
    bool capture_wgc = false;
    int capture_mode = 0;   // 0 auto, 1 DXGI duplication only, 2 WGC only
    double seconds = 8.0;
    bool paced = true, threaded = false;
    int queue = 2, delay_ms = 0;
    bool pattern = false;
    bool codec_test = false;
    int async = 4;
    UINT bind = D3D11_BIND_RENDER_TARGET | D3D11_BIND_VIDEO_ENCODER;
    UINT misc = 0;
    const char* out = "out/s23.h264";
    int output_index = 0;
    int kbps = 15000;
    const char* kbps_file = "";  // polled at runtime; a changed number re-applies TargetKbps
    const char* idr_file = "";   // polled each frame: a changed number forces an IDR on that frame
    const char* pointer_file = "";  // polled every 100 ms: 1 = composite the host pointer, 0 = do not
    int cursor_port = 0;            // CURS channel (shape + position), 0 = off
    bool cursor_default = true;     // send DEFAULT when the host cursor is the plain scheme arrow
    int fps = 60;
    int bufkb = -1;  // -1 = derive from kbps; smaller = lower latency, risk of NOT_ENOUGH_BUFFER at init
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
#include "pointer.hpp"   // needs Com<> and Duplicator::Pointer, so it comes after them
#include "capture_convert.hpp"
#include "threaded.hpp"
#ifdef RTC_TRIAL_NVENC
#include "nvenc_trial.hpp"
#endif

static UINT parse_bind(const std::string& s) {
    if (s == "rt") return D3D11_BIND_RENDER_TARGET;
    if (s == "rtve") return D3D11_BIND_RENDER_TARGET | D3D11_BIND_VIDEO_ENCODER;
    if (s == "rtvesr") return D3D11_BIND_RENDER_TARGET | D3D11_BIND_VIDEO_ENCODER | D3D11_BIND_SHADER_RESOURCE;
    if (s == "rtdecve") return D3D11_BIND_RENDER_TARGET | D3D11_BIND_DECODER | D3D11_BIND_VIDEO_ENCODER;
    return (UINT)strtoul(s.c_str(), nullptr, 0);
}

// Scope the DRR request to this capture process. Older Windows versions can
// still capture without the optional compositor API; no display mode is set.
class CaptureClockBoost {
    using Fn = HRESULT (WINAPI*)(BOOL);
    HMODULE library = nullptr;
    Fn release = nullptr;
public:
    explicit CaptureClockBoost(bool wanted) {
        if (!wanted) return;
        library = LoadLibraryExW(L"dcomp.dll", nullptr, LOAD_LIBRARY_SEARCH_SYSTEM32);
        Fn call = library ? reinterpret_cast<Fn>(GetProcAddress(library, "DCompositionBoostCompositorClock")) : nullptr;
        const HRESULT hr = call ? call(TRUE) : E_NOTIMPL;
        if (hr == S_OK) { release = call; printf("compositor boost acquired\n"); }
        else printf("compositor boost unavailable hr=0x%08lX; continuing capture\n", (unsigned long)hr);
    }
    ~CaptureClockBoost() {
        if (release) {
            const HRESULT hr = release(FALSE);
            if (hr == S_OK) printf("compositor boost released\n");
            else printf("compositor boost release hr=0x%08lX\n", (unsigned long)hr);
        }
        if (library) FreeLibrary(library);
    }
    CaptureClockBoost(const CaptureClockBoost&) = delete;
    CaptureClockBoost& operator=(const CaptureClockBoost&) = delete;
};

int main(int argc, char** argv) {
    setvbuf(stdout, nullptr, _IONBF, 0);  // stats must survive a kill; a crashed run is exactly when we need them
    Opts o;
    for (int i = 1; i < argc; i++) {
        std::string a = argv[i];
        auto next = [&]() { if (++i >= argc) { fprintf(stderr,"missing value for %s\n",a.c_str()); exit(1); } return std::string(argv[i]); };
        if (a == "--seconds") o.seconds = atof(next().c_str());
        else if (a == "--threaded") o.threaded = true;
        else if (a == "--capture-wgc") o.capture_wgc = true;
        else if (a == "--capture") {
            const std::string v = next();
            o.capture_mode = v == "wgc" ? 2 : (v == "dxgi" ? 1 : (v == "gdi" ? 3 : 0));
        }
        else if (a == "--queue") o.queue = atoi(next().c_str());
        else if (a == "--encode-delay-ms") o.delay_ms = atoi(next().c_str());
        else if (a == "--unpaced") o.paced = false;
        else if (a == "--pattern") o.pattern = true;
        else if (a == "--codec-selftest") o.codec_test = true;
        else if (a == "--async") o.async = atoi(next().c_str());
        else if (a == "--bind") o.bind = parse_bind(next());
        else if (a == "--shared") o.misc = D3D11_RESOURCE_MISC_SHARED;
        else if (a == "--out") o.out = strdup(next().c_str());
        else if (a == "--output") o.output_index = atoi(next().c_str());
        else if (a == "--kbps") o.kbps = atoi(next().c_str());
        else if (a == "--kbps-file") o.kbps_file = strdup(next().c_str());
        else if (a == "--idr-file") o.idr_file = strdup(next().c_str());
        else if (a == "--pointer-file") o.pointer_file = strdup(next().c_str());
        else if (a == "--cursor-port") o.cursor_port = atoi(next().c_str());
        else if (a == "--cursor-default") o.cursor_default = atoi(next().c_str()) != 0;
        else if (a == "--fps") o.fps = atoi(next().c_str());
        else if (a == "--bufkb") o.bufkb = atoi(next().c_str());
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
    const char* lowLatEnv = getenv("HERMES_LOW_LATENCY");
    const bool lowLat = lowLatEnv && *lowLatEnv && lowLatEnv[0] != '0';
    if (lowLat && o.queue > 1) o.queue = 1;

#ifdef RTC_TRIAL_NATIVE_SIZE
    // DXGI output coordinates must use the same physical pixels as WGC and input_server.
    using DpiAwareness = BOOL (WINAPI*)(HANDLE);
    auto dpi = reinterpret_cast<DpiAwareness>(GetProcAddress(GetModuleHandleW(L"user32.dll"), "SetProcessDpiAwarenessContext"));
    if (!dpi || !dpi(reinterpret_cast<HANDLE>(static_cast<INT_PTR>(-4)))) SetProcessDPIAware();
    int W = 1920, H = 1080;
#else
    const int W = 1920, H = 1080;
#endif
    printf("== S2.3 in-process oneVPL encode: %dx%d @60fps, %d kbps CBR, async=%d, bind=0x%X misc=0x%X src=%s paced=%d out=%s\n",
           W, H, o.kbps, o.async, o.bind, o.misc, o.pattern ? "pattern" : "dxgi-dup", (int)o.paced, o.out);

    CaptureClockBoost capture_clock(o.fps > 60 && !o.pattern && !o.codec_test && !o.enum_impls && !o.probe_internal);
    // ---- device
    Com<IDXGIFactory1> factory;
    if (FAILED(CreateDXGIFactory1(__uuidof(IDXGIFactory1), (void**)&factory))) {
        printf("FATAL: CreateDXGIFactory1\n");
        return 2;
    }
    Com<IDXGIAdapter1> adapter;
    // Two GPUs means the second screen hangs off another adapter, and desktop duplication only
    // works on the adapter that owns the output. Collect every attached output, order them the
    // way input_server does (top, then left), and treat --output N as an index into that list.
    UINT wanted_output = (UINT)(o.output_index < 0 ? 0 : o.output_index);
    UINT chosen_adapter = 0;
    UINT device_adapter = 0;
    RECT chosen_rect{};
    {
        struct Pick {
            LONG top, left;
            UINT adapter, output;
            RECT rect;
            bool rotated;
        };
        std::vector<Pick> picks;
        // One authoritative list, identical to input_server._dxgi_all_outputs: adapter-major over
        // every adapter, attached outputs only, virtual adapters skipped while a real one still
        // offers a screen. Both the encoder and the pointer resolver address screens by position
        // in this list, so a shorter list here (it used to stop after adapter 0) left the second
        // GPU's screen visible in the viewer's tabs but impossible to capture.
        for (UINT ai = 0; ai < 64; ++ai) {
            Com<IDXGIAdapter1> a;
            if (FAILED(factory->EnumAdapters1(ai, &a)) || !a) break;
            DXGI_ADAPTER_DESC1 ad{};
            if (FAILED(a->GetDesc1(&ad))) continue;
            // A virtual display adapter can own a desktop yet refuse a D3D device, which takes
            // the process down. Skip it while any real adapter still offers a screen.
            if (ai != 0 && adapter_is_virtual(ad)) {
                printf("adapter %u skipped (virtual): %ls\n", ai, ad.Description);
                bool other_real = false;
                for (UINT bi = 0; bi < 8 && !other_real; ++bi) {
                    if (bi == ai) continue;
                    Com<IDXGIAdapter1> b;
                    if (FAILED(factory->EnumAdapters1(bi, &b)) || !b) break;
                    DXGI_ADAPTER_DESC1 bd{};
                    if (SUCCEEDED(b->GetDesc1(&bd)) && !adapter_is_virtual(bd)) {
                        for (UINT oi = 0;; ++oi) {
                            Com<IDXGIOutput> o2;
                            if (FAILED(b->EnumOutputs(oi, &o2)) || !o2) break;
                            DXGI_OUTPUT_DESC od{};
                            if (SUCCEEDED(o2->GetDesc(&od)) && od.AttachedToDesktop) { other_real = true; break; }
                        }
                    }
                }
                if (other_real) continue;
            }
            for (UINT oi = 0;; ++oi) {
                Com<IDXGIOutput> out;
                if (FAILED(a->EnumOutputs(oi, &out)) || !out) break;
                DXGI_OUTPUT_DESC d{};
                if (FAILED(out->GetDesc(&d))) continue;
                if (!d.AttachedToDesktop) continue;   // input_server lists attached outputs only
                // Position in this list must equal the DXGI output index: input_server resolves the
                // selected index against EnumOutputs order, so skipping an output (detached, or on
                // a virtual adapter) shifted every later index onto the wrong screen.
                // A rotated screen needs a rotated frame; while some screen is upright, prefer it,
                // because the capture path cannot serve a rotated one.
                Pick p{d.DesktopCoordinates.top, d.DesktopCoordinates.left, ai, oi, d.DesktopCoordinates,
                       d.Rotation != DXGI_MODE_ROTATION_IDENTITY && d.Rotation != DXGI_MODE_ROTATION_UNSPECIFIED};
                picks.push_back(p);
            }
        }
        // No re-sorting: the viewer's tab index, input_server's dxgi_output_rect(index) and this
        // list must all mean the same screen. Any local ordering here showed one display while the
        // pointer was placed on another (147: portrait left of the 4K).

        if (o.output_index >= 0 && (size_t)o.output_index < picks.size()) {
            chosen_adapter = picks[(size_t)o.output_index].adapter;
            wanted_output = picks[(size_t)o.output_index].output;
            chosen_rect = picks[(size_t)o.output_index].rect;
        }
        // Encode on the strongest real GPU. A screen may hang off a weaker or virtual adapter
        // whose device creation takes the process down; WGC can still grab that monitor.
        device_adapter = chosen_adapter;
        bool chosen_hw_encode = false;
#ifdef RTC_TRIAL_NVENC
        // A screen on an NVIDIA/AMD adapter can be encoded on that same adapter with FFmpeg
        // NVENC/AMF: DXGI duplication stays on the screen's own GPU and runs at its refresh
        // rate. The old Intel-first rule sent hybrid laptops (126K: screen on RTX 4070, Intel
        // iGPU present) through cross-adapter WGC, which capped the stream near 60 fps.
        {
            Com<IDXGIAdapter1> ca;
            if (SUCCEEDED(factory->EnumAdapters1(chosen_adapter, &ca)) && ca) {
                DXGI_ADAPTER_DESC1 cd{};
                if (SUCCEEDED(ca->GetDesc1(&cd)) && !adapter_is_virtual(cd) &&
                    (cd.VendorId == 0x10DE || cd.VendorId == 0x1002)) {
                    device_adapter = chosen_adapter;
                    chosen_hw_encode = true;
                }
            }
        }
#endif
        if (!chosen_hw_encode) {
            // oneVPL is an Intel runtime: handing it a device from another vendor takes the
            // process down, so encode on Intel when the box has one and capture other GPUs'
            // screens with WGC instead.
            size_t best_mem = 0;
            bool have = false, have_intel = false;
            for (UINT ai = 0;; ++ai) {
                Com<IDXGIAdapter1> a;
                if (FAILED(factory->EnumAdapters1(ai, &a)) || !a) break;
                DXGI_ADAPTER_DESC1 ad{};
                if (FAILED(a->GetDesc1(&ad))) continue;
                if (adapter_is_virtual(ad)) continue;
                const bool intel = ad.VendorId == 0x8086;
                if (intel && (!have_intel || ad.DedicatedVideoMemory > best_mem)) {
                    best_mem = ad.DedicatedVideoMemory;
                    device_adapter = ai;
                    have = have_intel = true;
                } else if (!have_intel && (!have || ad.DedicatedVideoMemory > best_mem)) {
                    best_mem = ad.DedicatedVideoMemory;
                    device_adapter = ai;
                    have = true;
                }
            }
        }
        if (FAILED(factory->EnumAdapters1(device_adapter, &adapter)) || !adapter) {
            printf("FATAL: EnumAdapters1(%u)\n", device_adapter);
            return 2;
        }
        printf("device on adapter %u, screen %d on adapter %u\n", device_adapter, o.output_index, chosen_adapter);
        printf("outputs seen=%d picked %d -> adapter %u output %d\n", (int)picks.size(), o.output_index, chosen_adapter, (int)wanted_output);
    }
#ifdef RTC_TRIAL_NATIVE_SIZE
    if (!o.codec_test && !o.pattern && !o.enum_impls) {
        // The monitor rect from the screen's OWN adapter is the truth for both backends: DXGI
        // duplication hands back the output's back buffer of that size, and WGC delivers the same
        // extents in the orientation the user sees. Enumerating the DEVICE adapter's output 0
        // instead described a different screen entirely (126: 4K rotated output on the Intel
        // adapter while the box duplicated the 1080p TV on another one).
        if (chosen_rect.right > chosen_rect.left && chosen_rect.bottom > chosen_rect.top) {
            W = chosen_rect.right - chosen_rect.left;
            H = chosen_rect.bottom - chosen_rect.top;
            printf("trial capture size: %dx%d (output %u, monitor rect, screen adapter %u)\n",
                   W, H, wanted_output, chosen_adapter);
        } else {
            Com<IDXGIOutput> output;
            DXGI_OUTPUT_DESC desc{};
            if (o.output_index < 0 || FAILED(adapter->EnumOutputs(wanted_output, &output))) {
                printf("capture: no output %u on the chosen adapter\n", wanted_output);
                return 2;
            }
            if (FAILED(output->GetDesc(&desc))) {
                printf("capture: GetDesc failed\n");
                return 2;
            }
            if (!desc.AttachedToDesktop) {
                printf("capture: output %u not attached\n", wanted_output);
                return 2;
            }
            W = desc.DesktopCoordinates.right - desc.DesktopCoordinates.left;
            H = desc.DesktopCoordinates.bottom - desc.DesktopCoordinates.top;
            printf("trial capture size: %dx%d (output %u, rotation %d)\n", W, H, wanted_output, (int)desc.Rotation);
        }
        // A rotated screen is a normal screen: WGC hands back the pixels in the orientation the
        // user sees (147's portrait output arrives as 1080x1920). Only geometry sanity applies.
        if (W < 16 || H < 16 || W > 8192 || H > 8192 || (W & 1) || (H & 1)) return 2;
    }
#endif
    UINT flags = D3D11_CREATE_DEVICE_VIDEO_SUPPORT;  // required by the video encode path
    if (o.debug) flags |= D3D11_CREATE_DEVICE_DEBUG;
    D3D_FEATURE_LEVEL want[] = {D3D_FEATURE_LEVEL_11_1, D3D_FEATURE_LEVEL_11_0};
    Com<ID3D11Device> dev;
    Com<ID3D11DeviceContext> ctx;
    D3D_FEATURE_LEVEL got;
    HRESULT hr = D3D11CreateDevice(adapter.get(), D3D_DRIVER_TYPE_UNKNOWN, nullptr, flags, want, 2,
                                   D3D11_SDK_VERSION, &dev, &got, &ctx);
    if (FAILED(hr)) {
        // A virtual display adapter can own a desktop yet refuse a D3D device. Keep the output
        // choice (WGC captures by monitor, not by adapter) and build the device elsewhere.
        printf("capture: adapter %u has no D3D device (0x%08lX), trying the others\n",
               chosen_adapter, (unsigned long)hr);
        for (UINT ai = 0; ai < 8 && FAILED(hr); ++ai) {
            if (ai == chosen_adapter) continue;
            Com<IDXGIAdapter1> alt;
            if (FAILED(factory->EnumAdapters1(ai, &alt)) || !alt) break;
            hr = D3D11CreateDevice(alt.get(), D3D_DRIVER_TYPE_UNKNOWN, nullptr, flags, want, 2,
                                   D3D11_SDK_VERSION, &dev, &got, &ctx);
            if (SUCCEEDED(hr)) {
                adapter.reset();
                alt->AddRef();
                adapter.p = alt.get();
                o.capture_wgc = true;
                printf("capture: using adapter %u with WGC\n", ai);
            }
        }
    }
    if (FAILED(hr)) {
        printf("FATAL: D3D11CreateDevice hr=0x%08lX\n", (unsigned long)hr);
        return 2;
    }
    printf("device ready (feature level 0x%X)\n", (unsigned)got);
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

    // The LAN package chooses the encoder on the same adapter that owns the output.
#ifdef RTC_TRIAL_NVENC
    DXGI_ADAPTER_DESC1 adapter_desc{};
    if (SUCCEEDED(adapter->GetDesc1(&adapter_desc)) && (adapter_desc.VendorId == 0x10DE || adapter_desc.VendorId == 0x1002) &&
        !o.enum_impls && !o.pattern) {
        return run_nvenc_trial(o, adapter, dev.get(), ctx.get(), W, H, adapter_desc.VendorId == 0x1002);
    }
#endif
    if(o.codec_test) return 4; // no synthetic input may fall through into desktop capture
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
    const char* lowLatEnv2 = getenv("HERMES_LOW_LATENCY");
    const bool lowLatOn = lowLatEnv2 && *lowLatEnv2 && lowLatEnv2[0] != '0';
    par.mfx.TargetUsage = (gameFast || lowLatOn) ? MFX_TARGETUSAGE_BEST_SPEED : MFX_TARGETUSAGE_BALANCED;
    if (const char* tu = getenv("S32_TU")) { int v = atoi(tu); if (v >= 1 && v <= 7) par.mfx.TargetUsage = (mfxU16)v; }
    printf("AVC target_usage=%u\n",par.mfx.TargetUsage);
    par.mfx.RateControlMethod = MFX_RATECONTROL_CBR;
    {
        // Fixed multiplier so runtime Reset can change bitrate without touching the multiplier.
        const int mult = 5;
        par.mfx.BRCParamMultiplier = (mfxU16)mult;
        par.mfx.TargetKbps = (mfxU16)((o.kbps + mult - 1) / mult);
        const int bufkb = o.bufkb >= 0 ? o.bufkb : std::max(1, o.kbps / 8);
        par.mfx.BufferSizeInKB = (mfxU16)std::max(1, std::min(65535, (bufkb + mult - 1) / mult));
    }
    const char* cqpEnv = getenv("S32_GAME_CQP");
    if (std::string(o.out)=="s32:pipe" && cqpEnv && *cqpEnv && cqpEnv[0]!='0') {
        par.mfx.RateControlMethod=MFX_RATECONTROL_CQP;
        par.mfx.QPI=23; par.mfx.QPP=25; par.mfx.QPB=27;
    }
    par.mfx.GopPicSize = (mfxU16)o.gop;
    par.mfx.GopRefDist = 1;      // no B frames
    par.mfx.IdrInterval = 1;     // every GOP starts with a real IDR (the driver ignores a forced IDR here)
    par.mfx.NumRefFrame = 3;
    par.mfx.LowPower = o.lowpower ? MFX_CODINGOPTION_ON : MFX_CODINGOPTION_OFF;
    par.mfx.FrameInfo.FourCC = MFX_FOURCC_NV12;
    par.mfx.FrameInfo.ChromaFormat = MFX_CHROMAFORMAT_YUV420;
    par.mfx.FrameInfo.PicStruct = MFX_PICSTRUCT_PROGRESSIVE;
    par.mfx.FrameInfo.FrameRateExtN = (mfxU32)(o.fps > 0 ? o.fps : 60);
    par.mfx.FrameInfo.FrameRateExtD = 1;
    par.mfx.FrameInfo.CropX = 0;
    par.mfx.FrameInfo.CropY = 0;
    par.mfx.FrameInfo.CropW = W;
    par.mfx.FrameInfo.CropH = H;
#ifdef RTC_TRIAL_NATIVE_SIZE
    par.mfx.FrameInfo.Width = (W + 15) & ~15;
    par.mfx.FrameInfo.Height = (H + 15) & ~15;
#else
    par.mfx.FrameInfo.Width = W;
    par.mfx.FrameInfo.Height = H;
#endif

    // Optional AVC CBR trial: keep adaptive bitrate control, but limit I-frame quantization.
    mfxExtCodingOption2 coding2 = {};
    coding2.Header.BufferId = MFX_EXTBUFF_CODING_OPTION2;
    coding2.Header.BufferSz = sizeof(coding2);
    mfxExtCodingOption2 queried2 = {};
    queried2.Header = coding2.Header;
    mfxExtBuffer* in_ext[] = {&coding2.Header};
    mfxExtBuffer* out_ext[] = {&queried2.Header};
    if (par.mfx.RateControlMethod == MFX_RATECONTROL_CBR) {
        if (const char* v = getenv("S32_CBR_MAX_QPI")) {
            int limit = atoi(v);
            if (limit > 0 && limit <= 51) {
                coding2.MaxQPI = (mfxU8)limit;
                par.ExtParam = in_ext;
                par.NumExtParam = 1;
            }
        }
    }
    mfxVideoParam q = par;
    if (q.NumExtParam) q.ExtParam = out_ext;
    sts = p_MFXVideoENCODE_Query(session, &par, &q);
    if (q.NumExtParam)
        printf("AVC CBR MaxQPI requested=%u queried=%u\n", coding2.MaxQPI, queried2.MaxQPI);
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
        int mode = o.capture_wgc ? 2 : o.capture_mode;
#ifdef RTC_CURSORLESS_ALL_OUTPUTS
        mode = 2;
#endif
        if (mode == 3) {
            use_dup = dup.init_gdi(dev.get(), W, H, adapter, (int)wanted_output, chosen_rect);
        } else if (chosen_adapter != device_adapter && chosen_rect.right > chosen_rect.left) {
            HMONITOR mon = MonitorFromRect(&chosen_rect, MONITOR_DEFAULTTONEAREST);
            use_dup = mon && dup.init_monitor(dev.get(), mon, chosen_rect);
        } else {
            use_dup = dup.init(dev.get(), adapter, (int)wanted_output, mode);
        }
        if (!use_dup) {
            printf("FATAL: no capture backend (DXGI duplication and WGC both refused)\n");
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
        printf("capture source: %s on output %d\n", dup.gdi_active() ? "GDI (active input desktop)" :
               (dup.cursorless ? "WGC (cursor excluded)" : "DXGI duplication"), (int)wanted_output);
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

    // ---- pointer compositing: duplication never contains the hardware cursor
    PointerRenderer pr;
    g_ptr_switch.init(o.pointer_file);   // --pointer-file: runtime on/off, polled every 100 ms
    Com<ID3D11RenderTargetView> bounce_rtv;
    if (!pr.init(dev.get(), ctx.get())) {
        printf("pointer: compositing disabled (%s)\n", pr.why);
    } else if (!o.pattern && FAILED(dev->CreateRenderTargetView(bounce.get(), nullptr, &bounce_rtv))) {
        printf("pointer: CreateRenderTargetView(bounce) failed, no compositing\n");
    } else {
        printf("pointer: compositor ready (quad + alpha blend, GPU)\n");
    }

    // ---- cursor channel (SHAPE on change + POS at ~120 Hz), independent of the video.
    // Everything above already publishes into g_cpub; this only opens the socket.
    g_curs_send_default = o.cursor_default;
    static CursorServer curs_srv;
    if (o.cursor_port > 0) {
        g_curs_enabled = true;
        if (!curs_srv.start(o.cursor_port, &g_cpub)) {
            printf("FATAL: cursor channel could not listen on port %d\n", o.cursor_port);
            return 3;
        }
    }

    if (o.threaded) {
        int rc = run_threaded(o, dev.get(), ctx.get(), dup, pr, bounce.get(), make_input_view,
                              vctx.get(), vp.get(), ovs, surfaces, session, &par);
        curs_srv.shutdown();
        p_MFXVideoENCODE_Close(session);
        p_MFXClose(session);
        p_MFXUnload(loader);
        for (auto* t : own) t->Release();
        return dup.resize_pending ? kCaptureResizeExit : rc;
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
    std::vector<double> t_capture, t_ptr, t_blt, t_enq, t_sync, t_frame;
    long long bytes = 0;
    int frames = 0, encoded = 0, no_new = 0;
    long long idr_seen = -1, idr_forced = 0;   // --idr-file: the client asks for a keyframe when it falls behind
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
                ctx->Flush();   // the copy must be submitted before ReleaseFrame frees the surface
                dup.release();
                double pms = 0;
                if (g_ptr_switch.want() && !dup.gdi_active()) pr.draw(bounce_rtv.get(), dup.ptr, W, H, &pms);
                t_ptr.push_back(pms);
                if (getenv("S32_PTR_DEBUG") && (frames % 30) == 0) pr.dbg_dump(bounce.get());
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
        bool want_idr = false;
        if (o.idr_file && o.idr_file[0] && (frames & 3) == 0) {
            long long req = -1;
            if (FILE* idf = fopen(o.idr_file, "rb")) {
                if (fscanf(idf, "%lld", &req) != 1) req = -1;
                fclose(idf);
            }
            if (req >= 0) {
                if (idr_seen < 0) idr_seen = req;
                else if (req != idr_seen) {
                    idr_seen = req;
                    want_idr = true;
                    idr_forced++;
                    printf("IDR on request (req=%lld, forced=%lld)\n", req, idr_forced);
                }
            }
        }
        mfxEncodeCtrl ctrl = {};
        if (want_idr) ctrl.FrameType = MFX_FRAMETYPE_I | MFX_FRAMETYPE_IDR | MFX_FRAMETYPE_REF;
        mfxStatus s = p_MFXVideoENCODE_EncodeFrameAsync(session, want_idr ? &ctrl : nullptr, surf, &bs[slot], &syncp[slot]);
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
    printf("pointer frames_visible=%llu pointer_only=%llu shapes=%llu draws=%d composite_avg=%.3fms updates=%llu hidden_updates=%llu\n",
           dup.ptr_frames, dup.ptr_only_frames, dup.shape_fetches, pr.draws, pr.draws ? pr.total_ms / pr.draws : 0.0,
           dup.ptr_updates, dup.ptr_hidden_updates);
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
    line("pointer", t_ptr, "ms");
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
