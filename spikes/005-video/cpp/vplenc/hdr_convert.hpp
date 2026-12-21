#pragma once
#include <d3dcompiler.h>
// GPU conversion of an HDR scRGB (R16G16B16A16_FLOAT) or SDR BGRA8 capture surface
// straight into a 10-bit P010 HDR10 texture (BT.2020 primaries, SMPTE 2084 PQ,
// limited range), ready for HEVC Main10 encoders.  No CPU pixel copy.
//
// scRGB 1.0 is the display's SDR white; the display query passes its nits value so
// SDR content keeps its brightness while HDR highlights (scRGB > 1) survive as PQ.
struct CaptureToP010 {
    static constexpr const char* kHLSL = R"(
cbuffer HdrConv : register(b0) {
    float sdr_white;
    float rotation;
    float input_linear;
    float pad0;
    float out_w;
    float out_h;
    float pad1;
    float pad2;
};
Texture2D<float4> src : register(t0);
SamplerState sp : register(s0);
RWTexture2D<unorm float> outY : register(u0);
RWTexture2D<unorm float2> outUV : register(u1);

float3 to_linear(uint2 p) {
    float2 uv = (float2(p) + 0.5) / float2(out_w, out_h);
    float2 suv = uv;
    if (rotation > 1.5 && rotation < 2.5)      suv = float2(uv.y, 1.0 - uv.x);
    else if (rotation > 2.5 && rotation < 3.5) suv = float2(1.0 - uv.x, 1.0 - uv.y);
    else if (rotation > 3.5)                   suv = float2(1.0 - uv.y, uv.x);
    float4 c = src.SampleLevel(sp, suv, 0);
    float3 rgb = c.rgb;
    if (input_linear < 0.5) {
        rgb = saturate(rgb);
        rgb = (rgb <= 0.04045) ? rgb / 12.92 : pow((rgb + 0.055) / 1.055, 2.4);
    }
    return max(rgb, 0.0);
}

float3 pq_oetf(float3 rgb709) {
    // Rec.709 linear RGB -> Rec.2020 linear RGB (D65)
    float3 rgb = float3(
        dot(rgb709, float3(0.6274040, 0.3292820, 0.0433136)),
        dot(rgb709, float3(0.0690970, 0.9195404, 0.0113612)),
        dot(rgb709, float3(0.0163916, 0.0880132, 0.8955950))) * sdr_white;
    const float m1 = 0.1593017578125;
    const float m2 = 78.84375;
    const float c1 = 0.8359375;
    const float c2 = 18.8515625;
    const float c3 = 18.6875;
    float3 l = saturate(rgb / 10000.0);
    float3 l1 = pow(l, m1);
    return pow((c1 + c2 * l1) / (1.0 + c3 * l1), m2);
}

float2 pq_to_cbcr(float3 pq) {
    float Y = dot(pq, float3(0.2627, 0.6780, 0.0593));
    float Cb = (pq.b - Y) / 1.8814;
    float Cr = (pq.r - Y) / 1.4746;
    return float2(Cb, Cr);
}

float p010_norm(float code) {
    // P010 stores the 10-bit code in the high bits of a 16-bit lane.
    return clamp(code, 4.0, 1019.0) * 64.0 / 65535.0;
}

[numthreads(8, 8, 1)]
void CSMain(uint3 id : SV_DispatchThreadID) {
    uint2 p = id.xy;
    if (p.x >= (uint)out_w || p.y >= (uint)out_h) return;
    float3 pq = pq_oetf(to_linear(p));
    float Y = dot(pq, float3(0.2627, 0.6780, 0.0593));
    outY[p] = p010_norm(64.0 + Y * 876.0);
    if ((p.x & 1) == 0 && (p.y & 1) == 0) {
        float2 c[4];
        c[0] = pq_to_cbcr(pq);
        c[1] = pq_to_cbcr(pq_oetf(to_linear(p + uint2(1, 0))));
        c[2] = pq_to_cbcr(pq_oetf(to_linear(p + uint2(0, 1))));
        c[3] = pq_to_cbcr(pq_oetf(to_linear(p + uint2(1, 1))));
        float2 avg = (c[0] + c[1] + c[2] + c[3]) * 0.25;
        // BT.2020 limited-range chroma: 64..960 for 10 bit, centred on 512.
        float cb = 512.0 + avg.x * 896.0;
        float cr = 512.0 + avg.y * 896.0;
        outUV[p >> 1] = float2(p010_norm(cb), p010_norm(cr));
    }
}
)";
    ID3D11Device* dev = nullptr;
    ID3D11DeviceContext* ctx = nullptr;
    Com<ID3D11ComputeShader> cs;
    Com<ID3D11SamplerState> samp;
    Com<ID3D11Buffer> cb;
    Com<ID3D11Texture2D> scratch;
    Com<ID3D11ShaderResourceView> srv;
    Com<ID3D11Texture2D> p010;
    Com<ID3D11UnorderedAccessView> yUav, uvUav;
    int sw = 0, sh = 0;
    DXGI_FORMAT sf = DXGI_FORMAT_UNKNOWN;
    bool ready = false, tried = false;
    std::string err;

    bool init() {
        tried = true;
        Com<ID3DBlob> b, e;
        HRESULT hr = D3DCompile(kHLSL, strlen(kHLSL), "hdr_convert.hlsl", nullptr, nullptr,
                                "CSMain", "cs_5_0", D3DCOMPILE_OPTIMIZATION_LEVEL1, 0, &b, &e);
        if (FAILED(hr)) {
            printf("hdr convert: CS compile hr=0x%08lX %s\n", (unsigned long)hr,
                   e ? (const char*)e->GetBufferPointer() : "");
            return false;
        }
        if (FAILED(dev->CreateComputeShader(b->GetBufferPointer(), b->GetBufferSize(), nullptr, &cs))) {
            printf("hdr convert: CreateComputeShader failed\n");
            return false;
        }
        D3D11_SAMPLER_DESC sd = {};
        sd.Filter = D3D11_FILTER_MIN_MAG_MIP_LINEAR;
        sd.AddressU = sd.AddressV = sd.AddressW = D3D11_TEXTURE_ADDRESS_CLAMP;
        sd.MaxLOD = D3D11_FLOAT32_MAX;
        if (FAILED(dev->CreateSamplerState(&sd, &samp))) return false;
        D3D11_BUFFER_DESC cbd = {};
        cbd.ByteWidth = 32;
        cbd.Usage = D3D11_USAGE_DEFAULT;
        cbd.BindFlags = D3D11_BIND_CONSTANT_BUFFER;
        if (FAILED(dev->CreateBuffer(&cbd, nullptr, &cb))) return false;
        ready = true;
        return true;
    }

    int p010w = 0, p010h = 0;

    bool ensure(int srcw, int srch, DXGI_FORMAT src_fmt, int outw, int outh) {
        if (!tried && !init()) return false;
        if (!ready) return false;
        if (!scratch || sw != srcw || sh != srch || sf != src_fmt) {
            scratch.reset(); srv.reset();
            D3D11_TEXTURE2D_DESC d = {};
            d.Width = srcw; d.Height = srch; d.MipLevels = d.ArraySize = 1;
            d.SampleDesc.Count = 1; d.Format = src_fmt; d.Usage = D3D11_USAGE_DEFAULT;
            d.BindFlags = D3D11_BIND_SHADER_RESOURCE;
            if (FAILED(dev->CreateTexture2D(&d, nullptr, &scratch))) {
                printf("hdr convert: scratch CreateTexture2D format=%u failed\n", unsigned(src_fmt));
                return false;
            }
            D3D11_SHADER_RESOURCE_VIEW_DESC vd = {};
            vd.Format = src_fmt;
            vd.ViewDimension = D3D11_SRV_DIMENSION_TEXTURE2D;
            vd.Texture2D.MipLevels = 1;
            if (FAILED(dev->CreateShaderResourceView(scratch.get(), &vd, &srv))) {
                printf("hdr convert: scratch SRV failed\n");
                return false;
            }
            sw = srcw; sh = srch; sf = src_fmt;
        }
        if (!p010 || p010w != outw || p010h != outh) {
            p010.reset(); yUav.reset(); uvUav.reset();
            D3D11_TEXTURE2D_DESC pd = {};
            pd.Width = outw; pd.Height = outh; pd.MipLevels = pd.ArraySize = 1;
            pd.SampleDesc.Count = 1; pd.Format = DXGI_FORMAT_P010; pd.Usage = D3D11_USAGE_DEFAULT;
            pd.BindFlags = D3D11_BIND_UNORDERED_ACCESS | D3D11_BIND_SHADER_RESOURCE;
            HRESULT hr = dev->CreateTexture2D(&pd, nullptr, &p010);
            if (FAILED(hr)) {
                printf("hdr convert: P010 CreateTexture2D %dx%d hr=0x%08lX\n", outw, outh, (unsigned long)hr);
                return false;
            }
            D3D11_UNORDERED_ACCESS_VIEW_DESC ud = {};
            ud.ViewDimension = D3D11_UAV_DIMENSION_TEXTURE2D;
            ud.Format = DXGI_FORMAT_R16_UNORM;
            hr = dev->CreateUnorderedAccessView(p010.get(), &ud, &yUav);
            if (FAILED(hr)) {
                printf("hdr convert: P010 Y UAV hr=0x%08lX\n", (unsigned long)hr);
                return false;
            }
            ud.Format = DXGI_FORMAT_R16G16_UNORM;
            hr = dev->CreateUnorderedAccessView(p010.get(), &ud, &uvUav);
            if (FAILED(hr)) {
                printf("hdr convert: P010 UV UAV hr=0x%08lX\n", (unsigned long)hr);
                return false;
            }
            p010w = outw; p010h = outh;
        }
        return true;
    }

    // Returns the persistent P010 texture for the latest converted frame, or nullptr.
    ID3D11Texture2D* convert(ID3D11Texture2D* src, const D3D11_TEXTURE2D_DESC& sd,
                             int out_w, int out_h, int rotation, bool linear_source,
                             float sdr_white) {
        if (!ensure((int)sd.Width, (int)sd.Height, sd.Format, out_w, out_h)) return nullptr;
        ctx->CopyResource(scratch.get(), src);
        float params[8] = {sdr_white, (float)rotation, linear_source ? 1.0f : 0.0f, 0.0f,
                           (float)out_w, (float)out_h, 0.0f, 0.0f};
        ctx->UpdateSubresource(cb.get(), 0, nullptr, params, 0, 0);
        ID3D11ShaderResourceView* srv_p = srv.get();
        ID3D11UnorderedAccessView* uavs[2] = {yUav.get(), uvUav.get()};
        ctx->CSSetShader(cs.get(), nullptr, 0);
        ID3D11Buffer* cbuf = cb.get();
        ctx->CSSetConstantBuffers(0, 1, &cbuf);
        ID3D11SamplerState* samp_p = samp.get();
        ctx->CSSetSamplers(0, 1, &samp_p);
        ctx->CSSetShaderResources(0, 1, &srv_p);
        ctx->CSSetUnorderedAccessViews(0, 2, uavs, nullptr);
        ctx->Dispatch((UINT)((out_w + 7) / 8), (UINT)((out_h + 7) / 8), 1);
        ID3D11ShaderResourceView* null_srv = nullptr;
        ID3D11UnorderedAccessView* null_uav[2] = {nullptr, nullptr};
        ctx->CSSetShaderResources(0, 1, &null_srv);
        ctx->CSSetUnorderedAccessViews(0, 2, null_uav, nullptr);
        ctx->CSSetShader(nullptr, nullptr, 0);
        return p010.get();
    }
};
