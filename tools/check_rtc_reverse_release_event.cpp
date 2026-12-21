// Private Win32 window station: real WndProc/capture/mailbox, synthetic pointer and focus.
#include <winsock2.h>
#include <windows.h>
#include <cassert>
#include <filesystem>
#include <fstream>
#include <vector>

static HWND foreground;
static bool held;
static POINT cursor;
static HWND fixture_foreground() { return foreground; }
static SHORT fixture_key(int) { return held ? SHORT(0x8000) : 0; }
static BOOL fixture_cursor(POINT* p) { *p = cursor; return TRUE; }
static HWND marker_hit;
static HWND cover_on_top;
// In a private station, SetWindowPos cannot reliably change the z order.
// Use real window geometry/style, with the cover prepended to the z walk.
static HWND fixture_top(HWND h) { return !h && cover_on_top ? cover_on_top : GetTopWindow(h); }
static HWND fixture_next(HWND h, UINT command) {
    return cover_on_top && h == cover_on_top && command == GW_HWNDNEXT ? marker_hit : GetWindow(h, command);
}
static unsigned marker_ups;
static std::vector<std::wstring> painted_lines;
static BOOL fixture_text(HDC dc, int x, int y, LPCWSTR text, int count) {
    painted_lines.emplace_back(text, count);
    return TextOutW(dc, x, y, text, count);
}
static WNDPROC marker_proc;
static LRESULT CALLBACK count_marker_ups(HWND h, UINT m, WPARAM w, LPARAM l) {
    if (m == WM_LBUTTONUP) ++marker_ups;
    return CallWindowProcW(marker_proc, h, m, w, l);
}
static HWND fixture_hit(POINT p) { return p.x == 91 && p.y == 92 ? marker_hit : nullptr; }
static BOOL fixture_visible(HWND h) { return h == cover_on_top || (GetWindowLongPtrW(h, GWL_STYLE) & WS_VISIBLE) != 0; }
static BOOL fixture_present(HDC, int, int, int, int, HDC src, int, int, DWORD) {
    return GetPixel(src, 0, 0) != CLR_INVALID;
}
#define WindowFromPoint fixture_hit
#define GetTopWindow fixture_top
#define GetWindow fixture_next
#define IsWindowVisible fixture_visible
#define BitBlt fixture_present
#define TextOutW fixture_text
#define GetForegroundWindow fixture_foreground
#define GetAsyncKeyState fixture_key
#define GetCursorPos fixture_cursor
#define main unused_viewer_main
#include "../spikes/005-video/cpp/vpldec/main_ff.cpp"
#undef main
#undef GetCursorPos
#undef GetAsyncKeyState
#undef GetForegroundWindow
#undef WindowFromPoint
#undef GetTopWindow
#undef GetWindow
#undef IsWindowVisible
#undef BitBlt
#undef TextOutW

int wmain(int argc, wchar_t** argv) {
    assert(argc == 3 || argc == 4);
    const auto scenario = argc == 4 ? std::wstring_view(argv[3]) : L"";
    const bool pinned = scenario.starts_with(L"pinned");
    const bool local_fixture = scenario.starts_with(L"pinned-fixture-");
    const bool pinned_inside = scenario == L"pinned-inside" || scenario == L"pinned-reservation";
    const bool expect_receipt = scenario == L"pinned" || scenario == L"pinned-denied" || scenario == L"pinned-fixture-held-enter";
    const bool bridge = scenario == L"bridge" || pinned;
    const bool disabled = argc == 4 && std::wstring_view(argv[3]) == L"disabled";
    const auto orig_station = GetProcessWindowStation();
    const auto orig_desktop = GetThreadDesktop(GetCurrentThreadId());
    const auto name = L"ReverseFixture-" + std::to_wstring(GetCurrentProcessId());
    const auto station = CreateWindowStationW(name.c_str(), 0, WINSTA_ALL_ACCESS, nullptr);
    assert(station && SetProcessWindowStation(station));
    const auto desk = CreateDesktopW(L"Test", nullptr, nullptr, 0, GENERIC_ALL, nullptr);
    assert(desk && SetThreadDesktop(desk));
    const auto instance = GetModuleHandleW(nullptr);
    WNDCLASSW cls{};
    cls.hInstance = instance;
    cls.lpfnWndProc = WndProc;
    cls.lpszClassName = L"ReverseReleaseFixture";
    assert(RegisterClassW(&cls));
    foreground = g_wnd = CreateWindowExW(0, cls.lpszClassName, L"Reverse fixture",
        WS_POPUP | WS_VISIBLE, pinned ? 420 : 20, pinned ? 80 : 30, 128, 128, nullptr, nullptr, instance, nullptr);
    assert(g_wnd);
    SetActiveWindow(g_wnd);
    assert(input_open(("127.0.0.1:" + std::to_string(_wtoi(argv[1]))).c_str()));
    tab_current = 0;
    g_frame_ready = g_drop_geometry_ready = true;
    g_dst = {0, 0, 128, 128};
    std::atomic<int> generation(4);
    const std::filesystem::path mailbox(argv[2]);
    for (int i = 0; i < (disabled || pinned_inside ? 0 : bridge ? 1 : 4); ++i) {
        reverse_poll(generation, generation.load(), nullptr);
        g_drop_frame_tick = GetTickCount64();
        held = true;
        SendMessageW(g_wnd, WM_LBUTTONDOWN, MK_LBUTTON, MAKELPARAM(12, 17));
        assert(reverse_gesture.id && GetCapture() == g_wnd);
        const uint32_t offer[] = {reverse_gesture.id, 1, 4, 0, 1};
        if (local_fixture) {
            std::string name = "complete-file.txt";
            if (scenario == L"pinned-fixture-bidi") name.insert(0, "\xe2\x80\xae");
            std::ofstream out(mailbox / L"reverse.offer", std::ios::binary);
            const uint32_t record[] = {reverse_gesture.id, 1, 0, 0, uint32_t(name.size())};
            out.write(reinterpret_cast<const char*>(record), sizeof record);
            out.write(name.data(), name.size());
        } else if (!bridge) {
            std::ofstream out(mailbox / L"reverse.offer", std::ios::binary);
            out.write(reinterpret_cast<const char*>(offer), sizeof offer);
            out.put('a');
        }
        cursor = pinned ? POINT{90, 92} : POINT{-50, 31};

        const auto wait = [&](auto done, const char* stage = "result") {
            do {
                reverse_poll(generation, generation.load(), nullptr);
                if (done()) return;
                Sleep(5);
            } while (bridge && GetTickCount64() - reverse_tick < 4000);
            if (!done()) {
                fprintf(stderr, "Timed out waiting for %s (owner %d, gesture %u)\n", stage, int(reverse_owner), reverse_gesture.id);
                abort();
            }
        };
        wait([] { return reverse_owner == ReverseOwner::local; }, "local ownership");
        assert(reverse_owner == ReverseOwner::local && GetCapture() == g_wnd);
        HWND marker = nullptr;
        HWND cover = nullptr;
        if (pinned) {
            if (local_fixture) {
                wait([&] { return std::filesystem::exists(mailbox / L"reverse.target"); }, "target request");
                const auto deadline = reverse_tick + reverse_viewer::prepare_ms;
                const reverse_viewer::Nonce nonce{1};
                std::ofstream out(mailbox / L"reverse.candidate", std::ios::binary);
                out.write(reinterpret_cast<const char*>(&reverse_gesture.id), sizeof reverse_gesture.id);
                out.write(reinterpret_cast<const char*>(&deadline), sizeof deadline);
                out.write(reinterpret_cast<const char*>(nonce.data()), nonce.size());
                out << "C:/test/destination";
                if (scenario == L"pinned-fixture-oversize") out << std::string(4000, 'W');
            }
            if (scenario == L"pinned-fixture-bidi" || scenario == L"pinned-fixture-oversize") {
                wait([] {
                    assert(!FindWindowW(L"RtcReversePinnedTarget", nullptr));
                    return !reverse_gesture.id;
                }, "unrenderable layout rejection");
                assert(!std::filesystem::exists(mailbox / L"reverse.receipt"));
                assert(std::filesystem::remove(mailbox / L"reverse.candidate"));
                break;
            }
            wait([&] { return (marker = FindWindowW(L"RtcReversePinnedTarget", nullptr)) != nullptr; }, "pinned marker");
            assert(GetCapture() == g_wnd);
            marker_hit = marker;
            marker_proc = reinterpret_cast<WNDPROC>(SetWindowLongPtrW(marker, GWLP_WNDPROC,
                          reinterpret_cast<LONG_PTR>(count_marker_ups)));
            assert(marker_proc);
            if (scenario != L"pinned-unpainted") {
                InvalidateRect(marker, nullptr, FALSE);
                SendMessageW(marker, WM_PAINT, 0, 0);
                if (scenario == L"pinned") {
                    const auto& displayed = painted_lines;
                    assert(displayed.size() == reverse_entries.size() + 4);
                    for (size_t j = 0; j < reverse_entries.size(); ++j) assert(displayed[j + 1] == reverse_entries[j].name);
                    reverse_viewer::Candidate live;
                    assert(reverse_box.candidate(reverse_gesture.id, live) == reverse_viewer::OfferStatus::ready);
                    assert(displayed[displayed.size() - 2] == live.path);
                }
            }
            cursor = {91, 92};
            if (scenario != L"pinned-fixture-unconfirmed") {
                SendMessageW(g_wnd, WM_KEYDOWN, VK_RETURN, scenario == L"pinned-fixture-repeat" ? 1L << 30 : 0);
                if (scenario != L"pinned-fixture-held-enter") SendMessageW(g_wnd, WM_KEYUP, VK_RETURN, 1L << 31);
            }
            if (scenario == L"pinned-hidden") ShowWindow(marker, SW_HIDE);
            if (scenario == L"pinned-occluded") marker_hit = g_wnd;
            if (scenario == L"pinned-timeout") {
                while (GetTickCount64() - reverse_tick < reverse_viewer::prepare_ms) Sleep(5);
            }
            if (scenario == L"pinned-fixture-covered") {
                RECT r{};
                assert(GetWindowRect(marker, &r));
                // Cover only a corner; the synthetic hit still names the marker.
                WNDCLASSW cover_cls{};
                cover_cls.hInstance = instance;
                cover_cls.lpfnWndProc = DefWindowProcW;
                cover_cls.lpszClassName = L"ReverseFixtureCover";
                assert(RegisterClassW(&cover_cls));
                cover = CreateWindowExW(WS_EX_NOACTIVATE | WS_EX_TOPMOST, cover_cls.lpszClassName, L"cover",
                    WS_POPUP | WS_DISABLED, r.right - 10, r.bottom - 10, 10, 10,
                    nullptr, nullptr, instance, nullptr);
                assert(cover);
                cover_on_top = cover;
            }
            if (scenario == L"pinned-fixture-destroyed") {
                assert(DestroyWindow(marker));
                wait([] {
                    assert(!FindWindowW(L"RtcReversePinnedTarget", nullptr));
                    return !reverse_gesture.id;
                }, "destroyed marker retirement");
            }
            if (scenario == L"pinned-stale") {
                // Keep the same gesture/path but change the candidate identity.
                std::fstream candidate(mailbox / L"reverse.candidate", std::ios::in | std::ios::out | std::ios::binary);
                candidate.seekg(12);  // first byte of the nonce
                char byte{};
                assert(candidate.get(byte));
                candidate.seekp(12);
                assert(candidate.put(byte ^ char(1)));
            }
        }
        SendMessageW(g_wnd, WM_MOUSEMOVE, MK_LBUTTON, MAKELPARAM(-70, 1));
        assert(!std::filesystem::exists(mailbox / L"reverse.drop"));
        const auto messages = std::array{WM_LBUTTONUP, WM_LBUTTONUP, WM_LBUTTONUP, WM_CANCELMODE};
        if (i == 2) ++generation;
        held = false;
        // Cursor is no longer there; the up message is authoritative.
        cursor = {70, 80};
        const auto position = pinned ? MAKELPARAM(-329, 12) : i == 1 ? MAKELPARAM(15, 18) : MAKELPARAM(-70, 1);
        assert(PostMessageW(g_wnd, messages[i], 0, position));
        MSG message{};
        assert(PeekMessageW(&message, g_wnd, messages[i], messages[i], PM_REMOVE));
        DispatchMessageW(&message);
        cover_on_top = nullptr;
        if (cover) assert(DestroyWindow(cover));
        if (scenario == L"pinned-fixture-held-enter") SendMessageW(g_wnd, WM_KEYUP, VK_RETURN, 1L << 31);
        assert(!GetCapture() && reverse_owner != ReverseOwner::local);
        if (pinned) {
            assert(!IsWindow(marker) && !std::filesystem::exists(mailbox / L"reverse.drop"));
            assert((reverse_owner == ReverseOwner::released) == expect_receipt && !marker_ups);
        }
        if (i == 0 && !bridge) {
            std::ifstream in(mailbox / L"reverse.drop", std::ios::binary);
            int32_t release[3]{};
            assert(in.read(reinterpret_cast<char*>(release), sizeof release));
            assert(in.peek() == EOF && release[0] == int32_t(offer[0]) && release[1] == -50 && release[2] == 31);
            in.close();
            assert(std::filesystem::exists(mailbox / L"reverse.intent"));
            const uint32_t result[] = {offer[0], 1};
            {
                std::ofstream out(mailbox / L"reverse.result", std::ios::binary);
                out.write(reinterpret_cast<const char*>(result), sizeof result);
            }
            reverse_offer_poll = 0;
            reverse_poll(generation, generation.load(), nullptr);
        }
        if (local_fixture) {
            auto receipt = mailbox / L"reverse.receipt";
            assert(std::filesystem::exists(receipt) == expect_receipt);
            reverse_clear();
            assert(std::filesystem::remove(mailbox / L"reverse.candidate"));
        } else if (bridge) wait([] { return !reverse_gesture.id; });
        assert(!reverse_gesture.id && !std::filesystem::exists(mailbox / L"reverse.drop"));
        assert(!std::filesystem::exists(mailbox / L"reverse.intent"));
    }
    if (disabled || pinned_inside) {
        held = true;
        g_drop_frame_tick = GetTickCount64();
        reverse_poll(generation, generation.load(), nullptr);
        SendMessageW(g_wnd, WM_LBUTTONDOWN, MK_LBUTTON, MAKELPARAM(12, 17));
        assert(bool(reverse_gesture.id) == pinned_inside);
        assert(reverse_owner == (pinned_inside ? ReverseOwner::pending : ReverseOwner::remote));
        if (scenario == L"pinned-reservation") {
            cursor = {435, 98};
            const auto started = reverse_tick;
            assert(reverse_reserve_ms == 300);
            while (GetTickCount64() - started < reverse_reserve_ms) Sleep(1);
            reverse_poll(generation, generation.load(), nullptr);
            assert(reverse_owner == ReverseOwner::remote && !reverse_gesture.id);
        }
        held = false;
        SendMessageW(g_wnd, WM_LBUTTONUP, 0, MAKELPARAM(15, 18));
        assert(!GetCapture() && !reverse_gesture.id);
    } else if (!bridge) {
        const auto post = [&](UINT m, WPARAM wp, LPARAM lp) {
            assert(PostMessageW(g_wnd, m, wp, lp));
            MSG message{};
            assert(PeekMessageW(&message, g_wnd, m, m, PM_REMOVE));
            DispatchMessageW(&message);
        };
        const auto down = [&](WPARAM keys = MK_LBUTTON) {
            g_drop_frame_tick = GetTickCount64();
            held = true;
            post(WM_LBUTTONDOWN, keys, MAKELPARAM(12, 17));
        };
        const auto up = [&](int x, int y) {
            held = false;
            post(WM_LBUTTONUP, 0, MAKELPARAM(x, y));
            assert(!GetCapture() && !reverse_gesture.id);
            assert(!std::filesystem::exists(mailbox / L"reverse.drop"));
            assert(!std::filesystem::exists(mailbox / L"reverse.intent"));
        };
        const auto offer = [&](uint32_t id, bool valid = true) {
            const uint32_t data[] = {id, valid ? 1u : 0u, 4, 0, 1};
            std::ofstream out(mailbox / L"reverse.offer", std::ios::binary);
            out.write(reinterpret_cast<const char*>(data), sizeof data);
            out.put('a');
        };

        down();  // Fast outside release while pending: even an unread valid offer cannot claim it.
        offer(reverse_gesture.id);
        post(WM_MOUSEMOVE, MK_LBUTTON, MAKELPARAM(-70, 1));
        up(-70, 1);
        assert(std::filesystem::remove(mailbox / L"reverse.offer"));

        down();  // Quick ordinary click: use message coordinates, not the cursor sample.
        cursor = {-50, 31};
        up(15, 18);

        down();  // Hold inside until deadline, then a late offer and an outside move/up.
        const auto timed_out = reverse_gesture.id;
        assert(timed_out);
        cursor = {35, 48};
        Sleep(reverse_reserve_ms + 10);
        reverse_poll(generation, generation.load(), nullptr);
        assert(reverse_owner == ReverseOwner::remote && GetCapture() == g_wnd && !reverse_gesture.id);
        offer(timed_out);
        cursor = {-50, 31};
        post(WM_MOUSEMOVE, MK_LBUTTON, MAKELPARAM(-70, 1));
        reverse_poll(generation, generation.load(), nullptr);
        up(-70, 1);
        assert(std::filesystem::remove(mailbox / L"reverse.offer"));

        down();  // Invalid/no-file offer resolves ordinary input without waiting for the deadline.
        offer(reverse_gesture.id, false);
        cursor = {35, 48};
        reverse_poll(generation, generation.load(), nullptr);
        assert(reverse_owner == ReverseOwner::remote && !reverse_gesture.id);
        up(15, 18);

        down();  // A modifier arriving while reserved is ordered after the replayed down.
        cursor = {35, 48};
        post(WM_KEYDOWN, VK_CONTROL, 0);
        assert(reverse_owner == ReverseOwner::remote && !reverse_gesture.id);
        up(15, 18);
        post(WM_KEYUP, VK_CONTROL, 1L << 31);

        down(MK_LBUTTON | MK_CONTROL);  // Modified gesture bypasses reservation altogether.
        assert(!reverse_gesture.id && reverse_owner == ReverseOwner::remote);
        up(15, 18);
        post(WM_KEYDOWN, VK_ESCAPE, 0);
        post(WM_KEYUP, VK_ESCAPE, 1L << 31);

        down();  // Focus loss cleans up even before a result; no replay of stale up.
        foreground = nullptr;
        post(WM_KILLFOCUS, 0, 0);
        foreground = g_wnd;
        up(15, 18);

        down();  // Real capture-changed callback.
        assert(ReleaseCapture());
        up(15, 18);

        down();  // Input route changed before up; old press is not replayed.
        ++g_input_epoch;
        up(15, 18);

        down();  // Output changed before up, even though client coordinates are still inside.
        ++tab_current;
        up(15, 18);
        --tab_current;

        down();  // Local Escape consumes its own up as well as the reserved left up.
        offer(reverse_gesture.id);
        cursor = {-50, 31};
        reverse_poll(generation, generation.load(), nullptr);
        assert(reverse_owner == ReverseOwner::local);
        post(WM_KEYDOWN, VK_ESCAPE, 0);
        post(WM_KEYDOWN, VK_ESCAPE, 1L << 30);
        post(WM_KEYUP, VK_ESCAPE, 1L << 31);
        up(-70, 1);
    }
    closesocket(g_in);
    g_in = INVALID_SOCKET;
    assert(DestroyWindow(g_wnd) && UnregisterClassW(cls.lpszClassName, instance));
    assert(SetThreadDesktop(orig_desktop) && CloseDesktop(desk));
    assert(SetProcessWindowStation(orig_station) && CloseWindowStation(station));
    puts(local_fixture || scenario == L"pinned-reservation" ? "reverse release WndProc: pinned viewer checks passed" :
         bridge ? "reverse release WndProc: bridge scenario passed" :
         disabled ? "reverse WndProc: disabled bypass passed" : "reverse WndProc: ownership checks passed");
}
