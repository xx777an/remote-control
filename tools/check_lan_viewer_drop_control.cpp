// Test-only control. Compare Win32 drop marshalling and flip-discard Present
// on the probe's private station. Never actuate the input desktop.
#include <windows.h>
#include <d3d11.h>
#include <dxgi1_4.h>
#include <shellapi.h>
#include <cstdio>

static LRESULT CALLBACK proc(HWND hwnd, UINT msg, WPARAM wp, LPARAM lp) {
    if (msg == WM_DROPFILES) {
        auto drop = reinterpret_cast<HDROP>(wp);
        POINT pt{};
        wchar_t path[4096]{};
        char utf8[16384]{};
        const bool client = DragQueryPoint(drop, &pt);
        const unsigned count = DragQueryFileW(drop, 0xffffffff, nullptr, 0);
        const unsigned length = DragQueryFileW(drop, 0, path, ARRAYSIZE(path));
        if (length) WideCharToMultiByte(CP_UTF8, 0, path, -1, utf8, sizeof(utf8), nullptr, nullptr);
        DragFinish(drop);
        std::printf("CONTROL_DROP client=%d x=%ld y=%ld count=%u path=%s\n",
                    client, pt.x, pt.y, count, utf8);
        return 0;
    }
    if (msg == WM_DESTROY) {
        PostQuitMessage(0);
        return 0;
    }
    return DefWindowProcW(hwnd, msg, wp, lp);
}

template <class T> struct com {
    T* p = nullptr;
    ~com() { if (p) p->Release(); }
    T* operator->() const { return p; }
};

static void present_control(HWND hwnd) {
    com<IDXGIFactory2> factory;
    com<IDXGIAdapter1> adapter;
    com<ID3D11Device> dev;
    com<ID3D11DeviceContext> ctx;
    com<IDXGISwapChain1> swap;
    com<ID3D11Texture2D> buf;
    com<ID3D11RenderTargetView> rtv;
    D3D_FEATURE_LEVEL levels[] = {D3D_FEATURE_LEVEL_11_1, D3D_FEATURE_LEVEL_11_0};
    D3D_FEATURE_LEVEL level{};
    DXGI_SWAP_CHAIN_DESC1 d{};
    d.Width = 320;
    d.Height = 300;
    d.Format = DXGI_FORMAT_B8G8R8A8_UNORM;
    d.SampleDesc.Count = 1;
    d.BufferUsage = DXGI_USAGE_RENDER_TARGET_OUTPUT;
    d.BufferCount = 2;
    d.SwapEffect = DXGI_SWAP_EFFECT_FLIP_DISCARD;
    d.Scaling = DXGI_SCALING_NONE;
#define STEP(call) do { const auto hr = (call); if (FAILED(hr)) { \
    std::printf("CONTROL_DXGI_ERROR %s hr=0x%08lx\n", #call, static_cast<unsigned long>(hr)); return; } } while (0)
    STEP(CreateDXGIFactory2(0, __uuidof(IDXGIFactory2), reinterpret_cast<void**>(&factory.p)));
    STEP(factory->EnumAdapters1(0, &adapter.p));
    STEP(D3D11CreateDevice(adapter.p, D3D_DRIVER_TYPE_UNKNOWN, nullptr,
                          D3D11_CREATE_DEVICE_VIDEO_SUPPORT | D3D11_CREATE_DEVICE_BGRA_SUPPORT,
                          levels, ARRAYSIZE(levels), D3D11_SDK_VERSION, &dev.p, &level, &ctx.p));
    STEP(factory->CreateSwapChainForHwnd(dev.p, hwnd, &d, nullptr, nullptr, &swap.p));
    STEP(swap->GetBuffer(0, __uuidof(ID3D11Texture2D), reinterpret_cast<void**>(&buf.p)));
    STEP(dev->CreateRenderTargetView(buf.p, nullptr, &rtv.p));
#undef STEP
    const float rgba[] = {.4f, .4f, .4f, 1.0f};
    ctx->ClearRenderTargetView(rtv.p, rgba);
    const HRESULT hr = swap->Present(0, 0);
    UINT count = 0;
    const HRESULT count_hr = swap->GetLastPresentCount(&count);
    std::printf("CONTROL_DXGI_PRESENT hr=0x%08lx count_hr=0x%08lx count=%u\n",
                static_cast<unsigned long>(hr), static_cast<unsigned long>(count_hr), count);
}

int main() {
    std::setvbuf(stdout, nullptr, _IONBF, 0);
    USEROBJECTFLAGS flags{};
    if (!GetUserObjectInformationW(GetProcessWindowStation(), UOI_FLAGS, &flags, sizeof(flags), nullptr)
        || (flags.dwFlags & WSF_VISIBLE)) return 2;
    WNDCLASSW cls{};
    cls.lpfnWndProc = proc;
    cls.hInstance = GetModuleHandleW(nullptr);
    cls.lpszClassName = L"RTCPrivateDropControl";
    if (!RegisterClassW(&cls)) return 3;
    HWND hwnd = CreateWindowExW(0, cls.lpszClassName, L"Private drop control",
                               WS_POPUP | WS_VISIBLE | WS_CLIPCHILDREN,
                               0, 0, 320, 300, nullptr, nullptr, cls.hInstance, nullptr);
    if (!hwnd) return 4;
    DragAcceptFiles(hwnd, TRUE);
    ShowWindow(hwnd, SW_SHOW);
    present_control(hwnd);
    std::puts("CONTROL_READY");
    MSG msg{};
    int result = 0;
    while ((result = GetMessageW(&msg, nullptr, 0, 0)) > 0) DispatchMessageW(&msg);
    return result < 0 ? 5 : 0;
}
