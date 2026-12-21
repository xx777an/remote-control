#pragma once
#include <windows.h>
#include <string>
#include <cstdio>
#include <iterator>

// Published atomically into the launcher's private, per-viewer directory.
static bool audio_muted = false;
static int audio_level = 100;
static std::wstring audio_settings;
static HANDLE audio_window_marker = INVALID_HANDLE_VALUE;
static constexpr UINT audio_mute_command = 0x6a00;
static constexpr UINT audio_level_base = 0x6b00;

static void audio_init(int output) {
    wchar_t path[32768];
    const auto n = GetEnvironmentVariableW(L"RTC_AUDIO_CONTROLS", path, DWORD(std::size(path)));
    if (!n || n >= std::size(path)) return;
    audio_settings.assign(path, n);
    wchar_t windowed[2]{};
    if (output < 0 || GetEnvironmentVariableW(L"RTC_AUDIO_WINDOWS", windowed, 2) != 1 || windowed[0] != L'1') return;
    audio_settings += L".window-" + std::to_wstring(GetCurrentProcessId());
    DeleteFileW(audio_settings.c_str());
    DeleteFileW((audio_settings + L".tmp").c_str());
    const auto live = audio_settings + L".live";
    audio_window_marker = CreateFileW(live.c_str(), GENERIC_WRITE, FILE_SHARE_READ | FILE_SHARE_DELETE,
                                     nullptr, CREATE_NEW, FILE_ATTRIBUTE_TEMPORARY | FILE_FLAG_DELETE_ON_CLOSE, nullptr);
    if (audio_window_marker == INVALID_HANDLE_VALUE) { audio_settings.clear(); return; }
    audio_muted = true; // The same remote desktop mix must not play twice when a tab is detached.
}

static void audio_end() {
    if (audio_window_marker != INVALID_HANDLE_VALUE) {
        CloseHandle(audio_window_marker);
        audio_window_marker = INVALID_HANDLE_VALUE;
        DeleteFileW(audio_settings.c_str());
        DeleteFileW((audio_settings + L".tmp").c_str());
    }
    audio_settings.clear();
}

static bool audio_command(UINT cmd) {
    if (cmd != audio_mute_command && cmd != audio_level_base + 25 && cmd != audio_level_base + 50 &&
        cmd != audio_level_base + 75 && cmd != audio_level_base + 100) return false;
    if (audio_settings.empty()) return false;
    const bool new_mute = cmd == audio_mute_command ? !audio_muted : false;
    const int new_level = cmd == audio_mute_command ? audio_level : int(cmd - audio_level_base);
    const auto tmp = audio_settings + L".tmp";
    if (FILE* f = _wfopen(tmp.c_str(), L"wb")) {
        const bool written = std::fprintf(f, "%d %d", int(new_mute), new_level) > 0;
        const bool closed = std::fclose(f) == 0;
        if (written && closed && MoveFileExW(tmp.c_str(), audio_settings.c_str(), MOVEFILE_REPLACE_EXISTING)) {
            audio_muted = new_mute;
            audio_level = new_level;
        } else DeleteFileW(tmp.c_str());
    }
    return true;
}

static bool audio_set_level(int level) {
    if (audio_settings.empty()) return false;
    if (level < 0) level = 0;
    if (level > 100) level = 100;
    const auto tmp = audio_settings + L".tmp";
    if (FILE* f = _wfopen(tmp.c_str(), L"wb")) {
        const bool written = std::fprintf(f, "0 %d", level) > 0;
        const bool closed = std::fclose(f) == 0;
        if (written && closed && MoveFileExW(tmp.c_str(), audio_settings.c_str(), MOVEFILE_REPLACE_EXISTING)) {
            audio_muted = false;
            audio_level = level;
            return true;
        }
        DeleteFileW(tmp.c_str());
    }
    return false;
}

static bool audio_menu(HWND h, LPARAM point) {
    if (audio_settings.empty()) return false;
    HMENU menu = CreatePopupMenu();
    if (!menu) return false;
    AppendMenuW(menu, MF_STRING | (audio_muted ? MF_CHECKED : 0), audio_mute_command, L"\u9759\u97f3");
    AppendMenuW(menu, MF_SEPARATOR, 0, nullptr);
    const int levels[] = {25, 50, 75, 100};
    for (const int value : levels) {
        const auto name = L"\u97f3\u91cf " + std::to_wstring(value) + L"%";
        AppendMenuW(menu, MF_STRING | (audio_level == value ? MF_CHECKED : 0), audio_level_base + UINT(value), name.c_str());
    }
    const UINT cmd = TrackPopupMenu(menu, TPM_RETURNCMD | TPM_NONOTIFY | TPM_RIGHTBUTTON,
                                    short(LOWORD(point)), short(HIWORD(point)), 0, h, nullptr);
    DestroyMenu(menu);
    if (cmd) PostMessageW(h, WM_COMMAND, cmd, 0);
    return true;
}
