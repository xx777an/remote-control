#pragma once
#include <d3dcompiler.h>
// Shared GPU conversion + rotation for BGRA8 capture surfaces.
// Desktop Duplication returns BGRA8 on an SDR output but RGBA16F (scRGB) while a
// display is in HDR/advanced-colour mode; the surface can even change between frames.
// NVENC/AMF want a stable BGRA8 surface, so convert any other format on the GPU.
struct CaptureToBgra {
    static constexpr const char* kHLSL = R"(
cbuffer Conv : register(b0) { float gamma; float scale; float rotation; float pad; };
struct VSOut { float4 pos : SV_Position; float2 uv : TEXCOORD0; };
VSOut VSMain(uint id : SV_VertexID) {
    float2 t = float2((id << 1) & 2, id & 2);
    VSOut o;
    o.pos = float4(t.x * 2.0 - 1.0, 1.0 - t.y * 2.0, 0.0, 1.0);
    o.uv = t;
    return o;
}
Texture2D src : register(t0);
SamplerState sp : register(s0);
float4 PSMain(VSOut i) : SV_Target {
    float2 uv = i.uv;
    if (rotation > 1.5 && rotation < 2.5)      uv = float2(i.uv.y, 1.0 - i.uv.x);
    else if (rotation > 2.5 && rotation < 3.5) uv = float2(1.0 - i.uv.x, 1.0 - i.uv.y);
    else if (rotation > 3.5)                   uv = float2(1.0 - i.uv.y, i.uv.x);
    float4 c = src.Sample(sp, uv);
    c.rgb *= scale;
    c.rgb = saturate(c.rgb);
    if (gamma > 0.5) {
        c.rgb = (c.rgb <= 0.0031308) ? (c.rgb * 12.92)
              : (1.055 * pow(c.rgb, 1.0 / 2.4) - 0.055);
    }
    return float4(c.rgb, 1.0);
}
)";
    ID3D11Device* dev = nullptr;
    ID3D11DeviceContext* ctx = nullptr;
    Com<ID3D11VertexShader> vs;
    Com<ID3D11PixelShader> ps;
    Com<ID3D11SamplerState> samp;
    Com<ID3D11Buffer> cb;
    Com<ID3D11Texture2D> scratch;
    Com<ID3D11ShaderResourceView> srv;
    Com<ID3D11Texture2D> target;
    Com<ID3D11RenderTargetView> rtv;
    int sw = 0, sh = 0;
    DXGI_FORMAT sf = DXGI_FORMAT_UNKNOWN;
    bool ready = false, tried = false;
    void reset_cache() { srv.reset(); rtv.reset(); target.reset(); }

    bool init(ID3D11Device* d, ID3D11DeviceContext* c) {
        dev = d; ctx = c; tried = true;
        Com<ID3DBlob> vsb, psb, err;
        HRESULT hr = D3DCompile(kHLSL, strlen(kHLSL), "capture_convert.hlsl", nullptr, nullptr,
                                "VSMain", "vs_5_0", D3DCOMPILE_OPTIMIZATION_LEVEL1, 0, &vsb, &err);
        if (FAILED(hr)) {
            printf("convert: VS compile hr=0x%08lX %s\n", (unsigned long)hr,
                   err ? (const char*)err->GetBufferPointer() : "");
            return false;
        }
        err.reset();
        hr = D3DCompile(kHLSL, strlen(kHLSL), "capture_convert.hlsl", nullptr, nullptr,
                        "PSMain", "ps_5_0", D3DCOMPILE_OPTIMIZATION_LEVEL1, 0, &psb, &err);
        if (FAILED(hr)) {
            printf("convert: PS compile hr=0x%08lX %s\n", (unsigned long)hr,
                   err ? (const char*)err->GetBufferPointer() : "");
            return false;
        }
        if (FAILED(dev->CreateVertexShader(vsb->GetBufferPointer(), vsb->GetBufferSize(), nullptr, &vs)) ||
            FAILED(dev->CreatePixelShader(psb->GetBufferPointer(), psb->GetBufferSize(), nullptr, &ps))) {
            printf("convert: Create shader failed\n");
            return false;
        }
        D3D11_SAMPLER_DESC sd = {};
        sd.Filter = D3D11_FILTER_MIN_MAG_MIP_LINEAR;
        sd.AddressU = sd.AddressV = sd.AddressW = D3D11_TEXTURE_ADDRESS_CLAMP;
        sd.MaxLOD = D3D11_FLOAT32_MAX;
        if (FAILED(dev->CreateSamplerState(&sd, &samp))) return false;
        D3D11_BUFFER_DESC cbd = {};
        cbd.ByteWidth = 16;
        cbd.Usage = D3D11_USAGE_DEFAULT;
        cbd.BindFlags = D3D11_BIND_CONSTANT_BUFFER;
        if (FAILED(dev->CreateBuffer(&cbd, nullptr, &cb))) return false;
        ready = true;
        return true;
    }

    bool convert(ID3D11Texture2D* src, ID3D11Texture2D* dst, const D3D11_TEXTURE2D_DESC& sd, int rotation = 0, float scale = 1.0f) {
        if (!tried && !init(dev, ctx)) return false;
        if (!ready) return false;
        if (sd.Width == 0 || sd.Height == 0) return false;
        if (!scratch || sw != (int)sd.Width || sh != (int)sd.Height || sf != sd.Format) {
            scratch.reset(); srv.reset();
            D3D11_TEXTURE2D_DESC d = {};
            d.Width = sd.Width; d.Height = sd.Height; d.MipLevels = d.ArraySize = 1;
            d.SampleDesc.Count = 1; d.Format = sd.Format; d.Usage = D3D11_USAGE_DEFAULT;
            d.BindFlags = D3D11_BIND_SHADER_RESOURCE;
            if (FAILED(dev->CreateTexture2D(&d, nullptr, &scratch))) {
                printf("convert: CreateTexture2D scratch format=%u failed\n", unsigned(sd.Format));
                return false;
            }
            sw = (int)sd.Width; sh = (int)sd.Height; sf = sd.Format;
        }
        if (!srv) {
            D3D11_SHADER_RESOURCE_VIEW_DESC vd = {};
            vd.Format = sd.Format;
            vd.ViewDimension = D3D11_SRV_DIMENSION_TEXTURE2D;
            vd.Texture2D.MipLevels = 1;
            if (FAILED(dev->CreateShaderResourceView(scratch.get(), &vd, &srv))) return false;
        }
        if (target.get() != dst || !rtv) {
            target.reset(); rtv.reset();
            D3D11_RENDER_TARGET_VIEW_DESC rd = {};
            rd.Format = DXGI_FORMAT_B8G8R8A8_UNORM;
            rd.ViewDimension = D3D11_RTV_DIMENSION_TEXTURE2D;
            if (FAILED(dev->CreateRenderTargetView(dst, &rd, &rtv))) return false;
            dst->AddRef();
            target.p = dst;
        }
        ctx->CopyResource(scratch.get(), src);
        const float gamma = (sd.Format == DXGI_FORMAT_R16G16B16A16_FLOAT) ? 1.0f : 0.0f;
        float params[4] = {gamma, scale, (float)rotation, 0};
        ctx->UpdateSubresource(cb.get(), 0, nullptr, params, 0, 0);
        D3D11_TEXTURE2D_DESC dd{};
        dst->GetDesc(&dd);
        D3D11_VIEWPORT vp = {0, 0, (float)dd.Width, (float)dd.Height, 0, 1};
        ctx->RSSetViewports(1, &vp);
        ctx->IASetInputLayout(nullptr);
        ctx->IASetPrimitiveTopology(D3D11_PRIMITIVE_TOPOLOGY_TRIANGLELIST);
        ctx->VSSetShader(vs.get(), nullptr, 0);
        ctx->PSSetShader(ps.get(), nullptr, 0);
        ID3D11Buffer* cb_p = cb.get();
        ctx->PSSetConstantBuffers(0, 1, &cb_p);
        ID3D11SamplerState* samp_p = samp.get();
        ctx->PSSetSamplers(0, 1, &samp_p);
        ID3D11ShaderResourceView* srv_p = srv.get();
        ctx->PSSetShaderResources(0, 1, &srv_p);
        ID3D11RenderTargetView* rtv_p = rtv.get();
        ctx->OMSetRenderTargets(1, &rtv_p, nullptr);
        ctx->Draw(3, 0);
        ID3D11ShaderResourceView* null_srv = nullptr;
        ctx->PSSetShaderResources(0, 1, &null_srv);
        ctx->OMSetRenderTargets(0, nullptr, nullptr);
        return true;
    }
};

