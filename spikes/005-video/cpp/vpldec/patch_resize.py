"""Resize support: without it, maximising the window leaves the video at the old size
while the mouse mapping still assumes the old client area, so clicks land elsewhere."""
import pathlib

NL = chr(92) + 'n'
p = pathlib.Path(r'C:\hermes\projects\remote-control\spikes\005-video\cpp\vpldec\main.cpp')
s = p.read_text(encoding='utf-8')

# 1. globals
if 'g_resize_req' not in s:
    s = s.replace("static bool g_quit = false;",
                  "static bool g_quit = false;\nstatic bool g_resize_req = false;\nstatic int g_resize_w = 0, g_resize_h = 0;", 1)

# 2. window proc
if 'case WM_SIZE:' not in s:
    s = s.replace("        case WM_SETCURSOR:",
"""        case WM_SIZE:
            if (wp != SIZE_MINIMIZED && LOWORD(lp) > 0 && HIWORD(lp) > 0) {
                g_resize_w = (int)LOWORD(lp);
                g_resize_h = (int)HIWORD(lp);
                g_resize_req = true;
            }
            return 0;
        case WM_SETCURSOR:""", 1)

# 3. resize worker, declared before present_now so the lambda can call it
anchor = "    // Presenting is a callable: one present per decoded picture instead of one per batch.\n    auto present_now = [&]() {"
if 'auto do_resize' not in s:
    s = s.replace(anchor,
"""    // Rebuild the swapchain when the window changes size; the video processor output
    // views and the mouse mapping rectangle are both derived from the client area.
    auto do_resize = [&]() {
        if (!g_resize_req) return;
        g_resize_req = false;
        int nw = g_resize_w, nh = g_resize_h;
        if (nw <= 0 || nh <= 0 || (nw == OUTW && nh == OUTH)) return;
        ctx->OMSetRenderTargets(0, nullptr, nullptr);
        for (auto& r : rtv) r.reset();
        for (auto& o : ovs) o.reset();
        ++vp_gen;
        HRESULT hr = sc->ResizeBuffers(0, (UINT)nw, (UINT)nh, DXGI_FORMAT_UNKNOWN, present_flags);
        if (FAILED(hr)) { printf("ResizeBuffers hr=0x%08lX""" + NL + """", (unsigned long)hr); return; }
        OUTW = nw; OUTH = nh;
        printf("resized -> %dx%d""" + NL + """", OUTW, OUTH);
    };

""" + anchor, 1)

# 4. call it at the start of every present
if 'do_resize();' not in s:
    s = s.replace("""    auto present_now = [&]() {
        if (!latest_tex) return;""",
"""    auto present_now = [&]() {
        do_resize();
        if (!latest_tex) return;""", 1)

p.write_text(s, encoding='utf-8')
print('resize patch applied', 'do_resize' in s, 'g_resize_req' in s)
