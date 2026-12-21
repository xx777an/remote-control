#include "../spikes/005-video/cpp/vpldec/reverse_drag_viewer.hpp"
#include <cassert>
#include <filesystem>
#include <fstream>
using namespace reverse_viewer;

int wmain(int argc, wchar_t** argv) {
    assert(argc == 2);
    Mailbox box(argv[1]);
    const auto write = [&](const wchar_t* name, const auto& bytes) {
        std::ofstream f(std::filesystem::path(argv[1]) / name, std::ios::binary);
        f.write(reinterpret_cast<const char*>(bytes.data()), bytes.size());
    };
    Gesture g;
    g.begin(7, {15, 15});
    assert(!g.can_exit({20, 20}, {0, 0, 100, 100}, 4, 4));
    assert(g.can_exit({100, 20}, {0, 0, 100, 100}, 4, 4));
    g.begin(8, {99, 15});
    assert(!g.can_exit({100, 15}, {0, 0, 100, 100}, 4, 4));
    g.clear();
    assert(!g.can_exit({200, 20}, {0, 0, 100, 100}, 4, 4));
    assert(!box.publish_intent(8, 2, 1920, 1080, {12, 34}));
    std::ofstream(std::filesystem::path(argv[1]) / L"ready");
    assert(box.publish_intent(8, 2, 1920, 1080, {12, 34}));
    assert(std::filesystem::file_size(std::filesystem::path(argv[1]) / L"reverse.intent") == 36);
    const std::vector<unsigned char> offer{8,0,0,0,1,0,0,0, 4,0,0,0,0,0,0,0, 2,0,0,0,0xc3,0xa9};
    auto stale = offer;
    stale[0] = 7;
    write(L"reverse.offer", stale);
    std::vector<Entry> entries;
    assert(box.offer(8, entries) == OfferStatus::waiting);
    auto malformed = offer;
    malformed.push_back(0);
    write(L"reverse.offer", malformed);
    assert(box.offer(8, entries) == OfferStatus::rejected);
    auto path = offer;
    path[20] = 'a'; path[21] = '/';
    write(L"reverse.offer", path);
    assert(box.offer(8, entries) == OfferStatus::rejected);
    write(L"reverse.offer", offer);
    assert(box.offer(8, entries) == OfferStatus::ready);
    assert(entries.size() == 1 && entries[0].name == L"\u00e9" && entries[0].size == 4);
    assert(!std::filesystem::exists(std::filesystem::path(argv[1]) / L"reverse.drop"));
    assert(box.publish_drop(8, {-50, 31}));
    assert(!box.publish_drop(8, {0, 0}));
    assert(std::filesystem::file_size(std::filesystem::path(argv[1]) / L"reverse.drop") == 12);
    const std::vector<unsigned char> response{8,0,0,0,1,0,0,0};
    auto wrong = response; wrong[0] = 7;
    write(L"reverse.result", wrong);
    assert(box.result(8) == OfferStatus::waiting);
    auto invalid = response; invalid[4] = 2;
    write(L"reverse.result", invalid);
    assert(box.result(8) == OfferStatus::rejected);
    write(L"reverse.result", response);
    assert(box.result(8) == OfferStatus::ready);
    box.finish();
    assert(!std::filesystem::exists(std::filesystem::path(argv[1]) / L"reverse.intent"));
    assert(!std::filesystem::exists(std::filesystem::path(argv[1]) / L"reverse.drop"));
    puts("reverse viewer gesture and mailbox checks passed");
}
