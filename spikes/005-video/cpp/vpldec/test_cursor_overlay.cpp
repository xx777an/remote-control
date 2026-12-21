#define NOMINMAX
#include <windows.h>
#include <d3d11.h>
#include <d3dcompiler.h>
#include <cstdio>
#include <cassert>
#include <vector>
#include <algorithm>
#include <cstdint>
#include <wrl/client.h>
#include "remote_cursor_overlay.hpp"
using Microsoft::WRL::ComPtr;
int main(int argc, char**) {
    ComPtr<ID3D11Device> dev; ComPtr<ID3D11DeviceContext> ctx;
    assert(SUCCEEDED(D3D11CreateDevice(nullptr,argc>1?D3D_DRIVER_TYPE_HARDWARE:D3D_DRIVER_TYPE_WARP,nullptr,0,nullptr,0,D3D11_SDK_VERSION,&dev,nullptr,&ctx)));
    RemoteCursorOverlay overlay;
    for (int width : {24,48,96}) {
        RECT viewport={4,4,4+width,32};
        const auto p=remote_cursor_origin(viewport,48,28,10,8,2,1);
        assert(p.x==4+12*width/48-2 && p.y==12);
        D3D11_TEXTURE2D_DESC d={}; d.Width=128;d.Height=40;d.MipLevels=d.ArraySize=d.SampleDesc.Count=1;
        d.Format=DXGI_FORMAT_B8G8R8A8_UNORM;d.BindFlags=D3D11_BIND_RENDER_TARGET;
        ComPtr<ID3D11Texture2D> frame,stage; ComPtr<ID3D11RenderTargetView> rt;
        assert(SUCCEEDED(dev->CreateTexture2D(&d,nullptr,&frame)));
        assert(SUCCEEDED(dev->CreateRenderTargetView(frame.Get(),nullptr,&rt)));
        d.BindFlags=0; d.Usage=D3D11_USAGE_STAGING;d.CPUAccessFlags=D3D11_CPU_ACCESS_READ;
        assert(SUCCEEDED(dev->CreateTexture2D(&d,nullptr,&stage)));
        for (unsigned bg : {0x302010u,0xC08040u}) {
            float clear[]={(bg>>16)/255.f,((bg>>8)&255)/255.f,(bg&255)/255.f,1};
            ctx->ClearRenderTargetView(rt.Get(),clear);
            std::vector<uint8_t> pixels={0,0,0,255, 255,255,255,255, 0x55,0x44,0x33,0};
            assert(overlay.upload(dev.Get(),3,3,1,12,pixels));
            assert(overlay.draw(dev.Get(),ctx.Get(),rt.Get(),p.x,p.y,viewport));
            ctx->CopyResource(stage.Get(),frame.Get());
            D3D11_MAPPED_SUBRESOURCE m={};assert(SUCCEEDED(ctx->Map(stage.Get(),0,D3D11_MAP_READ,0,&m)));
            const auto row=reinterpret_cast<const uint32_t*>(static_cast<const uint8_t*>(m.pData)+p.y*m.RowPitch);
            assert((row[p.x-1]&0xffffff)==bg && (row[p.x]&0xffffff)==bg);
            assert((row[p.x+1]&0xffffff)==(bg^0xffffff) && (row[p.x+2]&0xffffff)==0x334455 && (row[p.x+3]&0xffffff)==bg);
            ctx->Unmap(stage.Get(),0);
        }
        printf("viewport %d: native cursor width=3, transparent/XOR/replace exact on two backgrounds\n",width);
    }
}
