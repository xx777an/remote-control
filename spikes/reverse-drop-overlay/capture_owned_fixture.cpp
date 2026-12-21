// Isolated experiment. The runner replaces only the legacy release sink in a scratch copy.
#include <winsock2.h>
#include <windows.h>
#include <cassert>
#include <filesystem>
#include <fstream>
#include <iostream>
#include <string_view>
#include "overlay_window.h"

static HWND foreground;
static bool held;
static POINT cursor;
static HWND fixture_foreground() { return foreground; }
static SHORT fixture_key(int) { return held ? SHORT(0x8000) : 0; }
static BOOL fixture_cursor(POINT* p) { *p = cursor; return TRUE; }
static bool capture_owned_release(HWND viewer, uint32_t generation, POINT screen);
#define GetForegroundWindow fixture_foreground
#define GetAsyncKeyState fixture_key
#define GetCursorPos fixture_cursor
#define main unused_viewer_main
#include "main_ff.cpp"
#undef main
#undef GetCursorPos
#undef GetAsyncKeyState
#undef GetForegroundWindow

static Overlay marker;
static int marker_ups;
static WNDPROC marker_proc;
static LRESULT CALLBACK count_marker_ups(HWND h, UINT m, WPARAM w, LPARAM l) {
    if (m == WM_LBUTTONUP) ++marker_ups;
    return CallWindowProcW(marker_proc, h, m, w, l);
}

struct Arm {
    HWND hwnd{};
    Binding binding{};
    RECT bounds{};
};
static Arm arm;
// WindowFromPoint has no foreground visibility evidence on this private station.
// The fixture substitutes the hit HWND and checks the popup's own show bit.
static HWND fixture_hit;
static std::optional<Receipt> receipt;
static int release_calls;

static bool capture_owned_release(HWND viewer, uint32_t generation, POINT screen) {
    ++release_calls;
#ifdef CAPTURE_OWNED_BASELINE
    (void)viewer; (void)generation; (void)screen;
    return false;
#else
    RECT actual{};
    const HWND h = arm.hwnd;
    if (receipt || GetCapture() != viewer || foreground != viewer ||
        !h || h != marker.active() || generation != arm.binding.generation ||
        !Overlay::shown(h) || marker.pixels.empty() || !GetWindowRect(h, &actual) ||
        !EqualRect(&actual, &arm.bounds) || !PtInRect(&actual, screen) || fixture_hit != h) return false;
    // No dispatched or synthesized input to the marker. Consume the armed
    // binding in the viewer's current stack frame, before releasing capture.
    Receipt accepted{arm.binding, h, screen};
    if (!DestroyWindow(h)) return false;
    assert(GetCapture() == viewer && foreground == viewer);
    receipt = std::move(accepted);
    return true;
#endif
}

static void dispatch(HWND h, UINT msg, WPARAM w = 0, LPARAM l = 0) {
    assert(PostMessageW(h, msg, w, l));
    MSG event{};
    assert(PeekMessageW(&event, h, msg, msg, PM_REMOVE));
    DispatchMessageW(&event);
}

int wmain(int argc, wchar_t** argv) {
    assert(argc == 5);
    const std::wstring_view scenario = argv[4];
    const auto original_station = GetProcessWindowStation();
    const auto original_desktop = GetThreadDesktop(GetCurrentThreadId());
    const auto station_name = L"CaptureOwned-" + std::to_wstring(GetCurrentProcessId());
    const auto station = CreateWindowStationW(station_name.c_str(), 0, WINSTA_ALL_ACCESS, nullptr);
    assert(station && SetProcessWindowStation(station));
    const auto desktop = CreateDesktopW(L"CaptureOwned", nullptr, nullptr, 0, GENERIC_ALL, nullptr);
    assert(desktop && SetThreadDesktop(desktop));
    const auto instance = GetModuleHandleW(nullptr);
    WNDCLASSW wc{};
    wc.hInstance = instance;
    wc.lpfnWndProc = WndProc;
    wc.lpszClassName = L"CaptureOwnedViewer";
    assert(RegisterClassW(&wc) && marker.register_class());
    foreground = g_wnd = CreateWindowExW(0, wc.lpszClassName, L"Fixture viewer", WS_POPUP | WS_VISIBLE,
                                       420, 80, 128, 128, nullptr, nullptr, instance, nullptr);
    assert(g_wnd && !GetForegroundWindow()); // real API, not the viewer's fixture substitution
    SetActiveWindow(g_wnd);
    assert(input_open(("127.0.0.1:" + std::to_string(_wtoi(argv[1]))).c_str()));
    const std::filesystem::path mailbox(argv[2]), target(argv[3]);
    const auto pin = CreateFileW(target.c_str(), FILE_READ_ATTRIBUTES, FILE_SHARE_READ | FILE_SHARE_WRITE,
                                 nullptr, OPEN_EXISTING, FILE_FLAG_BACKUP_SEMANTICS, nullptr);
    BY_HANDLE_FILE_INFORMATION info{};
    assert(pin != INVALID_HANDLE_VALUE && GetFileInformationByHandle(pin, &info) &&
           (info.dwFileAttributes & FILE_ATTRIBUTE_DIRECTORY));
    std::atomic<int> stream(4);
    tab_current = 0;
    g_frame_ready = g_drop_geometry_ready = true;
    g_dst = {0, 0, 128, 128};
    reverse_poll(stream, stream.load(), nullptr);
    g_drop_frame_tick = GetTickCount64();
    held = true;
    dispatch(g_wnd, WM_LBUTTONDOWN, MK_LBUTTON, MAKELPARAM(12, 17));
    assert(reverse_owner == ReverseOwner::pending && reverse_gesture.id && GetCapture() == g_wnd);
    const auto gesture = reverse_gesture.id;
    const bool inside = scenario == L"inside";
    if (!inside) {
        const uint32_t offer[] = {gesture, 1, 4, 0, 1};
        {
            std::ofstream out(mailbox / L"reverse.offer", std::ios::binary);
            out.write(reinterpret_cast<const char*>(offer), sizeof offer);
            out.put('a');
        }
        cursor = {90, 92};
        reverse_offer_poll = 0;
        reverse_poll(stream, stream.load(), nullptr);
        assert(reverse_owner == ReverseOwner::local && GetCapture() == g_wnd);
        arm.bounds = {70, 80, 370, 150};
        arm.binding = {gesture + (scenario == L"stale" ? 1u : 0u), info.dwVolumeSerialNumber,
                       (uint64_t(info.nFileIndexHigh) << 32) | info.nFileIndexLow, target.wstring()};
        arm.hwnd = marker.arm(arm.bounds, arm.binding);
        assert(arm.hwnd && GetCapture() == g_wnd && Overlay::shown(arm.hwnd));
        marker_proc = reinterpret_cast<WNDPROC>(SetWindowLongPtrW(arm.hwnd, GWLP_WNDPROC,
                      reinterpret_cast<LONG_PTR>(count_marker_ups)));
        assert(marker_proc);
        dispatch(arm.hwnd, WM_PAINT);
        assert(marker.pixels.size() == 300 * 70 && marker.pixels.front() == 0x004bc4ff);
        fixture_hit = arm.hwnd;
        if (scenario == L"hidden") ShowWindow(arm.hwnd, SW_HIDE);
        if (scenario == L"obscured") fixture_hit = g_wnd;
        if (scenario == L"capture_lost") assert(ReleaseCapture());
        if (scenario == L"stream_changed") ++stream;
        std::cout << "ARM " << arm.binding.generation << ' ' << reinterpret_cast<uintptr_t>(arm.hwnd) << ' '
                  << arm.binding.volume << ' ' << arm.binding.file << ' ' << arm.bounds.left << ' ' << arm.bounds.top
                  << ' ' << arm.bounds.right << ' ' << arm.bounds.bottom << std::endl;
    }
    assert(!std::filesystem::exists(mailbox / L"reverse.drop"));
    held = false;
    cursor = {440, 100}; // intentionally different; never use it for release coordinates
    const auto xy = inside ? MAKELPARAM(15, 18) : scenario == L"outside" ? MAKELPARAM(-50, 12)
                                                                        : MAKELPARAM(-330, 12);
    dispatch(g_wnd, WM_LBUTTONUP, 0, xy); // only viewer receives the fixture's up
    const bool positive = scenario == L"valid";
    assert(bool(receipt) == positive && "expected viewer-owned receipt only for live marked release");
    assert(!GetCapture() && reverse_owner == (positive ? ReverseOwner::released : ReverseOwner::remote));
    assert(release_calls == ((inside || scenario == L"capture_lost" || scenario == L"stream_changed") ? 0 : 1));
    assert(!std::filesystem::exists(mailbox / L"reverse.drop")); // never fall back to late Shell path
    if (receipt) {
        assert(receipt->screen.x == 90 && receipt->screen.y == 92 && receipt->binding == arm.binding &&
               receipt->hwnd == arm.hwnd && !marker.active());
        std::cout << "RELEASE " << receipt->binding.generation << ' ' << reinterpret_cast<uintptr_t>(receipt->hwnd)
                  << ' ' << receipt->binding.volume << ' ' << receipt->binding.file << ' '
                  << receipt->screen.x << ' ' << receipt->screen.y << std::endl;
    }
    MSG msg{};
    while (PeekMessageW(&msg, nullptr, 0, 0, PM_REMOVE)) DispatchMessageW(&msg);
    assert(marker_ups == 0 && marker.receipts.empty());
    reverse_clear();
    if (marker.active()) assert(DestroyWindow(marker.active()));
    closesocket(g_in);
    g_in = INVALID_SOCKET;
    assert(CloseHandle(pin) && DestroyWindow(g_wnd));
    assert(SetThreadDesktop(original_desktop) && CloseDesktop(desktop));
    assert(SetProcessWindowStation(original_station) && CloseWindowStation(station));
}
