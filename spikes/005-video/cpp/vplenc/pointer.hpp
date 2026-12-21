// Pointer compositing for DXGI desktop duplication.
//
// Desktop duplication NEVER contains the hardware cursor: the OS composites the
// pointer after the frame is duplicated. So the pointer has to be drawn into the
// captured frame ourselves, from the shape that GetFramePointerShape hands us.
// This is a 4-vertex quad (SV_VertexID, no vertex buffer) + one small sprite
// texture + src-alpha blending, drawn straight into the BGRA texture that is
// about to be colour-converted to NV12 -- no readback, no CPU pixel pass.
#pragma once
#include <d3dcompiler.h>

static inline LONGLONG pr_qpc() { LARGE_INTEGER n; QueryPerformanceCounter(&n); return n.QuadPart; }
static inline double pr_qpc_ms(LONGLONG a, LONGLONG b) {
    static LARGE_INTEGER f;
    if (!f.QuadPart) QueryPerformanceFrequency(&f);
    return (double)(b - a) * 1000.0 / (double)f.QuadPart;
}

static bool ptr_composite_enabled() {
    const char* v = getenv("S32_NO_POINTER");
    return !(v && *v && v[0] != '0');   // 1/anything -> draw, 0 -> skip drawing
}

// Runtime switch: the streamer writes "1"/"0" into a control file and the encoder picks it up
// within ~100 ms, so the client can flip pointer compositing without restarting the encoder.
// The file wins over S32_NO_POINTER (which only seeds the initial value).
struct PointerSwitch {
    const char* path = nullptr;
    bool on = true;         // current decision
    int seen = -1;          // last value read back from the file
    LONGLONG last_qpc = 0;
    int polls = 0, flips = 0;

    void init(const char* p) {
        path = p;
        on = ptr_composite_enabled();
        if (path && *path) {
            if (FILE* f = fopen(path, "rb")) {
                int v = -1;
                if (fscanf(f, "%d", &v) == 1 && (v == 0 || v == 1)) { seen = v; on = v != 0; }
                fclose(f);
            }
            printf("pointer: switch file %s, initial composite=%d\n", path, on ? 1 : 0);
        }
    }
    bool want() {
        if (!path || !*path) return on;
        LONGLONG now = pr_qpc();
        if (last_qpc && pr_qpc_ms(last_qpc, now) < 100.0) return on;
        last_qpc = now;
        ++polls;
        if (FILE* f = fopen(path, "rb")) {
            int v = -1;
            if (fscanf(f, "%d", &v) == 1 && (v == 0 || v == 1) && v != seen) {
                if (seen >= 0) {
                    on = v != 0;
                    ++flips;
                    printf("pointer: composite %s (runtime switch #%d)\n", on ? "on" : "off", flips);
                    fflush(stdout);
                }
                seen = v;
                on = v != 0;
            }
            fclose(f);
        }
        return on;
    }
};
static PointerSwitch g_ptr_switch;

struct PointerRenderer {
    // rect/uv are (x0,y0,x1,y1) in NDC resp. normalised sprite coords
    static constexpr const char* kHLSL = R"(
cbuffer PT : register(b0) { float4 rect; float4 uv; };
struct VSOut { float4 pos : SV_Position; float2 uv : TEXCOORD0; };
VSOut VSMain(uint id : SV_VertexID) {
    float2 c = float2((float)(id & 1u), (float)((id >> 1) & 1u));
    VSOut o;
    o.pos = float4(rect.x + (rect.z - rect.x) * c.x, rect.y + (rect.w - rect.y) * c.y, 0.0, 1.0);
    o.uv  = float2(uv.x + (uv.z - uv.x) * c.x,   uv.y + (uv.w - uv.y) * c.y);
    return o;
}
Texture2D sprite : register(t0);
SamplerState sp : register(s0);
float4 PSMain(VSOut i) : SV_Target { return sprite.Sample(sp, i.uv); }
)";

    ID3D11Device* dev = nullptr;
    ID3D11DeviceContext* ctx = nullptr;
    Com<ID3D11VertexShader> vs;
    Com<ID3D11PixelShader> ps;
    Com<ID3D11BlendState> blend;
    Com<ID3D11SamplerState> samp;
    Com<ID3D11Buffer> cb;
    Com<ID3D11Texture2D> tex;
    Com<ID3D11ShaderResourceView> srv;
    int tw = 0, th = 0;
    std::vector<BYTE> px;      // CPU sprite scratch (w*h BGRA)
    bool ok = false;
    const char* why = "not initialised";
    // metrics
    double total_ms = 0; int draws = 0, shape_uploads = 0, shape_rejects = 0, offscreen = 0;

    struct Rect4 { float x0, y0, x1, y1; };
    struct CBuf { float rect[4]; float uv[4]; };

    bool init(ID3D11Device* d, ID3D11DeviceContext* c) {
        dev = d; ctx = c;
        Com<ID3DBlob> vsb, psb, err;
        HRESULT hr = D3DCompile(kHLSL, strlen(kHLSL), "pointer.hlsl", nullptr, nullptr, "VSMain", "vs_5_0",
                                D3DCOMPILE_OPTIMIZATION_LEVEL2, 0, &vsb, &err);
        if (FAILED(hr)) {
            why = err ? (const char*)err->GetBufferPointer() : "D3DCompile(vs) failed";
            printf("pointer: VS compile hr=0x%08lX %s\n", (unsigned long)hr, why);
            return false;
        }
        err.reset();
        hr = D3DCompile(kHLSL, strlen(kHLSL), "pointer.hlsl", nullptr, nullptr, "PSMain", "ps_5_0",
                        D3DCOMPILE_OPTIMIZATION_LEVEL2, 0, &psb, &err);
        if (FAILED(hr)) {
            why = err ? (const char*)err->GetBufferPointer() : "D3DCompile(ps) failed";
            printf("pointer: PS compile hr=0x%08lX %s\n", (unsigned long)hr, why);
            return false;
        }
        if (FAILED(dev->CreateVertexShader(vsb->GetBufferPointer(), vsb->GetBufferSize(), nullptr, &vs)) ||
            FAILED(dev->CreatePixelShader(psb->GetBufferPointer(), psb->GetBufferSize(), nullptr, &ps))) {
            why = "Create*Shader failed";
            printf("pointer: %s\n", why);
            return false;
        }
        D3D11_BLEND_DESC bd = {};
        bd.RenderTarget[0].BlendEnable = TRUE;
        bd.RenderTarget[0].SrcBlend = D3D11_BLEND_SRC_ALPHA;
        bd.RenderTarget[0].DestBlend = D3D11_BLEND_INV_SRC_ALPHA;
        bd.RenderTarget[0].BlendOp = D3D11_BLEND_OP_ADD;
        bd.RenderTarget[0].SrcBlendAlpha = D3D11_BLEND_ONE;
        bd.RenderTarget[0].DestBlendAlpha = D3D11_BLEND_INV_SRC_ALPHA;
        bd.RenderTarget[0].BlendOpAlpha = D3D11_BLEND_OP_ADD;
        bd.RenderTarget[0].RenderTargetWriteMask = D3D11_COLOR_WRITE_ENABLE_ALL;
        if (FAILED(dev->CreateBlendState(&bd, &blend))) { why = "CreateBlendState"; return false; }
        D3D11_SAMPLER_DESC sd = {};
        sd.Filter = D3D11_FILTER_MIN_MAG_MIP_POINT;
        sd.AddressU = sd.AddressV = sd.AddressW = D3D11_TEXTURE_ADDRESS_CLAMP;
        sd.MaxLOD = D3D11_FLOAT32_MAX;
        if (FAILED(dev->CreateSamplerState(&sd, &samp))) { why = "CreateSamplerState"; return false; }
        D3D11_BUFFER_DESC cbd = {};
        cbd.ByteWidth = sizeof(CBuf);
        cbd.Usage = D3D11_USAGE_DEFAULT;
        cbd.BindFlags = D3D11_BIND_CONSTANT_BUFFER;
        if (FAILED(dev->CreateBuffer(&cbd, nullptr, &cb))) { why = "CreateBuffer(cb)"; return false; }
        ok = true;
        why = "";
        return true;
    }

    // ---- shape bytes -> BGRA sprite texture ------------------------------------
    // COLOR / MASKED_COLOR: 32bpp ARGB, straight copy (MASKED_COLOR: alpha 0 means
    // "leave the desktop pixel", which src-alpha blending gives us for free).
    // MONOCHROME: the real rule is dest = (dest AND and_mask) XOR xor_mask, i.e. the
    // shape only carries a mask and the colour comes from the desktop. We do not have
    // the desktop pixels on the CPU, so we draw the classic arrow instead:
    // and_mask bit = 0 -> opaque pixel, coloured by xor_mask (0=black outline,
    // 1=white fill); and_mask bit = 1 -> transparent (desktop shows through).
    bool upload_shape(const Duplicator::Pointer& p) {
        const DXGI_OUTDUPL_POINTER_SHAPE_INFO& si = p.si;
        // DXGI reports a monochrome shape's Height as AND rows + XOR rows; the cursor itself is
        // half that. Without this the shape is rejected (buffer "too small") and nothing is drawn.
        int w = (int)si.Width;
        int h = (si.Type == DXGI_OUTDUPL_POINTER_SHAPE_TYPE_MONOCHROME) ? (int)si.Height / 2
                                                                       : (int)si.Height;
        if (w <= 0 || h <= 0 || w > 512 || h > 512 || !si.Pitch) { ++shape_rejects; return false; }
        const BYTE* shape = p.shape.data();
        const size_t avail = p.shape.size();
        px.resize((size_t)w * h * 4);
        if (si.Type == DXGI_OUTDUPL_POINTER_SHAPE_TYPE_COLOR ||
            si.Type == DXGI_OUTDUPL_POINTER_SHAPE_TYPE_MASKED_COLOR) {
            if (avail < (size_t)si.Pitch * h) { ++shape_rejects; return false; }
            for (int y = 0; y < h; y++) {
                BYTE* d = px.data() + (size_t)y * w * 4;
                memcpy(d, shape + (size_t)y * si.Pitch, (size_t)w * 4);
                if (si.Type == DXGI_OUTDUPL_POINTER_SHAPE_TYPE_MASKED_COLOR)
                    for (int x = 0; x < w; x++) d[x * 4 + 3] = d[x * 4 + 3] ? 0xFF : 0x00;
            }
        } else if (si.Type == DXGI_OUTDUPL_POINTER_SHAPE_TYPE_MONOCHROME) {
            if (avail < (size_t)si.Pitch * h * 2) { ++shape_rejects; return false; }
            for (int y = 0; y < h; y++) {
                const BYTE* andr = shape + (size_t)y * si.Pitch;
                const BYTE* xorr = shape + ((size_t)h + y) * si.Pitch;
                BYTE* d = px.data() + (size_t)y * w * 4;
                for (int x = 0; x < w; x++) {
                    const bool a = (andr[x >> 3] >> (7 - (x & 7))) & 1;
                    const bool o = (xorr[x >> 3] >> (7 - (x & 7))) & 1;
                    const BYTE v = o ? 0xFF : 0x00;
                    d[x * 4 + 0] = v; d[x * 4 + 1] = v; d[x * 4 + 2] = v;
                    d[x * 4 + 3] = a ? 0x00 : 0xFF;
                }
            }
        } else {
            ++shape_rejects;
            return false;
        }
        if (getenv("S32_PTR_OPAQUE"))          // diagnostic: ignore the alpha channel
            for (size_t i = 3; i < px.size(); i += 4) px[i] = 0xFF;
        if (getenv("S32_PTR_DEBUG")) {
            int opaque = 0;
            for (size_t i = 3; i < px.size(); i += 4) if (px[i]) ++opaque;
            printf("pointer: shape type=%d %dx%d pitch=%u bytes=%zu opaque=%d/%d firstbgra=%02X%02X%02X%02X\n",
                   (int)si.Type, w, h, si.Pitch, avail, opaque, w * h, px[2], px[1], px[0], px[3]);
            fflush(stdout);
        }
        if (!tex || w != tw || h != th) {
            tex.reset(); srv.reset();
            D3D11_TEXTURE2D_DESC td = {};
            td.Width = (UINT)w; td.Height = (UINT)h;
            td.MipLevels = 1; td.ArraySize = 1;
            td.Format = DXGI_FORMAT_B8G8R8A8_UNORM;
            td.SampleDesc.Count = 1;
            td.Usage = D3D11_USAGE_DYNAMIC;
            td.BindFlags = D3D11_BIND_SHADER_RESOURCE;
            td.CPUAccessFlags = D3D11_CPU_ACCESS_WRITE;
            if (FAILED(dev->CreateTexture2D(&td, nullptr, &tex))) { ++shape_rejects; return false; }
            D3D11_SHADER_RESOURCE_VIEW_DESC vd = {};
            vd.Format = td.Format;
            vd.ViewDimension = D3D11_SRV_DIMENSION_TEXTURE2D;
            vd.Texture2D.MipLevels = 1;
            if (FAILED(dev->CreateShaderResourceView(tex.get(), &vd, &srv))) { ++shape_rejects; return false; }
            tw = w; th = h;
        }
        D3D11_MAPPED_SUBRESOURCE m = {};
        if (FAILED(ctx->Map(tex.get(), 0, D3D11_MAP_WRITE_DISCARD, 0, &m))) { ++shape_rejects; return false; }
        for (int y = 0; y < h; y++)
            memcpy((BYTE*)m.pData + (size_t)y * m.RowPitch, px.data() + (size_t)y * w * 4, (size_t)w * 4);
        ctx->Unmap(tex.get(), 0);
        ++shape_uploads;
        return true;
    }

    // ---- diagnostic: read back the rect we just drew and count visible pixels -----
    int last_x0 = -1, last_y0 = -1;
    void dbg_dump(ID3D11Texture2D* tgt) {
        if (last_x0 < 0) return;
        Com<ID3D11Texture2D> stg;
        D3D11_TEXTURE2D_DESC td = {};
        td.Width = (UINT)tw; td.Height = (UINT)th;
        td.MipLevels = 1; td.ArraySize = 1;
        td.Format = DXGI_FORMAT_B8G8R8A8_UNORM;
        td.SampleDesc.Count = 1;
        td.Usage = D3D11_USAGE_STAGING;
        td.CPUAccessFlags = D3D11_CPU_ACCESS_READ;
        if (FAILED(dev->CreateTexture2D(&td, nullptr, &stg))) { printf("pointer: dbg staging failed\n"); return; }
        D3D11_BOX box = {(UINT)last_x0, (UINT)last_y0, 0, (UINT)(last_x0 + tw), (UINT)(last_y0 + th), 1};
        ctx->CopySubresourceRegion(stg.get(), 0, 0, 0, 0, tgt, 0, &box);
        D3D11_MAPPED_SUBRESOURCE m = {};
        if (FAILED(ctx->Map(stg.get(), 0, D3D11_MAP_READ, 0, &m))) { printf("pointer: dbg map failed\n"); return; }
        int bright = 0, dark = 0;
        for (int y = 0; y < th; y++) {
            const BYTE* row = (const BYTE*)m.pData + (size_t)y * m.RowPitch;
            for (int x = 0; x < tw; x++) {
                const BYTE b = row[x * 4 + 0], g = row[x * 4 + 1], r = row[x * 4 + 2];
                if (r > 200 && g > 200 && b > 200) ++bright;
                if (r < 60 && g < 60 && b < 60) ++dark;
            }
        }
        ctx->Unmap(stg.get(), 0);
        printf("pointer: dbg rect=%d,%d %dx%d bright=%d dark=%d (of %d)\n", last_x0, last_y0, tw, th, bright, dark, tw * th);
        if (getenv("S32_PTR_MAP")) {
            for (int y = 0; y < th; y++) {
                const BYTE* row = (const BYTE*)m.pData + (size_t)y * m.RowPitch;
                for (int x = 0; x < tw; x++) putchar(row[x * 4 + 2] > 150 ? '#' : (row[x * 4 + 2] > 60 ? '+' : '.'));
                putchar(10);
            }
            fflush(stdout);
        }
    }

    // ---- draw the pointer into `rtv` (a BGRA render target of outW x outH) ------
    // Returns true if a pointer was drawn. *drawn_ms receives the GPU-submit cost of
    // this call (command recording, not the async GPU execution).
    bool draw(ID3D11RenderTargetView* rtv, const Duplicator::Pointer& p, int outW, int outH, double* drawn_ms) {
        if (drawn_ms) *drawn_ms = 0;
        if (!ok || !rtv) return false;
        if (!p.visible) { ++offscreen; return false; }
        const LONGLONG t0 = pr_qpc();
        if (!upload_shape(p)) return false;
        int x0 = (int)p.x, y0 = (int)p.y, x1 = x0 + tw, y1 = y0 + th;
        if (x1 <= 0 || y1 <= 0 || x0 >= outW || y0 >= outH) { ++offscreen; return false; }
        const int cx0 = std::max(0, x0), cy0 = std::max(0, y0);
        const int cx1 = std::min(outW, x1), cy1 = std::min(outH, y1);
        last_x0 = cx0; last_y0 = cy0;
        CBuf c = {};
        c.rect[0] = 2.0f * cx0 / outW - 1.0f;
        c.rect[1] = 1.0f - 2.0f * cy0 / outH;
        c.rect[2] = 2.0f * cx1 / outW - 1.0f;
        c.rect[3] = 1.0f - 2.0f * cy1 / outH;
        c.uv[0] = (float)(cx0 - x0) / tw;
        c.uv[1] = (float)(cy0 - y0) / th;
        c.uv[2] = (float)(cx1 - x0) / tw;
        c.uv[3] = (float)(cy1 - y0) / th;

        // save the tiny bit of state we disturb, so the video-processor blit that
        // follows on the same immediate context starts from where it left off.
        ID3D11RenderTargetView* oldRT[1] = {nullptr};
        ID3D11DepthStencilView* oldDS = nullptr;
        ctx->OMGetRenderTargets(1, oldRT, &oldDS);
        D3D11_VIEWPORT oldVP = {};
        UINT nvp = 1;
        ctx->RSGetViewports(&nvp, &oldVP);

        D3D11_VIEWPORT vp = {0, 0, (float)outW, (float)outH, 0.0f, 1.0f};
        ctx->OMSetRenderTargets(1, &rtv, nullptr);
        ctx->RSSetViewports(1, &vp);
        ctx->IASetInputLayout(nullptr);
        ctx->IASetPrimitiveTopology(D3D11_PRIMITIVE_TOPOLOGY_TRIANGLESTRIP);
        ctx->VSSetShader(vs.get(), nullptr, 0);
        ctx->PSSetShader(ps.get(), nullptr, 0);
        ctx->UpdateSubresource(cb.get(), 0, nullptr, &c, 0, 0);
        ctx->VSSetConstantBuffers(0, 1, &cb.p);
        ID3D11ShaderResourceView* sv = srv.get();
        ctx->PSSetShaderResources(0, 1, &sv);
        ID3D11SamplerState* sp = samp.get();
        ctx->PSSetSamplers(0, 1, &sp);
        const float bf[4] = {1, 1, 1, 1};
        ctx->OMSetBlendState(blend.get(), bf, 0xFFFFFFFF);
        ctx->Draw(4, 0);

        ctx->OMSetRenderTargets(1, oldRT, oldDS);
        D3D11_VIEWPORT vpr[1] = {oldVP};
        ctx->RSSetViewports(1, vpr);
        if (oldRT[0]) oldRT[0]->Release();
        if (oldDS) oldDS->Release();
        ++draws;
        const double dt = pr_qpc_ms(t0, pr_qpc());
        total_ms += dt;
        if (drawn_ms) *drawn_ms = dt;
        return true;
    }
};
