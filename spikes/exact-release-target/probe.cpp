// Non-deployable. Reuse the existing isolated fixture and UIA/MSAA locator.
#define wmain unused_fixture_main
#include "../../tools/spike_s72_hit.cpp"
#undef wmain
#include <cstring>
#include <filesystem>

namespace {
using Path = std::filesystem::path;
struct Target {
    POINT point{};
    HWND root{}, surface{}, view{};
    DWORD process{};
    Com<IUnknown> identity;
    std::wstring path;
    FILE_ID_INFO directory_id{};
    HANDLE directory = INVALID_HANDLE_VALUE;
    Target() = default;
    Target(const Target&) = delete;
    Target& operator=(const Target&) = delete;
    ~Target() { if (directory != INVALID_HANDLE_VALUE) CloseHandle(directory); }
};
bool same_point(POINT a, POINT b) { return a.x == b.x && a.y == b.y; }

bool browse(IExplorerBrowser* browser, const Path& path) {
    PIDLIST_ABSOLUTE raw{};
    const auto hr = SHParseDisplayName(path.c_str(), nullptr, &raw, 0, nullptr);
    std::unique_ptr<ITEMIDLIST_ABSOLUTE, Free> folder(raw);
    return hr == S_OK && folder && SUCCEEDED(browser->BrowseToIDList(folder.get(), SBSP_ABSOLUTE));
}

bool sample(IExplorerBrowser* browser, HWND root, const Path& expected, Target& out) {
    Com<IShellView> view;
    Com<IFolderView> items;
    const auto end = GetTickCount64() + 4000;
    for (;;) {
        pump();
        int count{};
        if (SUCCEEDED(browser->GetCurrentView(IID_IShellView, reinterpret_cast<void**>(view.out()))) &&
            view.p && SUCCEEDED(view->QueryInterface(IID_IFolderView, reinterpret_cast<void**>(items.out()))) &&
            items.p && resolve_parent(items.p) == expected.wstring() &&
            items->ItemCount(SVGIO_ALLVIEW, &count) == S_OK && count == 2) break;
        if (GetTickCount64() >= end) return false;
        Sleep(10);
    }
    if (FAILED(view->GetWindow(&out.view)) || !out.view ||
        FAILED(view->QueryInterface(IID_IUnknown, reinterpret_cast<void**>(out.identity.out()))) ||
        !out.identity.p) return false;
    EnumChildWindows(out.view, enum_surface, LPARAM(&out.surface));
    if (!out.surface || GetAncestor(out.surface, GA_ROOT) != root) return false;
    out.root = root;
    if (!GetWindowThreadProcessId(out.surface, &out.process)) return false;
    const auto hit = observe_pumping(out.surface);
    if (!hit.ready || hit.hit_child != L"Child" || fixture_top(root, hit.child) != root) return false;
    const auto dest = resolve(items.p, *hit.hit_child);
    if (!dest || *dest != (expected / L"Child").wstring()) return false;
    out.point = hit.child;
    out.path = *dest;
    // Read-only identity check for fixture-owned plain directories. Retain the
    // handle even across rename so the old directory remains a distinct object.
    out.directory = CreateFileW(out.path.c_str(), FILE_READ_ATTRIBUTES,
                                FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE, nullptr,
                                OPEN_EXISTING, FILE_FLAG_BACKUP_SEMANTICS | FILE_FLAG_OPEN_REPARSE_POINT, nullptr);
    FILE_ATTRIBUTE_TAG_INFO attributes{};
    return out.directory != INVALID_HANDLE_VALUE &&
           GetFileInformationByHandleEx(out.directory, FileAttributeTagInfo, &attributes, sizeof attributes) &&
           (attributes.FileAttributes & (FILE_ATTRIBUTE_DIRECTORY | FILE_ATTRIBUTE_REPARSE_POINT)) == FILE_ATTRIBUTE_DIRECTORY &&
           GetFileInformationByHandleEx(out.directory, FileIdInfo, &out.directory_id, sizeof out.directory_id);
}

bool same_win32(const Target& a, const Target& b) {
    return same_point(a.point, b.point) && a.root == b.root && a.surface == b.surface && a.process == b.process;
}
bool matches(const Target& a, const Target& b) {
    return a.directory != INVALID_HANDLE_VALUE && b.directory != INVALID_HANDLE_VALUE &&
           a.identity.p && same_win32(a, b) && a.view == b.view && a.identity.p == b.identity.p &&
           a.path == b.path && a.directory_id.VolumeSerialNumber == b.directory_id.VolumeSerialNumber &&
           std::memcmp(a.directory_id.FileId.Identifier, b.directory_id.FileId.Identifier,
                       sizeof a.directory_id.FileId.Identifier) == 0;
}

bool check(bool result, const char* name) {
    std::cout << (result ? "PASS " : "FAIL ") << name << std::endl;
    return result;
}

bool run_cases(HWND window, const Path& root) {
    Com<IExplorerBrowser> browser;
    if (FAILED(CoCreateInstance(CLSID_ExplorerBrowser, nullptr, CLSCTX_INPROC_SERVER,
                                IID_IExplorerBrowser, reinterpret_cast<void**>(browser.out()))) || !browser.p) return false;
    RECT rect{};
    if (!GetClientRect(window, &rect)) return false;
    FOLDERSETTINGS settings{FVM_ICON, FWF_NOCLIENTEDGE | FWF_NOBROWSERVIEWSTATE | FWF_AUTOARRANGE};
    if (FAILED(browser->Initialize(window, &rect, &settings))) return false;
    struct Destroy { IExplorerBrowser* browser; ~Destroy() { browser->Destroy(); } } destroy{browser.p};
    const auto a = root / L"A", b = root / L"B";
    Target first, repeat, navigated;
    if (!browse(browser.p, a) || !sample(browser.p, window, a, first) ||
        !sample(browser.p, window, a, repeat)) return check(false, "initial Shell observations");
    bool ok = check(matches(first, repeat), "unchanged view accepted");
    if (!browse(browser.p, b) || !sample(browser.p, window, b, navigated)) return check(false, "navigate B");
    if (!check(same_point(first.point, navigated.point) && first.root == navigated.root &&
               first.path != navigated.path, "same coordinate and root resolve to different directories")) return false;
    ok = check(!matches(first, navigated), "binding rejects navigation at the same point") && ok;
    Target returned;
    if (!browse(browser.p, a) || !sample(browser.p, window, a, returned)) return check(false, "navigate back to A");
    ok = check(same_point(first.point, returned.point) && first.path == returned.path &&
               first.identity.p != returned.identity.p && !matches(first, returned),
               "same-location round trip replaces the Shell view") && ok;

    // Do not notify the Shell or pump its queue between the two renames. Its
    // existing Child item can still resolve the same path to a different object.
    const auto child = a / L"Child", original = root / L"original", replacement = root / L"replacement";
    if (!MoveFileW(child.c_str(), original.c_str()) || !MoveFileW(replacement.c_str(), child.c_str()))
        return check(false, "swap directory objects");
    Target swapped;
    const bool swapped_ok = sample(browser.p, window, a, swapped);
    if (!MoveFileW(child.c_str(), replacement.c_str()) || !MoveFileW(original.c_str(), child.c_str()))
        return check(false, "restore directories");
    if (!check(swapped_ok && same_win32(returned, swapped) && returned.view == swapped.view &&
               returned.identity.p == swapped.identity.p && returned.path == swapped.path,
               "replacement preserves Win32 hit, COM view and path")) return false;
    ok = check(!matches(returned, swapped), "binding rejects same-path object replacement") && ok;
    Target restored;
    if (!sample(browser.p, window, a, restored)) return check(false, "sample restored target");
    // A release recorded while the replacement existed has exactly the same
    // cheap stamp. If the worker samples only after restoration, it cannot tell
    // that release apart from a release on the original directory.
    return check(same_win32(returned, swapped) && same_win32(swapped, restored) && matches(returned, restored),
                 "Win32 release stamp plus matching before/after samples misses an intervening replacement") && ok;
}
}

int wmain(int argc, wchar_t** argv) {
    if (argc != 2) return 2;
    auto old_station = GetProcessWindowStation();
    auto old_desktop = GetThreadDesktop(GetCurrentThreadId());
    const auto name = L"RTCExactRelease-" + std::to_wstring(GetCurrentProcessId());
    auto station = CreateWindowStationW(name.c_str(), 0, WINSTA_ALL_ACCESS, nullptr);
    HDESK desk{};
    bool ok = false;
    if (station && SetProcessWindowStation(station) &&
        (desk = CreateDesktopW(L"Release", nullptr, nullptr, 0, 0x1ff, nullptr)) &&
        SetThreadDesktop(desk) && SUCCEEDED(OleInitialize(nullptr))) {
        HWND window = CreateWindowExW(0, L"Static", L"Exact release fixture", WS_POPUP | WS_VISIBLE,
                                      20, 20, 640, 400, nullptr, nullptr, GetModuleHandleW(nullptr), nullptr);
        if (window) {
            ok = run_cases(window, argv[1]);
            DestroyWindow(window);
        }
        OleUninitialize();
    } else std::cerr << "isolated GUI setup failed: " << GetLastError() << std::endl;
    if (desk) { SetThreadDesktop(old_desktop); CloseDesktop(desk); }
    if (station) { SetProcessWindowStation(old_station); CloseWindowStation(station); }
    return ok ? 0 : 1;
}
