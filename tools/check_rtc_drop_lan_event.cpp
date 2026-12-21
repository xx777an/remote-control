// Test-only window; exercises the actual viewer WndProc without display/input I/O.
#define main unused_viewer_main
#include "../spikes/005-video/cpp/vpldec/main_ff.cpp"
#undef main
#include <shlobj.h>
#include <cwchar>

int wmain(int argc, wchar_t** argv) {
    if (argc != 8) return 2;
    auto fail = [](const wchar_t* where) {
        fwprintf(stderr, L"%ls failed: %lu\n", where, GetLastError());
        return 1;
    };
    // This is never WinSta0 and is never switched onto the input desktop.
    const auto name = L"S72Drop-" + std::to_wstring(GetCurrentProcessId());
    const auto original = GetProcessWindowStation();
    const auto original_desktop = GetThreadDesktop(GetCurrentThreadId());
    const auto station = CreateWindowStationW(name.c_str(), 0, WINSTA_ALL_ACCESS, nullptr);
    if (!station || !SetProcessWindowStation(station)) return fail(L"private station");
    const auto desk = CreateDesktopW(L"DropTest", nullptr, nullptr, 0, GENERIC_ALL, nullptr);
    if (!desk || !SetThreadDesktop(desk)) return fail(L"private desktop");
    WNDCLASSW cls{};
    cls.hInstance = GetModuleHandleW(nullptr);
    cls.lpfnWndProc = WndProc;
    cls.lpszClassName = L"S72DropEventFixture";
    if (!RegisterClassW(&cls)) return fail(L"RegisterClassW");
    const auto hwnd = CreateWindowExW(0, cls.lpszClassName, L"S7.2 isolated drop event",
        WS_POPUP, 0, 0, 64, 64, nullptr, nullptr, cls.hInstance, nullptr);
    if (!hwnd) return fail(L"CreateWindowExW");
    DragAcceptFiles(hwnd, TRUE);
    g_opt.output = _wtoi(argv[1]);
    g_vid_w = _wtoi(argv[2]);
    g_vid_h = _wtoi(argv[3]);
    g_dst = {16, 24, 16 + g_vid_w, 24 + g_vid_h};
    if (!SetWindowPos(hwnd, nullptr, 0, 0, g_vid_w + 32, g_vid_h + 48,
                      SWP_NOZORDER | SWP_NOACTIVATE)) return fail(L"SetWindowPos");
    g_input_addr = "fixture-no-input-socket";
    g_frame_ready = true;
    g_drop_geometry_ready = true;
    g_wait_generation = wcscmp(argv[6], L"waiting") == 0;
    g_drop_frame_tick = wcscmp(argv[6], L"stale") == 0 ? GetTickCount64() - 3000 : GetTickCount64();
    const std::wstring path = argv[7];
    const auto mem = GlobalAlloc(GMEM_MOVEABLE | GMEM_ZEROINIT,
                                 sizeof(DROPFILES) + (path.size() + 2) * sizeof(wchar_t));
    if (!mem) return fail(L"GlobalAlloc");
    auto data = static_cast<DROPFILES*>(GlobalLock(mem));
    if (!data) return fail(L"GlobalLock");
    data->pFiles = sizeof(DROPFILES);
    data->pt = {16 + _wtoi(argv[4]), 24 + _wtoi(argv[5])};
    data->fWide = TRUE;
    memcpy(data + 1, path.data(), path.size() * sizeof(wchar_t));
    GlobalUnlock(mem);
    if (!PostMessageW(hwnd, WM_DROPFILES, reinterpret_cast<WPARAM>(mem), 0)) {
        GlobalFree(mem);
        return fail(L"PostMessageW");
    }
    MSG msg{};
    if (!PeekMessageW(&msg, hwnd, WM_DROPFILES, WM_DROPFILES, PM_REMOVE)) return fail(L"PeekMessageW");
    DispatchMessageW(&msg); // The production handler owns the HDROP from here.
    puts("S72_WM_DROPFILES_DISPATCHED private_station=1");
    const bool destroyed = DestroyWindow(hwnd) && UnregisterClassW(cls.lpszClassName, cls.hInstance);
    if (!destroyed || !SetThreadDesktop(original_desktop) || !CloseDesktop(desk) ||
        !SetProcessWindowStation(original) || !CloseWindowStation(station)) return fail(L"Win32 cleanup");
    return 0;
}
