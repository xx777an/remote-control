// Test-only adapter to run the same pixel checks on the encoder's WGC implementation.
#include <windows.h>
#include <d3d11.h>
#include <d3d10.h>
#include <dxgi1_2.h>
#include <cstring>
#include <cstdio>
#include "wgc_capture.hpp"
using Microsoft::WRL::ComPtr;
struct Probe {
    ComPtr<ID3D11Device> dev;
    ComPtr<ID3D11DeviceContext> ctx;
    ComPtr<ID3D11Texture2D> staging;
    WgcCapture capture;
};
extern "C" __declspec(dllexport) Probe* start(int x, int y) {
    auto p = new Probe;
    auto hr = D3D11CreateDevice(nullptr,D3D_DRIVER_TYPE_HARDWARE,nullptr,D3D11_CREATE_DEVICE_BGRA_SUPPORT,
                                nullptr,0,D3D11_SDK_VERSION,p->dev.GetAddressOf(),nullptr,p->ctx.GetAddressOf());
    ComPtr<ID3D10Multithread> multi;
    if (SUCCEEDED(hr)) hr = p->ctx.As(&multi);
    if (SUCCEEDED(hr)) {
        multi->SetMultithreadProtected(TRUE);
        hr = p->capture.start(p->dev.Get(),MonitorFromPoint({x,y},MONITOR_DEFAULTTONULL));
    }
    if (FAILED(hr)) { fprintf(stderr,"WGC pixel probe start: 0x%08lx\n",(unsigned long)hr); delete p; return nullptr; }
    return p;
}
extern "C" __declspec(dllexport) int grab(Probe* p, unsigned w, unsigned h, void* out) {
    ComPtr<ID3D11Texture2D> texture;
    LONGLONG ts{};
    HRESULT hr = p->capture.acquire(texture.GetAddressOf(),&ts);
    if (hr == S_FALSE) return 0;
    struct Release { WgcCapture& cap; ~Release(){ cap.release(); } } release{p->capture};
    if (FAILED(hr)) return -1;
    D3D11_TEXTURE2D_DESC d{}; texture->GetDesc(&d);
    if (d.Width != w || d.Height != h || d.Format != DXGI_FORMAT_B8G8R8A8_UNORM) return -2;
    if (!p->staging) {
        d.Usage=D3D11_USAGE_STAGING; d.BindFlags=0; d.CPUAccessFlags=D3D11_CPU_ACCESS_READ; d.MiscFlags=0;
        if (FAILED(p->dev->CreateTexture2D(&d,nullptr,p->staging.GetAddressOf()))) return -3;
    }
    p->ctx->CopyResource(p->staging.Get(),texture.Get());
    D3D11_MAPPED_SUBRESOURCE m{};
    if (FAILED(p->ctx->Map(p->staging.Get(),0,D3D11_MAP_READ,0,&m))) return -4;
    for (unsigned y=0; y<h; ++y) memcpy(static_cast<char*>(out)+y*w*4,static_cast<const char*>(m.pData)+y*m.RowPitch,w*4);
    p->ctx->Unmap(p->staging.Get(),0);
    return 1;
}
extern "C" __declspec(dllexport) void stop(Probe* p) {delete p;}
