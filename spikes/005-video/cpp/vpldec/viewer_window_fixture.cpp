// Test-only entry point. Run the real viewer with a nested Win32 message pump that
// keeps the decode/outer loop stopped, just like system move/size. No desktop input.
#define main viewer_main
#include "main_ff.cpp"
#undef main

static constexpr UINT begin_test_sizing = WM_APP + 0x390;
static constexpr UINT end_test_sizing = begin_test_sizing + 1;

static LRESULT CALLBACK test_pump(int code, WPARAM wp, LPARAM lp) {
    auto* event = reinterpret_cast<MSG*>(lp);
    if (code == HC_ACTION && wp == PM_REMOVE && event->hwnd == g_wnd &&
        g_wnd && event->message == begin_test_sizing) {
        event->message = WM_NULL;
        auto window = g_wnd;
        SendMessageW(window, WM_ENTERSIZEMOVE, 0, 0);
        puts("fixture: entered nested size pump");
        MSG nested{};
        int status = -1;
        while (!g_quit && (status = GetMessageW(&nested, nullptr, 0, 0)) > 0) {
            if (nested.hwnd == window && nested.message == end_test_sizing) break;
            TranslateMessage(&nested);
            DispatchMessageW(&nested);
        }
        if (IsWindow(window)) SendMessageW(window, WM_EXITSIZEMOVE, 0, 0);
        if (!g_quit && status == 0) PostQuitMessage((int)nested.wParam);
        puts("fixture: exited nested size pump");
    }
    return CallNextHookEx(nullptr, code, wp, lp);
}

int main(int argc, char** argv) {
    USEROBJECTFLAGS flags{};
    if (!GetUserObjectInformationW(GetProcessWindowStation(), UOI_FLAGS, &flags, sizeof(flags), nullptr) ||
        (flags.dwFlags & WSF_VISIBLE)) {
        fputs("viewer fixture requires a non-visible private window station", stderr);
        return 1;
    }
    auto hook = SetWindowsHookExW(WH_GETMESSAGE, test_pump, nullptr, GetCurrentThreadId());
    if (!hook) return 2;
    const auto status = viewer_main(argc, argv);
    UnhookWindowsHookEx(hook);
    return status;
}
