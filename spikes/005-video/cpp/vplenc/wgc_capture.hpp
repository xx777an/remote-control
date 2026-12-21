#pragma once
#include <wrl/client.h>
#include <roapi.h>
#include <cstdio>
#include <winstring.h>
#include <windows.graphics.capture.h>
#include <windows.graphics.capture.interop.h>

// The SDK interface from windows.graphics.directx.direct3d11.interop.h, which
// the bundled mingw headers do not include.
struct __declspec(uuid("A9B3D012-3DF2-4EE3-B8D1-8695F457D3C1")) WgcDxgiAccess : IUnknown {
    virtual HRESULT STDMETHODCALLTYPE GetInterface(REFIID iid, void** out) = 0;
};
namespace wgc = ABI::Windows::Graphics::Capture;
namespace wgdx = ABI::Windows::Graphics::DirectX;

class WgcCapture {
    template<class T> using Ptr = Microsoft::WRL::ComPtr<T>;
    Ptr<wgc::IDirect3D11CaptureFramePool> pool;
    Ptr<wgc::IGraphicsCaptureSession> session;
    Ptr<wgc::IDirect3D11CaptureFrame> frame;
    ABI::Windows::Graphics::SizeInt32 pool_size{};
    bool apartment = false;

    template<class T> static HRESULT factory(const wchar_t* name, Ptr<T>& out) {
        HSTRING_HEADER header;
        HSTRING str;
        HRESULT hr = WindowsCreateStringReference(name, (UINT32)wcslen(name), &header, &str);
        if (FAILED(hr)) return hr;
        return RoGetActivationFactory(str, __uuidof(T), (void**)out.ReleaseAndGetAddressOf());
    }
    template<class T> static void close(Ptr<T>& obj) {
        Ptr<ABI::Windows::Foundation::IClosable> closable;
        if (obj && SUCCEEDED(obj.As(&closable))) closable->Close();
        obj.Reset();
    }
public:
    WgcCapture() = default;
    WgcCapture(const WgcCapture&) = delete;
    WgcCapture& operator=(const WgcCapture&) = delete;
    ~WgcCapture() {
        release(); close(session); close(pool);
        if (apartment) RoUninitialize();
    }
    HRESULT start(ID3D11Device* dev, HMONITOR monitor, bool include_cursor = false) {
        HRESULT hr = RoInitialize(RO_INIT_MULTITHREADED);
        if (FAILED(hr) && hr != RPC_E_CHANGED_MODE) return hr;
        apartment = SUCCEEDED(hr);  // a UI test host may already own an STA
        Ptr<IDXGIDevice> dxgi;
        if (FAILED(hr = dev->QueryInterface(IID_PPV_ARGS(dxgi.GetAddressOf())))) return hr;
        using Wrap = HRESULT (WINAPI*)(IDXGIDevice*, IInspectable**);
        auto wrap = reinterpret_cast<Wrap>(GetProcAddress(GetModuleHandleW(L"d3d11.dll"), "CreateDirect3D11DeviceFromDXGIDevice"));
        if (!wrap) return HRESULT_FROM_WIN32(ERROR_PROC_NOT_FOUND);
        Ptr<IInspectable> inspect;
        if (FAILED(hr = wrap(dxgi.Get(), inspect.GetAddressOf()))) return hr;
        Ptr<wgdx::Direct3D11::IDirect3DDevice> device;
        if (FAILED(hr = inspect.As(&device))) return hr;
        Ptr<IGraphicsCaptureItemInterop> item_factory;
        if (FAILED(hr = factory(L"Windows.Graphics.Capture.GraphicsCaptureItem", item_factory))) return hr;
        Ptr<wgc::IGraphicsCaptureItem> item;
        if (FAILED(hr = item_factory->CreateForMonitor(monitor, IID_PPV_ARGS(item.GetAddressOf())))) return hr;
        ABI::Windows::Graphics::SizeInt32 size{};
        if (FAILED(hr = item->get_Size(&size))) return hr;
        Ptr<wgc::IDirect3D11CaptureFramePoolStatics2> pool_factory;
        if (FAILED(hr = factory(L"Windows.Graphics.Capture.Direct3D11CaptureFramePool", pool_factory))) return hr;
        if (FAILED(hr = pool_factory->CreateFreeThreaded(device.Get(), wgdx::DirectXPixelFormat_B8G8R8A8UIntNormalized, 2, size, pool.GetAddressOf()))) return hr;
        pool_size = size;
        if (FAILED(hr = pool->CreateCaptureSession(item.Get(), session.GetAddressOf()))) return hr;
        Ptr<wgc::IGraphicsCaptureSession2> controls;
        if (FAILED(hr = session.As(&controls))) return hr;
        if (FAILED(hr = controls->put_IsCursorCaptureEnabled(include_cursor))) return hr;
        return session->StartCapture();
    }
    HRESULT acquire(ID3D11Texture2D** tex, LONGLONG* timestamp, bool watch_resize = false) {
        // Consumer holds the Runtime frame until its GPU copy has been submitted.
        *tex = nullptr;
        HRESULT hr = pool->TryGetNextFrame(frame.GetAddressOf());
        if (FAILED(hr) || !frame) return FAILED(hr) ? hr : S_FALSE;
        hr = read_frame(frame.Get(), watch_resize ? pool_size : ABI::Windows::Graphics::SizeInt32{}, tex, timestamp);
        if (hr != S_OK) release();
        return hr;
    }
    template<class Frame>
    static HRESULT read_frame(Frame* frame, ABI::Windows::Graphics::SizeInt32 pool_size,
                              ID3D11Texture2D** tex, LONGLONG* timestamp) {
        HRESULT hr;
        if (pool_size.Width > 0) {
            ABI::Windows::Graphics::SizeInt32 content{};
            if (FAILED(hr = frame->get_ContentSize(&content))) return hr;
            if (content.Width <= 0 || content.Height <= 0) return S_FALSE;
            // Surface desc can still be the OLD pool size, with just the top-left pixels.
            if (content.Width != pool_size.Width || content.Height != pool_size.Height) {
                printf("WGC resize: pool %dx%d content %dx%d\n", pool_size.Width, pool_size.Height, content.Width, content.Height);
                return DXGI_ERROR_MODE_CHANGE_IN_PROGRESS;
            }
        }
        ABI::Windows::Foundation::TimeSpan time{};
        if (FAILED(hr = frame->get_SystemRelativeTime(&time))) return hr;
        *timestamp = time.Duration;
        Ptr<wgdx::Direct3D11::IDirect3DSurface> surface;
        if (FAILED(hr = frame->get_Surface(surface.GetAddressOf()))) return hr;
        Ptr<WgcDxgiAccess> access;
        const GUID iid = {0xA9B3D012,0x3DF2,0x4EE3,{0xB8,0xD1,0x86,0x95,0xF4,0x57,0xD3,0xC1}};
        if (FAILED(hr = surface->QueryInterface(iid, reinterpret_cast<void**>(access.GetAddressOf())))) return hr;
        return access->GetInterface(IID_PPV_ARGS(tex));
    }
    void release() { close(frame); }
    // Drop the session and pool as well, so the caller can come back later (or never).
    void stop() { release(); close(session); close(pool); }
};
