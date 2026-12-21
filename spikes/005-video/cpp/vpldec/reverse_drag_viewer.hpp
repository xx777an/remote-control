#pragma once
#include "drop_geometry.hpp"
#include <windows.h>
#include <array>
#include <cstring>
#include <string>
#include <string_view>
#include <vector>

namespace reverse_viewer {
constexpr uint64_t max_batch = uint64_t(1) << 31;
constexpr uint64_t prepare_ms = 5000;
constexpr uint64_t lifetime_ms = 600000;


struct Gesture {
    uint32_t id = 0;
    POINT start{};
    void begin(uint32_t next, POINT screen) { id = next; start = screen; }
    void clear() { id = 0; }
    bool can_exit(POINT screen, RECT window, int dx, int dy) const {
        if (!id || PtInRect(&window, screen)) return false;
        const int64_t x = int64_t(screen.x) - start.x, y = int64_t(screen.y) - start.y;
        return x >= dx || x <= -int64_t(dx) || y >= dy || y <= -int64_t(dy);
    }
};

struct Entry { std::wstring name; uint64_t size; };
using Nonce = std::array<unsigned char, 16>;
struct Candidate { uint64_t deadline{}; Nonce nonce{}; std::wstring path; };
enum class OfferStatus { waiting, rejected, ready };

class Mailbox {
    std::wstring root_, stage_, ready_, intent_, drop_, target_, receipt_;
    struct Handle {
        HANDLE value;
        ~Handle() { if (value != INVALID_HANDLE_VALUE) CloseHandle(value); }
        explicit operator bool() const { return value != INVALID_HANDLE_VALUE; }
    };
    struct Reader {
        const unsigned char* data;
        size_t left;
        template<class T> bool get(T& n) {
            if (left < sizeof n) return false;
            // Windows viewer targets are little endian; byte-copy avoids struct padding.
            std::memcpy(&n, data, sizeof n);
            data += sizeof n;
            left -= sizeof n;
            return true;
        }
    };
    bool publish(const std::wstring& dest, const void* bytes, DWORD size) const {
        {
            Handle f{CreateFileW(stage_.c_str(), GENERIC_WRITE, 0, nullptr, CREATE_NEW,
                                 FILE_ATTRIBUTE_TEMPORARY, nullptr)};
            if (!f) return false;
            DWORD written = 0;
            if (WriteFile(f.value, bytes, size, &written, nullptr) && written == size) size = 0;
        }
        if (!size && MoveFileExW(stage_.c_str(), dest.c_str(), 0)) return true;
        DeleteFileW(stage_.c_str());
        return false;
    }
    // Hold the exact object open without delete sharing. Disposition-by-handle
    // cannot accidentally remove an offer or response that replaced this one.
    template<class Parse>
    OfferStatus consume(const wchar_t* leaf, DWORD limit, Parse parse, bool remove_record = true) const {
        Handle f{CreateFileW((root_ + leaf).c_str(), GENERIC_READ | (remove_record ? DELETE : 0),
                            FILE_SHARE_READ | (remove_record ? 0 : FILE_SHARE_DELETE),
                            nullptr, OPEN_EXISTING, FILE_FLAG_OPEN_REPARSE_POINT, nullptr)};
        if (!f) return OfferStatus::waiting;
        BY_HANDLE_FILE_INFORMATION info{};
        if (GetFileType(f.value) != FILE_TYPE_DISK || !GetFileInformationByHandle(f.value, &info) ||
            info.dwFileAttributes & (FILE_ATTRIBUTE_DIRECTORY | FILE_ATTRIBUTE_REPARSE_POINT))
            return OfferStatus::rejected;
        if (info.nFileSizeHigh || info.nFileSizeLow > limit) return OfferStatus::rejected;
        std::vector<unsigned char> bytes(info.nFileSizeLow);
        DWORD got = 0;
        if (!bytes.empty() && (!ReadFile(f.value, bytes.data(), info.nFileSizeLow, &got, nullptr) ||
                               got != info.nFileSizeLow)) return OfferStatus::rejected;
        Reader r{bytes.data(), bytes.size()};
        auto status = parse(r);
        if (remove_record && status != OfferStatus::waiting) {
            FILE_DISPOSITION_INFO remove{TRUE};
            if (!SetFileInformationByHandle(f.value, FileDispositionInfo, &remove, sizeof remove))
                return OfferStatus::rejected;
        }
        return status;
    }
public:
    explicit Mailbox(const std::wstring& dir) {
        if (dir.empty()) return;
        root_ = dir + L"/";
        ready_ = root_ + L"ready";
        intent_ = root_ + L"reverse.intent";
        drop_ = root_ + L"reverse.drop";
        target_ = root_ + L"reverse.target";
        receipt_ = root_ + L"reverse.receipt";
        stage_ = root_ + L"reverse.stage-" + std::to_wstring(GetCurrentProcessId()) +
                 L"-" + std::to_wstring(GetTickCount64());
    }
    bool ready() const noexcept {
        if (ready_.empty()) return false;
        const auto flags = GetFileAttributesW(ready_.c_str());
        return flags != INVALID_FILE_ATTRIBUTES && !(flags & (FILE_ATTRIBUTE_DIRECTORY | FILE_ATTRIBUTE_REPARSE_POINT));
    }
    bool publish_intent(uint32_t id, uint32_t output, uint32_t w, uint32_t h, DropPoint p, bool pinned = false) const {
        if (!id || output >= 32 || !w || !h || p.x < 0 || p.y < 0 ||
            uint32_t(p.x) >= w || uint32_t(p.y) >= h || !ready()) return false;
        unsigned char bytes[36];
        const uint64_t tick = GetTickCount64();
        const uint32_t fields[] = {pinned ? 0x32565244u : 0x31565244u, id, output, w, h, uint32_t(p.x), uint32_t(p.y)};
        std::memcpy(bytes, &tick, sizeof tick);
        std::memcpy(bytes + sizeof tick, fields, sizeof fields);
        return publish(intent_, bytes, sizeof bytes);
    }
    OfferStatus offer(uint32_t id, std::vector<Entry>& out) const {
        std::vector<Entry> entries;
        const auto result = consume(L"reverse.offer", 8 + 32 * (12 + 255 * 4), [&](Reader r) {
            uint32_t received = 0, count = 0;
            if (!r.get(received)) return OfferStatus::rejected;
            if (received != id) return OfferStatus::waiting;
            if (!r.get(count) || !count || count > 32) return OfferStatus::rejected;
            uint64_t remaining = max_batch;
            for (uint32_t i = 0; i < count; ++i) {
                uint64_t size = 0;
                uint32_t len = 0;
                if (!r.get(size) || size > remaining || !r.get(len) || !len || len > 255 * 4 || len > r.left)
                    return OfferStatus::rejected;
                remaining -= size;
                const auto text = reinterpret_cast<const char*>(r.data);
                const int length = MultiByteToWideChar(CP_UTF8, MB_ERR_INVALID_CHARS, text, int(len), nullptr, 0);
                if (length <= 0 || length > 255) return OfferStatus::rejected;
                std::wstring name(length, 0);
                if (MultiByteToWideChar(CP_UTF8, MB_ERR_INVALID_CHARS, text, int(len), name.data(), length) != length ||
                    name.find_first_of(L"\\/:*?\"<>|") != std::wstring::npos || name.back() == L'.' || name.back() == L' ')
                    return OfferStatus::rejected;
                for (wchar_t c : name) if (c < 32) return OfferStatus::rejected;
                for (const auto& item : entries) if (CompareStringOrdinal(item.name.c_str(), -1, name.c_str(), -1, TRUE) == CSTR_EQUAL)
                    return OfferStatus::rejected;
                entries.push_back({std::move(name), size});
                r.data += len;
                r.left -= len;
            }
            return r.left ? OfferStatus::rejected : OfferStatus::ready;
        });
        if (result == OfferStatus::ready) out = std::move(entries);
        return result;
    }
    bool publish_drop(uint32_t id, POINT point) const {
        if (!id || !ready()) return false;
        unsigned char bytes[12];
        const int32_t coords[] = {point.x, point.y};
        std::memcpy(bytes, &id, sizeof id);
        std::memcpy(bytes + sizeof id, coords, sizeof coords);
        return publish(drop_, bytes, sizeof bytes);
    }
    bool request_target(uint32_t id, POINT point) const {
        const uint32_t words[] = {id, uint32_t(point.x), uint32_t(point.y)};
        return id && ready() && publish(target_, words, sizeof words);
    }
    OfferStatus candidate(uint32_t id, Candidate& out) const {
        return consume(L"reverse.candidate", 28 + 4096, [&](Reader r) {
            uint32_t got_id{};
            if (!r.get(got_id)) return OfferStatus::rejected;
            if (got_id != id) return OfferStatus::waiting;
            if (!r.get(out.deadline) || !r.get(out.nonce) || !r.left) return OfferStatus::rejected;
            const auto text = reinterpret_cast<const char*>(r.data);
            const int n = MultiByteToWideChar(CP_UTF8, MB_ERR_INVALID_CHARS, text, int(r.left), nullptr, 0);
            if (n <= 0) return OfferStatus::rejected;
            out.path.resize(n);
            if (MultiByteToWideChar(CP_UTF8, MB_ERR_INVALID_CHARS, text, int(r.left), out.path.data(), n) != n)
                return OfferStatus::rejected;
            for (auto ch : out.path) if (ch < 32) return OfferStatus::rejected;
            return OfferStatus::ready;
        }, false);
    }
    bool publish_receipt(uint32_t id, const Nonce& nonce, POINT point) const {
        if (!id || !ready()) return false;
        unsigned char bytes[28];
        const int32_t coords[] = {point.x, point.y};
        std::memcpy(bytes, &id, sizeof id);
        std::memcpy(bytes + 4, nonce.data(), nonce.size());
        std::memcpy(bytes + 20, coords, sizeof coords);
        return publish(receipt_, bytes, sizeof bytes);
    }
    OfferStatus result(uint32_t id) const {
        return consume(L"reverse.result", 8, [&](Reader r) {
            uint32_t got_id = 0, ok = 0;
            if (!r.get(got_id)) return OfferStatus::rejected;
            if (got_id != id) return OfferStatus::waiting;
            if (!r.get(ok) || ok > 1 || r.left) return OfferStatus::rejected;
            return ok ? OfferStatus::ready : OfferStatus::rejected;
        });
    }
    void finish() const {
        if (root_.empty()) return;
        DeleteFileW(intent_.c_str());
        DeleteFileW(drop_.c_str());
        DeleteFileW(target_.c_str());
        DeleteFileW(receipt_.c_str());
    }
};

inline bool left_down() {
    const auto key = GetSystemMetrics(SM_SWAPBUTTON) ? VK_RBUTTON : VK_LBUTTON;
    return (GetAsyncKeyState(key) & 0x8000) != 0;
}

} // namespace reverse_viewer
