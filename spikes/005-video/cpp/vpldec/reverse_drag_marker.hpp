#pragma once
#include "reverse_drag_viewer.hpp"
#include <algorithm>

namespace reverse_viewer {
class Marker {
    HWND hwnd_{};
    RECT bounds_{};
    Candidate candidate_;
    std::vector<std::wstring> lines_;
    LONG line_height_{};
    bool armed_{}, painted_{}, invalid_{}, confirmed_{};
    static constexpr int pad = 12;
    static constexpr const wchar_t* klass = L"RtcReversePinnedTarget";
    static bool measure(HDC dc, const std::wstring& line, SIZE& size) {
        // Reject invisible format/control characters and glyph fallback rather
        // than showing a name that cannot be distinguished from another one.
        for (auto c : line) {
            if (c < 0x20 || (c >= 0x7f && c <= 0x9f) || c == 0xad || c == 0x34f ||
                (c >= 0x600 && c <= 0x605) || c == 0x61c || c == 0x6dd || c == 0x70f ||
                (c >= 0x890 && c <= 0x891) || c == 0x8e2 || (c >= 0x115f && c <= 0x1160) ||
                (c >= 0x17b4 && c <= 0x17b5) || (c >= 0x180b && c <= 0x180f) ||
                (c >= 0x200b && c <= 0x200f) || (c >= 0x2028 && c <= 0x202e) ||
                (c >= 0x2060 && c <= 0x206f) || c == 0x3164 || (c >= 0xd800 && c <= 0xdfff) ||
                (c >= 0xfe00 && c <= 0xfe0f) || c == 0xfeff || c == 0xffa0 ||
                (c >= 0xfff0 && c <= 0xfffb)) return false;
        }
        std::vector<WORD> glyphs(line.size());
        const int n = int(line.size());
        return n && GetGlyphIndicesW(dc, line.data(), n, glyphs.data(), GGI_MARK_NONEXISTING_GLYPHS) == DWORD(n) &&
               std::find(glyphs.begin(), glyphs.end(), WORD(0xffff)) == glyphs.end() &&
               GetTextExtentPoint32W(dc, line.data(), n, &size);
    }

    bool draw(HDC dst) const {
        const int w = bounds_.right - bounds_.left, h = bounds_.bottom - bounds_.top;
        HDC mem = CreateCompatibleDC(nullptr);
        if (!mem || !dst) { if (mem) DeleteDC(mem); return false; }
        BITMAPINFO bi{};
        bi.bmiHeader = {sizeof(BITMAPINFOHEADER), w, -h, 1, 32, BI_RGB};
        void* pixels{};
        HBITMAP bmp = CreateDIBSection(nullptr, &bi, DIB_RGB_COLORS, &pixels, nullptr, 0);
        HGDIOBJ old = bmp ? SelectObject(mem, bmp) : nullptr;
        bool good = false;
        if (old) {
            RECT panel{0, 0, w, h};
            good = SelectObject(mem, GetStockObject(DEFAULT_GUI_FONT)) && SetBkMode(mem, TRANSPARENT) &&
                   SetTextColor(mem, GetSysColor(COLOR_INFOTEXT)) != CLR_INVALID &&
                   FillRect(mem, &panel, GetSysColorBrush(COLOR_INFOBK)) &&
                   FrameRect(mem, &panel, GetSysColorBrush(COLOR_INFOTEXT));
            LONG y = pad;
            for (const auto& line : lines_) {
                if (!good || !TextOutW(mem, pad, y, line.data(), int(line.size()))) { good = false; break; }
                y += line_height_;
            }
            good = good && BitBlt(dst, 0, 0, w, h, mem, 0, 0, SRCCOPY);
            SelectObject(mem, old);
        }
        if (bmp) DeleteObject(bmp);
        DeleteDC(mem);
        return good;
    }

    static LRESULT CALLBACK proc(HWND h, UINT m, WPARAM w, LPARAM l) {
        auto self = reinterpret_cast<Marker*>(GetWindowLongPtrW(h, GWLP_USERDATA));
        if (m == WM_NCCREATE) {
            self = static_cast<Marker*>(reinterpret_cast<CREATESTRUCTW*>(l)->lpCreateParams);
            SetWindowLongPtrW(h, GWLP_USERDATA, reinterpret_cast<LONG_PTR>(self));
        }
        if (!self) return DefWindowProcW(h, m, w, l);
        switch (m) {
            case WM_MOUSEACTIVATE: return MA_NOACTIVATE;
            case WM_PAINT: {
                PAINTSTRUCT ps{};
                BeginPaint(h, &ps);
                // Paint the whole panel, even when only a stripe is dirty.
                auto dc = GetDC(h);
                self->painted_ = self->draw(dc);
                if (dc) ReleaseDC(h, dc);
                EndPaint(h, &ps);
                if (!self->painted_) self->invalid_ = true;
                return 0;
            }
            case WM_SHOWWINDOW:
                if (self->armed_ && !w) self->invalid_ = true;
                break;
            case WM_WINDOWPOSCHANGED: {
                RECT r{};
                if (self->armed_ && (!GetWindowRect(h, &r) || !EqualRect(&r, &self->bounds_) ||
                    (reinterpret_cast<WINDOWPOS*>(l)->flags & SWP_HIDEWINDOW))) self->invalid_ = true;
                break;
            }
            case WM_NCDESTROY:
                self->hwnd_ = nullptr;
                self->invalid_ = true;
                break;
        }
        return DefWindowProcW(h, m, w, l);
    }

    bool uncovered() const {
        MONITORINFO mi{sizeof mi};
        RECT intersection{};
        if (!GetMonitorInfoW(MonitorFromRect(&bounds_, MONITOR_DEFAULTTONULL), &mi) ||
            !IntersectRect(&intersection, &bounds_, &mi.rcWork) || !EqualRect(&intersection, &bounds_)) return false;
        // The one-point hit test skips disabled windows. Also reject any
        // overlap above the marker, even from a shaped or transparent window.
        auto win = GetTopWindow(nullptr);
        for (unsigned i = 0; win && i < 4096; ++i, win = GetWindow(win, GW_HWNDNEXT)) {
            if (win == hwnd_) return true;
            if (!IsWindowVisible(win) || IsIconic(win)) continue;
            RECT r{};
            if (!GetWindowRect(win, &r) || IntersectRect(&intersection, &r, &bounds_)) return false;
        }
        return false;
    }
    bool eligible(uint64_t now, POINT point, const Candidate& active) const {
        return matches(active) && live(now) && painted_ && PtInRect(&bounds_, point) &&
               WindowFromPoint(point) == hwnd_ && uncovered();
    }

public:
    bool arm(HWND viewer, POINT point, Candidate candidate, const std::vector<Entry>& entries) {
        if (armed_ || entries.empty()) return false;
        auto instance = GetModuleHandleW(nullptr);
        WNDCLASSW wc{};
        wc.hInstance = instance;
        wc.lpszClassName = klass;
        wc.lpfnWndProc = proc;
        wc.hCursor = LoadCursorW(nullptr, MAKEINTRESOURCEW(32512));
        if (!RegisterClassW(&wc) && GetLastError() != ERROR_CLASS_ALREADY_EXISTS) return false;
        auto dc = CreateCompatibleDC(nullptr);
        if (!dc) return false;
        lines_ = {L"Copy these files:"};
        for (const auto& entry : entries) lines_.push_back(entry.name);
        lines_.push_back(L"To this folder:");
        lines_.push_back(candidate.path);
        lines_.push_back(L"Press Enter while holding the button here, then release here.");
        bool measured = SelectObject(dc, GetStockObject(DEFAULT_GUI_FONT)) != nullptr;
        LONG widest = 0;
        line_height_ = 0;
        for (const auto& line : lines_) {
            SIZE size{};
            if (!measured || !measure(dc, line, size)) { measured = false; break; }
            widest = (std::max)(widest, size.cx);
            line_height_ = (std::max)(line_height_, size.cy + 4);
        }
        DeleteDC(dc);
        MONITORINFO mi{sizeof mi};
        if (!measured || !GetMonitorInfoW(MonitorFromPoint(point, MONITOR_DEFAULTTONULL), &mi) ||
            !PtInRect(&mi.rcWork, point)) return false;
        const LONG width = widest + 2 * pad;
        const LONG height = LONG(lines_.size()) * line_height_ + 2 * pad;
        if (width > mi.rcWork.right - mi.rcWork.left || height > mi.rcWork.bottom - mi.rcWork.top) return false;
        const LONG x = std::clamp(point.x - width / 2, mi.rcWork.left, mi.rcWork.right - width);
        const LONG y = std::clamp(point.y - height / 2, mi.rcWork.top, mi.rcWork.bottom - height);
        bounds_ = {x, y, x + width, y + height};
        candidate_ = std::move(candidate);
        invalid_ = painted_ = confirmed_ = false;
        hwnd_ = CreateWindowExW(WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE | WS_EX_TOPMOST, klass, L"", WS_POPUP,
                               x, y, width, height, viewer, nullptr, instance, this);
        if (!hwnd_) return false;
        armed_ = true;
        ShowWindow(hwnd_, SW_SHOWNOACTIVATE);
        return true;
    }

    bool live(uint64_t now) const {
        RECT actual{};
        return hwnd_ && !invalid_ && now < candidate_.deadline && IsWindowVisible(hwnd_) &&
               GetWindowRect(hwnd_, &actual) && EqualRect(&actual, &bounds_);
    }
    bool matches(const Candidate& active) const {
        return active.nonce == candidate_.nonce && active.path == candidate_.path && active.deadline == candidate_.deadline;
    }
    void confirm(uint64_t now, POINT point, const Candidate& active) {
        confirmed_ = eligible(now, point, active);
    }
    bool accept(uint64_t now, POINT point, const Candidate& active, Nonce& nonce) {
        if (!confirmed_ || !eligible(now, point, active)) return false;
        nonce = candidate_.nonce;
        return DestroyWindow(hwnd_) != FALSE;
    }
    bool armed() const { return armed_; }  // Terminal even if the HWND was destroyed.
    void clear() {
        armed_ = false;
        if (hwnd_) DestroyWindow(hwnd_);
        candidate_ = {};
        lines_.clear();
    }
};
} // namespace reverse_viewer
