#pragma once
#include <d3dcompiler.h>
// Decode-side HDR10 (P010, BT.2020 PQ limited range) -> SDR BGRA8 tone mapping on the GPU.
// The SDR master is the host's SDR white level (240 nits on the HDR display), so SDR
// desktop content round-trips unchanged while HDR highlights roll off instead of clipping.
struct HdrToneMap {
    static constexpr const char* kHLSL = R"(
cbuffer Tm : register(b0) { float sdr_white; float width; float height; float pad; };
Texture2DArray<float> yTex : register(t0);
Texture2DArray<float2> uvTex : register(t1);
RWTexture2D<unorm float4> dst : register(u0);

float3 pq_to_linear(float3 n) {
    const float m1 = 0.1593017578125;
    const float m2 = 78.84375;
    const float c1 = 0.8359375;
    const float c2 = 18.8515625;
    const float c3 = 18.6875;
    float3 p = pow(max(n, 0.0), 1.0 / m2);
    float3 num = max(p - c1, 0.0);
    float3 den = max(c2 - c3 * p, 1e-5);
    return pow(num / den, 1.0 / m1);
}

float4 read_pixel(uint2 p) {
    float yv = yTex.Load(int4(p.x, p.y, 0, 0));
    float2 uv = uvTex.Load(int4(p.x >> 1, p.y >> 1, 0, 0));
    uint yr = (uint)round(saturate(yv) * 65535.0);
    uint2 ur = (uint2)round(saturate(uv) * 65535.0);
    float Y  = (float)(yr >> 6) / 1023.0;
    float Cb = (float)(ur.x >> 6) / 1023.0;
    float Cr = (float)(ur.y >> 6) / 1023.0;
    float y  = (Y * 1023.0 - 64.0) / 876.0;
    float cb = (Cb * 1023.0 - 512.0) / 896.0;
    float cr = (Cr * 1023.0 - 512.0) / 896.0;
    float r = y + 1.4746 * cr;
    float b = y + 1.8814 * cb;
    float g = (y - 0.2627 * r - 0.0593 * b) / 0.6780;
    return saturate(float4(r, g, b, 1.0));
}

[numthreads(8, 8, 1)]
void CSMain(uint3 id : SV_DispatchThreadID) {
    if (id.x >= (uint)width || id.y >= (uint)height) return;
    float3 pq = read_pixel(id.xy).rgb;
    if (pad > 0.5) {
        // True HDR10 output: BT.2020 PQ straight to the R10G10B10A2 backbuffer.
        dst[id.xy] = float4(saturate(pq), 1.0);
        return;
    }
    // PQ EOTF -> absolute linear BT.2020 (0..1 of 10000 nits)
    float3 lin = pq_to_linear(pq) * 10000.0;
    // SDR reference white is normalised to 1.0 (240 nits).  Above a 0.80 knee a
    // rational shoulder (C1 continuous, slope 1 at the knee) compresses the HDR range
    // gently instead of clipping: 240 nits -> 0.857 (sRGB 238), 400 -> 0.927 (247),
    // 600 -> 0.955 (250), 1000 -> 0.974 (252), 4000 -> 0.992 (254).  Desktop whites
    // stay near SDR white while HDR highlights roll off without collapsing to white.
    float3 x = max(lin / sdr_white, 0.0);
    const float knee = 0.80;
    const float shoulder = 0.50;
    float3 dx = max(x - knee, 0.0);
    x = (x <= knee) ? x : (knee + (1.0 - knee) * dx / (dx + shoulder));
    // BT.2020 -> BT.709 linear
    float3 r709 = float3( 1.660491 * x.r - 0.587641 * x.g - 0.072850 * x.b,
                         -0.124550 * x.r + 1.132900 * x.g - 0.008349 * x.b,
                         -0.018151 * x.r - 0.100579 * x.g + 1.118730 * x.b);
    r709 = saturate(r709);
    float3 srgb = (r709 <= 0.0031308) ? (r709 * 12.92) : (1.055 * pow(r709, 1.0 / 2.4) - 0.055);
    dst[id.xy] = float4(saturate(srgb), 1.0);
}
)";
    ID3D11Device* dev = nullptr;
    ID3D11DeviceContext* ctx = nullptr;
    Com<ID3D11ComputeShader> cs;
    Com<ID3D11Buffer> cb;
    Com<ID3D11Texture2D> out[4];
    Com<ID3D11UnorderedAccessView> uav[4];
    Com<ID3D11ShaderResourceView> ySrv, uvSrv;
    int w = 0, h = 0;
    bool hdr_mode = false;
    int idx = 0;
    const ID3D11Texture2D* cached_tex = nullptr;
    UINT cached_sub = ~0u;
    bool ready = false, tried = false;

    bool init() {
        tried = true;
        Com<ID3DBlob> b, e;
        HRESULT hr = D3DCompile(kHLSL, strlen(kHLSL), "hdr_tonemap.hlsl", nullptr, nullptr,
                                "CSMain", "cs_5_0", D3DCOMPILE_OPTIMIZATION_LEVEL1, 0, &b, &e);
        if (FAILED(hr)) {
            printf("tonemap: CS compile hr=0x%08lX %s\n", (unsigned long)hr,
                   e ? (const char*)e->GetBufferPointer() : "");
            return false;
        }
        if (FAILED(dev->CreateComputeShader(b->GetBufferPointer(), b->GetBufferSize(), nullptr, &cs))) {
            printf("tonemap: CreateComputeShader failed\n");
            return false;
        }
        D3D11_BUFFER_DESC cbd = {};
        cbd.ByteWidth = 16;
        cbd.Usage = D3D11_USAGE_DEFAULT;
        cbd.BindFlags = D3D11_BIND_CONSTANT_BUFFER;
        if (FAILED(dev->CreateBuffer(&cbd, nullptr, &cb))) return false;
        ready = true;
        return true;
    }

    bool ensure(int nw, int nh, bool hdr = false) {
        if (!tried && !init()) return false;
        if (!ready) return false;
        if (w == nw && h == nh && out[0] && hdr_mode == hdr) return true;
        const DXGI_FORMAT fmt = hdr ? DXGI_FORMAT_R10G10B10A2_UNORM : DXGI_FORMAT_B8G8R8A8_UNORM;
        for (int i = 0; i < 4; ++i) { out[i].reset(); uav[i].reset(); }
        for (int i = 0; i < 4; ++i) {
            D3D11_TEXTURE2D_DESC td = {};
            td.Width = nw; td.Height = nh; td.MipLevels = td.ArraySize = 1;
            td.SampleDesc.Count = 1;
            td.Format = fmt;
            td.Usage = D3D11_USAGE_DEFAULT;
            td.BindFlags = D3D11_BIND_UNORDERED_ACCESS | D3D11_BIND_SHADER_RESOURCE;
            HRESULT hr = dev->CreateTexture2D(&td, nullptr, &out[i]);
            if (FAILED(hr)) {
                printf("tonemap: out CreateTexture2D %dx%d fmt=%u hr=0x%08lX\n", nw, nh, (unsigned)fmt, (unsigned long)hr);
                return false;
            }
            D3D11_UNORDERED_ACCESS_VIEW_DESC ud = {};
            ud.Format = fmt;
            ud.ViewDimension = D3D11_UAV_DIMENSION_TEXTURE2D;
            hr = dev->CreateUnorderedAccessView(out[i].get(), &ud, &uav[i]);
            if (FAILED(hr)) {
                printf("tonemap: out UAV fmt=%u hr=0x%08lX\n", (unsigned)fmt, (unsigned long)hr);
                return false;
            }
        }
        w = nw; h = nh; hdr_mode = hdr; idx = 0;
        cached_tex = nullptr;
        return true;
    }

    // src is a D3D11VA P010 texture array; sub selects the decoded slice.
    ID3D11Texture2D* convert(ID3D11Texture2D* src, UINT sub, int nw, int nh, float sdr_white, bool hdr_out = false) {
        if (!ensure(nw, nh, hdr_out)) return nullptr;
        if (cached_tex != src || cached_sub != sub) {
            cached_tex = src; cached_sub = sub;
            ySrv.reset(); uvSrv.reset();
            D3D11_TEXTURE2D_DESC td = {};
            src->GetDesc(&td);
            D3D11_SHADER_RESOURCE_VIEW_DESC vd = {};
            vd.ViewDimension = D3D11_SRV_DIMENSION_TEXTURE2DARRAY;
            vd.Texture2DArray.MostDetailedMip = 0;
            vd.Texture2DArray.MipLevels = 1;
            vd.Texture2DArray.FirstArraySlice = sub;
            vd.Texture2DArray.ArraySize = 1;
            vd.Format = DXGI_FORMAT_R16_UNORM;
            HRESULT hr = dev->CreateShaderResourceView(src, &vd, &ySrv);
            if (FAILED(hr)) {
                printf("tonemap: P010 Y SRV hr=0x%08lX (fmt=%u array=%u sub=%u)\n",
                       (unsigned long)hr, td.Format, td.ArraySize, sub);
                return nullptr;
            }
            vd.Format = DXGI_FORMAT_R16G16_UNORM;
            hr = dev->CreateShaderResourceView(src, &vd, &uvSrv);
            if (FAILED(hr)) {
                printf("tonemap: P010 UV SRV hr=0x%08lX\n", (unsigned long)hr);
                return nullptr;
            }
        }
        int i = idx & 3;
        idx++;
        float params[4] = {sdr_white, (float)nw, (float)nh, hdr_out ? 1.0f : 0.0f};
        ctx->UpdateSubresource(cb.get(), 0, nullptr, params, 0, 0);
        ID3D11ShaderResourceView* srvs[2] = {ySrv.get(), uvSrv.get()};
        ID3D11Buffer* cbuf = cb.get();
        ID3D11UnorderedAccessView* uav_p = uav[i].get();
        ctx->CSSetShader(cs.get(), nullptr, 0);
        ctx->CSSetConstantBuffers(0, 1, &cbuf);
        ctx->CSSetShaderResources(0, 2, srvs);
        ctx->CSSetUnorderedAccessViews(0, 1, &uav_p, nullptr);
        ctx->Dispatch((UINT)((nw + 7) / 8), (UINT)((nh + 7) / 8), 1);
        ID3D11ShaderResourceView* nulls[2] = {nullptr, nullptr};
        ID3D11UnorderedAccessView* null_uav = nullptr;
        ctx->CSSetShaderResources(0, 2, nulls);
        ctx->CSSetUnorderedAccessViews(0, 1, &null_uav, nullptr);
        ctx->CSSetShader(nullptr, nullptr, 0);
        return out[i].get();
    }
};
