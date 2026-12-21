#include <windows.h>
#include <windowsx.h>
#include <algorithm>
#include <cstdint>
#include <filesystem>
#include <fstream>
#include <iostream>
#include <string>
#include <string_view>
#include <vector>
#include "overlay_window.h"

namespace {
bool check(bool ok, const char* what) {
    std::cout << (ok ? "PASS " : "FAIL ") << what << std::endl;
    return ok;
}
void pump() {
    MSG msg{};
    while (PeekMessageW(&msg, nullptr, 0, 0, PM_REMOVE)) DispatchMessageW(&msg);
}
bool post(HWND hwnd, UINT msg = WM_LBUTTONUP, int x = 20, int y = 12) {
    return PostMessageW(hwnd, msg, 0, MAKELPARAM(x, y)) != FALSE;
}
int other_ups = 0;
int capture_changes = 0;
HWND next_capture = nullptr;
HWND capture_at_notification = nullptr;
LRESULT CALLBACK other_proc(HWND hwnd, UINT msg, WPARAM wp, LPARAM lp) {
    if (msg == WM_LBUTTONUP) ++other_ups;
    if (msg == WM_CAPTURECHANGED) {
        ++capture_changes;
        next_capture = reinterpret_cast<HWND>(lp);
        capture_at_notification = GetCapture();
    }
    return DefWindowProcW(hwnd, msg, wp, lp);
}

struct Pin {
    HANDLE handle;
    explicit Pin(const std::filesystem::path& path)
        : handle(CreateFileW(path.c_str(), FILE_READ_ATTRIBUTES, FILE_SHARE_READ | FILE_SHARE_WRITE,
                            nullptr, OPEN_EXISTING, FILE_FLAG_BACKUP_SEMANTICS, nullptr)) {}
    ~Pin() { if (handle != INVALID_HANDLE_VALUE) CloseHandle(handle); }
    Pin(const Pin&) = delete;
    Binding binding(std::uint64_t generation, const wchar_t* label) const {
        BY_HANDLE_FILE_INFORMATION data{};
        if (handle == INVALID_HANDLE_VALUE || !GetFileInformationByHandle(handle, &data) ||
            !(data.dwFileAttributes & FILE_ATTRIBUTE_DIRECTORY)) return {};
        return {generation, data.dwVolumeSerialNumber,
                (static_cast<std::uint64_t>(data.nFileIndexHigh) << 32) | data.nFileIndexLow, label};
    }
};

bool save_bitmap(const std::filesystem::path& path, const std::vector<DWORD>& pixels) {
    if (pixels.size() != 300 * 70) return false;
    BITMAPFILEHEADER file{};
    BITMAPINFOHEADER info{};
    file.bfType = 0x4d42;
    file.bfOffBits = sizeof(file) + sizeof(info);
    file.bfSize = file.bfOffBits + static_cast<DWORD>(pixels.size() * sizeof(DWORD));
    info.biSize = sizeof(info);
    info.biWidth = 300;
    info.biHeight = -70;
    info.biPlanes = 1;
    info.biBitCount = 32;
    std::ofstream out(path, std::ios::binary | std::ios::out);
    out.write(reinterpret_cast<const char*>(&file), sizeof(file));
    out.write(reinterpret_cast<const char*>(&info), sizeof(info));
    out.write(reinterpret_cast<const char*>(pixels.data()), file.bfSize - file.bfOffBits);
    out.close();
    return static_cast<bool>(out);
}

bool fixture(const std::filesystem::path& root, const std::filesystem::path& artifact, bool integration) {
    const Pin first_dir(root / L"AAAA"), second_dir(root / L"ZZZZ");
    const auto first = first_dir.binding(1, L"Scratch fixture: AAAA");
    const auto second = second_dir.binding(2, L"Scratch fixture: ZZZZ");
    if (!check(first.file && second.file && first.volume == second.volume && first.file != second.file,
               "bound identities come from distinct open scratch directory handles")) return false;
    Overlay overlay;
    WNDCLASSW other{};
    other.lpfnWndProc = other_proc;
    other.hInstance = GetModuleHandleW(nullptr);
    other.lpszClassName = L"OverlayFixtureOther";
    if (!RegisterClassW(&other) || !overlay.register_class()) return check(false, "register window classes");
    auto target = CreateWindowExW(WS_EX_NOACTIVATE, other.lpszClassName, L"Scratch target",
                                  WS_POPUP, 40, 40, 340, 140, nullptr, nullptr, other.hInstance, nullptr);
    if (!target) return check(false, "create scratch target");
    ShowWindow(target, SW_SHOWNOACTIVATE);
    const HWND focus = GetFocus(), active = GetActiveWindow();
    const RECT a{60, 60, 360, 130}, b{70, 80, 370, 150};

    auto h1 = overlay.arm(a, first);
    if (!h1) { DestroyWindow(target); return check(false, "create overlay"); }
    if (!post(h1, WM_PAINT, 0, 0)) { DestroyWindow(target); return check(false, "queue initial paint"); }
    pump();
    RECT r{};
    bool ok = check(GetWindowRect(h1, &r) && EqualRect(&r, &a) && Overlay::shown(h1) &&
                    (GetWindowLongPtrW(h1, GWL_EXSTYLE) & WS_EX_NOACTIVATE) &&
                    SendMessageW(h1, WM_MOUSEACTIVATE, 0, 0) == MA_NOACTIVATE &&
                    GetFocus() == focus && GetActiveWindow() == active, "shown overlay is anchored and does not activate");
    const auto pixels = overlay.pixels;
    const auto count = [&](DWORD rgb) { return std::count(pixels.begin(), pixels.end(), rgb); };
    ok &= check(pixels.size() == 300 * 70 && pixels[0] == 0x004bc4ff &&
                pixels[5 * 300 + 5] == 0x00162b45 && count(0x00ffffff) > 20,
                "WM_PAINT rendered border, interior and label glyphs into its GDI backing bitmap");
    std::cout << "INFO private desktop WM_PAINT BitBlt status=" << overlay.blit_error << std::endl;
    ok &= check(SendMessageW(h1, WM_NCHITTEST, 0, MAKELPARAM(80, 75)) == HTCLIENT,
                "highlight returns HTCLIENT at an interior screen point");
    ok &= check(post(target), "queued mouse-up for other HWND");
    pump();
    ok &= check(other_ups == 1 && overlay.receipts.empty() && Overlay::shown(h1),
                "other HWND receives its own mouse-up, not an overlay receipt");

    ok &= check(post(h1), "queued release for old overlay before replacement");
    const auto h2 = overlay.arm(b, second);
    ok &= check(h2 && post(h2, WM_PAINT, 0, 0), "queued paint for replacement HWND");
    pump();
    ok &= check(h2 && h2 != h1 && !IsWindow(h1) && overlay.receipts.empty() &&
                GetWindowRect(h2, &r) && EqualRect(&r, &b), "replacement moves overlay and rejects queued old release");
    bool label_changed = pixels.size() == 300 * 70 && overlay.pixels.size() == pixels.size();
    if (label_changed) {
        const auto text = 33 * 300;
        const auto end = 64 * 300;
        label_changed = !std::equal(pixels.begin() + text, pixels.begin() + end, overlay.pixels.begin() + text);
    }
    ok &= check(label_changed, "changing bound destination changes destination-label pixels");
    if (integration && h2) {
        std::cout << "ARM " << second.generation << ' ' << reinterpret_cast<std::uintptr_t>(h2) << ' '
                  << second.volume << ' ' << second.file << ' ' << r.left << ' ' << r.top << ' '
                  << r.right << ' ' << r.bottom << std::endl;
        // Exercise real capture APIs without activating the station or injecting input.
        SetCapture(target);
        const bool owner = GetCapture() == target;
        const bool foreground = GetForegroundWindow() == target;
        const int before = capture_changes;
        SetCapture(h2);
        const bool transfer = GetCapture() == h2;
        const bool notified = capture_changes == before + 1 && next_capture == h2;
        const bool new_at_notify = capture_at_notification == h2;
        const bool released = ReleaseCapture() && !GetCapture();
        SetCapture(target);
        const int before_release = capture_changes;
        const bool owner_released = ReleaseCapture() && !GetCapture();
        const bool release_notified = capture_changes == before_release + 1 && !next_capture &&
                                      !capture_at_notification;
        std::cout << "CAPTURE viewer=" << owner << " foreground=" << foreground
                  << " overlay=" << transfer << " viewer_notified=" << notified
                  << " new_owner_during_notify=" << new_at_notify << " released=" << released
                  << " viewer_release_notified=" << release_notified << std::endl;
        ok &= check(owner && !foreground && transfer && notified && new_at_notify && released &&
                    owner_released && release_notified, "same-thread capture transfer and release notify old owner");
    }
    if (!artifact.empty()) ok &= check(save_bitmap(artifact, overlay.pixels), "wrote actual replacement paint bitmap");
    ok &= check(post(h2, WM_LBUTTONUP, -1, 12) && post(h2, WM_LBUTTONUP, 300, 12), "queued outside releases");
    pump();
    ok &= check(overlay.receipts.empty() && Overlay::shown(h2), "signed outside and right-edge release rejected");
    ok &= check(post(h2) && post(h2), "queued valid and duplicate releases");
    pump();
    ok &= check(overlay.receipts.size() == 1 && overlay.receipts[0].binding == second &&
                overlay.receipts[0].hwnd == h2 && overlay.receipts[0].screen.x == 90 &&
                overlay.receipts[0].screen.y == 92 && !IsWindow(h2), "active HWND emits exact one-use binding and screen point");
    if (integration && overlay.receipts.size() == 1) {
        const auto& receipt = overlay.receipts.front();
        std::cout << "RELEASE " << receipt.binding.generation << ' '
                  << reinterpret_cast<std::uintptr_t>(receipt.hwnd) << ' ' << receipt.binding.volume << ' '
                  << receipt.binding.file << ' ' << receipt.screen.x << ' ' << receipt.screen.y << std::endl;
    }

    const auto h3 = overlay.arm(a, first_dir.binding(3, first.label.c_str()));
    ok &= check(h3 && post(h3, WM_PAINT, 0, 0) && post(h3, WM_CANCELMODE) && post(h3), "queued paint, cancel, then release");
    pump();
    ok &= check(!IsWindow(h3) && overlay.receipts.size() == 1, "cancel retires target before queued release");
    const auto h4 = overlay.arm(a, first_dir.binding(4, first.label.c_str()));
    ok &= check(h4 && post(h4, WM_PAINT, 0, 0) && post(h4, WM_CLOSE) && post(h4), "queued paint, close, then release");
    pump();
    ok &= check(!IsWindow(h4) && overlay.receipts.size() == 1, "close/destroy retires target before queued release");
    const auto h5 = overlay.arm(a, first_dir.binding(5, first.label.c_str()));
    ok &= check(h5 && post(h5) && DestroyWindow(h5), "destroyed HWND with a release already in the queue");
    pump();
    ok &= check(overlay.receipts.size() == 1 && !overlay.active(), "external destruction invalidates the active binding");
    ok &= check(!overlay.arm(a, second) && !overlay.active(), "a retired generation cannot be rearmed");
    ok &= check(GetFocus() == focus && GetActiveWindow() == active, "fixture focus unchanged");
    ok &= check(DestroyWindow(target) && !IsWindow(target), "fixture window destroyed");
    return ok;
}
} // namespace

int wmain(int argc, wchar_t** argv) {
    const bool integration = argc == 4 && std::wstring_view(argv[3]) == L"integration";
    if (argc != 3 && !integration) return 2;
    const auto old_station = GetProcessWindowStation();
    const auto old_desktop = GetThreadDesktop(GetCurrentThreadId());
    const auto name = L"RTCDropOverlay-" + std::to_wstring(GetCurrentProcessId());
    const auto station = CreateWindowStationW(name.c_str(), 0, WINSTA_ALL_ACCESS, nullptr);
    if (!station) { check(false, "create isolated window station"); return 2; }
    bool ok = false;
    const bool selected_station = SetProcessWindowStation(station);
    const auto desk = selected_station ? CreateDesktopW(L"DropOverlay", nullptr, nullptr, 0, 0x1ff, nullptr) : nullptr;
    const bool selected_desktop = desk && SetThreadDesktop(desk);
    if (selected_desktop) ok = fixture(argv[1], argv[2], integration);
    else std::cerr << "Isolated GUI setup failed: " << GetLastError() << std::endl;
    bool cleaned = true;
    if (selected_desktop) cleaned &= SetThreadDesktop(old_desktop) != FALSE;
    if (desk) cleaned &= CloseDesktop(desk) != FALSE;
    if (selected_station) cleaned &= SetProcessWindowStation(old_station) != FALSE;
    cleaned &= CloseWindowStation(station) != FALSE;
    return (check(cleaned, "closed isolated desktop and window station") && ok) ? 0 : 1;
}
