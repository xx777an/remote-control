#include <cassert>
#include <cstdio>
#include <utility>
#include <vector>
#include "win_shortcuts.hpp"

int main() {
    WinShortcuts r;
    using Edge = std::pair<unsigned, bool>;
    std::vector<Edge> events;
    const auto q = [&](unsigned vk, bool up, bool) { events.emplace_back(vk, up); return true; };
    constexpr unsigned L = 0x5b, R = 0x5c, V = 0x56, E = 0x45;
    for (auto win : {L, R}) {
        assert(r.route(win, false, true, q));
        assert(r.route(V, false, true, q));
        assert(r.route(win, true, true, q));
        assert(r.route(V, true, true, q));
        assert((events == std::vector<Edge>{{win,false},{V,false},{win,true},{V,true}}));
        events.clear();
    }
    assert(!r.route(L, false, false, q));
    assert(!r.route(V, false, true, q)); // Win was pressed outside the viewer
    assert(!r.route(V, true, true, q));
    assert(!r.route(L, true, true, q));
    assert(r.route(L, false, true, q));
    assert(r.route(V, false, true, q));
    r.blur(); // focus handler releases remote keys with the existing reset command
    assert(r.route(V, true, false, q));
    assert(r.route(L, true, false, q));
    assert(!r.route(V, false, false, q));
    assert((events == std::vector<Edge>{{L,false},{V,false}}));
    events.clear();
    assert(!r.route(E, false, true, q)); // ordinary keys use the existing path
    assert(!r.route(E, true, true, q));
    assert(r.route(R, false, true, q));
    assert(r.route(E, false, true, q));
    assert(r.route(E, true, true, q));
    assert(r.route(R, true, true, q));
    assert((events == std::vector<Edge>{{R,false},{E,false},{E,true},{R,true}}));
    const auto fail = [](unsigned, bool, bool) { return false; };
    assert(!r.route(L, false, true, fail));
    assert(!r.route(V, false, true, q));
    puts("WIN_SHORTCUT_ROUTE_PASS");
}
