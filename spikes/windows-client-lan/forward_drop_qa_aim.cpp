// Read-only preflight for the stock viewer on an active Windows input desktop.
// Does not move the cursor, inject events, activate windows, or read pixels.
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <cerrno>

#include <cstdio>
#include <cstdlib>
#include <cwchar>
#include <vector>

namespace {
int stop(const char* why) {
    std::fprintf(stderr, "DROP_AIM_NOT_READY %s%c", why, 10);
    return 1;
}
bool number(const wchar_t* s, long& result) {
    wchar_t* tail{};
    errno = 0;
    result = std::wcstol(s, &tail, 10);
    return s != tail && *tail == 0 && errno == 0;
}
bool object_named(HANDLE object, const wchar_t* expected) {
    wchar_t name[64]{};
    DWORD size{};
    return object && GetUserObjectInformationW(object, UOI_NAME, name, sizeof(name), &size) &&
           std::wcscmp(name, expected) == 0;
}
bool integrity(HANDLE process, DWORD& rid) {
    HANDLE token{};
    if (!OpenProcessToken(process, TOKEN_QUERY, &token)) return false;
    DWORD size{};
    GetTokenInformation(token, TokenIntegrityLevel, nullptr, 0, &size);
    if (size < sizeof(TOKEN_MANDATORY_LABEL) || size > 4096) {
        CloseHandle(token);
        return false;
    }
    std::vector<BYTE> data(size);
    const BOOL ok = GetTokenInformation(token, TokenIntegrityLevel, data.data(), size, &size);
    CloseHandle(token);
    if (!ok) return false;
    const PSID sid = reinterpret_cast<TOKEN_MANDATORY_LABEL*>(data.data())->Label.Sid;
    if (!IsValidSid(sid) || !*GetSidSubAuthorityCount(sid)) return false;
    rid = *GetSidSubAuthority(sid, *GetSidSubAuthorityCount(sid) - 1);
    return true;
}
bool user_sid(HANDLE process, std::vector<BYTE>& data) {
    HANDLE token{};
    if (!OpenProcessToken(process, TOKEN_QUERY, &token)) return false;
    DWORD size{};
    GetTokenInformation(token, TokenUser, nullptr, 0, &size);
    if (size < sizeof(TOKEN_USER) || size > 4096) {CloseHandle(token); return false;}
    data.resize(size);
    const bool ok = GetTokenInformation(token, TokenUser, data.data(), size, &size) != FALSE;
    CloseHandle(token);
    return ok && IsValidSid(reinterpret_cast<const TOKEN_USER*>(data.data())->User.Sid);
}
bool equal_user(HANDLE source, HANDLE viewer) {
    std::vector<BYTE> a,b;
    return user_sid(source,a) && user_sid(viewer,b) &&
           EqualSid(reinterpret_cast<const TOKEN_USER*>(a.data())->User.Sid,
                    reinterpret_cast<const TOKEN_USER*>(b.data())->User.Sid);
}
bool stock_explorer(HANDLE p) {
    wchar_t path[32768]{}, dir[MAX_PATH]{};
    DWORD n = 32768;
    const UINT len = GetWindowsDirectoryW(dir, MAX_PATH);
    if (!len || len >= MAX_PATH-14 || !QueryFullProcessImageNameW(p, 0, path, &n)) return false;
    const wchar_t tail[] = {92,L'e',L'x',L'p',L'l',L'o',L'r',L'e',L'r',L'.',L'e',L'x',L'e',0};
    std::wcscat(dir, tail);
    return CompareStringOrdinal(path, -1, dir, -1, TRUE) == CSTR_EQUAL;
}
}

int wmain(int argc, wchar_t** argv) {
    if (argc != 5 && argc != 6) {
        std::fputs("usage: drop-aim.exe <absolute viewer image> <viewer pid> <screen x> <screen y> [source Explorer pid]", stderr);
        return 2;
    }
    long pid{}, x{}, y{};
    if (!number(argv[2], pid) || pid <= 0 || !number(argv[3], x) || !number(argv[4], y))
        return stop("bad arguments");
    using SetDpi = BOOL(WINAPI*)(HANDLE);
    const auto dpi = reinterpret_cast<SetDpi>(GetProcAddress(GetModuleHandleW(L"user32.dll"), "SetProcessDpiAwarenessContext"));
    if (!dpi || !dpi(reinterpret_cast<HANDLE>(static_cast<INT_PTR>(-4)))) return stop("physical DPI unavailable");
    const HDESK input = OpenInputDesktop(0, FALSE, DESKTOP_READOBJECTS);
    const bool active = object_named(GetProcessWindowStation(), L"WinSta0") &&
                        object_named(input, L"Default") &&
                        object_named(GetThreadDesktop(GetCurrentThreadId()), L"Default");
    if (input) CloseDesktop(input);
    DWORD session{};
    if (!active || !ProcessIdToSessionId(GetCurrentProcessId(), &session) || !session ||
        session != WTSGetActiveConsoleSessionId()) return stop("not the active Default console desktop");

    const POINT p{x, y};
    if (!MonitorFromPoint(p, MONITOR_DEFAULTTONULL)) return stop("point is not on a display");
    const HWND hit = WindowFromPoint(p);
    const HWND root = GetAncestor(hit, GA_ROOT);
    DWORD owner{};
    wchar_t cls[64]{};
    const bool owner_known = hit && GetWindowThreadProcessId(hit, &owner);
    const bool same_pid = owner_known && owner == static_cast<DWORD>(pid);
    const bool top_level = root == hit;
    const bool visible = hit && IsWindowVisible(hit) && !IsIconic(hit);
    const bool viewer_class = hit && GetClassNameW(hit, cls, 64) && std::wcscmp(cls, L"vpldec-s42") == 0;
    if (!same_pid || !top_level || !visible || !viewer_class) {
        std::fprintf(stderr,"DROP_AIM_HIT same_pid=%d top_level=%d visible=%d viewer_class=%d%c",
                     int(same_pid), int(top_level), int(visible), int(viewer_class), 10);
        return stop("point does not hit the exact candidate's viewer HWND");
    }
    RECT client{};
    POINT local = p;
    if (!ScreenToClient(hit, &local) || !GetClientRect(hit, &client) || !PtInRect(&client, local) ||
        !(GetWindowLongPtrW(hit, GWL_EXSTYLE) & WS_EX_ACCEPTFILES)) return stop("outside a drop-accepting client area");

    HANDLE process = OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, FALSE, owner);
    if (!process) return stop("candidate process not available");
    wchar_t image[32768]{}, expected[32768]{};
    DWORD count = 32768, il{};
    const DWORD chars = GetFullPathNameW(argv[1], 32768, expected, nullptr);
    const bool image_ok = chars && chars < 32768 && QueryFullProcessImageNameW(process, 0, image, &count) &&
                          CompareStringOrdinal(image, -1, expected, -1, TRUE) == CSTR_EQUAL;
    const bool have_level = integrity(process, il);
    bool permitted = have_level && il == SECURITY_MANDATORY_MEDIUM_RID;
    // Accept the native level only if Explorer and the limited launch context
    // already match it. This probe changes no token or message filter.
    if (!permitted && argc == 6 && have_level && il == SECURITY_MANDATORY_HIGH_RID) {
        long source_pid{};
        DWORD source_session{}, source_level{}, self_level{};
        if (number(argv[5], source_pid) && source_pid > 0 &&
            ProcessIdToSessionId(static_cast<DWORD>(source_pid), &source_session) && source_session == session &&
            integrity(GetCurrentProcess(), self_level) && self_level == il) {
            HANDLE src = OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, FALSE, static_cast<DWORD>(source_pid));
            if (src) {
                permitted = stock_explorer(src) && equal_user(src, process) && integrity(src, source_level) && source_level == il;
                CloseHandle(src);
            }
        }
    }
    CloseHandle(process);
    if (!image_ok || !permitted) {
        std::fprintf(stderr,"DROP_AIM_IMAGE match=%d integrity=%lu%c",int(image_ok),il,10);
        return stop("viewer image or same-level Explorer verification failed");
    }
    if (WindowFromPoint(p) != hit) return stop("hit changed during preflight");
    std::printf("DROP_AIM_READY pid=%lu hwnd=%p screen=%ld,%ld client=%ld,%ld%c",
                owner, static_cast<void*>(hit), x, y, local.x, local.y, 10);
    return 0;
}
