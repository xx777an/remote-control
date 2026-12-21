"""Insert the resize worker into the generated client (present_now only exists there)."""
import pathlib

NL = chr(92) + 'n'
p = pathlib.Path(r'C:\hermes\projects\remote-control\spikes\005-video\cpp\vpldec\main_mf.cpp')
s = p.read_text(encoding='utf-8')

anchor = "    auto present_now = [&]() {"
if 'auto do_resize' in s:
    print('already present')
else:
    assert anchor in s, 'present_now anchor not found'
    s = s.replace(anchor,
"""    // Rebuild the swapchain when the window changes size: the video-processor output
    // views and the mouse mapping rectangle both derive from the client area, so a
    // maximised window used to send clicks to the wrong place.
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
        g_dst = {0, 0, nw, nh};   // sane mapping until the next present recomputes the letterbox
        printf("resized -> %dx%d""" + NL + """", OUTW, OUTH);
    };

""" + anchor, 1)

    s = s.replace("""    auto present_now = [&]() {
        if (!latest_tex) return;""",
"""    auto present_now = [&]() {
        do_resize();
        if (!latest_tex) return;""", 1)
    p.write_text(s, encoding='utf-8')
    print('resize inserted into main_mf.cpp')
