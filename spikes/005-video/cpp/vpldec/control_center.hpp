#pragma once
// Control centre: rounded card anchored under the title-strip button, plus cascading
// sub-panels. Visual style follows the reference (icons, chevrons, checked dots, soft card),
// while the rows and actions are our own.
#include <sstream>
#include <cstdio>
#include <algorithm>
#include <cmath>

static constexpr UINT ctrl_quality_base = 0x6c00;
static constexpr UINT ctrl_more_base = 0x6e00;
static constexpr UINT ctrl_mouse_base = 0x6f00;
static int ctrl_hover = -1;
static bool ctrl_in_menu = false;
static bool ctrl_sub_no_reload = false;
static int ctrl_quality_kbps = 8000;
static int ctrl_quality_index = 0;   // 0 自动 1 原画30 2 超清14 3 高清8 4 省流 5 自定义
static int ctrl_prev_quality_index = 0;
static int ctrl_custom_kbps = 16000;
static constexpr int ctrl_custom_max_kbps = 300000;
static bool ctrl_custom_dragging = false;
static DWORD ctrl_custom_last_http = 0;
static int ctrl_auto_base_kbps = 8000;
static int ctrl_auto_cur_kbps = 8000;
static double ctrl_auto_last_change = 0.0;
static double ctrl_auto_last_ok = 0.0;

static const int ctrl_quality_values[] = {0, 30000, 14000, 8000, 2000, 0};
static const wchar_t* const ctrl_quality_names[] = {L"自动", L"原画", L"超清", L"高清", L"省流", L"自定义"};
static const wchar_t* const ctrl_quality_labels[] = {
    L"自动", L"原画 30M", L"超清 14M", L"高清 8M", L"省流", L"自定义"};
static const wchar_t* const ctrl_rows[] = {L"画质", L"声音", L"鼠标", L"网络状态栏", L"文件传输", L"全屏"};
static constexpr int ctrl_row_count = 6;
static HWND ctrl_sub = nullptr;
static int ctrl_sub_row = -1;
static int ctrl_sub_hover = -1;
static RECT ctrl_panel_rect{};
static RECT ctrl_sub_rect{};
static HWND ctrl_sub2 = nullptr;
static int ctrl_sub2_parent = -1;
static int ctrl_sub2_hover = -1;
static RECT ctrl_sub2_rect{};

static constexpr UINT ctrl_res_base = 0x7000;
static constexpr UINT ctrl_hz_base = 0x7100;
static constexpr UINT ctrl_follow_base = 0x7200;
static constexpr UINT ctrl_hz_custom_cmd = 0x7300;
static constexpr UINT ctrl_quality_custom_cmd = 0x6d00;
static constexpr UINT ctrl_zoom_base = 0x7400;
static int ctrl_zoom_pct = 100;
static int ctrl_res_mode = 1;   // 0 跟随当前显示屏 1 跟随被控端 2 指定分辨率
static int ctrl_res_pick_w = 0, ctrl_res_pick_h = 0;
static int ctrl_host_w = 0, ctrl_host_h = 0, ctrl_host_hz = 0;   // host's own (original) display mode

struct CtrlItem {
    std::wstring label;
    UINT cmd;
    bool checked;
    bool enabled;
    int group = -1;
    std::wstring value;
    bool separator = false;
    int kind = 0;   // 0 normal, 1 switch on the right, 2 custom bitrate slider
};

static std::vector<CtrlItem> ctrl_sub2_items;

struct CtrlMode { int w, h, hz; bool current; };
static std::vector<CtrlMode> ctrl_modes;
static std::vector<std::pair<int, int>> ctrl_resolutions;
static std::wstring ctrl_res_value = L"\u2014", ctrl_hz_value = L"\u2014";
static std::vector<CtrlItem> ctrl_sub_items;

static int ctrl_row_h(HWND h) { return display_px(h, 38); }
static int ctrl_pad(HWND h) { return display_px(h, 4); }
static int ctrl_width(HWND h) { return display_px(h, 236); }
static int ctrl_sub_row_h(HWND h) { return display_px(h, 32); }
static int ctrl_sep_h(HWND h) { return display_px(h, 11); }
static int ctrl_item_h(HWND h, const CtrlItem& it) {
    if (it.separator) return ctrl_sep_h(h);
    if (it.kind == 2) return display_px(h, 50);
    return ctrl_sub_row_h(h);
}
static int ctrl_items_height(HWND h, const std::vector<CtrlItem>& v) {
    int s = 0; for (const auto& it : v) s += ctrl_item_h(h, it); return s;
}
static int ctrl_item_top(HWND h, const std::vector<CtrlItem>& v, int idx) {
    int y = 0; for (int i = 0; i < idx && i < (int)v.size(); i++) y += ctrl_item_h(h, v[i]); return y;
}
static int ctrl_item_at(HWND h, const std::vector<CtrlItem>& v, int y, int pad) {
    const int top = pad + ctrl_items_height(h, v);
    if (y < pad || y >= top) return -1;
    int cy = pad;
    for (int i = 0; i < (int)v.size(); i++) {
        const int ih = ctrl_item_h(h, v[i]);
        if (y >= cy && y < cy + ih) return i;
        cy += ih;
    }
    return -1;
}

static void ctrl_round_region(HWND h, int radius_px) {
    RECT r{};
    GetClientRect(h, &r);
    if (r.right <= 0 || r.bottom <= 0) return;
    HRGN rgn = CreateRoundRectRgn(0, 0, r.right + 1, r.bottom + 1, radius_px * 2, radius_px * 2);
    if (rgn) SetWindowRgn(h, rgn, TRUE);
}

static HFONT ctrl_font(HDC dc, int pt) {
    return CreateFontW(-MulDiv(pt, GetDeviceCaps(dc, LOGPIXELSY), 72), 0, 0, 0, FW_NORMAL, 0, 0, 0,
                       DEFAULT_CHARSET, 0, 0, CLEARTYPE_QUALITY, 0, L"Microsoft YaHei UI");
}

// ---- line icons (16x16 dip box, centred at cx,cy) ---------------------------------------
// ---- vector icons via GDI+ (anti-aliased; sharper than 1px GDI lines) ----------------
struct CgPointF { float X, Y; };
typedef int (WINAPI *FGCreateFromHDC)(HDC, void**);
typedef int (WINAPI *FGSmoothing)(void*, int);
typedef int (WINAPI *FGCreatePen)(unsigned int, float, int, void**);
typedef int (WINAPI *FGSetCap)(void*, int);
typedef int (WINAPI *FGDrawLine)(void*, void*, float, float, float, float);
typedef int (WINAPI *FGDrawLines)(void*, void*, CgPointF*, int);
typedef int (WINAPI *FGDrawArc)(void*, void*, float, float, float, float, float, float);
typedef int (WINAPI *FGDrawEllipse)(void*, void*, float, float, float, float);
typedef int (WINAPI *FGDeleteG)(void*);
typedef int (WINAPI *FGDeletePen)(void*);
static HMODULE cg_mod = nullptr;
static bool cg_loaded = false;
static FGCreateFromHDC cg_from_hdc = nullptr;
static FGSmoothing cg_smooth = nullptr;
static FGCreatePen cg_pen = nullptr;
static FGSetCap cg_setcap = nullptr;
static FGSetCap cg_endcap = nullptr;
static FGDrawLine cg_line = nullptr;
static FGDrawLines cg_lines = nullptr;
static FGDrawArc cg_arc = nullptr;
static FGDrawEllipse cg_ellipse = nullptr;
static FGDeleteG cg_delg = nullptr;
static FGDeletePen cg_delpen = nullptr;

static bool cg_init() {
    if (cg_loaded) return cg_from_hdc != nullptr;
    cg_loaded = true;
    cg_mod = LoadLibraryW(L"gdiplus.dll");
    if (!cg_mod) return false;
    typedef int (WINAPI *FGStartup)(ULONG_PTR*, const void*, void*);
    auto startup = (FGStartup)GetProcAddress(cg_mod, "GdiplusStartup");
    if (!startup) return false;
    struct { unsigned int version; void* cb; int suppress_thread; int suppress_codecs; } in{1, nullptr, 0, 0};
    ULONG_PTR token = 0;
    if (startup(&token, &in, nullptr) != 0) return false;
    cg_from_hdc = (FGCreateFromHDC)GetProcAddress(cg_mod, "GdipCreateFromHDC");
    cg_smooth = (FGSmoothing)GetProcAddress(cg_mod, "GdipSetSmoothingMode");
    cg_pen = (FGCreatePen)GetProcAddress(cg_mod, "GdipCreatePen1");
    cg_setcap = (FGSetCap)GetProcAddress(cg_mod, "GdipSetPenStartCap");
    cg_line = (FGDrawLine)GetProcAddress(cg_mod, "GdipDrawLine");
    cg_lines = (FGDrawLines)GetProcAddress(cg_mod, "GdipDrawLines");
    cg_arc = (FGDrawArc)GetProcAddress(cg_mod, "GdipDrawArc");
    cg_ellipse = (FGDrawEllipse)GetProcAddress(cg_mod, "GdipDrawEllipse");
    cg_endcap = (FGSetCap)GetProcAddress(cg_mod, "GdipSetPenEndCap");
    cg_delg = (FGDeleteG)GetProcAddress(cg_mod, "GdipDeleteGraphics");
    cg_delpen = (FGDeletePen)GetProcAddress(cg_mod, "GdipDeletePen");
    if (!cg_from_hdc || !cg_smooth || !cg_pen || !cg_setcap || !cg_line || !cg_lines || !cg_arc || !cg_ellipse || !cg_endcap || !cg_delg || !cg_delpen) {
        cg_from_hdc = nullptr; return false;
    }
    return true;
}

static unsigned int cg_argb(COLORREF c, unsigned char a = 255) {
    return ((unsigned int)a << 24) | (unsigned int)GetRValue(c) | ((unsigned int)GetGValue(c) << 8) | ((unsigned int)GetBValue(c) << 16);
}

static void ctrl_icon(HDC dc, int kind, int cx, int cy, int size_px, COLORREF ink) {
    if (!cg_init()) return;
    void* g = nullptr;
    if (cg_from_hdc(dc, &g) != 0 || !g) return;
    cg_smooth(g, 4);   // SmoothingModeAntiAlias
    const float s = (float)std::max(8, size_px) / 16.0f;
    const float sw = std::max(1.15f, 1.45f * s);
    void* pen = nullptr;
    cg_pen(cg_argb(ink), sw, 2, &pen);   // UnitPixel = 2
    if (pen) {
        cg_setcap(pen, 2);           // StartCap / LineCapRound
        cg_endcap(pen, 2);
    }
    auto P = [&](float x, float y) -> CgPointF { return CgPointF{cx + x * s, cy + y * s}; };
    auto ln = [&](float x1, float y1, float x2, float y2) {
        CgPointF a = P(x1, y1), b = P(x2, y2);
        cg_line(g, pen, a.X, a.Y, b.X, b.Y);
    };
    auto poly = [&](std::initializer_list<CgPointF> pts) {
        std::vector<CgPointF> v(pts); cg_lines(g, pen, v.data(), (int)v.size());
    };
    if (kind == 0) {          // 画质: display
        ln(-7, -5, 7, -5); ln(7, -5, 7, 4); ln(7, 4, -7, 4); ln(-7, 4, -7, -5);
        ln(0, 4, 0, 8); ln(-4, 8, 4, 8);
    } else if (kind == 1 || kind == 5) {   // 声音 / 静音
        CgPointF a = P(-7, -2), b = P(-4, -2), c = P(0, -6), d = P(0, 6), e = P(-4, 2), f = P(-7, 2);
        CgPointF sp[] = {a, b, c, d, e, f, a};
        cg_lines(g, pen, sp, 7);
        if (kind == 1) {
            CgPointF p1 = P(2, -4), p2 = P(8, 4);
            cg_arc(g, pen, p1.X, p1.Y, p2.X - p1.X, p2.Y - p1.Y, -55, 110);
        } else {
            void* rpen = nullptr;
            cg_pen(cg_argb(RGB(220, 38, 38)), sw, 2, &rpen);
            if (rpen) {
                cg_setcap(rpen, 2);
                cg_endcap(rpen, 2);
                CgPointF q1 = P(-6, -7), q2 = P(6, 7);
                cg_line(g, rpen, q1.X, q1.Y, q2.X, q2.Y);
                cg_delpen(rpen);
            }
        }
    } else if (kind == 2) {   // 鼠标
        CgPointF p1 = P(-4, -7.5f), p2 = P(4, 7.5f);
        cg_ellipse(g, pen, p1.X, p1.Y, p2.X - p1.X, p2.Y - p1.Y);
        ln(0, -7, 0, -1.5f);
    } else if (kind == 3) {   // 网络状态栏: signal bars
        if (pen) { cg_setcap(pen, 2); cg_endcap(pen, 2); }
        ln(-6, 6, -6, 2.5f);
        ln(0, 6, 0, -1.5f);
        ln(6, 6, 6, -5.5f);
    } else if (kind == 4) {   // 文件传输: folder
        ln(-7, -4, -7, 5); ln(-7, 5, 7, 5); ln(7, 5, 7, -2);
        ln(7, -2, -1, -2); ln(-1, -2, -2, -4); ln(-2, -4, -7, -4);
    } else {                  // 全屏: corner brackets
        ln(-7, -3, -7, -7); ln(-7, -7, -3, -7);
        ln(3, -7, 7, -7); ln(7, -7, 7, -3);
        ln(7, 3, 7, 7); ln(7, 7, 3, 7);
        ln(-3, 7, -7, 7); ln(-7, 7, -7, 3);
    }
    if (pen) cg_delpen(pen);
    cg_delg(g);
}

static void ctrl_chevron(HDC dc, int cx, int cy, int u, COLORREF ink) {
    if (!cg_init()) return;
    void* g = nullptr;
    if (cg_from_hdc(dc, &g) != 0 || !g) return;
    cg_smooth(g, 4);
    const float s = std::max(1.0f, display_px(g_wnd, 16) / 16.0f);
    const float sw = std::max(1.1f, 1.4f * s);
    void* pen = nullptr;
    cg_pen(cg_argb(ink), sw, 2, &pen);
    if (pen) {
        cg_setcap(pen, 2);
        cg_endcap(pen, 2);
        CgPointF pts[3] = {{cx - 2.2f * s, cy - 4.4f * s}, {cx + 2.2f * s, cy}, {cx - 2.2f * s, cy + 4.4f * s}};
        cg_lines(g, pen, pts, 3);
        cg_delpen(pen);
    }
    cg_delg(g);
}

static int ctrl_row_at(HWND h, int y) {
    const int pad = ctrl_pad(h), rh = ctrl_row_h(h);
    if (y < pad || y >= pad + ctrl_row_count * rh) return -1;
    return (y - pad) / rh;
}

static bool ctrl_row_has_sub(int row) { return row == 0 || row == 2; }

static void ctrl_kill_sub2() {
    if (ctrl_sub2) { DestroyWindow(ctrl_sub2); ctrl_sub2 = nullptr; }
    ctrl_sub2_parent = -1;
    ctrl_sub2_items.clear();
}

static void ctrl_kill_sub() {
    ctrl_kill_sub2();
    if (ctrl_sub) { DestroyWindow(ctrl_sub); ctrl_sub = nullptr; }
    ctrl_sub_row = -1;
    ctrl_sub_items.clear();
}

static void ctrl_close_all() {
    ctrl_kill_sub();
    if (ctrl_panel) DestroyWindow(ctrl_panel);
}

static void ctrl_hover_round_rect(HDC dc, const RECT& r, int radius) {
    HBRUSH hb = CreateSolidBrush(RGB(241, 243, 245));
    HPEN np = CreatePen(PS_SOLID, 1, RGB(241, 243, 245));
    HGDIOBJ o1 = SelectObject(dc, hb), o2 = SelectObject(dc, np);
    RoundRect(dc, r.left, r.top, r.right, r.bottom, radius, radius);
    SelectObject(dc, o1);
    SelectObject(dc, o2);
    DeleteObject(hb);
    DeleteObject(np);
}

static void ctrl_card_surface(HDC dc, const RECT& r, HWND h) {
    HBRUSH bg = CreateSolidBrush(RGB(255, 255, 255));
    FillRect(dc, &r, bg);
    DeleteObject(bg);
    HPEN pen = CreatePen(PS_SOLID, 1, RGB(228, 232, 238));
    HGDIOBJ op = SelectObject(dc, pen);
    HGDIOBJ ob = SelectObject(dc, GetStockObject(NULL_BRUSH));
    RoundRect(dc, 0, 0, r.right - 1, r.bottom - 1, display_px(h, 10), display_px(h, 10));
    SelectObject(dc, ob);
    SelectObject(dc, op);
    DeleteObject(pen);
}

static void ctrl_http_async(const std::string& path) {
    if (g_control_addr.empty()) return;
    const std::string addr = g_control_addr;
    std::thread([addr, path]() {
        DWORD code = 0;
        http_get_status(addr, path, &code);
    }).detach();
}

static void ctrl_reload_modes() {
    if (g_control_addr.empty()) return;
    DWORD code = 0;
    std::string body;
    if (!http_get_status(g_control_addr, "/display-modes", &code, &body) || code != 200) return;
    std::istringstream in(body);
    std::string line;
    std::vector<CtrlMode> fresh_modes;
    int cw = 0, ch = 0, chz = 0;
    while (std::getline(in, line)) {
        if (line.empty()) continue;
        const bool current = line.find(" current") != std::string::npos;
        int w = 0, h = 0, hz = 0;
        if (sscanf(line.c_str(), "%dx%d@%d", &w, &h, &hz) != 3) continue;
        fresh_modes.push_back({w, h, hz, current});
        if (current) { cw = w; ch = h; chz = hz; }
    }
    if (fresh_modes.empty()) return;   // keep the last good list rather than blanking the menu
    ctrl_modes.swap(fresh_modes);
    ctrl_resolutions.clear();
    for (const auto& m : ctrl_modes) {
        bool seen = false;
        for (const auto& r : ctrl_resolutions)
            if (r.first == m.w && r.second == m.h) { seen = true; break; }
        if (!seen) ctrl_resolutions.push_back({m.w, m.h});
    }
    if (!cw) { cw = ctrl_modes[0].w; ch = ctrl_modes[0].h; chz = ctrl_modes[0].hz; }
    ctrl_res_value = std::to_wstring(cw) + L"\u00d7" + std::to_wstring(ch);
    ctrl_hz_value = std::to_wstring(chz) + L" Hz";
    DWORD scode = 0;
    std::string sbody;
    if (http_get_status(g_control_addr, "/display-scale", &scode, &sbody) && scode == 200) {
        const auto pos = sbody.find("\"current\"");
        if (pos != std::string::npos) {
            const auto colon = sbody.find(':', pos);
            if (colon != std::string::npos) {
                const int cur = atoi(sbody.c_str() + colon + 1);
                if (cur >= 100 && cur <= 500) ctrl_zoom_pct = cur;
            }
        }
    }
    DWORD mcode = 0;
    std::string mbody;
    bool got_host_mode = false;
    if (http_get_status(g_control_addr, "/display-host-mode", &mcode, &mbody) && mcode == 200) {
        auto parse_int = [&](const char* key) -> int {
            const auto p = mbody.find(key);
            if (p == std::string::npos) return 0;
            const auto colon = mbody.find(':', p);
            if (colon == std::string::npos) return 0;
            return atoi(mbody.c_str() + colon + 1);
        };
        const int hw = parse_int("\"w\""), hh = parse_int("\"h\""), hhz = parse_int("\"hz\"");
        if (hw > 0 && hh > 0 && hhz > 0) {
            ctrl_host_w = hw; ctrl_host_h = hh; ctrl_host_hz = hhz;
            got_host_mode = true;
        }
    }
    if (!got_host_mode && (ctrl_host_w <= 0 || ctrl_host_h <= 0)) {
        ctrl_host_w = cw; ctrl_host_h = ch; ctrl_host_hz = chz;
    }
}

static void ctrl_build_group_items(int group) {
    ctrl_sub2_items.clear();
    ctrl_sub2_hover = -1;
    if (group == 0) {   // every resolution the host offers, largest first
        for (size_t i = 0; i < ctrl_resolutions.size(); i++) {
            const int w = ctrl_resolutions[i].first, h = ctrl_resolutions[i].second;
            const bool picked = ctrl_res_mode == 2 && w == ctrl_res_pick_w && h == ctrl_res_pick_h;
            ctrl_sub2_items.push_back({std::to_wstring(w) + L" \u00d7 " + std::to_wstring(h),
                                       ctrl_res_base + UINT(i), picked, true});
        }
    } else if (group == 1) {   // refresh rates supported at the current resolution
        int cw = 0, ch = 0, chz = 0;
        bool found = false;
        for (const auto& m : ctrl_modes)
            if (m.current) { cw = m.w; ch = m.h; chz = m.hz; found = true; break; }
        if (!found && !ctrl_modes.empty()) { cw = ctrl_modes[0].w; ch = ctrl_modes[0].h; }
        std::vector<int> rates;
        for (const auto& m : ctrl_modes)
            if (m.w == cw && m.h == ch && std::find(rates.begin(), rates.end(), m.hz) == rates.end())
                rates.push_back(m.hz);
        std::sort(rates.begin(), rates.end());
        for (int hz : rates)
            ctrl_sub2_items.push_back({std::to_wstring(hz) + L" Hz", ctrl_hz_base + UINT(hz),
                                       hz == chz, true});
    } else if (group == 2) {   // bitrates
        for (int i = 0; i < 4; i++)
            ctrl_sub2_items.push_back({std::wstring(ctrl_quality_names[i]) + L"  " +
                                       std::to_wstring(ctrl_quality_values[i] / 1000) + L" Mbps",
                                       ctrl_quality_base + UINT(i),
                                       ctrl_quality_values[i] == ctrl_quality_kbps, true});
    }
}

// ---- double-buffered paint helpers -------------------------------------------------------
struct CtrlBuf {
    HDC screen = nullptr, mem = nullptr;
    HBITMAP bm = nullptr;
    HGDIOBJ old = nullptr;
    PAINTSTRUCT ps{};
    RECT r{};
};
static bool ctrl_buf_begin(HWND h, CtrlBuf& b) {
    b.screen = BeginPaint(h, &b.ps);
    if (!b.screen) return false;
    GetClientRect(h, &b.r);
    b.mem = CreateCompatibleDC(b.screen);
    b.bm = CreateCompatibleBitmap(b.screen, std::max(1, (int)b.r.right), std::max(1, (int)b.r.bottom));
    b.old = SelectObject(b.mem, b.bm);
    return true;
}
static void ctrl_buf_end(HWND h, CtrlBuf& b) {
    BitBlt(b.screen, 0, 0, b.r.right, b.r.bottom, b.mem, 0, 0, SRCCOPY);
    SelectObject(b.mem, b.old);
    DeleteObject(b.bm);
    DeleteDC(b.mem);
    EndPaint(h, &b.ps);
}

static void ctrl_refresh_sub(HWND h);
static void ctrl_inline_close();

static LRESULT CALLBACK CtrlSub2Proc(HWND h, UINT m, WPARAM wp, LPARAM lp) {
    switch (m) {
        case WM_ERASEBKGND: return 1;
        case WM_MOUSEACTIVATE: return MA_NOACTIVATE;
        case WM_PAINT: {
            CtrlBuf b;
            if (!ctrl_buf_begin(h, b)) return 0;
            HDC dc = b.mem;
            RECT r = b.r;
            ctrl_card_surface(dc, r, h);
            HFONT font = ctrl_font(dc, 10);
            HGDIOBJ oldf = SelectObject(dc, font ? (HGDIOBJ)font : GetStockObject(DEFAULT_GUI_FONT));
            SetBkMode(dc, TRANSPARENT);
            const int rh = ctrl_sub_row_h(h), pad = ctrl_pad(h);
            for (int i = 0; i < (int)ctrl_sub2_items.size(); i++) {
                const CtrlItem& it = ctrl_sub2_items[i];
                RECT row{display_px(h, 5), pad + i * rh, r.right - display_px(h, 5), pad + (i + 1) * rh};
                if (i == ctrl_sub2_hover && it.enabled)
                    ctrl_hover_round_rect(dc, row, display_px(h, 8));
                if (it.checked) {
                    HBRUSH dot = CreateSolidBrush(RGB(31, 41, 55));
                    HGDIOBJ oldd = SelectObject(dc, dot);
                    const int cy = (row.top + row.bottom) / 2, cx = display_px(h, 20);
                    const int rr = std::max(2, display_px(h, 2));
                    Ellipse(dc, cx - rr, cy - rr, cx + rr + 1, cy + rr + 1);
                    SelectObject(dc, oldd);
                    DeleteObject(dot);
                }
                SetTextColor(dc, RGB(31, 41, 55));
                RECT txt{row.left + display_px(h, 32), row.top, row.right - display_px(h, 12), row.bottom};
                DrawTextW(dc, it.label.c_str(), -1, &txt, DT_LEFT | DT_VCENTER | DT_SINGLELINE | DT_NOPREFIX | DT_END_ELLIPSIS);
            }
            SelectObject(dc, oldf);
            if (font) DeleteObject(font);
            ctrl_buf_end(h, b);
            return 0;
        }
        case WM_MOUSEMOVE: {
            const int rh = ctrl_sub_row_h(h), pad = ctrl_pad(h);
            const int y = (short)HIWORD(lp);
            int row = -1;
            if (y >= pad && y < pad + (int)ctrl_sub2_items.size() * rh) row = (y - pad) / rh;
            if (row != ctrl_sub2_hover) { ctrl_sub2_hover = row; InvalidateRect(h, nullptr, FALSE); }
            TRACKMOUSEEVENT ev{sizeof(ev), TME_LEAVE, h, 0};
            TrackMouseEvent(&ev);
            return 0;
        }
        case WM_MOUSELEAVE:
            ctrl_sub2_hover = -1;
            InvalidateRect(h, nullptr, FALSE);
            PostMessageW(h, WM_APP + 1, 0, 0);
            return 0;
        case WM_APP + 1: {
            POINT p{};
            if (GetCursorPos(&p) && !PtInRect(&ctrl_sub2_rect, p) && !PtInRect(&ctrl_sub_rect, p)
                && !PtInRect(&ctrl_panel_rect, p))
                ctrl_kill_sub2();
            return 0;
        }
        case WM_LBUTTONDOWN: {
            const int rh = ctrl_sub_row_h(h), pad = ctrl_pad(h);
            const int y = (short)HIWORD(lp);
            if (y >= pad && y < pad + (int)ctrl_sub2_items.size() * rh) {
                const int row = (y - pad) / rh;
                const CtrlItem it = ctrl_sub2_items[row];
                if (it.enabled && it.cmd) {
                    SendMessageW(g_wnd, WM_COMMAND, it.cmd, 0);
                    if (ctrl_sub) ctrl_refresh_sub(ctrl_sub);
                }
            }
            return 0;
        }
        case WM_DESTROY:
            if (ctrl_sub2 == h) ctrl_sub2 = nullptr;
            return 0;
    }
    return DefWindowProcW(h, m, wp, lp);
}

static void ctrl_open_sub2(HWND sub, int parent_row) {
    if (ctrl_sub2 && ctrl_sub2_parent == parent_row) return;
    ctrl_kill_sub2();
    if (parent_row < 0 || parent_row >= (int)ctrl_sub_items.size()) return;
    if (ctrl_sub_items[parent_row].group < 0) return;
    ctrl_build_group_items(ctrl_sub_items[parent_row].group);
    if (ctrl_sub2_items.empty()) return;
    const int rh = ctrl_sub_row_h(sub), pad = ctrl_pad(sub);
    const int rows_h = (int)ctrl_sub2_items.size() * rh + 2 * pad;
    HDC dc = GetDC(sub);
    HFONT font = ctrl_font(dc, 10);
    HGDIOBJ oldf = SelectObject(dc, font ? (HGDIOBJ)font : GetStockObject(DEFAULT_GUI_FONT));
    int maxw = 0;
    for (const auto& it : ctrl_sub2_items) {
        RECT rc{0, 0, 0, 0};
        DrawTextW(dc, it.label.c_str(), -1, &rc, DT_CALCRECT | DT_SINGLELINE | DT_NOPREFIX);
        maxw = std::max(maxw, (int)(rc.right - rc.left));
    }
    SelectObject(dc, oldf);
    if (font) DeleteObject(font);
    ReleaseDC(sub, dc);
    int w = maxw + display_px(sub, 32) + display_px(sub, 26);
    w = std::max(w, display_px(sub, 140));
    int x = ctrl_sub_rect.right;
    int y = ctrl_sub_rect.top + pad + ctrl_item_top(sub, ctrl_sub_items, parent_row);
    RECT work{0, 0, GetSystemMetrics(SM_CXSCREEN), GetSystemMetrics(SM_CYSCREEN)};
    MONITORINFO mi{sizeof(mi)};
    if (GetMonitorInfoW(MonitorFromWindow(sub, MONITOR_DEFAULTTONEAREST), &mi)) work = mi.rcWork;
    if (x + w > work.right) x = ctrl_sub_rect.left - w;
    if (y + rows_h > work.bottom) y = work.bottom - rows_h;
    if (y < work.top) y = work.top;
    WNDCLASSW wc{};
    wc.lpfnWndProc = CtrlSub2Proc; wc.hInstance = GetModuleHandleW(nullptr);
    wc.hCursor = LoadCursor(nullptr, IDC_ARROW); wc.lpszClassName = L"RTCCtrlSub2";
    wc.style = CS_DROPSHADOW;
    if (!RegisterClassW(&wc) && GetLastError() != ERROR_CLASS_ALREADY_EXISTS) return;
    ctrl_sub2 = CreateWindowExW(WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE, wc.lpszClassName, L"", WS_POPUP,
                                x, y, w, rows_h, sub, nullptr, wc.hInstance, nullptr);
    if (!ctrl_sub2) return;
    ctrl_sub2_parent = parent_row;
    ctrl_sub2_hover = -1;
    SetRect(&ctrl_sub2_rect, x, y, x + w, y + rows_h);
    ctrl_round_region(ctrl_sub2, display_px(sub, 5));
    ShowWindow(ctrl_sub2, SW_SHOWNOACTIVATE);
    InvalidateRect(ctrl_sub2, nullptr, TRUE);
}

// ---- inline numeric input next to 自定义 ------------------------------------------------
static HWND ctrl_inline_edit = nullptr;
static UINT ctrl_inline_cmd = 0;
static int ctrl_inline_pending = 0;
static WNDPROC ctrl_inline_prev = nullptr;
static bool ctrl_inline_activating = false;

static LRESULT CALLBACK CtrlInlineEditProc(HWND h, UINT m, WPARAM wp, LPARAM lp) {
    if (m == WM_KEYDOWN && wp == VK_RETURN) {
        wchar_t buf[32] = {};
        GetWindowTextW(h, buf, 32);
        ctrl_inline_pending = _wtoi(buf);
        const UINT cmd = ctrl_inline_cmd;
        ctrl_inline_close();
        if (cmd) SendMessageW(g_wnd, WM_COMMAND, cmd, 0);
        if (ctrl_sub) ctrl_refresh_sub(ctrl_sub);
        return 0;
    }
    if (m == WM_KEYDOWN && wp == VK_ESCAPE) {
        ctrl_inline_edit = nullptr;
        DestroyWindow(h);
        return 0;
    }
    if (m == WM_CHAR) {
        const wchar_t ch = (wchar_t)wp;
        if (ch == 8 || ch == 0x7f || (ch >= L'0' && ch <= L'9'))
            return CallWindowProcW(ctrl_inline_prev, h, m, wp, lp);
        return 0;
    }
    if (m == WM_NCDESTROY) {
        if (ctrl_inline_edit == h) ctrl_inline_edit = nullptr;
        return CallWindowProcW(ctrl_inline_prev, h, m, wp, lp);
    }
    return CallWindowProcW(ctrl_inline_prev, h, m, wp, lp);
}

static void ctrl_inline_close() {
    if (ctrl_inline_edit && IsWindow(ctrl_inline_edit)) DestroyWindow(ctrl_inline_edit);
    ctrl_inline_edit = nullptr;
}

static void ctrl_inline_open(HWND sub, int row, UINT cmd) {
    ctrl_inline_close();
    if (row < 0 || row >= (int)ctrl_sub_items.size()) return;
    const int pad = ctrl_pad(sub);
    const int rh = ctrl_sub_row_h(sub);
    const int top = pad + ctrl_item_top(sub, ctrl_sub_items, row);
    RECT cr{}; GetClientRect(sub, &cr);
    const int ew = display_px(sub, 78), eh = std::max(display_px(sub, 18), rh - display_px(sub, 12));
    const int ex = cr.right - ew - display_px(sub, 12);
    const int ey = top + (rh - eh) / 2;
    std::wstring init;
    if (cmd == ctrl_hz_custom_cmd) {
        int chz = 60;
        for (const auto& m : ctrl_modes) if (m.current) { chz = m.hz; break; }
        init = std::to_wstring(chz);
    } else if (cmd == ctrl_quality_custom_cmd) {
        init = std::to_wstring((ctrl_quality_kbps + 500) / 1000);
    } else {
        return;
    }
    HWND ed = CreateWindowExW(WS_EX_CLIENTEDGE, L"EDIT", init.c_str(),
                              WS_CHILD | WS_VISIBLE | ES_AUTOHSCROLL,
                              ex, ey, ew, eh, sub, (HMENU)77, GetModuleHandleW(nullptr), nullptr);
    if (!ed) return;
    HDC dc = GetDC(sub);
    HFONT font = ctrl_font(dc, 10);
    ReleaseDC(sub, dc);
    SendMessageW(ed, WM_SETFONT, (WPARAM)font, TRUE);
    SendMessageW(ed, EM_SETLIMITTEXT, 6, 0);
    ctrl_inline_prev = (WNDPROC)SetWindowLongPtrW(ed, GWLP_WNDPROC, (LONG_PTR)CtrlInlineEditProc);
    ctrl_inline_edit = ed;
    ctrl_inline_cmd = cmd;
    ctrl_inline_pending = 0;
    ctrl_inline_activating = true;
    if (ctrl_panel) SetForegroundWindow(ctrl_panel);
    SetFocus(ed);
    ctrl_inline_activating = false;
    SendMessageW(ed, EM_SETSEL, 0, -1);
}

static void ctrl_build_sub_items(int row);
static void ctrl_sub_resize(HWND h);
static void ctrl_refresh_sub(HWND h);
static void ctrl_quality_toggle_custom(HWND h);
static void ctrl_quality_select_custom(HWND h);
static void ctrl_custom_slider_from_x(HWND h, int x, bool final);

static int ctrl_current_w(int* w, int* h, int* hz);
static void ctrl_maybe_auto_kbps(int w, int h, int hz);

static void ctrl_on_display_changed(bool reset_follow_host) {
    // The display set or current screen changed on the host (virtual screen added/removed or a
    // tab switch): drop stale resolution choices and reload the host's real mode/scale state.
    if (reset_follow_host) ctrl_res_mode = 1;
    const bool panel_open = ctrl_panel && IsWindow(ctrl_panel);
    // Default bitrate is 自动: even before the panel is first opened, load the real host mode
    // once and send its auto target bitrate so the encoder never starts on a stale tier.
    if (ctrl_quality_index == 0 || panel_open) ctrl_reload_modes();
    if (ctrl_quality_index == 0) {
        int w = 0, h = 0, hz = 0;
        ctrl_current_w(&w, &h, &hz);
        if (w > 0 && h > 0 && hz > 0) ctrl_maybe_auto_kbps(w, h, hz);
    }
    if (!panel_open) return;
    if (ctrl_sub && IsWindow(ctrl_sub) && ctrl_sub_row == 0) ctrl_refresh_sub(ctrl_sub);
    InvalidateRect(ctrl_panel, nullptr, TRUE);
    UpdateWindow(ctrl_panel);
}

static LRESULT CALLBACK CtrlSubProc(HWND h, UINT m, WPARAM wp, LPARAM lp) {
    switch (m) {
        case WM_ERASEBKGND: return 1;
        case WM_MOUSEACTIVATE: return MA_NOACTIVATE;
        case WM_PAINT: {
            CtrlBuf b;
            if (!ctrl_buf_begin(h, b)) return 0;
            HDC dc = b.mem;
            ctrl_card_surface(dc, b.r, h);
            HFONT font = ctrl_font(dc, 10);
            HGDIOBJ oldf = SelectObject(dc, font ? (HGDIOBJ)font : GetStockObject(DEFAULT_GUI_FONT));
            SetBkMode(dc, TRANSPARENT);
            const int pad = ctrl_pad(h);
            int ytop = pad;
            for (int i = 0; i < (int)ctrl_sub_items.size(); i++) {
                const CtrlItem& it = ctrl_sub_items[i];
                const int ih = ctrl_item_h(h, it);
                RECT row{display_px(h, 5), ytop, b.r.right - display_px(h, 5), ytop + ih};
                ytop += ih;
                if (it.separator) {
                    HPEN sep = CreatePen(PS_SOLID, 1, RGB(226, 230, 235));
                    HGDIOBJ so = SelectObject(dc, sep);
                    const int sy = (row.top + row.bottom) / 2;
                    MoveToEx(dc, row.left + display_px(h, 14), sy, nullptr);
                    LineTo(dc, row.right - display_px(h, 14), sy);
                    SelectObject(dc, so);
                    DeleteObject(sep);
                    continue;
                }
                if ((i == ctrl_sub_hover || (i == ctrl_sub2_parent && ctrl_sub2)) && it.enabled)
                    ctrl_hover_round_rect(dc, row, display_px(h, 8));
                if (it.kind == 1) {
                    SetTextColor(dc, RGB(31, 41, 55));
                    RECT txt{row.left + display_px(h, 32), row.top,
                             row.right - display_px(h, 58), row.bottom};
                    DrawTextW(dc, it.label.c_str(), -1, &txt, DT_LEFT | DT_VCENTER | DT_SINGLELINE | DT_NOPREFIX | DT_END_ELLIPSIS);
                    const int tw = display_px(h, 34), th = display_px(h, 18);
                    const int tx = row.right - display_px(h, 12) - tw, ty = (row.top + row.bottom) / 2 - th / 2;
                    HBRUSH bg = CreateSolidBrush(it.checked ? RGB(31, 41, 55) : RGB(203, 213, 225));
                    HGDIOBJ ob = SelectObject(dc, bg);
                    HGDIOBJ op = SelectObject(dc, GetStockObject(NULL_PEN));
                    RoundRect(dc, tx, ty, tx + tw, ty + th, th, th);
                    SelectObject(dc, op); SelectObject(dc, ob); DeleteObject(bg);
                    const int kd = th - display_px(h, 4);
                    const int kx = it.checked ? tx + tw - display_px(h, 2) - kd : tx + display_px(h, 2);
                    HBRUSH kb = CreateSolidBrush(RGB(255, 255, 255));
                    HGDIOBJ okb = SelectObject(dc, kb);
                    Ellipse(dc, kx, ty + display_px(h, 2), kx + kd, ty + display_px(h, 2) + kd);
                    SelectObject(dc, okb); DeleteObject(kb);
                    continue;
                }
                if (it.kind == 2) {
                    SetTextColor(dc, RGB(31, 41, 55));
                    RECT lbl{row.left + display_px(h, 32), row.top + display_px(h, 5),
                             row.right - display_px(h, 14), row.top + display_px(h, 24)};
                    DrawTextW(dc, L"\u7801\u7387", -1, &lbl, DT_LEFT | DT_VCENTER | DT_SINGLELINE | DT_NOPREFIX);
                    SetTextColor(dc, RGB(107, 114, 128));
                    std::wstring val = std::to_wstring(ctrl_custom_kbps / 1000) + L"/" +
                                       std::to_wstring(ctrl_custom_max_kbps / 1000) + L"Mbps";
                    RECT vrc{row.left + display_px(h, 60), row.top + display_px(h, 5),
                             row.right - display_px(h, 14), row.top + display_px(h, 24)};
                    DrawTextW(dc, val.c_str(), -1, &vrc, DT_RIGHT | DT_VCENTER | DT_SINGLELINE | DT_NOPREFIX);
                    const int sl = row.left + display_px(h, 32), sr = row.right - display_px(h, 14);
                    const int cy = row.bottom - display_px(h, 15);
                    const int track_h = std::max(2, display_px(h, 4));
                    RECT trk{sl, cy - track_h / 2, sr, cy + track_h / 2 + 1};
                    HBRUSH bg = CreateSolidBrush(RGB(226, 232, 240));
                    HGDIOBJ ob = SelectObject(dc, bg);
                    HGDIOBJ op = SelectObject(dc, GetStockObject(NULL_PEN));
                    RoundRect(dc, trk.left, trk.top, trk.right, trk.bottom, track_h, track_h);
                    const double frac = std::clamp((double)ctrl_custom_kbps / (double)ctrl_custom_max_kbps, 0.0, 1.0);
                    const int fill_r = sl + (int)std::lround((double)(sr - sl) * frac);
                    HBRUSH fg = CreateSolidBrush(RGB(55, 65, 81));
                    SelectObject(dc, fg);
                    RoundRect(dc, trk.left, trk.top, std::max((int)trk.left + track_h, fill_r), trk.bottom, track_h, track_h);
                    DeleteObject(fg);
                    SelectObject(dc, op); SelectObject(dc, ob); DeleteObject(bg);
                    const int kx = sl + (int)std::lround((double)(sr - sl) * frac);
                    const int kr = std::max(4, display_px(h, 6));
                    HBRUSH kb = CreateSolidBrush(RGB(255, 255, 255));
                    HPEN kp = CreatePen(PS_SOLID, std::max(1, display_px(h, 1)), RGB(148, 163, 184));
                    HGDIOBJ okb = SelectObject(dc, kb), okp = SelectObject(dc, kp);
                    Ellipse(dc, kx - kr, cy - kr, kx + kr + 1, cy + kr + 1);
                    SelectObject(dc, okp); SelectObject(dc, okb);
                    DeleteObject(kb); DeleteObject(kp);
                    continue;
                }
                const COLORREF ink = it.enabled ? RGB(31, 41, 55) : RGB(176, 184, 195);
                if (it.checked) {
                    HBRUSH dot = CreateSolidBrush(RGB(31, 41, 55));
                    HGDIOBJ oldd = SelectObject(dc, dot);
                    const int cy = (row.top + row.bottom) / 2, cx = display_px(h, 20);
                    const int rr = std::max(2, display_px(h, 2));
                    Ellipse(dc, cx - rr, cy - rr, cx + rr + 1, cy + rr + 1);
                    SelectObject(dc, oldd);
                    DeleteObject(dot);
                }
                SetTextColor(dc, ink);
                RECT txt{row.left + display_px(h, 32), row.top,
                         row.right - display_px(h, it.group >= 0 ? 30 : 12), row.bottom};
                DrawTextW(dc, it.label.c_str(), -1, &txt, DT_LEFT | DT_VCENTER | DT_SINGLELINE | DT_NOPREFIX | DT_END_ELLIPSIS);
                if (!it.value.empty()) {
                    SetTextColor(dc, RGB(107, 114, 128));
                    RECT val = row;
                    val.right -= display_px(h, it.group >= 0 ? 28 : 12);
                    DrawTextW(dc, it.value.c_str(), -1, &val, DT_RIGHT | DT_VCENTER | DT_SINGLELINE | DT_NOPREFIX | DT_END_ELLIPSIS);
                }
                if (it.group >= 0)
                    ctrl_chevron(dc, row.right - display_px(h, 14), (row.top + row.bottom) / 2, 1, RGB(148, 163, 184));
            }
            SelectObject(dc, oldf);
            if (font) DeleteObject(font);
            ctrl_buf_end(h, b);
            return 0;
        }
        case WM_MOUSEMOVE: {
            const int pad = ctrl_pad(h);
            const int y = (short)HIWORD(lp);
            if (ctrl_custom_dragging) {
                ctrl_custom_slider_from_x(h, (short)LOWORD(lp), false);
                InvalidateRect(h, nullptr, FALSE);
                return 0;
            }
            int row = ctrl_item_at(h, ctrl_sub_items, y, pad);
            if (row >= 0 && ctrl_sub_items[row].separator) row = -1;
            if (row != ctrl_sub_hover) {
                ctrl_sub_hover = row;
                InvalidateRect(h, nullptr, FALSE);
            }
            if (row >= 0 && row < (int)ctrl_sub_items.size() && ctrl_sub_items[row].group >= 0)
                ctrl_open_sub2(h, row);
            else if (ctrl_sub2 && row != ctrl_sub2_parent)
                ctrl_kill_sub2();
            TRACKMOUSEEVENT ev{sizeof(ev), TME_LEAVE, h, 0};
            TrackMouseEvent(&ev);
            return 0;
        }
        case WM_MOUSELEAVE:
            ctrl_sub_hover = -1;
            InvalidateRect(h, nullptr, FALSE);
            PostMessageW(h, WM_APP + 1, 0, 0);
            return 0;
        case WM_APP + 1: {
            POINT p{};
            if (GetCursorPos(&p) && !PtInRect(&ctrl_sub_rect, p) && !PtInRect(&ctrl_panel_rect, p)
                && !(ctrl_sub2 && PtInRect(&ctrl_sub2_rect, p)))
                ctrl_kill_sub();
            return 0;
        }
        case WM_LBUTTONDOWN: {
            const int pad = ctrl_pad(h);
            const int y = (short)HIWORD(lp);
            const int row = ctrl_item_at(h, ctrl_sub_items, y, pad);
            if (row >= 0) {
                const CtrlItem it = ctrl_sub_items[row];
                if (it.separator) return 0;
                if (it.kind == 1) {
                    ctrl_quality_toggle_custom(h);
                } else if (it.kind == 2) {
                    ctrl_custom_dragging = true;
                    SetCapture(h);
                    ctrl_custom_slider_from_x(h, (short)LOWORD(lp), true);
                    InvalidateRect(h, nullptr, FALSE);
                } else if (it.cmd == ctrl_quality_base + 5) {
                    ctrl_quality_select_custom(h);
                } else if (it.cmd == ctrl_hz_custom_cmd) {
                    ctrl_inline_open(h, row, it.cmd);
                } else if (it.group >= 0) {
                    ctrl_open_sub2(h, row);
                } else if (it.enabled && it.cmd) {
                    SendMessageW(g_wnd, WM_COMMAND, it.cmd, 0);
                    ctrl_refresh_sub(h);
                }
            }
            return 0;
        }
        case WM_LBUTTONUP: {
            if (ctrl_custom_dragging) {
                ctrl_custom_slider_from_x(h, (short)LOWORD(lp), true);
                ctrl_custom_dragging = false;
                ReleaseCapture();
                InvalidateRect(h, nullptr, FALSE);
            }
            return 0;
        }
        case WM_CAPTURECHANGED:
            ctrl_custom_dragging = false;
            return 0;
        case WM_DESTROY:
            ctrl_inline_close();
            if (ctrl_sub == h) ctrl_sub = nullptr;
            return 0;
    }
    return DefWindowProcW(h, m, wp, lp);
}

static int ctrl_auto_kbps_for(int w, int h, int hz) {
    if (w <= 0 || h <= 0 || hz <= 0) return 8000;
    double mbps = (double)w * (double)h * (double)hz * 0.065 / 1e6;
    if (mbps < 8.0) mbps = 8.0;
    if (mbps > 30.0) mbps = 30.0;
    return (int)(std::lround(mbps) * 1000.0);
}

static int ctrl_current_w(int* w, int* h, int* hz) {
    for (const auto& m : ctrl_modes)
        if (m.current) { if (w) *w = m.w; if (h) *h = m.h; if (hz) *hz = m.hz; return 1; }
    if (!ctrl_modes.empty()) {
        if (w) *w = ctrl_modes[0].w; if (h) *h = ctrl_modes[0].h; if (hz) *hz = ctrl_modes[0].hz;
        return 1;
    }
    return 0;
}

static void ctrl_mark_mode_current(int w, int h, int hz) {
    if (w <= 0 || h <= 0 || hz <= 0) return;
    bool found = false;
    for (const auto& m : ctrl_modes)
        if (m.w == w && m.h == h && m.hz == hz) { found = true; break; }
    if (!found) ctrl_modes.push_back({w, h, hz, true});
    for (auto& m : ctrl_modes) m.current = (m.w == w && m.h == h && m.hz == hz);
    ctrl_res_value = std::to_wstring(w) + L"\u00d7" + std::to_wstring(h);
    ctrl_hz_value = std::to_wstring(hz) + L" Hz";
}

static void ctrl_maybe_auto_kbps(int w, int h, int hz) {
    if (ctrl_quality_index != 0 || g_control_addr.empty()) return;
    const int kbps = ctrl_auto_kbps_for(w, h, hz);
    ctrl_auto_base_kbps = kbps;
    ctrl_auto_cur_kbps = kbps;
    ctrl_quality_kbps = kbps;
    ctrl_http_async("/kbps?k=" + std::to_string(kbps));
}

// UDP loss feedback for 自动 quality: back off quickly on real loss, recover slowly
// toward the resolution-derived target. Only runs while the user stays on 自动.
static void ctrl_adaptive_tick(double loss_pct, double rtt_ms, double queue_ms = 0.0, double bw_kbps = 0.0) {
    if (ctrl_quality_index != 0 || g_control_addr.empty()) return;
    if (ctrl_auto_base_kbps <= 0) ctrl_auto_base_kbps = std::max(ctrl_quality_kbps, 8000);
    if (ctrl_auto_cur_kbps <= 0) ctrl_auto_cur_kbps = ctrl_auto_base_kbps;
    const double now = (double)GetTickCount64() / 1000.0;
    int want = ctrl_auto_cur_kbps;
    if (loss_pct >= 2.0) want = (int)(ctrl_auto_cur_kbps * 0.70);
    else if (loss_pct >= 0.8) want = (int)(ctrl_auto_cur_kbps * 0.85);
    else if (loss_pct >= 0.2) want = (int)(ctrl_auto_cur_kbps * 0.95);
    else {
        if (ctrl_auto_last_ok == 0.0) ctrl_auto_last_ok = now;
        if (now - ctrl_auto_last_ok >= 4.0 && ctrl_auto_cur_kbps < ctrl_auto_base_kbps) {
            want = (int)(ctrl_auto_cur_kbps * 1.08) + 200;
            ctrl_auto_last_ok = now;
        }
    }
    // Delay-based (queueing) signal catches buffer bloat before loss appears.
    if (queue_ms >= 80.0) want = std::min(want, (int)(ctrl_auto_cur_kbps * 0.72));
    else if (queue_ms >= 40.0) want = std::min(want, (int)(ctrl_auto_cur_kbps * 0.87));
    else if (queue_ms >= 20.0) want = std::min(want, (int)(ctrl_auto_cur_kbps * 0.95));
    if (queue_ms >= 40.0) ctrl_auto_last_ok = now;
    if (loss_pct >= 0.8 || queue_ms >= 40.0) ctrl_auto_last_ok = now;
    want = std::max(3000, std::min(ctrl_auto_base_kbps, want));
    if (want != ctrl_auto_cur_kbps && (now - ctrl_auto_last_change >= 0.5 || want < ctrl_auto_cur_kbps)) {
        ctrl_auto_cur_kbps = want;
        ctrl_quality_kbps = want;
        ctrl_auto_last_change = now;
        ctrl_http_async("/kbps?k=" + std::to_string(want));
    }
}

static const wchar_t* ctrl_quality_tier_for_kbps(int kbps) {
    if (kbps >= 30000) return L"\u539f\u753b";
    if (kbps >= 14000) return L"\u8d85\u6e05";
    if (kbps >= 8000) return L"\u9ad8\u6e05";
    return L"\u7701\u6d41";
}

static void ctrl_send_kbps_value() {
    if (g_control_addr.empty() || ctrl_quality_kbps <= 0) return;
    ctrl_http_async("/kbps?k=" + std::to_string(ctrl_quality_kbps));
}

static void ctrl_apply_fixed_quality(int idx) {
    if (idx < 0 || idx > 4) idx = 3;
    ctrl_prev_quality_index = idx;
    ctrl_quality_index = idx;
    if (idx == 0) {
        int w = 0, h = 0, hz = 0;
        ctrl_current_w(&w, &h, &hz);
        ctrl_quality_kbps = ctrl_auto_kbps_for(w, h, hz);
        ctrl_auto_base_kbps = ctrl_quality_kbps;
        ctrl_auto_cur_kbps = ctrl_quality_kbps;
        ctrl_auto_last_ok = 0.0;
        ctrl_auto_last_change = 0.0;
    } else {
        ctrl_quality_kbps = ctrl_quality_values[idx];
    }
    ctrl_send_kbps_value();
}

static void ctrl_sub_resize(HWND h) {
    RECT wr{};
    if (!GetWindowRect(h, &wr)) return;
    const int w = wr.right - wr.left;
    ctrl_build_sub_items(ctrl_sub_row);
    const int pad = ctrl_pad(h);
    const int rows_h = ctrl_items_height(h, ctrl_sub_items) + 2 * pad;
    int y = wr.top;
    MONITORINFO mi{}; mi.cbSize = sizeof(mi);
    if (GetMonitorInfoW(MonitorFromWindow(h, MONITOR_DEFAULTTONEAREST), &mi)) {
        if (y + rows_h > mi.rcWork.bottom)
            y = std::max((int)mi.rcWork.top, (int)mi.rcWork.bottom - rows_h);
    }
    SetWindowPos(h, nullptr, wr.left, y, w, rows_h, SWP_NOZORDER | SWP_NOACTIVATE);
    // SetWindowPos keeps the old window region; without refreshing it the new
    // slider row is clipped away even though the window itself got taller.
    ctrl_round_region(h, display_px(h, 5));
    SetRect(&ctrl_sub_rect, wr.left, y, wr.left + w, y + rows_h);
    ctrl_sub_hover = -1;
    InvalidateRect(h, nullptr, TRUE);
}

static void ctrl_refresh_sub(HWND h) {
    if (!h || !IsWindow(h)) return;
    ctrl_sub_no_reload = true;
    ctrl_sub_resize(h);
    ctrl_sub_no_reload = false;
}

static void ctrl_quality_select_custom(HWND h) {
    if (ctrl_quality_index != 5) {
        if (ctrl_quality_index >= 0 && ctrl_quality_index <= 4)
            ctrl_prev_quality_index = ctrl_quality_index;
        ctrl_quality_index = 5;
        ctrl_quality_kbps = ctrl_custom_kbps;
        ctrl_send_kbps_value();
        ctrl_sub_resize(h);
    }
}

static void ctrl_quality_toggle_custom(HWND h) {
    if (ctrl_quality_index == 5) {
        int idx = ctrl_prev_quality_index;
        if (idx < 0 || idx > 4) idx = 3;
        ctrl_apply_fixed_quality(idx);
    } else {
        if (ctrl_quality_index >= 0 && ctrl_quality_index <= 4)
            ctrl_prev_quality_index = ctrl_quality_index;
        ctrl_quality_index = 5;
        ctrl_quality_kbps = ctrl_custom_kbps;
        ctrl_send_kbps_value();
    }
    ctrl_sub_resize(h);
}

static void ctrl_custom_slider_from_x(HWND h, int x, bool final) {
    RECT cr{};
    GetClientRect(h, &cr);
    const int sl = display_px(h, 32), sr = cr.right - display_px(h, 14);
    const double t = std::clamp((double)(x - sl) / (double)std::max(1, sr - sl), 0.0, 1.0);
    const int max_mbps = ctrl_custom_max_kbps / 1000;
    int mbps = (int)std::lround(1.0 + t * (double)(max_mbps - 1));
    mbps = std::clamp(mbps, 1, max_mbps);
    ctrl_custom_kbps = mbps * 1000;
    ctrl_quality_kbps = ctrl_custom_kbps;
    const DWORD now = GetTickCount();
    if (final || now - ctrl_custom_last_http >= 120) {
        ctrl_custom_last_http = now;
        ctrl_send_kbps_value();
    }
}

static void ctrl_build_sub_items(int row) {
    ctrl_sub_items.clear();
    ctrl_sub_hover = -1;
    if (row == 0) {
        if (!ctrl_sub_no_reload) ctrl_reload_modes();
        int cw = 0, ch = 0, chz = 0;
        ctrl_current_w(&cw, &ch, &chz);
        int vw = 0, vh = 0;
        {
            MONITORINFO mi{sizeof(mi)};
            if (g_wnd && GetMonitorInfoW(MonitorFromWindow(g_wnd, MONITOR_DEFAULTTONEAREST), &mi)) {
                vw = mi.rcMonitor.right - mi.rcMonitor.left;
                vh = mi.rcMonitor.bottom - mi.rcMonitor.top;
            } else { vw = GetSystemMetrics(SM_CXSCREEN); vh = GetSystemMetrics(SM_CYSCREEN); }
        }
        const bool viewer_supported = !ctrl_modes.empty();
        auto res_text = [](int w, int h) { return std::to_wstring(w) + L" \u00d7 " + std::to_wstring(h); };
        std::wstring follow_this = L"\u8ddf\u968f\u5f53\u524d\u663e\u793a\u5c4f";
        if (vw && vh) follow_this += L"\uff08" + res_text(vw, vh) + L"\uff09";
        ctrl_sub_items.push_back({follow_this, ctrl_follow_base, ctrl_res_mode == 0, viewer_supported});
        std::wstring follow_host = L"\u8ddf\u968f\u88ab\u63a7\u7aef";
        const int fh_w = ctrl_host_w > 0 ? ctrl_host_w : cw;
        const int fh_h = ctrl_host_h > 0 ? ctrl_host_h : ch;
        if (fh_w && fh_h) follow_host += L"\uff08" + res_text(fh_w, fh_h) + L"\uff09";
        ctrl_sub_items.push_back({follow_host, ctrl_follow_base + 1, ctrl_res_mode == 1, true});
        ctrl_sub_items.push_back({L"\u5176\u4ed6\u5206\u8fa8\u7387", 0, false, true, 0});
        ctrl_sub_items.push_back({L"", 0, false, false, -1, L"", true});

        const int zooms[] = {100, 125, 150, 175, 200};
        for (int z : zooms)
            ctrl_sub_items.push_back({std::to_wstring(z) + L"%", ctrl_zoom_base + UINT(z), z == ctrl_zoom_pct, true});
        ctrl_sub_items.push_back({L"", 0, false, false, -1, L"", true});

        const int rates[] = {30, 60, 120};
        for (int hz : rates) {
            bool supported = false;
            for (const auto& m : ctrl_modes)
                if (m.w == cw && m.h == ch && m.hz == hz) { supported = true; break; }
            ctrl_sub_items.push_back({std::to_wstring(hz) + L" Hz", ctrl_hz_base + UINT(hz), hz == chz, supported});
        }
        const bool custom_hz = !(chz == 30 || chz == 60 || chz == 120);
        ctrl_sub_items.push_back({L"\u81ea\u5b9a\u4e49", ctrl_hz_custom_cmd, custom_hz, true});
        ctrl_sub_items.push_back({L"", 0, false, false, -1, L"", true});

        for (int i = 0; i < 6; i++) {
            std::wstring label = ctrl_quality_labels[i];
            if (i == 0) label = L"\u81ea\u52a8\uff08" + std::wstring(ctrl_quality_tier_for_kbps(ctrl_quality_kbps)) + L"\uff09";
            CtrlItem item;
            item.label = label;
            item.cmd = ctrl_quality_base + UINT(i);
            item.checked = (i == ctrl_quality_index);
            item.enabled = true;
            ctrl_sub_items.push_back(item);
        }
        if (ctrl_quality_index == 5) {
            CtrlItem custom_slider;
            custom_slider.label = L"\u7801\u7387";
            custom_slider.cmd = 0;
            custom_slider.checked = false;
            custom_slider.enabled = true;
            custom_slider.kind = 2;
            ctrl_sub_items.push_back(custom_slider);
        }
    } else if (row == 2) {
        ctrl_sub_items.push_back({L"\u4e3b\u63a7\u7aef\u9f20\u6807", ctrl_mouse_base + 0, !g_cursor_remote, true});
        ctrl_sub_items.push_back({L"\u88ab\u63a7\u7aef\u9f20\u6807", ctrl_mouse_base + 1, g_cursor_remote, true});
        ctrl_sub_items.push_back({L"\u76f8\u5bf9\u9f20\u6807\uff08\u6e38\u620f\u6a21\u5f0f\uff09", ctrl_mouse_base + 2, g_mouse_rel, true});
    }
}

static void ctrl_open_sub(HWND panel, int row) {
    if (!ctrl_row_has_sub(row)) { ctrl_kill_sub(); return; }
    if (ctrl_sub && ctrl_sub_row == row) return;
    ctrl_kill_sub();
    ctrl_build_sub_items(row);
    if (ctrl_sub_items.empty()) return;
    const int pad = ctrl_pad(panel);
    const int rows_h = ctrl_items_height(panel, ctrl_sub_items) + 2 * pad;
    HDC dc = GetDC(panel);
    HFONT font = ctrl_font(dc, 10);
    HGDIOBJ oldf = SelectObject(dc, font ? (HGDIOBJ)font : GetStockObject(DEFAULT_GUI_FONT));
    int maxw = 0;
    for (const auto& it : ctrl_sub_items) {
        RECT rc{0, 0, 0, 0};
        DrawTextW(dc, it.label.c_str(), -1, &rc, DT_CALCRECT | DT_SINGLELINE | DT_NOPREFIX);
        int row_w = (int)(rc.right - rc.left);
        if (!it.value.empty()) {
            RECT rv{0, 0, 0, 0};
            DrawTextW(dc, it.value.c_str(), -1, &rv, DT_CALCRECT | DT_SINGLELINE | DT_NOPREFIX);
            row_w += (int)(rv.right - rv.left) + display_px(panel, 24);
        }
        if (it.group >= 0) row_w += display_px(panel, 18);
        if (it.cmd == ctrl_hz_custom_cmd || it.cmd == ctrl_quality_custom_cmd)
            row_w = std::max(row_w, display_px(panel, 150));
        maxw = std::max(maxw, row_w);
    }
    SelectObject(dc, oldf);
    if (font) DeleteObject(font);
    ReleaseDC(panel, dc);
    int w = maxw + display_px(panel, 32) + display_px(panel, 34);
    w = std::max(w, display_px(panel, 150));
    int x = ctrl_panel_rect.right;
    int y = ctrl_panel_rect.top + pad + row * ctrl_row_h(panel);
    RECT work{0, 0, GetSystemMetrics(SM_CXSCREEN), GetSystemMetrics(SM_CYSCREEN)};
    MONITORINFO mi{sizeof(mi)};
    if (GetMonitorInfoW(MonitorFromWindow(panel, MONITOR_DEFAULTTONEAREST), &mi)) work = mi.rcWork;
    if (x + w > work.right) x = ctrl_panel_rect.left - w;
    if (x < work.left) x = work.left;
    if (y + rows_h > work.bottom) y = work.bottom - rows_h;
    if (y < work.top) y = work.top;
    WNDCLASSW wc{};
    wc.lpfnWndProc = CtrlSubProc; wc.hInstance = GetModuleHandleW(nullptr);
    wc.hCursor = LoadCursor(nullptr, IDC_ARROW); wc.lpszClassName = L"RTCCtrlSub";
    wc.style = CS_DROPSHADOW;
    if (!RegisterClassW(&wc) && GetLastError() != ERROR_CLASS_ALREADY_EXISTS) return;
    ctrl_sub = CreateWindowExW(WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE, wc.lpszClassName, L"", WS_POPUP,
                               x, y, w, rows_h, panel, nullptr, wc.hInstance, nullptr);
    if (!ctrl_sub) return;
    ctrl_sub_row = row;
    ctrl_sub_hover = -1;
    SetRect(&ctrl_sub_rect, x, y, x + w, y + rows_h);
    ctrl_round_region(ctrl_sub, display_px(panel, 5));
    ShowWindow(ctrl_sub, SW_SHOWNOACTIVATE);
    InvalidateRect(ctrl_sub, nullptr, TRUE);
}

static void ctrl_open_row(HWND h, int row);

static bool ctrl_sound_drag = false;
static void ctrl_sound_bounds(HWND h, int right, int* left, int* trak_r) {
    *left = display_px(h, 94);
    *trak_r = std::max(*left + display_px(h, 24), right - display_px(h, 50));
}
static bool ctrl_mute_hit(HWND h, int x) {
    RECT cr{}; GetClientRect(h, &cr);
    return x >= cr.right - display_px(h, 44);
}
static void ctrl_sound_set_from_x(HWND h, int x) {
    if (audio_settings.empty()) return;
    RECT cr{}; GetClientRect(h, &cr);
    int l = 0, r = 0; ctrl_sound_bounds(h, cr.right, &l, &r);
    int v = (int)lround(100.0 * (double)(x - l) / (double)std::max(1, r - l));
    if (v < 0) v = 0;
    if (v > 100) v = 100;
    if (audio_set_level(v)) InvalidateRect(h, nullptr, FALSE);
}

static LRESULT CALLBACK CtrlProc(HWND h, UINT m, WPARAM wp, LPARAM lp) {
    switch (m) {
        case WM_ERASEBKGND: return 1;
        case WM_MOUSEACTIVATE: return MA_ACTIVATE;
        case WM_PAINT: {
            CtrlBuf b;
            if (!ctrl_buf_begin(h, b)) return 0;
            HDC dc = b.mem;
            RECT r = b.r;
            ctrl_card_surface(dc, r, h);
            HFONT font = ctrl_font(dc, 10);
            HGDIOBJ oldf = SelectObject(dc, font ? (HGDIOBJ)font : GetStockObject(DEFAULT_GUI_FONT));
            SetBkMode(dc, TRANSPARENT);
            const int rh = ctrl_row_h(h), pad = ctrl_pad(h);
            for (int i = 0; i < ctrl_row_count; i++) {
                RECT row{display_px(h, 5), pad + i * rh, r.right - display_px(h, 5), pad + (i + 1) * rh};
                const bool hot = i == ctrl_hover || (i == ctrl_sub_row && ctrl_sub != nullptr);
                if (hot) ctrl_hover_round_rect(dc, row, display_px(h, 8));
                if (i == ctrl_row_count - 1) {
                    HPEN sep = CreatePen(PS_SOLID, 1, RGB(236, 239, 243));
                    HGDIOBJ o = SelectObject(dc, sep);
                    MoveToEx(dc, row.left + display_px(h, 14), row.top, nullptr);
                    LineTo(dc, row.right - display_px(h, 14), row.top);
                    SelectObject(dc, o);
                    DeleteObject(sep);
                }
                const int cy = (row.top + row.bottom) / 2;
                ctrl_icon(dc, i == 4 ? 4 : (i == ctrl_row_count - 1 ? 6 : i), display_px(h, 22), cy, display_px(h, 20), RGB(55, 65, 81));
                SetTextColor(dc, RGB(31, 41, 55));
                RECT txt{display_px(h, 44), row.top, row.right - display_px(h, 30), row.bottom};
                DrawTextW(dc, ctrl_rows[i], -1, &txt, DT_LEFT | DT_VCENTER | DT_SINGLELINE | DT_NOPREFIX);
                if (i == 1) {
                    int sl = 0, sr = 0; ctrl_sound_bounds(h, r.right, &sl, &sr);
                    const int track_h = std::max(2, display_px(h, 4));
                    RECT trk{sl, cy - track_h / 2, sr, cy + track_h / 2 + 1};
                    HBRUSH bg = CreateSolidBrush(RGB(226, 232, 240));
                    HGDIOBJ ob = SelectObject(dc, bg);
                    HGDIOBJ op = SelectObject(dc, GetStockObject(NULL_PEN));
                    RoundRect(dc, trk.left, trk.top, trk.right, trk.bottom, track_h, track_h);
                    const bool live = !audio_settings.empty();
                    if (live && !audio_muted && audio_level > 0) {
                        const int fill_r = sl + (int)lround((double)(sr - sl) * audio_level / 100.0);
                        HBRUSH fg = CreateSolidBrush(RGB(55, 65, 81));
                        SelectObject(dc, fg);
                        RoundRect(dc, trk.left, trk.top, std::max((int)trk.left + track_h, fill_r), trk.bottom, track_h, track_h);
                        DeleteObject(fg);
                    }
                    SelectObject(dc, op); SelectObject(dc, ob); DeleteObject(bg);
                    const int kx = sl + (int)lround((double)(sr - sl) * audio_level / 100.0);
                    const int kr = std::max(4, display_px(h, 6));
                    HBRUSH kb = CreateSolidBrush(live && !audio_muted ? RGB(255, 255, 255) : RGB(241, 245, 249));
                    HPEN kp = CreatePen(PS_SOLID, std::max(1, display_px(h, 1)), RGB(148, 163, 184));
                    HGDIOBJ okb = SelectObject(dc, kb), okp = SelectObject(dc, kp);
                    Ellipse(dc, kx - kr, cy - kr, kx + kr + 1, cy + kr + 1);
                    SelectObject(dc, okp); SelectObject(dc, okb);
                    DeleteObject(kb); DeleteObject(kp);
                    // mute toggle icon to the right of the slider
                    const int mcx = r.right - display_px(h, 26);
                    const COLORREF mink = live ? (audio_muted ? RGB(156, 163, 175) : RGB(55, 65, 81)) : RGB(203, 213, 225);
                    ctrl_icon(dc, (live && audio_muted) ? 5 : 1, mcx, cy, display_px(h, 18), mink);
                } else if (i == 3) {
                    const int tw = display_px(h, 34), th = display_px(h, 18);
                    const int tx = r.right - display_px(h, 16) - tw, ty = cy - th / 2;
                    HBRUSH bg = CreateSolidBrush(g_hud_on ? RGB(31, 41, 55) : RGB(203, 213, 225));
                    HGDIOBJ ob = SelectObject(dc, bg);
                    HGDIOBJ op = SelectObject(dc, GetStockObject(NULL_PEN));
                    RoundRect(dc, tx, ty, tx + tw, ty + th, th, th);
                    SelectObject(dc, op); SelectObject(dc, ob); DeleteObject(bg);
                    const int kd = th - display_px(h, 4);
                    const int kx = g_hud_on ? tx + tw - display_px(h, 2) - kd : tx + display_px(h, 2);
                    HBRUSH kb = CreateSolidBrush(RGB(255, 255, 255));
                    HGDIOBJ okb = SelectObject(dc, kb);
                    Ellipse(dc, kx, ty + display_px(h, 2), kx + kd, ty + display_px(h, 2) + kd);
                    SelectObject(dc, okb); DeleteObject(kb);
                }
                if (ctrl_row_has_sub(i))
                    ctrl_chevron(dc, r.right - display_px(h, 20), cy, 1, RGB(148, 163, 184));
                if (i == ctrl_row_count - 1) {
                    HFONT small = ctrl_font(dc, 8);
                    HGDIOBJ prev = SelectObject(dc, small ? (HGDIOBJ)small : GetStockObject(DEFAULT_GUI_FONT));
                    SetTextColor(dc, RGB(156, 163, 175));
                    RECT hint{row.left, row.top, r.right - display_px(h, 14), row.bottom};
                    DrawTextW(dc, L"Ctrl+Alt+F", -1, &hint, DT_RIGHT | DT_VCENTER | DT_SINGLELINE | DT_NOPREFIX);
                    SelectObject(dc, prev);
                    if (small) DeleteObject(small);
                }
            }
            SelectObject(dc, oldf);
            if (font) DeleteObject(font);
            ctrl_buf_end(h, b);
            return 0;
        }
        case WM_MOUSEMOVE: {
            if (ctrl_sound_drag && (wp & MK_LBUTTON)) {
                ctrl_sound_set_from_x(h, (short)LOWORD(lp));
                return 0;
            }
            const int row = ctrl_row_at(h, (short)HIWORD(lp));
            if (row != ctrl_hover) {
                ctrl_hover = row;
                InvalidateRect(h, nullptr, FALSE);
                if (row >= 0 && ctrl_row_has_sub(row)) ctrl_open_sub(h, row);
                else if (row != ctrl_sub_row) ctrl_kill_sub();
            }
            TRACKMOUSEEVENT ev{sizeof(ev), TME_LEAVE, h, 0};
            TrackMouseEvent(&ev);
            return 0;
        }
        case WM_MOUSELEAVE: {
            if (ctrl_hover != -1) { ctrl_hover = -1; InvalidateRect(h, nullptr, FALSE); }
            POINT p{};
            if (GetCursorPos(&p) && !PtInRect(&ctrl_sub_rect, p)) {
                if (ctrl_sub) ctrl_kill_sub();
            }
            return 0;
        }
        case WM_LBUTTONDOWN: {
            const int row = ctrl_row_at(h, (short)HIWORD(lp));
            if (row == 1) {
                if (ctrl_mute_hit(h, (short)LOWORD(lp))) {
                    if (audio_command(audio_mute_command)) {
                        g_mouse_dirty = true;
                        InvalidateRect(h, nullptr, FALSE);
                    }
                } else {
                    ctrl_sound_drag = true;
                    SetCapture(h);
                    ctrl_sound_set_from_x(h, (short)LOWORD(lp));
                }
            } else if (row == 3) {
                g_hud_on = !g_hud_on;
                g_mouse_dirty = true;
                InvalidateRect(h, nullptr, FALSE);
            } else if (row >= 0) {
                ctrl_open_row(h, row);
            }
            return 0;
        }
        case WM_LBUTTONUP:
            if (ctrl_sound_drag) { ctrl_sound_drag = false; ReleaseCapture(); }
            return 0;
        case WM_CAPTURECHANGED:
            ctrl_sound_drag = false;
            return 0;
        case WM_KEYDOWN:
            if (wp == VK_ESCAPE) ctrl_close_all();
            return 0;
        case WM_ACTIVATE:
            if (LOWORD(wp) == WA_INACTIVE && !ctrl_in_menu && !ctrl_inline_activating) ctrl_close_all();
            return 0;
        case WM_DESTROY:
            ctrl_sound_drag = false;
            ctrl_kill_sub();
            ctrl_panel = nullptr;
            ctrl_hover = -1;
            if (g_wnd && tab_bar) InvalidateRect(tab_bar, nullptr, FALSE);
            return 0;
    }
    return DefWindowProcW(h, m, wp, lp);
}

static void ctrl_toggle_panel() {
    if (ctrl_panel) { ctrl_close_all(); return; }
    if (!g_wnd || g_fullscreen) return;
    RECT cr{}; GetClientRect(g_wnd, &cr);
    RECT btn = bar_button_rect(g_wnd, cr.right, 3);
    POINT tl{btn.left, btn.bottom};
    ClientToScreen(g_wnd, &tl);
    const int w = ctrl_width(g_wnd), pad = ctrl_pad(g_wnd), rh = ctrl_row_h(g_wnd);
    const int hgt = ctrl_row_count * rh + 2 * pad;
    int x = tl.x + (btn.right - btn.left) / 2 - w / 2;
    int y = tl.y;
    RECT work{0, 0, GetSystemMetrics(SM_CXSCREEN), GetSystemMetrics(SM_CYSCREEN)};
    MONITORINFO mi{sizeof(mi)};
    if (GetMonitorInfoW(MonitorFromWindow(g_wnd, MONITOR_DEFAULTTONEAREST), &mi)) work = mi.rcWork;
    if (x + w > work.right) x = work.right - w;
    if (x < work.left) x = work.left;
    if (y + hgt > work.bottom) y = work.bottom - hgt;
    WNDCLASSW wc{};
    wc.lpfnWndProc = CtrlProc; wc.hInstance = GetModuleHandleW(nullptr);
    wc.hCursor = LoadCursor(nullptr, IDC_ARROW); wc.lpszClassName = L"RTCCtrlCenter";
    wc.style = CS_DROPSHADOW;
    if (!RegisterClassW(&wc) && GetLastError() != ERROR_CLASS_ALREADY_EXISTS) return;
    ctrl_panel = CreateWindowExW(WS_EX_TOOLWINDOW, wc.lpszClassName, L"控制中心", WS_POPUP,
                                 x, y, w, hgt, g_wnd, nullptr, wc.hInstance, nullptr);
    if (!ctrl_panel) return;
    SetRect(&ctrl_panel_rect, x, y, x + w, y + hgt);
    ctrl_hover = -1;
    ctrl_round_region(ctrl_panel, display_px(g_wnd, 5));
    ShowWindow(ctrl_panel, SW_SHOWNORMAL);
    SetForegroundWindow(ctrl_panel);
    InvalidateRect(ctrl_panel, nullptr, TRUE);
    if (tab_bar) InvalidateRect(tab_bar, nullptr, FALSE);
}

static void ctrl_launch_file_manager() {
    if (g_control_addr.empty()) return;
    wchar_t module[MAX_PATH];
    DWORD n = GetModuleFileNameW(nullptr, module, MAX_PATH);
    if (!n || n >= MAX_PATH) return;
    wchar_t* slash = wcsrchr(module, L'\\');
    if (!slash) return;
    slash[1] = 0;
    std::wstring exe = std::wstring(module) + L"RtcFileManager.exe";
    if (GetFileAttributesW(exe.c_str()) == INVALID_FILE_ATTRIBUTES) {
        MessageBoxW(g_wnd, L"未找到文件管理组件 RtcFileManager.exe", L"远控", MB_OK | MB_ICONWARNING);
        return;
    }
    std::wstring cmd = L"\"" + exe + L"\" --control " + std::wstring(g_control_addr.begin(), g_control_addr.end());
    std::vector<wchar_t> mutable_cmd(cmd.begin(), cmd.end());
    mutable_cmd.push_back(0);
    STARTUPINFOW si{};
    si.cb = sizeof(si);
    PROCESS_INFORMATION pi{};
    if (CreateProcessW(exe.c_str(), mutable_cmd.data(), nullptr, nullptr, FALSE, 0, nullptr, nullptr, &si, &pi)) {
        CloseHandle(pi.hThread);
        CloseHandle(pi.hProcess);
    } else {
        MessageBoxW(g_wnd, L"无法启动文件管理组件", L"远控", MB_OK | MB_ICONWARNING);
    }
}

static void ctrl_open_row(HWND h, int row) {
    if (row == 4) {
        ctrl_close_all();
        ctrl_launch_file_manager();
        return;
    }
    if (row == ctrl_row_count - 1) {
        toggle_fullscreen();
        return;
    }
    if (row == 1 || row == 3) return;
    if (ctrl_row_has_sub(row)) ctrl_open_sub(h, row);
    else ctrl_kill_sub();
}

static bool ctrl_command(UINT cmd) {
    if (cmd == ctrl_follow_base) {
        int vw = 0, vh = 0;
        MONITORINFO mi{sizeof(mi)};
        if (g_wnd && GetMonitorInfoW(MonitorFromWindow(g_wnd, MONITOR_DEFAULTTONEAREST), &mi)) {
            vw = mi.rcMonitor.right - mi.rcMonitor.left;
            vh = mi.rcMonitor.bottom - mi.rcMonitor.top;
        } else { vw = GetSystemMetrics(SM_CXSCREEN); vh = GetSystemMetrics(SM_CYSCREEN); }
        if (!ctrl_modes.empty() && vw > 0 && vh > 0) {
            bool exact = false;
            for (const auto& m : ctrl_modes)
                if (m.w == vw && m.h == vh) { exact = true; break; }
            int cur_hz = 60;
            for (const auto& m : ctrl_modes) if (m.current) { cur_hz = m.hz; break; }
            if (exact) {
                int pick = 0;
                bool has_current = false, has_60 = false;
                for (const auto& m : ctrl_modes) if (m.w == vw && m.h == vh) {
                    if (!pick || m.hz > pick) pick = m.hz;
                    if (m.hz == cur_hz) has_current = true;
                    if (m.hz == 60) has_60 = true;
                }
                if (pick && !g_control_addr.empty()) {
                    if (has_current) pick = cur_hz; else if (has_60) pick = 60;
                    ctrl_res_mode = 0;
                    ctrl_res_pick_w = vw; ctrl_res_pick_h = vh;
                    ctrl_mark_mode_current(vw, vh, pick);
                    ctrl_http_async("/display-mode?w=" + std::to_string(vw) + "&h=" + std::to_string(vh) +
                                    "&hz=" + std::to_string(pick));
                    ctrl_maybe_auto_kbps(vw, vh, pick);
                }
            } else if (!g_control_addr.empty()) {
                // Physical display cannot reach the controller's resolution: ask, then create
                // a virtual display at that resolution, close the source display and switch
                // this session to the virtual screen (UU's 超级屏 behavior).
                ctrl_in_menu = true;
                const int answer = MessageBoxW(
                    g_wnd,
                    L"无法切换指定分辨率，可使用「虚拟屏」实现效果。\n\n"
                    L"该显示屏分辨率与控制端不兼容，若使用「虚拟屏」，所有内容将适配显示至「虚拟屏」，"
                    L"被控端显示屏将被关闭。",
                    L"远控", MB_OKCANCEL | MB_ICONINFORMATION);
                ctrl_in_menu = false;
                if (ctrl_panel) SetForegroundWindow(ctrl_panel);
                if (answer != IDOK) return true;
                ctrl_res_mode = 0;
                ctrl_res_pick_w = vw; ctrl_res_pick_h = vh;
                ctrl_mark_mode_current(vw, vh, cur_hz);
                const std::string addr = g_control_addr;
                const std::string path = "/virtual-display?action=create&select=1&close_source=1&w=" +
                                         std::to_string(vw) + "&h=" + std::to_string(vh) + "&hz=" + std::to_string(cur_hz);
                tab_refresh_until = GetTickCount() + 25000;
                std::thread([addr, path, vw, vh, cur_hz]() {
                    DWORD code = 0;
                    std::string reply;
                    const bool ok = http_get_status(addr, path, &code, &reply) && code == 200 &&
                                    (reply.find("\"ok\": true") != std::string::npos ||
                                     reply.find("\"ok\":true") != std::string::npos);
                    printf("control center: create virtual display %dx%d@%d -> %s (http %lu) %s\n",
                           vw, vh, cur_hz, ok ? "ok" : "failed", (unsigned long)code, reply.c_str());
                    fflush(stdout);
                    if (ok) tab_refresh_until = GetTickCount() + 25000;
                }).detach();
            }
        }
        return true;
    }
    if (cmd == ctrl_follow_base + 1) {
        ctrl_res_mode = 1;
        // Following the host's own resolution means its physical screen, not a virtual
        // screen we created at the controller's size. Leave the virtual screen first so
        // the engine restores the host topology and its original resolution.
        if (tab_current >= 0 && is_virtual_tab(tab_current) && !g_control_addr.empty()) {
            const int vdd_index = virtual_tab_ordinal(tab_current);
            const int out_index = tab_current;
            const std::string addr = g_control_addr;
            tab_refresh_until = GetTickCount() + 25000;
            std::thread([addr, vdd_index, out_index]() {
                DWORD code = 0;
                std::string reply;
                const std::string path = "/virtual-display?action=remove&index=" + std::to_string(vdd_index) +
                                         "&output=" + std::to_string(out_index);
                const bool ok = http_get_status(addr, path, &code, &reply) && code == 200 &&
                                (reply.find("\"ok\": true") != std::string::npos ||
                                 reply.find("\"ok\":true") != std::string::npos);
                printf("control center: leave virtual display for follow-host -> %s (http %lu) %s\n",
                       ok ? "ok" : "failed", (unsigned long)code, reply.c_str());
                fflush(stdout);
                if (ok) tab_refresh_until = GetTickCount() + 25000;
            }).detach();
            return true;
        }
        int cw = 0, ch = 0, chz = 0;
        ctrl_current_w(&cw, &ch, &chz);
        const int hw = ctrl_host_w, hh = ctrl_host_h;
        const int hhz = ctrl_host_hz > 0 ? ctrl_host_hz : chz;
        if (hw > 0 && hh > 0 && hhz > 0 && (hw != cw || hh != ch || hhz != chz) && !g_control_addr.empty()) {
            ctrl_res_pick_w = hw; ctrl_res_pick_h = hh;
            ctrl_mark_mode_current(hw, hh, hhz);
            ctrl_http_async("/display-mode?w=" + std::to_string(hw) + "&h=" + std::to_string(hh) +
                            "&hz=" + std::to_string(hhz));
            ctrl_maybe_auto_kbps(hw, hh, hhz);
        }
        return true;
    }
    if (cmd >= ctrl_res_base && cmd < ctrl_res_base + 64) {
        const size_t i = cmd - ctrl_res_base;
        ctrl_res_mode = 2;
        if (i < ctrl_resolutions.size() && !g_control_addr.empty()) {
            const int w = ctrl_resolutions[i].first, h = ctrl_resolutions[i].second;
            int current_hz = 60, pick = 0;
            for (const auto& m : ctrl_modes) if (m.current) { current_hz = m.hz; break; }
            bool has_current = false, has_60 = false;
            for (const auto& m : ctrl_modes) if (m.w == w && m.h == h) {
                if (!pick || m.hz > pick) pick = m.hz;
                if (m.hz == current_hz) has_current = true;
                if (m.hz == 60) has_60 = true;
            }
            if (has_current) pick = current_hz;
            else if (has_60) pick = 60;
            ctrl_res_pick_w = w; ctrl_res_pick_h = h;
            ctrl_mark_mode_current(w, h, pick);
            ctrl_http_async("/display-mode?w=" + std::to_string(w) + "&h=" + std::to_string(h) +
                            "&hz=" + std::to_string(pick));
            ctrl_maybe_auto_kbps(w, h, pick);
        }
        return true;
    }
    if (cmd == ctrl_hz_custom_cmd) {
        int cw = 0, ch = 0, chz = 60;
        ctrl_current_w(&cw, &ch, &chz);
        const int hz = ctrl_inline_pending;
        if (hz >= 24 && hz <= 480 && cw && !g_control_addr.empty()) {
            ctrl_res_mode = 2;
            ctrl_res_pick_w = cw; ctrl_res_pick_h = ch;
            ctrl_mark_mode_current(cw, ch, hz);
            ctrl_http_async("/display-mode?w=" + std::to_string(cw) + "&h=" + std::to_string(ch) +
                            "&hz=" + std::to_string(hz));
            ctrl_maybe_auto_kbps(cw, ch, hz);
        }
        return true;
    }
    if (cmd >= ctrl_hz_base && cmd < ctrl_hz_base + 512) {
        const int hz = cmd - ctrl_hz_base;
        if (!g_control_addr.empty()) {
            int cw = 0, ch = 0, chz = 0;
            ctrl_current_w(&cw, &ch, &chz);
            if (cw) {
                ctrl_res_mode = 2;
                ctrl_res_pick_w = cw; ctrl_res_pick_h = ch;
                ctrl_mark_mode_current(cw, ch, hz);
                ctrl_http_async("/display-mode?w=" + std::to_string(cw) + "&h=" + std::to_string(ch) +
                                "&hz=" + std::to_string(hz));
                ctrl_maybe_auto_kbps(cw, ch, hz);
            }
        }
        return true;
    }
    if (cmd == ctrl_quality_custom_cmd) {
        const int mbps = ctrl_inline_pending;
        if (mbps >= 1 && mbps <= 300 && !g_control_addr.empty()) {
            ctrl_quality_index = 5;
            ctrl_custom_kbps = mbps * 1000;
            ctrl_quality_kbps = ctrl_custom_kbps;
            ctrl_http_async("/kbps?k=" + std::to_string(ctrl_quality_kbps));
        }
        return true;
    }
    if (cmd >= ctrl_quality_base && cmd < ctrl_quality_base + 6) {
        const int idx = (int)(cmd - ctrl_quality_base);
        if (idx == 5) {
            if (ctrl_quality_index >= 0 && ctrl_quality_index <= 4)
                ctrl_prev_quality_index = ctrl_quality_index;
            ctrl_quality_index = 5;
            ctrl_quality_kbps = ctrl_custom_kbps;
            ctrl_send_kbps_value();
        } else {
            ctrl_apply_fixed_quality(idx);
        }
        return true;
    }
    if (cmd >= ctrl_zoom_base && cmd < ctrl_zoom_base + 256) {
        const int pct = (int)(cmd - ctrl_zoom_base);
        if (pct >= 50 && pct <= 400) {
            // Scaling follows the controlled machine's Windows display settings,
            // not the local picture. Keep our own zoom at 100% and ask the host
            // to change its per-monitor scale.
            ctrl_zoom_pct = pct;
            g_zoom_pct = 100;
            if (!g_control_addr.empty())
                ctrl_http_async("/display-scale?pct=" + std::to_string(pct));
            g_mouse_dirty = true;
        }
        return true;
    }
    if (cmd >= ctrl_mouse_base && cmd < ctrl_mouse_base + 8) {
        switch (cmd - ctrl_mouse_base) {
            case 0: if (g_cursor_remote) cursor_toggle(); break;
            case 1: if (!g_cursor_remote) cursor_toggle(); break;
            case 2: mouse_mode_toggle(); break;
        }
        return true;
    }
    if (cmd >= ctrl_more_base && cmd < ctrl_more_base + 8) {
        switch (cmd - ctrl_more_base) {
            case 0: g_hud_on = !g_hud_on; break;
            case 1: cursor_toggle(); break;
            case 2: cycle_display(); break;
        }
        return true;
    }
    return false;
}
