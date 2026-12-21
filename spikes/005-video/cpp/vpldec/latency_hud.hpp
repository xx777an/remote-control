// Session stats panel: the little transparency box in the corner of the remote window.
//
// It is a layered child window of the viewer, so it floats above the presented video and
// never travels back to the host as part of the stream.  Drawing is GDI into a DIB, then
// composited by hand (GDI cannot write alpha), because a full D2D/DirectWrite surface costs
// far more code than eight lines of text are worth.
#pragma once

#include <windows.h>
#include <cstdio>
#include <cstring>
#include <string>

struct HudMetrics {
    double seconds = 0.0;      // how long this session has been up
    const wchar_t* transport = L"TCP LAN";
    const wchar_t* codec = L"";
    double fps = 0.0;          // frames actually presented this second
    double kbps = 0.0;         // payload received this second
    double rtt_ms = 0.0;       // round trip of a ping over the input path
    double frame_ms = 0.0;     // capture -> on screen, p50 over the last few seconds
    double enc_ms = 0.0;       // host: capture -> packet written
    double queue_ms = 0.0;     // host: packet -> written to the socket
    double net_ms = 0.0;       // half the round trip
    double dec_ms = 0.0;       // ours: arrival -> decoded
    double show_ms = 0.0;      // ours: decoded -> on screen
    double loss_pct = 0.0;
    int width = 0, height = 0; // decoded picture size
};

class Hud {
public:
    // A child window cannot show above a DXGI flip-model swapchain, so this is a small
    // owned popup: DWM composites it over the video, WS_EX_TRANSPARENT keeps it click-through
    // and WS_EX_TOOLWINDOW keeps it out of the taskbar and alt-tab.
    bool create(HWND parent) {
        if (window_) return true;
        HINSTANCE hi = (HINSTANCE)GetWindowLongPtrW(parent, GWLP_HINSTANCE);
        window_ = CreateWindowExW(WS_EX_LAYERED | WS_EX_TRANSPARENT | WS_EX_NOACTIVATE |
                                      WS_EX_TOOLWINDOW,
                                  L"STATIC", L"", WS_POPUP,
                                  0, 0, 8, 8, parent, nullptr, hi, nullptr);
        if (!window_) return false;
        font_ = CreateFontW(-15, 0, 0, 0, FW_NORMAL, FALSE, FALSE, FALSE, DEFAULT_CHARSET,
                            OUT_TT_PRECIS, CLIP_DEFAULT_PRECIS, CLEARTYPE_QUALITY,
                            FIXED_PITCH | FF_MODERN, L"Consolas");
        parent_ = parent;
        return true;
    }

    void destroy() {
        if (window_) DestroyWindow(window_);
        window_ = nullptr;
        if (font_) DeleteObject(font_);
        font_ = nullptr;
        if (mask_dc_) DeleteDC(mask_dc_);
        if (mask_bmp_) DeleteObject(mask_bmp_);
        mask_dc_ = nullptr;
        mask_bmp_ = nullptr;
    }

    // frame: where the picture sits in client coordinates, so the panel hugs its corner.
    // visible=false hides it entirely (the F8 toggle).
    void update(const HudMetrics& m, const RECT& frame, bool visible) {
        if (!window_ || !create(parent_)) return;
        if (!visible) {
            ShowWindow(window_, SW_HIDE);
            return;
        }
        wchar_t lines[8][64];
        int h = int(m.seconds / 3600.0), mi = int(m.seconds / 60.0) % 60;
        int s = int(m.seconds) % 60;
        swprintf_s(lines[0], L"%02d:%02d:%02d", h, mi, s);
        if (m.codec && m.codec[0]) swprintf_s(lines[1], L"%s %s", m.transport, m.codec);
        else swprintf_s(lines[1], L"%s", m.transport);
        swprintf_s(lines[2], L"%.0f fps", m.fps);
        swprintf_s(lines[3], L"%.2f Mbps", m.kbps / 1000.0);
        swprintf_s(lines[4], L"%.0f ms", m.rtt_ms);
        swprintf_s(lines[5], L"%.0f ms frm. %.0f/%.0f/%.0f/%.0f", m.frame_ms, m.enc_ms,
                   m.queue_ms, m.net_ms, m.dec_ms + m.show_ms);
        swprintf_s(lines[6], L"%.1f%% loss", m.loss_pct);
        if (m.height >= 2000) swprintf_s(lines[7], L"%dP", m.height);
        else if (m.height > 0) swprintf_s(lines[7], L"%dP", m.height);
        else lines[7][0] = 0;

        SIZE widest{};
        HDC screen = GetDC(nullptr);
        HGDIOBJ old = SelectObject(screen, font_);
        for (auto& line : lines) {
            SIZE sz{};
            if (line[0] && GetTextExtentPoint32W(screen, line, (int)wcslen(line), &sz) && sz.cx > widest.cx)
                widest = sz;
        }
        SelectObject(screen, old);
        ReleaseDC(nullptr, screen);

        const int pad = 11, line_h = 20;
        const int box_w = widest.cx + pad * 2;
        int rows = 0;
        for (auto& line : lines) rows += line[0] ? 1 : 0;
        const int box_h = rows * line_h + pad * 2 - 4;

        int cx = frame.right - box_w - 16;
        int cy = frame.bottom - box_h - 16;
        if (cx < frame.left) cx = frame.left;
        if (cy < frame.top) cy = frame.top;
        POINT pt{cx, cy};
        ClientToScreen(parent_, &pt);
        const int left = pt.x, top = pt.y;

        if (!render(lines, box_w, box_h)) return;
        place(left, top, box_w, box_h);
        HDC screen2 = GetDC(nullptr);
        POINT dst{left, top}, src{0, 0};
        SIZE size{box_w, box_h};
        BLENDFUNCTION bf{AC_SRC_OVER, 0, 255, AC_SRC_ALPHA};
        UpdateLayeredWindow(window_, screen2, &dst, &size, mem_dc_, &src, 0, &bf, ULW_ALPHA);
        ReleaseDC(nullptr, screen2);
    }

    // Cheap per-frame call: the panel only moves, it does not re-render.
    void follow(const RECT& frame, bool visible) {
        if (!window_ || !visible || box_w_ <= 0) return;
        int cx = frame.right - box_w_ - 16;
        int cy = frame.bottom - box_h_ - 16;
        if (cx < frame.left) cx = frame.left;
        if (cy < frame.top) cy = frame.top;
        POINT pt{cx, cy};
        ClientToScreen(parent_, &pt);
        const int left = pt.x, top = pt.y;
        if (left != last_left_ || top != last_top_) place(left, top, box_w_, box_h_);
    }

private:
    void place(int left, int top, int w, int h) {
        SetWindowPos(window_, HWND_TOP, left, top, w, h,
                     SWP_NOACTIVATE | SWP_NOOWNERZORDER | SWP_SHOWWINDOW);
        last_left_ = left;
        last_top_ = top;
        box_w_ = w;
        box_h_ = h;
    }

    // Draw the text as a black-on-white mask, then compose the final premultiplied pixels
    // so the panel keeps its translucency over whatever the video shows.
    bool render(wchar_t (&lines)[8][64], int w, int h) {
        if (!mem_dc_) {
            mem_dc_ = CreateCompatibleDC(nullptr);
            mask_dc_ = CreateCompatibleDC(nullptr);
        }
        if (!mem_bmp_ || bmp_w_ != w || bmp_h_ != h) {
            if (mem_bmp_) DeleteObject(mem_bmp_);
            if (mask_bmp_) DeleteObject(mask_bmp_);
            BITMAPINFO bi{};
            bi.bmiHeader.biSize = sizeof(BITMAPINFOHEADER);
            bi.bmiHeader.biWidth = w;
            bi.bmiHeader.biHeight = -h;   // top-down
            bi.bmiHeader.biPlanes = 1;
            bi.bmiHeader.biBitCount = 32;
            bi.bmiHeader.biCompression = BI_RGB;
            void* bits = nullptr;
            void* mb = nullptr;
            mem_bmp_ = CreateDIBSection(mem_dc_, &bi, DIB_RGB_COLORS, &bits, nullptr, 0);
            mask_bmp_ = CreateDIBSection(mask_dc_, &bi, DIB_RGB_COLORS, &mb, nullptr, 0);
            mask_bits_ = (unsigned char*)mb;
            if (!mem_bmp_ || !mask_bmp_) return false;
            mem_bits_ = (unsigned char*)bits;
            SelectObject(mem_dc_, mem_bmp_);
            SelectObject(mask_dc_, mask_bmp_);
            bmp_w_ = w;
            bmp_h_ = h;
        }
        // Mask: white page, black glyphs.
        RECT all{0, 0, w, h};
        FillRect(mask_dc_, &all, (HBRUSH)GetStockObject(WHITE_BRUSH));
        SetBkMode(mask_dc_, TRANSPARENT);
        SetTextColor(mask_dc_, RGB(0, 0, 0));
        HGDIOBJ old = SelectObject(mask_dc_, font_);
        int y = 8;
        for (auto& line : lines) {
            if (!line[0]) continue;
            TextOutW(mask_dc_, 11, y, line, (int)wcslen(line));
            y += 20;
        }
        SelectObject(mask_dc_, old);

        // Compose: translucent slate background, white text, rounded corners.
        const double bg_a = 0.62;
        const int radius = 7;
        for (int py = 0; py < h; ++py) {
            for (int px = 0; px < w; ++px) {
                double a = bg_a;
                int cx = px < radius ? radius - px : (px >= w - radius ? px - (w - radius - 1) : 0);
                int cy = py < radius ? radius - py : (py >= h - radius ? py - (h - radius - 1) : 0);
                if (cx > 0 && cy > 0 && cx * cx + cy * cy > radius * radius) a = 0.0;
                const unsigned char* m = mask_bits_ + (py * w + px) * 4;
                const double lum = (m[0] * 0.114 + m[1] * 0.587 + m[2] * 0.299) / 255.0;
                const double text = 1.0 - lum;         // 1 inside a glyph, 0 on the page
                // Text stays fully opaque; only the plate behind it is translucent.
                const double alpha = text + (1.0 - text) * a;
                const double plate = (1.0 - text) * a;
                unsigned char* o = mem_bits_ + (py * w + px) * 4;
                o[0] = (unsigned char)(text * 255.0 + plate * 34.0);   // B
                o[1] = (unsigned char)(text * 255.0 + plate * 36.0);   // G
                o[2] = (unsigned char)(text * 255.0 + plate * 40.0);   // R
                o[3] = (unsigned char)(alpha * 255.0);                 // A
            }
        }
        return true;
    }

    HWND window_ = nullptr, parent_ = nullptr;
    HFONT font_ = nullptr;
    HDC mem_dc_ = nullptr, mask_dc_ = nullptr;
    HBITMAP mem_bmp_ = nullptr, mask_bmp_ = nullptr;
    unsigned char* mem_bits_ = nullptr;
    unsigned char* mask_bits_ = nullptr;
    int bmp_w_ = 0, bmp_h_ = 0;
    int box_w_ = 0, box_h_ = 0, last_left_ = INT_MIN, last_top_ = INT_MIN;
};
