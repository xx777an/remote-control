#pragma once
#include <shellapi.h>
#include <string>
#include <vector>
#include "drop_geometry.hpp"

// The controller's clipboard supervisor owns this private per-view mailbox.
// Paths are local-only; the authenticated peer sees basenames and sizes only.
static inline std::wstring drop_mailbox() {
    wchar_t path[1024];
    const DWORD len = GetEnvironmentVariableW(L"RTC_DROP_MAILBOX", path, 1024);
    return len && len < 1024 ? std::wstring(path, len) : std::wstring();
}

static inline bool queue_file_drop(HDROP drop, RECT video, int output, int width, int height) {
    struct Release { HDROP h; ~Release() { DragFinish(h); } } release{drop};
    if (output < 0 || output >= 32) return false;
    POINT point{};
    DropPoint p;
    if (!DragQueryPoint(drop, &point) || !map_drop(video, point, width, height, p)) return false;
    const auto dir = drop_mailbox();
    if (dir.empty() || GetFileAttributesW((dir + L"/ready").c_str()) == INVALID_FILE_ATTRIBUTES) return false;
    const UINT count = DragQueryFileW(drop, 0xffffffff, nullptr, 0);
    if (!count || count > 32) return false;
    std::vector<std::wstring> paths;
    for (UINT i = 0; i < count; ++i) {
        const UINT size = DragQueryFileW(drop, i, nullptr, 0);
        if (!size || size > 16384) return false;
        std::wstring name(size + 1, 0);
        if (DragQueryFileW(drop, i, name.data(), size + 1) != size) return false;
        name.resize(size);
        paths.push_back(std::move(name));
    }
    const auto stage = dir + L"/stage-" + std::to_wstring(GetCurrentProcessId());
    const auto pending = dir + L"/pending";
    HANDLE file = CreateFileW(stage.c_str(), GENERIC_WRITE, 0, nullptr, CREATE_NEW,
                              FILE_ATTRIBUTE_TEMPORARY, nullptr);
    if (file == INVALID_HANDLE_VALUE) return false;
    auto put = [&](const void* data, DWORD n) {
        DWORD actual = 0;
        return WriteFile(file, data, n, &actual, nullptr) && actual == n;
    };
    const uint64_t tick = GetTickCount64();
    const uint32_t head[] = {0x31504452, uint32_t(output), uint32_t(width), uint32_t(height),
                             uint32_t(p.x), uint32_t(p.y), count};
    bool ok = put(&tick, sizeof(tick)) && put(head, sizeof(head));
    for (const auto& name : paths) {
        uint32_t size = uint32_t(name.size());
        ok = ok && put(&size, sizeof(size)) && put(name.data(), size * sizeof(wchar_t));
    }
    CloseHandle(file);
    if (ok && MoveFileExW(stage.c_str(), pending.c_str(), 0)) return true;
    DeleteFileW(stage.c_str());
    return false;
}
