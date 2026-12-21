#pragma once
#include <windows.h>
#include <windowsx.h>
#include <cstdint>
#include <string>
#include <utility>
#include <vector>

struct Binding {
    std::uint64_t generation, volume, file;
    std::wstring label;
    bool operator==(const Binding&) const = default;
};
struct Receipt {
    Binding binding;
    HWND hwnd;
    POINT screen;
};

// Single desktop thread. Each arm creates a new HWND with an immutable binding.
class Overlay {
    static constexpr wchar_t name[] = L"RTCReverseDropOverlay";
    HWND hwnd_{};
    Binding binding_{};
    std::uint64_t last_generation_{};

    static LRESULT CALLBACK proc(HWND hwnd, UINT msg, WPARAM wp, LPARAM lp) {
        if (msg == WM_NCCREATE) {
            const auto* create = reinterpret_cast<CREATESTRUCTW*>(lp);
            auto* self = static_cast<Overlay*>(create->lpCreateParams);
            SetWindowLongPtrW(hwnd, GWLP_USERDATA, reinterpret_cast<LONG_PTR>(self));
            self->hwnd_ = hwnd;
        }
        auto* self = reinterpret_cast<Overlay*>(GetWindowLongPtrW(hwnd, GWLP_USERDATA));
        if (!self || self->hwnd_ != hwnd) return DefWindowProcW(hwnd, msg, wp, lp);
        switch (msg) {
        case WM_MOUSEACTIVATE: return MA_NOACTIVATE;
        case WM_ERASEBKGND: return 1;
        case WM_PAINT: self->paint(hwnd); return 0;
        case WM_LBUTTONUP:
#ifndef OVERLAY_BASELINE
            self->release(hwnd, POINT{GET_X_LPARAM(lp), GET_Y_LPARAM(lp)});
#endif
            return 0;
        case WM_CANCELMODE:
        case WM_CLOSE: DestroyWindow(hwnd); return 0;
        case WM_NCDESTROY:
            SetWindowLongPtrW(hwnd, GWLP_USERDATA, 0);
            self->hwnd_ = nullptr;
            break;
        }
        return DefWindowProcW(hwnd, msg, wp, lp);
    }

    void release(HWND hwnd, POINT point) {
        RECT client{};
        if (!shown(hwnd) || pixels.empty() || !GetClientRect(hwnd, &client) || !PtInRect(&client, point) ||
            !ClientToScreen(hwnd, &point)) return;
        const Receipt receipt{binding_, hwnd, point};
        if (DestroyWindow(hwnd)) receipts.push_back(receipt);
    }

    void paint(HWND hwnd) {
        PAINTSTRUCT ps{};
        const auto dc = BeginPaint(hwnd, &ps);
#ifndef OVERLAY_BASELINE
        if (dc) {
            RECT client{};
            if (GetClientRect(hwnd, &client)) render(dc, client);
        }
#else
        (void)dc;
#endif
        EndPaint(hwnd, &ps);
    }

    void render(HDC dc, RECT client) {
        const auto w = client.right, h = client.bottom;
        BITMAPINFO bmi{};
        bmi.bmiHeader.biSize = sizeof(BITMAPINFOHEADER);
        bmi.bmiHeader.biWidth = w;
        bmi.bmiHeader.biHeight = -h;
        bmi.bmiHeader.biPlanes = 1;
        bmi.bmiHeader.biBitCount = 32;
        void* bits = nullptr;
        const auto surface = CreateDIBSection(dc, &bmi, DIB_RGB_COLORS, &bits, nullptr, 0);
        const auto mem = CreateCompatibleDC(dc);
        if (surface && mem) {
            const auto previous = SelectObject(mem, surface);
            if (previous && previous != HGDI_ERROR) {
                const auto fill = [&](const RECT& rect, COLORREF rgb) {
                    SetDCBrushColor(mem, rgb);
                    return FillRect(mem, &rect, static_cast<HBRUSH>(GetStockObject(DC_BRUSH))) != 0;
                };
                const RECT interior{3, 3, w - 3, h - 3};
                const bool fill_ok = fill(client, RGB(75, 196, 255)) && fill(interior, RGB(22, 43, 69));
                SelectObject(mem, GetStockObject(SYSTEM_FIXED_FONT));
                SetBkMode(mem, TRANSPARENT);
                SetTextColor(mem, RGB(255, 255, 255));
                RECT title{12, 7, w - 12, 32}, label{12, 33, w - 12, h - 6};
                constexpr auto flags = DT_SINGLELINE | DT_VCENTER | DT_NOPREFIX | DT_END_ELLIPSIS;
                const bool text_ok = DrawTextW(mem, L"Drop here to copy into:", -1, &title, flags) &&
                                     DrawTextW(mem, binding_.label.c_str(), -1, &label, flags);
                if (fill_ok && text_ok && GdiFlush()) {
                    const auto* pixel = static_cast<const DWORD*>(bits);
                    pixels.assign(pixel, pixel + w * h);
                    if (!BitBlt(dc, 0, 0, w, h, mem, 0, 0, SRCCOPY)) blit_error = GetLastError();
                    else if (!GdiFlush()) blit_error = ERROR_GEN_FAILURE;
                    else blit_error = ERROR_SUCCESS;
                }
                SelectObject(mem, previous);
            }
        }
        if (mem) DeleteDC(mem);
        if (surface) DeleteObject(surface);
    }

public:
    std::vector<Receipt> receipts;
    // Fixture observations from WM_PAINT's real GDI draw, before any presentation.
    std::vector<DWORD> pixels;
    DWORD blit_error{ERROR_NOT_READY};
    Overlay() = default;
    Overlay(const Overlay&) = delete;
    Overlay& operator=(const Overlay&) = delete;
    ~Overlay() { if (hwnd_) DestroyWindow(hwnd_); }

    HWND active() const { return hwnd_; }
    // On a private noninteractive station IsWindowVisible also considers the
    // invisible desktop ancestor. We only want the popup's own show state.
    static bool shown(HWND hwnd) { return (GetWindowLongPtrW(hwnd, GWL_STYLE) & WS_VISIBLE) != 0; }
    bool register_class() const {
        WNDCLASSW wc{};
        wc.lpfnWndProc = proc;
        wc.hInstance = GetModuleHandleW(nullptr);
        wc.lpszClassName = name;
        return RegisterClassW(&wc) != 0;
    }
    HWND arm(const RECT& bounds, Binding binding) {
        if (hwnd_ && !DestroyWindow(hwnd_)) return nullptr;
        const auto w = static_cast<long long>(bounds.right) - bounds.left;
        const auto h = static_cast<long long>(bounds.bottom) - bounds.top;
        if (binding.generation <= last_generation_ || !binding.file || binding.label.empty() ||
            w < 240 || w > 1024 || h < 60 || h > 160) return nullptr;
        pixels.clear();
        blit_error = ERROR_NOT_READY;
        last_generation_ = binding.generation;
        binding_ = std::move(binding);
        const auto hwnd = CreateWindowExW(WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW, name, L"Drop target",
                                         WS_POPUP, bounds.left, bounds.top, static_cast<int>(w), static_cast<int>(h),
                                         nullptr, nullptr, GetModuleHandleW(nullptr), this);
        if (!hwnd) return nullptr;
        if (!SetWindowPos(hwnd, HWND_TOPMOST, 0, 0, 0, 0,
                          SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE | SWP_SHOWWINDOW)) {
            DestroyWindow(hwnd);
            return nullptr;
        }
        // Force the native paint path: a desktop that cannot be displayed may
        // not synthesize a low-priority WM_PAINT for invalidated windows.
        RedrawWindow(hwnd, nullptr, nullptr, RDW_INVALIDATE | RDW_UPDATENOW);
        return hwnd;
    }
};
