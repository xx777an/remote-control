// Included by main_ff.cpp on the window STA, after the input and shortcut helpers.
#include "reverse_drag_marker.hpp"
#include <cstdarg>

static bool reverse_enabled(const wchar_t* name) {
    wchar_t flag[2]{};
    return GetEnvironmentVariableW(name, flag, 2) == 1 && flag[0] == L'1';
}
// The viewer inherits stderr from the clipboard supervisor, which the launcher tees into
// run.log, so a real drag leaves a trace on the controller without attaching a debugger.
static bool reverse_debug_on() {
    static int on = -1;
    if (on < 0) on = reverse_enabled(L"RTC_REVERSE_DEBUG") ? 1 : 0;
    return on == 1;
}
static void rdlog(const char* fmt, ...) {
    if (!reverse_debug_on()) return;
    va_list ap;
    va_start(ap, fmt);
    char text[512];
    const int n = vsnprintf(text, sizeof text, fmt, ap);
    va_end(ap);
    if (n > 0) fprintf(stderr, "[%llu] reverse: %.480s\n", (unsigned long long)GetTickCount64(), text);
    fflush(stderr);
}
static const bool reverse_pinned = reverse_enabled(L"RTC_REVERSE_DRAG_PINNED");
static const std::wstring reverse_mailbox_dir =
    reverse_pinned || reverse_enabled(L"RTC_REVERSE_DRAG_EXPERIMENTAL") ? drop_mailbox() : std::wstring();
static reverse_viewer::Mailbox reverse_box(reverse_mailbox_dir);
static int reverse_offer_state = 0;
static reverse_viewer::Marker reverse_marker;
static bool reverse_target_requested = false;
static uint64_t reverse_hover_since = 0;
static POINT reverse_hover{};
static reverse_viewer::Gesture reverse_gesture;
static std::vector<reverse_viewer::Entry> reverse_entries;
static uint32_t reverse_next = 0;
static uint64_t reverse_tick = 0, reverse_input_epoch = 0, reverse_offer_poll = 0;
static int reverse_output = -1, reverse_width = 0, reverse_height = 0;
static POINT reverse_start_client{};
static RECT reverse_dst{};
static bool reverse_eat_escape_up = false;
static bool reverse_eat_enter_up = false;
// Opt-in probe budget, including when an offer arrives but the pointer stays inside.
static constexpr uint64_t reverse_reserve_ms = 300;
// Once the host confirms the press sits on a file selection, hold the local press longer:
// leaving the window with the button still down is the normal drag-out, and humans need
// more than 300 ms for it. A plain click inside still replays immediately on button-up.
static constexpr uint64_t reverse_reserve_ready_ms = 1200;
static const std::atomic<int>* reverse_generation = nullptr;
static int reverse_seen = 0;
static HANDLE reverse_dock = nullptr;

static int reverse_current_output() { return g_opt.output >= 0 ? g_opt.output : tab_current; }
static bool reverse_video_ready() {
    return !g_quit && g_frame_ready && g_drop_geometry_ready && !g_wait_generation &&
           !g_mouse_rel && !g_rel_live && g_in != INVALID_SOCKET;
}
static bool reverse_owns_press() {
    return reverse_owner == ReverseOwner::pending || reverse_owner == ReverseOwner::local;
}
static void reverse_finish(ReverseOwner next) {
    reverse_marker.clear();
    reverse_target_requested = false;
    reverse_hover_since = 0;
    if (reverse_gesture.id) reverse_box.finish();
    reverse_gesture.clear();
    reverse_entries.clear();
    reverse_owner = next;
}
static void reverse_clear() {
    const bool owned = reverse_owns_press();
    reverse_finish(owned || reverse_owner == ReverseOwner::discard ? ReverseOwner::discard : ReverseOwner::remote);
    if (owned && GetCapture() == g_wnd) ReleaseCapture();
}
static bool reverse_context_live() {
    return reverse_generation && reverse_generation->load() == reverse_seen &&
           (!reverse_dock || WaitForSingleObject(reverse_dock, 0) == WAIT_TIMEOUT);
}
static bool reverse_arm(HWND h, POINT point, WPARAM buttons) {
    const int why = buttons != MK_LBUTTON ? 1
        : g_dst.right - g_dst.left <= 8 || g_dst.bottom - g_dst.top <= 8 ? 2
        : !reverse_box.ready() ? 3 : !reverse_context_live() ? 4 : !reverse_video_ready() ? 5
        : GetCapture() != h ? 6 : GetTickCount64() - g_drop_frame_tick > 2000 ? 7
        : !reverse_viewer::left_down() ? 8
        : GetKeyState(VK_MENU) < 0 || GetKeyState(VK_LWIN) < 0 || GetKeyState(VK_RWIN) < 0 ? 9 : 0;
    if (why) {
        rdlog("arm refused reason=%d pinned=%d mailbox=%d ready=%d capture=%d frame_age=%llu", why,
              reverse_pinned ? 1 : 0, reverse_mailbox_dir.empty() ? 0 : 1, reverse_box.ready() ? 1 : 0,
              GetCapture() == h ? 1 : 0, (unsigned long long)(GetTickCount64() - g_drop_frame_tick));
        return false;
    }
    DropPoint source;
    POINT screen = point;
    if (!map_drop(g_dst, point, g_vid_w, g_vid_h, source) || !ClientToScreen(h, &screen)) return false;
    const int output = reverse_current_output();
    if (++reverse_next == 0) ++reverse_next;
    if (!reverse_box.publish_intent(reverse_next, output, g_vid_w, g_vid_h, source, reverse_pinned)) return false;
    reverse_gesture.begin(reverse_next, screen);
    reverse_tick = GetTickCount64();
    reverse_offer_poll = reverse_tick;
    reverse_input_epoch = g_input_epoch;
    reverse_output = output;
    reverse_width = g_vid_w;
    reverse_height = g_vid_h;
    reverse_start_client = point;
    reverse_dst = g_dst;
    reverse_owner = ReverseOwner::pending;
    reverse_offer_state = 0;
    rdlog("armed id=%u point=%ld,%ld pinned=%d", reverse_gesture.id, point.x, point.y, reverse_pinned ? 1 : 0);
    return true;
}

static bool reverse_live(uint64_t now) {
    return reverse_gesture.id && reverse_video_ready() && reverse_input_epoch == g_input_epoch &&
           reverse_output == reverse_current_output() && reverse_width == g_vid_w && reverse_height == g_vid_h &&
           EqualRect(&reverse_dst, &g_dst) && reverse_context_live() &&
           now - reverse_tick < reverse_viewer::lifetime_ms && reverse_box.ready();
}
static bool reverse_outside(HWND h, POINT pointer) {
    RECT window{};
    return GetWindowRect(h, &window) &&
           reverse_gesture.can_exit(pointer, window, GetSystemMetrics(SM_CXDRAG), GetSystemMetrics(SM_CYDRAG));
}

// Retire the probe before any remote write, including a partial write. Replay
// the original press point, then the inside release/current point, in order.
static void reverse_replay(HWND h, const POINT* point, bool up) {
    if (!reverse_live(GetTickCount64()) || !surface_active(h) || GetCapture() != h ||
        !point || !PtInRect(&g_dst, *point) || (up == reverse_viewer::left_down())) {
        reverse_clear();
    } else {
        reverse_finish(ReverseOwner::remote);
        const auto nx = [](LONG x) { return (x - g_dst.left) * 10000LL / (g_dst.right - g_dst.left); };
        const auto ny = [](LONG y) { return (y - g_dst.top) * 10000LL / (g_dst.bottom - g_dst.top); };
        char batch[96];
        snprintf(batch, sizeof batch, "p %lld %lld\nb 0 d\np %lld %lld\n%s",
                 nx(reverse_start_client.x), ny(reverse_start_client.y), nx(point->x), ny(point->y),
                 up ? "b 0 u\n" : "");
        if (!input_send(batch)) {
            reverse_owner = ReverseOwner::discard;
            if (GetCapture() == h) ReleaseCapture();
        }
    }
    if (up) {
        reverse_owner = ReverseOwner::remote;
        if (GetCapture() == h) ReleaseCapture();
    }
}
static void reverse_replay_at_cursor(HWND h) {
    POINT point{};
    const bool valid = GetCursorPos(&point) && ScreenToClient(h, &point);
    reverse_replay(h, valid ? &point : nullptr, false);
}

static void reverse_confirm(HWND h) {
    const auto now = GetTickCount64();
    POINT point{};
    reverse_viewer::Candidate active;
    if (reverse_marker.armed() && reverse_live(now) && now - reverse_tick < reverse_viewer::prepare_ms &&
        surface_active(h) && GetCapture() == h && reverse_viewer::left_down() &&
        GetCursorPos(&point) && reverse_outside(h, point) &&
        reverse_box.candidate(reverse_gesture.id, active) == reverse_viewer::OfferStatus::ready)
        reverse_marker.confirm(GetTickCount64(), point, active);
}

// Use the captured up message's position, not a later cursor sample.
static bool reverse_publish_pinned(HWND h, POINT point) {
    reverse_viewer::Candidate active;
    reverse_viewer::Nonce nonce;
    const auto id = reverse_gesture.id;
    if (!reverse_marker.armed() ||
        reverse_box.candidate(id, active) != reverse_viewer::OfferStatus::ready ||
        !reverse_marker.accept(GetTickCount64(), point, active, nonce)) return false;
    const auto now = GetTickCount64();
    return reverse_owner == ReverseOwner::local && reverse_gesture.id == id && reverse_live(now) &&
           now - reverse_tick < reverse_viewer::prepare_ms && now < active.deadline &&
           GetCapture() == h && surface_active(h) && reverse_box.publish_receipt(id, nonce, point);
}
static void reverse_release(HWND h, POINT point) {
    const auto now = GetTickCount64();
    if (!reverse_live(now) || now - reverse_tick >= reverse_viewer::prepare_ms ||
        !surface_active(h) || GetCapture() != h || reverse_viewer::left_down() || !ClientToScreen(h, &point) || !reverse_outside(h, point) ||
        !(reverse_pinned ? reverse_publish_pinned(h, point) : reverse_box.publish_drop(reverse_gesture.id, point))) {
        rdlog("release dropped age=%llu ms marker=%d capture=%d left_down=%d",
              (unsigned long long)(now - reverse_tick), reverse_marker.armed() ? 1 : 0,
              GetCapture() == h ? 1 : 0, reverse_viewer::left_down() ? 1 : 0);
        reverse_clear();
        reverse_owner = ReverseOwner::remote;
        return;
    }
    reverse_owner = ReverseOwner::released;  // preserve through WM_CAPTURECHANGED
    ReleaseCapture();
}

static void reverse_poll_marker(uint64_t now) {
    if (now < reverse_offer_poll) return;
    reverse_offer_poll = now + 15;
    if (reverse_marker.armed() || reverse_target_requested) {
        reverse_viewer::Candidate candidate;
        auto result = reverse_box.candidate(reverse_gesture.id, candidate);
        if (reverse_marker.armed()) {
            if (!reverse_marker.live(now) || result != reverse_viewer::OfferStatus::ready ||
                !reverse_marker.matches(candidate)) reverse_clear();
        } else if (result != reverse_viewer::OfferStatus::waiting &&
                   (result == reverse_viewer::OfferStatus::rejected || candidate.deadline <= now ||
                    !reverse_marker.arm(g_wnd, reverse_hover, std::move(candidate), reverse_entries))) {
            rdlog("marker arm refused status=%d path=%ls", (int)result, candidate.path.c_str());
            reverse_clear();
        }
        return;
    }
    POINT pointer{};
    if (!GetCursorPos(&pointer) || !reverse_outside(g_wnd, pointer)) {
        reverse_hover_since = 0;
        return;
    }
    if (!reverse_hover_since || pointer.x != reverse_hover.x || pointer.y != reverse_hover.y) {
        reverse_hover_since = now;
        reverse_hover = pointer;
        return;
    }
    if (now - reverse_hover_since >= 150) {
        reverse_target_requested = reverse_box.request_target(reverse_gesture.id, reverse_hover);
        rdlog("target request sent=%d at %ld,%ld", reverse_target_requested ? 1 : 0, reverse_hover.x, reverse_hover.y);
        if (!reverse_target_requested) reverse_clear();
    }
}

static void reverse_poll(const std::atomic<int>& generation, int seen, HANDLE dock) {
    if (reverse_gesture.id && (reverse_generation != &generation || reverse_seen != seen || reverse_dock != dock))
        reverse_clear();
    reverse_generation = &generation;
    reverse_seen = seen;
    reverse_dock = dock;
    if (!reverse_gesture.id) return;
    const auto now = GetTickCount64();
    if (!reverse_live(now)) { reverse_clear(); return; }
    if (reverse_owner == ReverseOwner::released) {
        if (now < reverse_offer_poll) return;
        reverse_offer_poll = now + 15;
        const auto result = reverse_box.result(reverse_gesture.id);
        if (result != reverse_viewer::OfferStatus::waiting) {
            reverse_clear();
            puts(result == reverse_viewer::OfferStatus::ready ? "reverse file drag: copied" : "reverse file drag: rejected");
            fflush(stdout);
        }
        return;
    }
    if (!surface_active(g_wnd) || GetCapture() != g_wnd ||
        now - reverse_tick >= reverse_viewer::prepare_ms) {
        reverse_clear();
        return;
    }
    // If the physical button rose after pumping, let its queued up decide.
    if (reverse_owner == ReverseOwner::local) {
        if (reverse_pinned && reverse_viewer::left_down()) reverse_poll_marker(now);
        return;
    }
    if (!reverse_viewer::left_down()) return;
    if (reverse_entries.empty() && now - reverse_tick >= reverse_reserve_ms) {
        rdlog("reserve expired without offer after %llu ms", (unsigned long long)(now - reverse_tick));
        reverse_replay_at_cursor(g_wnd);
        return;
    }
    if (reverse_entries.empty()) {
        if (now < reverse_offer_poll) return;
        reverse_offer_poll = now + 15;
        const auto result = reverse_box.offer(reverse_gesture.id, reverse_entries);
        if ((int)result != reverse_offer_state) {
            reverse_offer_state = (int)result;
            rdlog("offer status=%d entries=%zu at %llu ms", (int)result, reverse_entries.size(),
                  (unsigned long long)(now - reverse_tick));
        }
        if (result == reverse_viewer::OfferStatus::rejected) reverse_replay_at_cursor(g_wnd);
        if (result != reverse_viewer::OfferStatus::ready) return;
    }
    POINT pointer{};
    if (!GetCursorPos(&pointer) || !reverse_outside(g_wnd, pointer)) {
        if (now - reverse_tick >= reverse_reserve_ready_ms) {
            rdlog("pointer stayed inside for %llu ms, replaying", (unsigned long long)(now - reverse_tick));
            reverse_replay_at_cursor(g_wnd);
        }
        return;
    }
    reverse_owner = ReverseOwner::local;
    rdlog("took over press after %llu ms at %ld,%ld", (unsigned long long)(now - reverse_tick), pointer.x, pointer.y);
    win_shortcuts.blur();
    SetCursor(LoadCursor(nullptr, IDC_ARROW));
}
