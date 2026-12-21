#pragma once
#include <windows.h>
#include <d3d11.h>
#include <d3dcompiler.h>
#include <wrl/client.h>
#include <algorithm>
#include <cstdint>
#include <vector>

// CURS/POS is the source bitmap's top-left. Map its hotspot, not the bitmap size.
inline POINT remote_cursor_origin(RECT dst,int sw,int sh,int x,int y,int hx,int hy) {
    return {dst.left + MulDiv(x+hx,dst.right-dst.left,sw)-hx,
            dst.top + MulDiv(y+hy,dst.bottom-dst.top,sh)-hy};
}

class RemoteCursorOverlay {
    template<class T> using Ptr=Microsoft::WRL::ComPtr<T>;
    Ptr<ID3D11VertexShader> vs;
    Ptr<ID3D11PixelShader> ps;
    Ptr<ID3D11Buffer> constants;
    Ptr<ID3D11ShaderResourceView> shape,bg_view;
    Ptr<ID3D11Texture2D> bg;
    int width=0,height=0,kind=0;
    bool tried=false;
    bool init(ID3D11Device* dev) {
        if (tried) return vs && ps && constants;
        tried=true;
        static constexpr char code[]=R"(
cbuffer C : register(b0) { int4 origin; int4 options; };
Texture2D<float4> shape : register(t0);
Texture2D<float4> background : register(t1);
float4 vs_main(uint id : SV_VertexID) : SV_POSITION {
    return float4(id==1 ? 3 : -1, id==2 ? -3 : 1, 0, 1);
}
float4 ps_main(float4 p:SV_POSITION):SV_Target {
    int2 xy=int2(p.xy);
    float4 s=shape.Load(int3(xy-origin.xy,0));
    float4 b=background.Load(int3(xy-origin.zw,0));
    if (options.x==1) return float4(lerp(b.rgb,s.rgb,s.a),b.a);
    if (s.a<0.5) return float4(s.rgb,b.a);
    uint3 x=uint3(round(b.rgb*255.0)) ^ uint3(round(s.rgb*255.0));
    return float4(float3(x)/255.0,b.a);
}
)";
        Ptr<ID3DBlob> v,p;
        D3D11_BUFFER_DESC desc={}; desc.ByteWidth=32;desc.BindFlags=D3D11_BIND_CONSTANT_BUFFER;
        return SUCCEEDED(D3DCompile(code,sizeof(code)-1,"remote cursor",nullptr,nullptr,"vs_main","vs_4_0",0,0,&v,nullptr)) &&
               SUCCEEDED(D3DCompile(code,sizeof(code)-1,"remote cursor",nullptr,nullptr,"ps_main","ps_4_0",0,0,&p,nullptr)) &&
               SUCCEEDED(dev->CreateVertexShader(v->GetBufferPointer(),v->GetBufferSize(),nullptr,&vs)) &&
               SUCCEEDED(dev->CreatePixelShader(p->GetBufferPointer(),p->GetBufferSize(),nullptr,&ps)) &&
               SUCCEEDED(dev->CreateBuffer(&desc,nullptr,&constants));
    }
public:
    bool upload(ID3D11Device* dev,int type,int w,int h,int pitch,const std::vector<uint8_t>& data) {
        shape.Reset();
        if (w<=0 || h<=0 || w>512 || h>512 || type<1 || type>3 ||
            pitch<(type==2?(w+7)/8:w*4) || data.size()<size_t(pitch)*h*(type==2?2:1)) return false;
        std::vector<uint8_t> mono;
        const uint8_t* pixels=data.data();
        if (type==2) {
            mono.resize(size_t(w)*h*4);
            for (int y=0;y<h;++y) for (int x=0;x<w;++x) {
                const int mask=0x80>>(x%8), i=y*pitch+x/8;
                auto q=mono.data()+(y*w+x)*4;
                q[0]=q[1]=q[2]=(data[i+h*pitch]&mask)?255:0;
                q[3]=(data[i]&mask)?255:0;
            }
            pixels=mono.data();pitch=w*4;
        }
        D3D11_TEXTURE2D_DESC d={};d.Width=w;d.Height=h;d.MipLevels=d.ArraySize=d.SampleDesc.Count=1;
        d.Format=DXGI_FORMAT_B8G8R8A8_UNORM;d.Usage=D3D11_USAGE_IMMUTABLE;d.BindFlags=D3D11_BIND_SHADER_RESOURCE;
        D3D11_SUBRESOURCE_DATA init={pixels,UINT(pitch),0};
        Ptr<ID3D11Texture2D> tex;
        if (FAILED(dev->CreateTexture2D(&d,&init,&tex)) ||
            FAILED(dev->CreateShaderResourceView(tex.Get(),nullptr,&shape))) return false;
        if (w!=width || h!=height) { bg.Reset(); bg_view.Reset(); }
        width=w;height=h;kind=type;
        return true;
    }
    bool draw(ID3D11Device* dev,ID3D11DeviceContext* ctx,ID3D11RenderTargetView* target,int x,int y,RECT clip) {
        if (!shape || !init(dev)) return false;
        LONG l=std::max<LONG>(x,clip.left), t=std::max<LONG>(y,clip.top);
        LONG r=std::min<LONG>(x+width,clip.right), b=std::min<LONG>(y+height,clip.bottom);
        if (l>=r || t>=b || l<0 || t<0) return false;
        if (!bg_view) {
            bg.Reset();
            D3D11_TEXTURE2D_DESC d={};d.Width=width;d.Height=height;d.MipLevels=d.ArraySize=d.SampleDesc.Count=1;
            d.Format=DXGI_FORMAT_B8G8R8A8_UNORM;d.BindFlags=D3D11_BIND_SHADER_RESOURCE;
            if (FAILED(dev->CreateTexture2D(&d,nullptr,&bg)) ||
                FAILED(dev->CreateShaderResourceView(bg.Get(),nullptr,&bg_view))) return false;
        }
        Ptr<ID3D11Resource> dest;
        target->GetResource(&dest);
        D3D11_BOX box={UINT(l),UINT(t),0,UINT(r),UINT(b),1};
        ctx->OMSetRenderTargets(0,nullptr,nullptr);
        ctx->CopySubresourceRegion(bg.Get(),0,0,0,0,dest.Get(),0,&box);
        int c[8]={x,y,int(l),int(t),kind,0,0,0};
        ctx->UpdateSubresource(constants.Get(),0,nullptr,c,0,0);
        auto cb=constants.Get();
        ID3D11ShaderResourceView* srvs[]={shape.Get(),bg_view.Get()};
        D3D11_VIEWPORT vp={float(l),float(t),float(r-l),float(b-t),0,1};
        ctx->RSSetViewports(1,&vp);
        ctx->IASetInputLayout(nullptr);
        ctx->IASetPrimitiveTopology(D3D11_PRIMITIVE_TOPOLOGY_TRIANGLELIST);
        ctx->VSSetShader(vs.Get(),nullptr,0);
        ctx->PSSetShader(ps.Get(),nullptr,0);
        ctx->PSSetConstantBuffers(0,1,&cb);
        ctx->PSSetShaderResources(0,2,srvs);
        ctx->OMSetRenderTargets(1,&target,nullptr);
        ctx->OMSetBlendState(nullptr,nullptr,0xffffffff);
        ctx->Draw(3,0);
        ID3D11ShaderResourceView* none[2]={};
        ctx->PSSetShaderResources(0,2,none);
        ctx->OMSetRenderTargets(0,nullptr,nullptr);
        return true;
    }
};
