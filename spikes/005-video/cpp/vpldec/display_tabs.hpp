// Included by the native viewer after its input and HTTP helpers.
#include <atomic>
#include <mutex>


static constexpr UINT_PTR tab_timer = 71;
static HWND tab_bar = nullptr;
static std::vector<int> tab_outputs;
static std::unordered_map<int, HANDLE> tab_children;
static int tab_current = -1, tab_pressed = -1;
static POINT tab_origin{};
static bool tab_dragging = false;
static int tab_scroll = 0;
static int tab_hover_display = -1;
static int tab_hover_button = -1;
static bool tab_hover_plus = false;
static std::atomic<DWORD> tab_refresh_until{0};
static void ctrl_on_display_changed(bool reset_follow_host);
static std::mutex tab_poll_mu;
static bool tab_poll_busy = false, tab_poll_ready = false;
static int tab_poll_current = -1;
static std::vector<int> tab_poll_next;
static std::unordered_map<int, std::wstring> tab_poll_labels;
static std::vector<int> tab_poll_removable;
static bool bar_dragging = false;
static POINT bar_drag_from{};
static RECT bar_drag_window{};
static HWND tab_preview = nullptr;
static constexpr int tab_height_dip = 30;
static int display_px(HWND h, int dip) {
    using GetDpi = UINT (WINAPI*)(HWND);
    static auto get_dpi = reinterpret_cast<GetDpi>(GetProcAddress(GetModuleHandleW(L"user32.dll"), "GetDpiForWindow"));
    const auto dpi = get_dpi ? get_dpi(h) : 0;
    return MulDiv(dip, dpi ? dpi : 96, 96);
}
// The strip is painted by this window whether or not the helper child exists, so the height
// must not depend on tab_bar: a failed creation used to make every click fall through to the
// remote desktop.
static int tab_height() { return g_fullscreen ? 0 : display_px(g_wnd, tab_height_dip); }

// Output IDs on the wire are zero-based. Window text is only the screen name.
static std::wstring display_name(int output) {
    constexpr wchar_t digits[] = L"零一二三四五六七八九";
    const int n = std::max(0, output) + 1;
    std::wstring label = L"显示屏";
    if (n >= 100) return label + L"一百"; // --display-output accepts at most two digits
    if (n >= 20) label += digits[n / 10];
    if (n >= 10) label += L'十';
    if (n < 10 || n % 10) label += digits[n % 10];
    return label;
}

// Host-provided names: a virtual display is not "显示屏 N", it is 虚拟屏.
static std::unordered_map<int, std::wstring> tab_labels;
static std::vector<int> tab_removable;   // Parsec VDD outputs managed by the host engine
static std::wstring utf8_to_wide(const std::string& text) {
    if (text.empty()) return std::wstring();
    const int n = MultiByteToWideChar(CP_UTF8, 0, text.data(), (int)text.size(), nullptr, 0);
    if (n <= 0) return std::wstring();
    std::wstring out((size_t)n, L'\0');
    MultiByteToWideChar(CP_UTF8, 0, text.data(), (int)text.size(), &out[0], n);
    return out;
}
static std::wstring display_title(int output) {
    auto it = tab_labels.find(output);
    if (it != tab_labels.end() && !it->second.empty()) return it->second;
    return display_name(output);
}

static bool is_virtual_tab(int output) {
    const auto it = tab_labels.find(output);
    return it != tab_labels.end() && it->second.rfind(L"虚拟屏", 0) == 0;
}

static bool is_removable_tab(int output) {
    return std::find(tab_removable.begin(), tab_removable.end(), output) != tab_removable.end();
}

static int virtual_tab_ordinal(int output) {
    int ordinal = 0;
    for (int i : tab_outputs) {
        if (i == output) break;
        if (is_removable_tab(i)) ++ordinal;
    }
    return ordinal;
}

static constexpr UINT display_select_base = 0x6100, display_detach_base = 0x6200;
static HMENU display_select_menu = nullptr, display_detach_menu = nullptr;
static void update_display_menu();

struct DisplayRow { int width, height, tab; };
// The strip carries the window title on the left and the window buttons on the right,
// so tabs share the row with them instead of taking a line of their own.
static int bar_title_width(HWND h) { return display_px(h, 8); }   // no caption text: tabs start at the edge
static int bar_buttons_width(HWND h) { return display_px(h, 184); }
static constexpr int bar_button_count = 4;   // minimise, maximise, close, control centre
static RECT bar_button_rect(HWND h, int width, int index) {
    const int w = display_px(h, 46);
    // index 0/1/2 = minimise / maximise / close from the right edge inwards;
    // index 3 is the control centre added to the left of minimise.
    const int slot = index == 3 ? 4 : 3 - index;   // 1-based slot counted from the right edge
    const int left = width - slot * w;
    return RECT{left, 0, left + w, display_px(h, tab_height_dip)};
}
static DisplayRow display_row(HWND h) {
    RECT r{}; GetClientRect(h, &r);
    return {(int)r.right, display_px(h, tab_height_dip), display_px(h, 140)};
}

static int tab_plus_x(HWND h, int strip_w) {
    const auto row = display_row(h);
    const int count = std::max(0, (int)tab_outputs.size() - tab_scroll);
    int x = bar_title_width(h) + count * row.tab;
    const int right = std::max(bar_title_width(h), strip_w - bar_buttons_width(h));
    if (x + display_px(h, 44) > right) return -1;   // no room next to the tabs
    return x;
}
static bool tab_plus_hit(HWND h, int strip_w, int x, int y) {
    const int px = tab_plus_x(h, strip_w);
    return px >= 0 && y >= 0 && y < display_row(h).height && x >= px && x < px + display_px(h, 44);
}


static bool select_display(int output) {
    if (output == tab_current) return true;
    if (g_rel_live) rel_leave();
    input_send("z" "\n");
    DWORD code = 0;
    if (!http_get_status(g_control_addr, "/output?n=" + std::to_string(output), &code) || code != 200)
        return false;
    // The new screen only decodes once a keyframe arrives; waiting for the encoder's own
    // GOP made switching feel slow, so ask for one straight away.
    DWORD idr = 0;
    http_get_status(g_control_addr, "/idr", &idr);
    tab_current = output;
    SetWindowTextW(g_wnd, display_title(output).c_str());
    update_display_menu();
    g_frame_ready = false;
    g_wait_generation = true;
    if (tab_bar) InvalidateRect(tab_bar, nullptr, TRUE);
    return true;
}

static void cycle_display() {
    auto cur = std::find(tab_outputs.begin(), tab_outputs.end(), tab_current);
    size_t start = cur == tab_outputs.end() ? 0 : (size_t)(cur - tab_outputs.begin());
    for (size_t offset = 1; offset <= tab_outputs.size(); ++offset) {
        int candidate = tab_outputs[(start + offset) % tab_outputs.size()];
        if (!tab_children.count(candidate)) { select_display(candidate); break; }
    }
}

static void tab_prune() {
    bool changed = false;
    for (auto it = tab_children.begin(); it != tab_children.end();) {
        if (WaitForSingleObject(it->second, 0) == WAIT_OBJECT_0) {
            CloseHandle(it->second);
            it = tab_children.erase(it);
            changed = true;
        } else ++it;
    }
    if (changed) {
        update_display_menu();
        if (tab_bar) InvalidateRect(tab_bar, nullptr, FALSE);
    }
}

static void focus_detached(HANDLE process) {
    DWORD pid = GetProcessId(process);
    EnumWindows([](HWND h, LPARAM arg) -> BOOL {
        DWORD p = 0; GetWindowThreadProcessId(h, &p);
        if (p != (DWORD)arg || !IsWindowVisible(h)) return TRUE;
        if (IsIconic(h)) ShowWindow(h, SW_RESTORE);
        SetForegroundWindow(h);
        return FALSE;
    }, (LPARAM)pid);
}

static bool can_detach_display() {
    return g_opt.output < 0 && tab_outputs.size() > 1 &&
           (!g_opt.udp.empty() || (!g_opt.url.empty() && !g_control_addr.empty()));
}

static bool detach_display(int output, POINT drop) {
    if (!can_detach_display() || tab_children.count(output)) return false;
    int previous = tab_current;
    if (output == tab_current) {
        auto it = std::find_if(tab_outputs.begin(), tab_outputs.end(), [=](int i) {
            return i != output && !tab_children.count(i);
        });
        if (it == tab_outputs.end() || !select_display(*it)) return false;
    }
    wchar_t exe[32768];
    DWORD len = GetModuleFileNameW(nullptr, exe, 32768);
    if (!len || len >= 32768) return false;
    std::wstring cmd = L"\"" + std::wstring(exe, len) + L"\"";
    auto arg = [&](const wchar_t* key, const std::string& value) {
        if (value.empty()) return;
        cmd += std::wstring(L" ") + key + L" \"" + std::wstring(value.begin(), value.end()) + L"\"";
    };
    arg(L"--udp", g_opt.udp); arg(L"--udp-token", g_opt.udp_token);
    arg(L"--control", g_opt.control); arg(L"--input", g_opt.input);
    if (g_opt.udp.empty())
        arg(L"--url", "http://" + g_control_addr + "/live?n=" + std::to_string(output));
    arg(L"--cursor-host", g_opt.cursor_host); arg(L"--cursor-shape", g_opt.cursor_shape);
    arg(L"--cursor-mode", g_cursor_remote ? "remote" : "local");
    arg(L"--display-output", std::to_string(output));
    arg(L"--dock-pid", std::to_string(GetCurrentProcessId()));
    arg(L"--seconds", std::to_string(g_opt.seconds));
    auto json = g_opt.json;
    if (!json.empty()) arg(L"--json", json + ".display-" + std::to_string(output) + ".json");
    MONITORINFO mi{sizeof(mi)};
    RECT parent{}, frame{};
    if (!GetWindowRect(g_wnd, &parent) || !GetMonitorInfoW(MonitorFromPoint(drop, MONITOR_DEFAULTTONEAREST), &mi)) {
        if (previous != tab_current) select_display(previous);
        return false;
    }
    AdjustWindowRectEx(&frame, WS_OVERLAPPEDWINDOW | WS_CLIPCHILDREN, FALSE, WS_EX_DLGMODALFRAME);
    RECT r = mi.rcWork;
    const LONG w = std::min(parent.right - parent.left, r.right - r.left);
    const LONG h = std::min(parent.bottom - parent.top, r.bottom - r.top);
    arg(L"--x", std::to_string(std::clamp(drop.x - w / 2, r.left, r.right - w)));
    arg(L"--y", std::to_string(std::clamp(drop.y - display_px(g_wnd, 19), r.top, r.bottom - h)));
    arg(L"--w", std::to_string(std::max(1L, w - (frame.right - frame.left))));
    arg(L"--h", std::to_string(std::max(1L, h - (frame.bottom - frame.top))));
    if (g_opt.tearing) cmd += L" --tearing";
    STARTUPINFOW si{sizeof(si)}; PROCESS_INFORMATION pi{};
    auto log = std::wstring(json.begin(), json.end()) + L".display-" + std::to_wstring(output) + L".log";
    SECURITY_ATTRIBUTES inherit{sizeof(inherit), nullptr, TRUE};
    HANDLE out = CreateFileW(log.c_str(), GENERIC_WRITE, FILE_SHARE_READ, &inherit, CREATE_ALWAYS, FILE_ATTRIBUTE_NORMAL, nullptr);
    if (out != INVALID_HANDLE_VALUE) {
        si.dwFlags |= STARTF_USESTDHANDLES;
        si.hStdOutput = si.hStdError = out;
    }
    BOOL launched = CreateProcessW(exe, cmd.data(), nullptr, nullptr, out != INVALID_HANDLE_VALUE, CREATE_NO_WINDOW,
                                   nullptr, nullptr, &si, &pi);
    DWORD err = launched ? 0 : GetLastError();
    if (out != INVALID_HANDLE_VALUE) CloseHandle(out);
    printf("display tabs: detach output=%d pid=%lu err=%lu\n", output, (unsigned long)pi.dwProcessId, (unsigned long)err);
    if (!launched) {
        if (previous != tab_current) select_display(previous);
        return false;
    }
    CloseHandle(pi.hThread);
    tab_children.emplace(output, pi.hProcess);
    update_display_menu();
    if (tab_bar) InvalidateRect(tab_bar, nullptr, FALSE);
    return true;
}

static LRESULT CALLBACK TabPreviewProc(HWND h, UINT m, WPARAM wp, LPARAM lp) {
    if (m == WM_NCHITTEST) return HTTRANSPARENT;
    if (m == WM_MOUSEACTIVATE) return MA_NOACTIVATE;
    if (m != WM_PAINT) return DefWindowProcW(h, m, wp, lp);
    PAINTSTRUCT ps{};
    HDC dc = BeginPaint(h, &ps);
    RECT r{}; GetClientRect(h, &r);
    FillRect(dc, &r, GetSysColorBrush(COLOR_WINDOW));
    FrameRect(dc, &r, GetSysColorBrush(COLOR_HIGHLIGHT));
    SetBkMode(dc, TRANSPARENT);
    SetTextColor(dc, GetSysColor(COLOR_WINDOWTEXT));
    auto type = CreateFontW(-display_px(h, 14),0,0,0,FW_NORMAL,0,0,0,DEFAULT_CHARSET,0,0,CLEARTYPE_QUALITY,0,L"Microsoft YaHei UI");
    auto font = SelectObject(dc, type ? (HGDIOBJ)type : GetStockObject(DEFAULT_GUI_FONT));
    auto label = display_title(tab_pressed);
    DrawTextW(dc,label.c_str(),(int)label.size(),&r,DT_CENTER|DT_VCENTER|DT_SINGLELINE|DT_NOPREFIX);
    SelectObject(dc, font); if (type) DeleteObject(type);
    EndPaint(h, &ps);
    return 0;
}

static void hide_tab_preview() {
    if (tab_preview) { DestroyWindow(tab_preview); tab_preview = nullptr; }
}

static void move_tab_preview(HWND h, POINT p) {
    ClientToScreen(h, &p);
    if (!tab_preview) {
        const auto inst = GetModuleHandleW(nullptr);
        WNDCLASSW wc{};
        wc.hInstance = inst; wc.lpfnWndProc = TabPreviewProc; wc.lpszClassName = L"RTCDragPreview";
        if (!RegisterClassW(&wc) && GetLastError() != ERROR_CLASS_ALREADY_EXISTS) return;
        tab_preview = CreateWindowExW(WS_EX_TOOLWINDOW|WS_EX_NOACTIVATE|WS_EX_TRANSPARENT, wc.lpszClassName,
                                    L"", WS_POPUP, 0,0,0,0,g_wnd,nullptr,inst,nullptr);
    }
    if (tab_preview) SetWindowPos(tab_preview, HWND_TOP, p.x + display_px(h, 12), p.y + display_px(h, 14),
                                 display_px(h, 136), display_px(h, 32), SWP_NOACTIVATE|SWP_SHOWWINDOW);
}

// The native system menu (Alt+Space) gives keyboard/assistive-tech access to
// every display and to detaching, including tabs scrolled out of the client strip.
static void update_display_menu() {
    const auto free_count = std::count_if(tab_outputs.begin(), tab_outputs.end(), [](int i) {
        return !tab_children.count(i);
    });
    for (int i : tab_outputs) {
        const bool detached = tab_children.count(i) != 0;
        if (display_select_menu) {
            const auto label = display_title(i) + (detached ? L"（已拆分）" : L"");
            ModifyMenuW(display_select_menu, display_select_base + i,
                        MF_BYCOMMAND | MF_STRING | (i == tab_current ? MF_CHECKED : MF_UNCHECKED),
                        display_select_base + i, label.c_str());
        }
        if (display_detach_menu)
            EnableMenuItem(display_detach_menu, display_detach_base + i,
                           MF_BYCOMMAND | (detached || (i == tab_current && free_count < 2) ? MF_GRAYED : MF_ENABLED));
    }
}

static void add_display_menu(HWND h) {
    HMENU system = GetSystemMenu(h, FALSE);
    if (!system) return;
    auto add = [&](const wchar_t* label, UINT base) -> HMENU {
        auto menu = CreatePopupMenu();
        if (!menu) return nullptr;
        for (int i : tab_outputs)
            AppendMenuW(menu, MF_STRING, base + i, display_title(i).c_str());
        if (AppendMenuW(system, MF_POPUP, reinterpret_cast<UINT_PTR>(menu), label)) return menu;
        DestroyMenu(menu);
        return nullptr;
    };
    AppendMenuW(system, MF_SEPARATOR, 0, nullptr);
    display_select_menu = add(L"切换显示屏", display_select_base);
    if (can_detach_display()) display_detach_menu = add(L"拆分显示屏", display_detach_base);
    update_display_menu();
}

static void activate_display(int output) {
    if (auto child = tab_children.find(output); child != tab_children.end()) focus_detached(child->second);
    else select_display(output);
}

static bool display_system_command(HWND h, WPARAM command) {
    const bool select = command >= display_select_base && command < display_select_base + 64;
    const bool detach = command >= display_detach_base && command < display_detach_base + 64;
    if (!select && !detach) return false;
    const int output = int(command - (select ? display_select_base : display_detach_base));
    if (g_opt.output >= 0 || std::find(tab_outputs.begin(), tab_outputs.end(), output) == tab_outputs.end()) return true;
    if (select) activate_display(output);
    else {
        RECT r{};
        if (GetWindowRect(h, &r))
            detach_display(output, {r.left + (r.right - r.left) / 2 + display_px(h, 32), r.top + display_px(h, 48)});
    }
    return true;
}

static LRESULT CALLBACK TabProc(HWND h, UINT m, WPARAM wp, LPARAM lp) {
    // The strip is only a painting surface: every mouse message goes to the main window, so
    // there is exactly one place that decides drag / tabs / buttons / double-click. Without
    // this the child swallowed the double-click and the caption could not be maximised.
    switch (m) {
        // Hover stays with the child (it owns the highlight), everything that changes state
        // goes to the main window.
        case WM_LBUTTONDOWN: case WM_LBUTTONUP:
        case WM_LBUTTONDBLCLK: case WM_RBUTTONDOWN: case WM_RBUTTONUP: {
            if (g_wnd && g_wnd != h) {
                // Synchronous, and translate child-client coords into the main window's
                // client coords: the press coordinates must be the real press point, even
                // if the UI thread is busy when a fast drag starts.
                POINT pt{(short)LOWORD(lp), (short)HIWORD(lp)};
                MapWindowPoints(h, g_wnd, &pt, 1);
                SendMessageW(g_wnd, m, wp, MAKELPARAM(pt.x, pt.y));
                return 0;
            }
            break;
        }
        case WM_MOUSEWHEEL:
            if (g_wnd && g_wnd != h) {
                SendMessageW(g_wnd, m, wp, lp);
                return 0;
            }
            break;
        default:
            break;
    }
    const auto row = display_row(g_wnd);
    RECT self{};
    GetClientRect(h, &self);
    const int strip_width = self.right;
    auto hit = [&]() {
        const int x = (short)LOWORD(lp), y = (short)HIWORD(lp);
        if (x < 0 || x >= strip_width || y < 0 || y >= row.height || !row.tab) return -1;
        const int title_w = bar_title_width(h), tabs_right = std::max(title_w, strip_width - bar_buttons_width(h));
        if (x < title_w || x >= tabs_right) return -1;
        const size_t i = size_t((x - title_w) / row.tab + tab_scroll);
        return i < tab_outputs.size() ? tab_outputs[i] : -1;
    };
    auto button_at = [&]() {
        const int x = (short)LOWORD(lp), y = (short)HIWORD(lp);
        if (y < 0 || y >= row.height) return -1;
        for (int i = 0; i < bar_button_count; i++) {
            RECT b = bar_button_rect(h, strip_width, i);
            if (x >= b.left && x < b.right) return i;
        }
        return -1;
    };
    switch (m) {
        case WM_ERASEBKGND: return 1;
        case WM_SETCURSOR: {
            // Resize arrows on the strip's own top / side edges.
            if (LOWORD(lp) == HTCLIENT && !IsZoomed(g_wnd) && g_wnd) {
                POINT p{};
                if (GetCursorPos(&p) && ScreenToClient(h, &p)) {
                    RECT cr{};
                    GetClientRect(h, &cr);
                    const int band = GetSystemMetrics(SM_CXSIZEFRAME) + GetSystemMetrics(SM_CXPADDEDBORDER);
                    const bool left = p.x < band, right = p.x >= cr.right - band, top = p.y < band;
                    if (top && left) { SetCursor(LoadCursor(nullptr, IDC_SIZENWSE)); return TRUE; }
                    if (top && right) { SetCursor(LoadCursor(nullptr, IDC_SIZENESW)); return TRUE; }
                    if (top) { SetCursor(LoadCursor(nullptr, IDC_SIZENS)); return TRUE; }
                    if (left || right) { SetCursor(LoadCursor(nullptr, IDC_SIZEWE)); return TRUE; }
                }
            }
            break;
        }
        case WM_PAINT: {
            PAINTSTRUCT ps{};
            HDC dc = BeginPaint(h, &ps);
            RECT r{}; GetClientRect(h, &r);
            const int strip_w = r.right;
            // Flat, light caption: white surface, hairline separator, accent on the active tab.
            HBRUSH bg = CreateSolidBrush(RGB(255, 255, 255));
            FillRect(dc, &r, bg);
            DeleteObject(bg);
            {
                RECT line{0, r.bottom - 1, r.right, r.bottom};
                HBRUSH sep = CreateSolidBrush(RGB(228, 228, 228));
                FillRect(dc, &line, sep);
                DeleteObject(sep);
            }
            static HFONT ui_font = nullptr;
            if (!ui_font) {
                LOGFONTW lf{};
                lf.lfHeight = -MulDiv(9, GetDeviceCaps(dc, LOGPIXELSY), 72);
                lf.lfWeight = FW_NORMAL;
                lf.lfQuality = CLEARTYPE_QUALITY;
                wcscpy_s(lf.lfFaceName, L"Microsoft YaHei UI");
                ui_font = CreateFontIndirectW(&lf);
            }
            const auto old_font = SelectObject(dc, ui_font);
            SetBkMode(dc, TRANSPARENT);
            const int title_w = bar_title_width(h), buttons_w = bar_buttons_width(h);
            const int tabs_right = std::max(title_w, strip_w - buttons_w);
            for (int i = tab_scroll, x = title_w; i < (int)tab_outputs.size() && x < tabs_right; ++i, x += row.tab) {
                const int id = tab_outputs[i];
                const bool active = id == tab_current, hot = id == tab_hover_display || id == tab_pressed;
                RECT cell{x + display_px(h, 2), display_px(h, 3), std::min(x + row.tab, tabs_right) - display_px(h, 2),
                          row.height - display_px(h, 4)};
                if (active) {
                    HBRUSH fill = CreateSolidBrush(RGB(238, 246, 253));
                    FillRect(dc, &cell, fill);
                    DeleteObject(fill);
                    RECT bar{cell.left, cell.bottom - display_px(h, 2), cell.right, cell.bottom};
                    HBRUSH accent = CreateSolidBrush(RGB(15, 108, 189));
                    FillRect(dc, &bar, accent);
                    DeleteObject(accent);
                } else if (hot) {
                    HBRUSH fill = CreateSolidBrush(RGB(243, 243, 243));
                    FillRect(dc, &cell, fill);
                    DeleteObject(fill);
                }
                const auto label = display_title(id) + (tab_children.count(id) ? L" ↗" : L"");
                SetTextColor(dc, active ? RGB(15, 108, 189) : RGB(68, 68, 68));
                DrawTextW(dc, label.c_str(), -1, &cell, DT_CENTER | DT_VCENTER | DT_SINGLELINE | DT_END_ELLIPSIS | DT_NOPREFIX);
            }
            // "+" after the display tabs: asks the host to add a virtual screen.
            {
                const int px = tab_plus_x(h, strip_w);
                if (px >= 0) {
                    RECT cell{px, display_px(h, 3), px + display_px(h, 44), row.height - display_px(h, 4)};
                    if (tab_hover_plus) {
                        HBRUSH fill = CreateSolidBrush(RGB(243, 243, 243));
                        FillRect(dc, &cell, fill);
                        DeleteObject(fill);
                    }
                    const int cx = (cell.left + cell.right) / 2, cy = (cell.top + cell.bottom) / 2;
                    HPEN pen = CreatePen(PS_SOLID, 1, RGB(68, 68, 68));
                    HGDIOBJ oldp = SelectObject(dc, pen);
                    MoveToEx(dc, cx - 5, cy, nullptr); LineTo(dc, cx + 6, cy);
                    MoveToEx(dc, cx, cy - 5, nullptr); LineTo(dc, cx, cy + 6);
                    SelectObject(dc, oldp);
                    DeleteObject(pen);
                }
            }
            // Minimise / maximise / close in the usual place, drawn as hairlines so they stay
            // crisp at every DPI (the stock font's glyphs were uneven).
            for (int i = 0; i < bar_button_count; i++) {
                RECT b = bar_button_rect(h, strip_w, i);
                b.top = 0; b.bottom = row.height - 1;
                const bool hot = tab_hover_button == i || (i == 3 && ctrl_panel != nullptr);
                if (hot) {
                    HBRUSH fill = CreateSolidBrush(i == 2 ? RGB(196, 43, 28) : RGB(234, 234, 234));
                    FillRect(dc, &b, fill);
                    DeleteObject(fill);
                }
                const COLORREF ink = (i == 2 && hot) ? RGB(255, 255, 255) : RGB(60, 60, 60);
                const int cx = (b.left + b.right) / 2, cy = (b.top + b.bottom) / 2;
                HPEN pen = CreatePen(PS_SOLID, 1, ink);
                HGDIOBJ oldp = SelectObject(dc, pen);
                if (i == 3) {                       // control centre: three sliders
                    const int dy[3] = {-5, 0, 5}, knob[3] = {2, -3, 3};
                    for (int r = 0; r < 3; r++) {
                        MoveToEx(dc, cx - 6, cy + dy[r], nullptr); LineTo(dc, cx + 7, cy + dy[r]);
                        HBRUSH fill = CreateSolidBrush(hot ? RGB(234, 234, 234) : RGB(255, 255, 255));
                        HGDIOBJ oldb = SelectObject(dc, fill);
                        Ellipse(dc, cx + knob[r] - 2, cy + dy[r] - 2, cx + knob[r] + 3, cy + dy[r] + 3);
                        SelectObject(dc, oldb); DeleteObject(fill);
                    }
                } else if (i == 0) {                // minimise
                    MoveToEx(dc, cx - 5, cy, nullptr); LineTo(dc, cx + 6, cy);
                } else if (i == 1) {                // maximise / restore
                    if (IsZoomed(g_wnd)) {
                        MoveToEx(dc, cx - 4, cy - 3, nullptr); LineTo(dc, cx + 5, cy - 3); LineTo(dc, cx + 5, cy + 6);
                        MoveToEx(dc, cx - 4, cy - 3, nullptr); LineTo(dc, cx - 4, cy + 5); LineTo(dc, cx + 5, cy + 5);
                        MoveToEx(dc, cx - 1, cy - 5, nullptr); LineTo(dc, cx + 4, cy - 5); LineTo(dc, cx + 4, cy - 1);
                    } else {
                        MoveToEx(dc, cx - 5, cy - 5, nullptr); LineTo(dc, cx + 5, cy - 5); LineTo(dc, cx + 5, cy + 5);
                        LineTo(dc, cx - 5, cy + 5); LineTo(dc, cx - 5, cy - 5);
                    }
                } else {                            // close
                    MoveToEx(dc, cx - 5, cy - 5, nullptr); LineTo(dc, cx + 5, cy + 5);
                    MoveToEx(dc, cx + 5, cy - 5, nullptr); LineTo(dc, cx - 5, cy + 5);
                }
                SelectObject(dc, oldp);
                DeleteObject(pen);
            }
            SelectObject(dc, old_font);
            EndPaint(h, &ps);
            return 0;
        }
        case WM_SYSCOLORCHANGE: InvalidateRect(h, nullptr, FALSE); return 0;
        case WM_MOUSEWHEEL: {
            const int visible = std::max(1, row.width / row.tab);
            tab_scroll = std::clamp(tab_scroll + (GET_WHEEL_DELTA_WPARAM(wp) < 0 ? 1 : -1),
                                    0, std::max(0, (int)tab_outputs.size() - visible));
            InvalidateRect(h, nullptr, FALSE);
            return 0;
        }
        case WM_LBUTTONDBLCLK: {
            const int b = button_at();
            if (b < 0 && (short)LOWORD(lp) < bar_title_width(h)) {
                PostMessageW(g_wnd, WM_SYSCOMMAND, IsZoomed(g_wnd) ? SC_RESTORE : SC_MAXIMIZE, 0);
                return 0;
            }
            break;
        }
        case WM_LBUTTONDOWN: {
            const int button = button_at();
            if (button >= 0) {
                if (button == 3) PostMessageW(g_wnd, wm_ctrl_toggle, 0, 0);
                else PostMessageW(g_wnd, WM_SYSCOMMAND,
                             button == 0 ? SC_MINIMIZE : button == 1 ? (IsZoomed(g_wnd) ? SC_RESTORE : SC_MAXIMIZE) : SC_CLOSE, 0);
                return 0;
            }
            tab_pressed = hit();
            if (tab_pressed >= 0) {
                tab_origin = {(short)LOWORD(lp), (short)HIWORD(lp)};
                tab_dragging = false;
                SetCapture(h);
                return 0;
            }
            // Anywhere else on the strip - the title text and the empty space next to the tabs -
            // drags the window by hand: the borderless window's NC move loop is a no-op once the
            // native caption is gone, and a silent no-op reads as "the title bar is dead".
            GetCursorPos(&bar_drag_from);
            GetWindowRect(g_wnd, &bar_drag_window);
            bar_dragging = true;
            SetCapture(h);
            return 0;
        }
        case WM_MOUSEMOVE: {
            const bool over_plus = tab_plus_hit(h, strip_width, (short)LOWORD(lp), (short)HIWORD(lp));
            if (over_plus != tab_hover_plus) { tab_hover_plus = over_plus; InvalidateRect(h, nullptr, FALSE); }
            if (bar_dragging) {
                POINT now{};
                GetCursorPos(&now);
                SetWindowPos(g_wnd, nullptr,
                             bar_drag_window.left + (now.x - bar_drag_from.x),
                             bar_drag_window.top + (now.y - bar_drag_from.y),
                             0, 0, SWP_NOSIZE | SWP_NOZORDER | SWP_NOACTIVATE);
                return 0;
            }
            const int over_button = button_at();
            if (over_button != tab_hover_button) { tab_hover_button = over_button; InvalidateRect(h, nullptr, FALSE); }
            const int over = hit();
            if (over != tab_hover_display) {
                tab_hover_display = over;
                InvalidateRect(h, nullptr, FALSE);
                if (over >= 0) { TRACKMOUSEEVENT ev{sizeof(ev), TME_LEAVE, h, 0}; TrackMouseEvent(&ev); }
            }
            if (tab_pressed >= 0 && (std::abs((short)LOWORD(lp) - tab_origin.x) >= GetSystemMetrics(SM_CXDRAG) ||
                std::abs((short)HIWORD(lp) - tab_origin.y) >= GetSystemMetrics(SM_CYDRAG))) {
                tab_dragging = true;
                if (can_detach_display() && !tab_children.count(tab_pressed))
                    move_tab_preview(h, {(short)LOWORD(lp), (short)HIWORD(lp)});
            }
            return 0;
        }
        case WM_LBUTTONUP:
            if (bar_dragging) {
                bar_dragging = false;
                ReleaseCapture();
                return 0;
            } {
            const auto target = tab_pressed;
            if (target < 0) return 0;
            const bool drag = tab_dragging;
            tab_pressed = -1;
            ReleaseCapture();
            POINT p{(short)LOWORD(lp), (short)HIWORD(lp)};
            RECT r{0, 0, row.width, row.height};
            if (drag && !PtInRect(&r, p) && can_detach_display()) {
                ClientToScreen(h, &p);
                if (!detach_display(target, p)) MessageBeep(MB_OK);
            } else if (!drag && hit() == target) {
                activate_display(target);
            }
            InvalidateRect(h, nullptr, FALSE);
            return 0;
        }
        case WM_MOUSELEAVE:
            tab_hover_button = -1; tab_hover_display = -1; tab_hover_plus = false; InvalidateRect(h, nullptr, FALSE); return 0;
        case WM_CAPTURECHANGED: hide_tab_preview(); tab_pressed = -1; InvalidateRect(h, nullptr, FALSE); return 0;
        case WM_DESTROY: hide_tab_preview(); break;
    }
    return DefWindowProcW(h, m, wp, lp);
}

// The strip is painted inside the main window, so its clicks arrive as ordinary client clicks.
// Handle them before they are forwarded to the remote desktop. Everything the native caption
// does has to keep working here: drag, double-click to maximise, right-click system menu, snap
// to the screen edges, and the three window buttons.
static int bar_press_output = -2;    // -2 idle, -1 none, >=0 display id under the press
static POINT bar_press_from{};
static int bar_snap_zone = 0;        // 0 none, 1 top (maximise), 2 left half, 3 right half

static void bar_cancel_drag() {
    bar_dragging = false;
    bar_snap_zone = 0;
    bar_press_output = -2;
}

static RECT bar_work_area(HWND h) {
    RECT work{0, 0, GetSystemMetrics(SM_CXSCREEN), GetSystemMetrics(SM_CYSCREEN)};
    MONITORINFO mi{sizeof(mi)};
    if (GetMonitorInfoW(MonitorFromWindow(h, MONITOR_DEFAULTTONEAREST), &mi)) work = mi.rcWork;
    return work;
}

static void bar_apply_snap(HWND h, int zone) {
    bar_snap_zone = 0;
    if (zone == 1) { ShowWindow(h, SW_MAXIMIZE); return; }
    if (zone < 2) return;
    const RECT work = bar_work_area(h);
    const int w = (work.right - work.left) / 2, ht = work.bottom - work.top;
    if (IsZoomed(h)) ShowWindow(h, SW_RESTORE);
    SetWindowPos(h, nullptr, zone == 2 ? work.left : work.left + w, work.top, w, ht,
                 SWP_NOZORDER | SWP_NOACTIVATE);
}

static void init_tabs(HWND h);

// The strip only knows which displays exist after the host answers /display-tabs. That query
// runs once at startup and can lose the race with the backend, which left the title bar with no
// tabs at all; retry from the timer until it answers.
static void refresh_tabs(HWND h) {
    if (g_control_addr.empty()) return;
    DWORD code = 0;
    std::string body;
    if (!http_get_status(g_control_addr, "/display-tabs", &code, &body) || code != 200) return;
    std::istringstream in(body);
    int current = -1;
    if (!(in >> current) || current < 0 || current >= 64) return;
    std::vector<int> next;
    for (int i; in >> i && i >= 0 && i < 64;)
        if (std::find(next.begin(), next.end(), i) == next.end()) next.push_back(i);
    if (next.empty()) next.push_back(current);
    bool changed = next.size() != tab_outputs.size();
    if (!changed)
        for (int i : next) if (std::find(tab_outputs.begin(), tab_outputs.end(), i) == tab_outputs.end()) { changed = true; break; }
    if (!changed) return;   // keep polling until tab_refresh_until (checked by tabs_ensure)
    tab_outputs = next;
    DWORD label_code = 0;
    std::string labels;
    if (http_get_status(g_control_addr, "/display-labels", &label_code, &labels) && label_code == 200) {
        std::istringstream lines(labels);
        std::string line;
        while (std::getline(lines, line)) {
            const auto eq = line.find('=');
            if (eq == std::string::npos) continue;
            const int index = atoi(line.substr(0, eq).c_str());
            auto name = utf8_to_wide(line.substr(eq + 1));
            if (index >= 0 && index < 64 && !name.empty()) tab_labels[index] = name;
        }
    }
    if (std::find(tab_outputs.begin(), tab_outputs.end(), tab_current) == tab_outputs.end()) tab_current = current;
    if (tab_current >= 0) SetWindowTextW(h, display_title(tab_current).c_str());
    tab_refresh_until = 0;
    printf("display tabs: refreshed, outputs now %d\n", (int)tab_outputs.size());
    fflush(stdout);
    if (tab_bar) InvalidateRect(tab_bar, nullptr, FALSE);
    ctrl_on_display_changed(false);
}

static void start_tab_poll() {
    {
        std::lock_guard<std::mutex> lk(tab_poll_mu);
        if (tab_poll_busy || tab_poll_ready) return;
        tab_poll_busy = true;
    }
    const std::string addr = g_control_addr;
    std::thread([addr]() {
        int current = -1;
        std::vector<int> next;
        std::unordered_map<int, std::wstring> labels;
        std::vector<int> removable;
        DWORD code = 0;
        std::string body;
        if (http_get_status(addr, "/display-tabs", &code, &body) && code == 200) {
            std::istringstream in(body);
            if ((in >> current) && current >= 0 && current < 64) {
                for (int i; in >> i && i >= 0 && i < 64;)
                    if (std::find(next.begin(), next.end(), i) == next.end()) next.push_back(i);
                if (next.empty()) next.push_back(current);
                DWORD label_code = 0;
                std::string lines_text;
                if (http_get_status(addr, "/display-labels", &label_code, &lines_text) && label_code == 200) {
                    std::istringstream lines(lines_text);
                    std::string line;
                    while (std::getline(lines, line)) {
                        const auto eq = line.find('=');
                        if (eq == std::string::npos) continue;
                        const int index = atoi(line.substr(0, eq).c_str());
                        auto name = utf8_to_wide(line.substr(eq + 1));
                        if (index >= 0 && index < 64 && !name.empty()) labels[index] = name;
                    }
                }
                DWORD rem_code = 0;
                std::string rem_text;
                if (http_get_status(addr, "/display-removable", &rem_code, &rem_text) && rem_code == 200) {
                    std::istringstream rs(rem_text);
                    for (int o; rs >> o && o >= 0 && o < 64;)
                        if (std::find(removable.begin(), removable.end(), o) == removable.end()) removable.push_back(o);
                }
            }
        }
        std::lock_guard<std::mutex> lk(tab_poll_mu);
        tab_poll_current = current;
        tab_poll_next = next;
        tab_poll_labels = labels;
        tab_poll_removable = removable;
        tab_poll_ready = !next.empty();
        tab_poll_busy = false;
    }).detach();
}

static void apply_tab_poll(HWND h) {
    int current = -1;
    std::vector<int> next;
    std::unordered_map<int, std::wstring> labels;
    std::vector<int> removable;
    {
        std::lock_guard<std::mutex> lk(tab_poll_mu);
        if (!tab_poll_ready) return;
        current = tab_poll_current;
        next = tab_poll_next;
        labels = tab_poll_labels;
        removable = tab_poll_removable;
        tab_poll_ready = false;
    }
    if (labels.empty() && next.empty()) return;
    bool changed = next.size() != tab_outputs.size();
    if (!changed)
        for (int i : next) if (std::find(tab_outputs.begin(), tab_outputs.end(), i) == tab_outputs.end()) { changed = true; break; }
    const bool current_changed = current >= 0 && current != tab_current &&
        std::find(next.begin(), next.end(), current) != next.end();
    if (current_changed) changed = true;
    if (!changed) {
        // Output index and count can stay the same while the display behind that index
        // changes (virtual screen replaced by the restored physical screen). Compare labels.
        for (int i : next) {
            auto it = labels.find(i);
            if (it == labels.end()) continue;
            auto old = tab_labels.find(i);
            if (old == tab_labels.end() || old->second != it->second) { changed = true; break; }
        }
    }
    if (!changed && removable != tab_removable) changed = true;
    if (!changed) return;
    auto in_list = [](const std::vector<int>& v, int x) {
        return std::find(v.begin(), v.end(), x) != v.end();
    };
    const bool old_any_virtual = !tab_removable.empty();
    const bool old_current_virtual = tab_current >= 0 && in_list(tab_removable, tab_current);
    const int old_current = tab_current;
    tab_outputs = next;
    for (const auto& entry : labels) tab_labels[entry.first] = entry.second;
    tab_removable = removable;
    if (std::find(tab_outputs.begin(), tab_outputs.end(), tab_current) == tab_outputs.end()) tab_current = current;
    else if (current >= 0) tab_current = current;
    const bool new_any_virtual = !tab_removable.empty();
    const bool new_current_virtual = tab_current >= 0 && in_list(tab_removable, tab_current);
    const bool virtual_removed = (old_any_virtual && !new_any_virtual) || (old_current_virtual && !new_current_virtual);
    const bool switched_to_physical = (current_changed || (old_current >= 0 && old_current != tab_current)) && !new_current_virtual;
    if (tab_current >= 0) SetWindowTextW(h, display_title(tab_current).c_str());
    tab_refresh_until = 0;
    printf("display tabs: refreshed, outputs now %d\n", (int)tab_outputs.size());
    fflush(stdout);
    if (tab_bar) InvalidateRect(tab_bar, nullptr, FALSE);
    ctrl_on_display_changed(virtual_removed || switched_to_physical);
}

static void tabs_ensure(HWND h) {
    apply_tab_poll(h);
    if (!tab_outputs.empty() && tab_refresh_until && GetTickCount() < tab_refresh_until) start_tab_poll();
    else if (tab_refresh_until && GetTickCount() >= tab_refresh_until) tab_refresh_until = 0;
    if (!tab_outputs.empty() || g_fullscreen) return;
    static DWORD last = 0;
    static int tries = 0;
    const DWORD now = GetTickCount();
    if (last && now - last < 700) return;
    last = now;
    init_tabs(h);
    if (tab_outputs.empty() && ++tries >= 6) {
        // A single-display host has no /display-tabs to answer: fall back to one strip entry so
        // the caption still names the display instead of showing the bare app title.
        tab_current = tab_current < 0 ? 0 : tab_current;
        tab_outputs.push_back(tab_current);
        SetWindowTextW(h, display_title(tab_current).c_str());
        InvalidateRect(h, nullptr, FALSE);
    }
}


static bool bar_mouse(HWND h, UINT m, LPARAM lp) {
    if (g_fullscreen) return false;
    if (tab_outputs.empty()) {
        // Retry once, never per mouse message: init_tabs talks HTTP to the host and blocking the
        // message loop here would freeze the window.
        static bool retried = false;
        if (!retried) { retried = true; init_tabs(g_wnd); }
    }
    if (tab_height() <= 0) return false;
    const int x = (short)LOWORD(lp), y = (short)HIWORD(lp);
    RECT cr{};
    GetClientRect(h, &cr);

    // The strip is the caption, so it carries the frame bands too: a press on its own top /
    // left / right edge hands over to the system resize loop instead of starting a window drag.
    const int band = GetSystemMetrics(SM_CXSIZEFRAME) + GetSystemMetrics(SM_CXPADDEDBORDER);
    if (!IsZoomed(g_wnd) && cr.right > band * 2) {
        const bool left = x < band, right = x >= cr.right - band, top = y < band;
        const LRESULT resize = top && left ? HTTOPLEFT : top && right ? HTTOPRIGHT : top ? HTTOP
                               : left ? HTLEFT : right ? HTRIGHT : 0;
        if (resize && m == WM_LBUTTONDOWN) {
            POINT pt{x, y};
            ClientToScreen(h, &pt);
            ReleaseCapture();
            PostMessageW(g_wnd, WM_NCLBUTTONDOWN, (WPARAM)resize, MAKELPARAM(pt.x, pt.y));
            return true;
        }
        if (resize && m == WM_MOUSEMOVE) return true;   // the cursor comes from WM_SETCURSOR
    }
    if (m == WM_MOUSEMOVE) {
        if (bar_dragging) {
            if (!(GetKeyState(VK_LBUTTON) & 0x8000)) {   // release was lost (e.g. fast drag): stop now
                bar_cancel_drag();
                if (GetCapture() == h) ReleaseCapture();
                return y < tab_height();
            }
            POINT now{};
            GetCursorPos(&now);
            SetWindowPos(h, nullptr,
                         bar_drag_window.left + (now.x - bar_drag_from.x),
                         bar_drag_window.top + (now.y - bar_drag_from.y),
                         0, 0, SWP_NOSIZE | SWP_NOZORDER | SWP_NOACTIVATE);
            const RECT work = bar_work_area(h);
            bar_snap_zone = now.y <= work.top + 2 ? 1
                          : now.x <= work.left + 2 ? 2
                          : now.x >= work.right - 3 ? 3 : 0;
            return true;
        }
        return y < tab_height();   // swallow hover over the strip, never forward it
    }
    if (m == WM_LBUTTONUP) {
        if (bar_dragging) {
            // Fast drags can release before the last WM_MOUSEMOVE is delivered; apply
            // the release cursor position so the window ends exactly under the pointer.
            POINT now{};
            if (GetCursorPos(&now)) {
                SetWindowPos(h, nullptr,
                             bar_drag_window.left + (now.x - bar_drag_from.x),
                             bar_drag_window.top + (now.y - bar_drag_from.y),
                             0, 0, SWP_NOSIZE | SWP_NOZORDER | SWP_NOACTIVATE);
                const RECT work = bar_work_area(h);
                bar_snap_zone = now.y <= work.top + 2 ? 1
                              : now.x <= work.left + 2 ? 2
                              : now.x >= work.right - 3 ? 3 : 0;
            }
            bar_dragging = false;
            ReleaseCapture();
            if (bar_snap_zone) bar_apply_snap(h, bar_snap_zone);
            return true;
        }
        if (bar_press_output >= 0) {
            const int out = bar_press_output;
            bar_press_output = -2;
            ReleaseCapture();
            POINT pt{x, y};
            ClientToScreen(h, &pt);
            RECT wr{};
            GetWindowRect(h, &wr);
            // Dropping a display tab outside the window pulls that display out into its own
            // window; inside the window it is just a switch.
            if (!PtInRect(&wr, pt)) detach_display(out, pt);
            else activate_display(out);
            return true;
        }
        return y < tab_height();
    }
    if (m == WM_RBUTTONDOWN) {
        if (y >= tab_height()) return false;
        int hit_output = -1;
        {
            RECT bar_rect{};
            GetClientRect(tab_bar ? tab_bar : h, &bar_rect);
            const int strip_w = bar_rect.right;
            const int title_w = bar_title_width(h);
            const int tabs_right = std::max(title_w, strip_w - bar_buttons_width(h));
            const int tab_w = display_px(h, 140);
            if (x >= title_w && x < tabs_right && tab_w > 0) {
                const size_t i = size_t((x - title_w) / tab_w + tab_scroll);
                if (i < tab_outputs.size()) hit_output = tab_outputs[i];
            }
        }
        // Only tabs backed by our Parsec VDD are removable. Other virtual drivers
        // (Virtual Display Driver, GameViewer, ToDesk) are persistent host screens:
        // right-clicking them must not delete someone else's display.
        if (hit_output < 0 || !is_removable_tab(hit_output)) return true;
        POINT pt{x, y};
        ClientToScreen(h, &pt);
        HMENU menu = CreatePopupMenu();
        if (menu) {
            AppendMenuW(menu, MF_STRING, 1, L"删除虚拟屏");
            const int cmd = TrackPopupMenu(menu, TPM_RETURNCMD | TPM_RIGHTBUTTON, pt.x, pt.y, 0, h, nullptr);
            DestroyMenu(menu);
            if (cmd == 1 && !g_control_addr.empty()) {
                const std::string addr = g_control_addr;
                const int vdd_index = virtual_tab_ordinal(hit_output);
                const int out_index = hit_output;
                tab_refresh_until = GetTickCount() + 25000;
                std::thread([addr, vdd_index, out_index]() {
                    DWORD code = 0;
                    std::string reply;
                    const std::string path = "/virtual-display?action=remove&index=" + std::to_string(vdd_index) +
                                             "&output=" + std::to_string(out_index);
                    if (http_get_status(addr, path, &code, &reply) && code == 200
                        && (reply.find("\"ok\": true") != std::string::npos || reply.find("\"ok\":true") != std::string::npos)) {
                        tab_refresh_until = GetTickCount() + 25000;
                        printf("display tabs: remove virtual display started index=%d\n", vdd_index);
                    } else {
                        printf("display tabs: remove virtual display failed (http %lu) %s\n", (unsigned long)code, reply.c_str());
                    }
                    fflush(stdout);
                }).detach();
            }
        }
        return true;
    }
    if (m != WM_LBUTTONDOWN) return y < tab_height();
    if (y >= tab_height()) return false;
    // Double-click the caption toggles maximise. Done by hand: the doubled message only
    // arrives when the window class has CS_DBLCLKS and nothing in between swallows it.
    {
        static DWORD last_tick = 0;
        static POINT last_pt{};
        const DWORD now = GetTickCount();
        if (last_tick && now - last_tick <= GetDoubleClickTime() &&
            abs(x - last_pt.x) <= 4 && abs(y - last_pt.y) <= 4) {
            last_tick = 0;
            if (!IsZoomed(h)) ShowWindow(h, SW_MAXIMIZE);
            else ShowWindow(h, SW_RESTORE);
            return true;
        }
        last_tick = now;
        last_pt = {x, y};
    }
    for (int i = 0; i < bar_button_count; i++) {
        RECT b = bar_button_rect(h, cr.right, i);
        if (x >= b.left && x < b.right) {
            if (i == 3) PostMessageW(h, wm_ctrl_toggle, 0, 0);
            else PostMessageW(h, WM_SYSCOMMAND,
                         i == 0 ? SC_MINIMIZE : i == 1 ? (IsZoomed(h) ? SC_RESTORE : SC_MAXIMIZE) : SC_CLOSE, 0);
            return true;
        }
    }
    if (tab_plus_hit(h, cr.right, x, y)) {
        if (!g_control_addr.empty()) {
            const std::string addr = g_control_addr;
            tab_refresh_until = GetTickCount() + 25000;
            std::thread([addr]() {
                DWORD code = 0;
                std::string reply;
                if (http_get_status(addr, "/virtual-display?action=add", &code, &reply) && code == 200
                    && (reply.find("\"ok\": true") != std::string::npos || reply.find("\"ok\":true") != std::string::npos)) {
                    // Do not re-arm after the UI poll already saw the new display and cleared it.
                    tab_refresh_until = GetTickCount() + 25000;
                    printf("display tabs: add virtual display started\n");
                } else {
                    printf("display tabs: add virtual display failed (http %lu) %s\n", (unsigned long)code, reply.c_str());
                }
                fflush(stdout);
            }).detach();
        }
        return true;
    }
    const int title_w = bar_title_width(h), tab_w = display_px(h, 140);
    int tx = title_w;
    for (size_t i = 0; i < tab_outputs.size(); i++, tx += tab_w) {
        if (x < tx || x >= tx + tab_w) continue;
        bar_press_output = tab_outputs[i];
        bar_press_from = {x, y};
        SetCapture(h);
        return true;
    }
    // Empty strip space or the title text: drag the window by hand. The old HTCAPTION path
    // relied on DefWindowProc's caption move loop, which does nothing on a caption-less popup,
    // so the strip looked dead.
    // Anchor at the press point reported by the mouse-down message, not at the cursor
    // position when this message is processed: if the UI thread is busy (fast drag), the
    // cursor has already moved and using it made the window lag far behind / feel stuck.
    POINT down_pt{(short)LOWORD(lp), (short)HIWORD(lp)};
    ClientToScreen(h, &down_pt);
    bar_drag_from = down_pt;
    // Let the native move loop handle the drag: it tracks the cursor at hardware rate,
    // independent of the video present loop, so fast drags cannot queue up and freeze.
    ReleaseCapture();
    SendMessageW(h, WM_NCLBUTTONDOWN, HTCAPTION, MAKELPARAM(down_pt.x, down_pt.y));
    return true;
}

static void layout_tabs() {
    if (!tab_bar) return;
    if (g_fullscreen) { ShowWindow(tab_bar, SW_HIDE); return; }
    const auto row = display_row(g_wnd);
    const int visible = std::max(1, row.width / row.tab);
    tab_scroll = std::clamp(tab_scroll, 0, std::max(0, (int)tab_outputs.size() - visible));
    // 1 px inside the window: the frame band (and the black hairline the viewer paints on the
    // client edge) stays outside the strip, so the border runs all the way round and the top
    // edge still resizes.
    SetWindowPos(tab_bar, nullptr, 1, 1, std::max(1, row.width - 2), std::max(1, row.height - 1),
                 SWP_NOACTIVATE | SWP_NOZORDER | SWP_SHOWWINDOW);
    InvalidateRect(tab_bar, nullptr, FALSE);
}

static void init_tabs(HWND h) {
    // The strip is the window's title bar now, so it exists even for a single display.
    if (g_opt.output >= 0) {
        tab_current = g_opt.output;
        SetWindowTextW(h, display_title(tab_current).c_str());
    } else if (!g_control_addr.empty() && !(g_opt.udp.empty() && g_opt.url.empty())) {
        DWORD code = 0;
        std::string body;
        if (http_get_status(g_control_addr, "/display-tabs", &code, &body) && code == 200) {
            std::istringstream in(body);
            int current;
            if ((in >> current) && current >= 0 && current < 64) {
                tab_current = current;
                SetWindowTextW(h, display_title(tab_current).c_str());
                for (int i; in >> i && i >= 0 && i < 64;)
                    if (std::find(tab_outputs.begin(), tab_outputs.end(), i) == tab_outputs.end()) tab_outputs.push_back(i);
            }
        }
    }
    if (!tab_outputs.empty() && !g_control_addr.empty()) {
        DWORD label_code = 0;
        std::string body;
        if (http_get_status(g_control_addr, "/display-labels", &label_code, &body) && label_code == 200) {
            std::istringstream lines(body);
            std::string line;
            while (std::getline(lines, line)) {
                const auto eq = line.find('=');
                if (eq == std::string::npos) continue;
                const int index = atoi(line.substr(0, eq).c_str());
                auto name = utf8_to_wide(line.substr(eq + 1));
                if (index >= 0 && index < 64 && !name.empty()) tab_labels[index] = name;
            }
        }
    }
    // A host that answers nothing (single display, or /display-tabs unavailable) still gets one
    // strip entry, so the caption names the display instead of showing the bare app title.
    if (tab_outputs.empty()) {
        tab_current = tab_current < 0 ? 0 : tab_current;
        tab_outputs.push_back(tab_current);
    }
    // A session opens on the host's primary screen, whichever number that display happens to be.
    if (!g_control_addr.empty() && tab_outputs.size() > 1) {
        DWORD pcode = 0;
        std::string pbody;
        if (http_get_status(g_control_addr, "/display-primary", &pcode, &pbody) && pcode == 200) {
            const int primary = atoi(pbody.c_str());
            if (primary != tab_current && std::find(tab_outputs.begin(), tab_outputs.end(), primary) != tab_outputs.end()) {
                tab_current = primary;
                select_display(primary);
            }
        }
    }
    if (tab_current >= 0) SetWindowTextW(h, display_title(tab_current).c_str());
    if (tab_outputs.size() > 1) add_display_menu(h);
    WNDCLASSW wc{};
    wc.lpfnWndProc = TabProc; wc.hInstance = GetModuleHandleW(nullptr);
    wc.hCursor = LoadCursor(nullptr, IDC_ARROW); wc.lpszClassName = L"RTCDisplayTabs";
    wc.style = CS_DBLCLKS;   // double-click on the strip maximises / restores
    if (RegisterClassW(&wc)) {
        tab_bar = CreateWindowExW(0, wc.lpszClassName, L"屏幕", WS_CHILD,
                                 0, 0, 1, display_px(h, tab_height_dip), h, nullptr, wc.hInstance, nullptr);
        layout_tabs();
    }
    SetTimer(h, tab_timer, 350, nullptr);
}

static void end_tabs(HWND h) {
    KillTimer(h, tab_timer);
    tab_bar = nullptr;
    // The native system menu owns its submenus. The child watchers also use the
    // dock PID; they quit when this process ends, independently of these handles.
    display_select_menu = display_detach_menu = nullptr;
    for (auto& item : tab_children) CloseHandle(item.second);
    tab_children.clear();
}
