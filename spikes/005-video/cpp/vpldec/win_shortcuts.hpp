#pragma once
#include <array>
#include <cstdint>

// A key pair stays on the side that owned its down edge, even across focus loss.
struct WinShortcuts {
    enum Owner : unsigned char { none, local, remote, drain };
    std::array<Owner, 256> keys{};
    std::uint32_t generation = 0;

    void blur() {
        ++generation;
        for (auto& key : keys) if (key == remote) key = drain;
    }

    template<typename Enqueue>
    bool route(unsigned vk, bool up, bool focused, Enqueue enqueue) {
        if (vk >= keys.size()) return false;
        auto& key = keys[vk];
        const bool win = vk == 0x5b || vk == 0x5c;
        if (key == remote || key == drain) {
            const bool send = focused && key == remote;
            if (up) key = none;
            if (send && (up || !win)) enqueue(vk, up, !up);
            return true;
        }
        if (up) {
            key = none;
            return false;
        }
        const bool chord = keys[0x5b] == remote || keys[0x5c] == remote;
        if (key == none && focused && (win || chord) && enqueue(vk, false, false)) {
            key = remote;
            return true;
        }
        key = local;
        return false;
    }
};
