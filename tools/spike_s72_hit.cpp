// Isolated hit-testing fixture only; no drop, clipboard, or network operations.
#define WIN32_LEAN_AND_MEAN
#define STRICT_TYPED_ITEMIDS
#include <windows.h>
#include <shlobj.h>
#include <shobjidl.h>
#include <cstdint>
#include <iostream>
#include <memory>
#include <optional>
#include <string>
#include <cwchar>

template<class T> struct Com {
    T* p = nullptr;
    Com() = default;
    Com(const Com&) = delete;
    Com& operator=(const Com&) = delete;
    ~Com() { if (p) p->Release(); }
    T* operator->() const { return p; }
    T** out() { if (p) p->Release(); p = nullptr; return &p; }
};
struct Free { void operator()(void* p) const { CoTaskMemFree(p); } };

static std::optional<POINT> map_point(POINT pt, RECT video, RECT output) {
    if (!PtInRect(&video, pt) || IsRectEmpty(&output)) return {};
    const auto axis = [](LONG x, LONG a, LONG b, LONG c, LONG d) {
        return static_cast<LONG>(c + ((uint64_t(int64_t(x) - a) * (int64_t(d) - c)) /
                                      (int64_t(b) - a)));
    };
    return POINT{axis(pt.x, video.left, video.right, output.left, output.right),
                 axis(pt.y, video.top, video.bottom, output.top, output.bottom)};
}

static bool is_plain_directory(DWORD attr) {
    return attr != INVALID_FILE_ATTRIBUTES && (attr & FILE_ATTRIBUTE_DIRECTORY) &&
           !(attr & FILE_ATTRIBUTE_REPARSE_POINT);
}
static std::optional<std::wstring> directory(IShellItem* item) {
    SFGAOF attrs = 0;
    constexpr SFGAOF mask = SFGAO_FILESYSTEM | SFGAO_FOLDER;
    if (!item || FAILED(item->GetAttributes(mask, &attrs)) || (attrs & mask) != mask) return {};
    PWSTR path = nullptr;
    const HRESULT hr = item->GetDisplayName(SIGDN_FILESYSPATH, &path);
    std::unique_ptr<wchar_t, Free> free_path(path);
    if (FAILED(hr) || !path || !is_plain_directory(GetFileAttributesW(path))) return {};
    return std::wstring(path);
}

static std::optional<std::wstring> resolve_parent(IFolderView* view) {
    Com<IShellItem> parent;
    if (FAILED(view->GetFolder(IID_IShellItem, reinterpret_cast<void**>(parent.out())))) return {};
    return directory(parent.p);
}

static std::optional<std::wstring> resolve(IFolderView* view, const std::wstring& name) {
    auto parent = resolve_parent(view);
    if (!parent || name.empty()) return parent;
    Com<IShellFolder> folder;
    if (FAILED(view->GetFolder(IID_IShellFolder, reinterpret_cast<void**>(folder.out())))) return {};
    int count = 0;
    if (FAILED(view->ItemCount(SVGIO_ALLVIEW, &count)) || count < 0 || count > 512) return {};
    bool matched = false;
    std::optional<std::wstring> match;
    for (int i = 0; i < count; ++i) {
        PITEMID_CHILD raw = nullptr;
        HRESULT hr = view->Item(i, &raw);
        std::unique_ptr<ITEMID_CHILD, Free> pidl(raw);
        if (FAILED(hr) || !pidl) return {};
        Com<IShellItem> child;
        if (FAILED(SHCreateItemWithParent(nullptr, folder.p, pidl.get(), IID_IShellItem,
                                         reinterpret_cast<void**>(child.out())))) return {};
        PWSTR label = nullptr;
        hr = child->GetDisplayName(SIGDN_NORMALDISPLAY, &label);
        std::unique_ptr<wchar_t, Free> text(label);
        if (FAILED(hr) || !text) return {};
        if (name != label) continue;
        if (matched) return {};
        matched = true;
        match = directory(child.p);
    }
    return match;
}

static bool owned_surface(HWND hwnd) {
    wchar_t cls[128]{};
    DWORD pid{};
    GetWindowThreadProcessId(hwnd, &pid);
    return pid == GetCurrentProcessId() && GetClassNameW(hwnd, cls, 128) &&
           std::wcscmp(cls, L"DirectUIHWND") == 0;
}

static BOOL CALLBACK enum_surface(HWND hwnd, LPARAM arg) {
    if (!owned_surface(hwnd)) return TRUE;
    *reinterpret_cast<HWND*>(arg) = hwnd;
    return FALSE;
}
static BOOL CALLBACK dump_class(HWND hwnd, LPARAM) {
    wchar_t cls[128]{};
    GetClassNameW(hwnd, cls, 128);
    std::wcout << L"class=" << cls << std::endl;
    return TRUE;
}
static void pump() {
    MSG msg{};
    while (PeekMessageW(&msg, nullptr, 0, 0, PM_REMOVE)) DispatchMessageW(&msg);
}

#include "spike_s72_uia.h"

// Private non-input desktop only: Windows returned no WindowFromPoint HWND here.
// Our fixture has only rectangular top-level windows, so enumerate their Z order.
static HWND fixture_top(HWND host, POINT p) {
    for (HWND w = GetWindow(host, GW_HWNDFIRST); w; w = GetWindow(w, GW_HWNDNEXT)) {
        RECT rect{};
        if ((GetWindowLongPtrW(w, GWL_STYLE) & WS_VISIBLE) && GetWindowRect(w, &rect) && PtInRect(&rect, p)) return w;
    }
    return nullptr;
}

static bool check_browser(HWND host, const wchar_t* path) {
    Com<IExplorerBrowser> browser;
    HRESULT hr = CoCreateInstance(CLSID_ExplorerBrowser, nullptr, CLSCTX_INPROC_SERVER,
                                  IID_IExplorerBrowser, reinterpret_cast<void**>(browser.out()));
    if (FAILED(hr)) { std::cerr << "CoCreateInstance=" << std::hex << hr; return false; }
    RECT rc{};
    GetClientRect(host, &rc);
    FOLDERSETTINGS settings{FVM_ICON, FWF_NOCLIENTEDGE | FWF_NOBROWSERVIEWSTATE};
    hr = browser->Initialize(host, &rc, &settings);
    if (FAILED(hr)) { std::cerr << "Initialize=" << std::hex << hr; return false; }
    struct Destroy { IExplorerBrowser* p; ~Destroy() { p->Destroy(); } } destroy{browser.p};
    PIDLIST_ABSOLUTE raw = nullptr;
    hr = SHParseDisplayName(path, nullptr, &raw, 0, nullptr);
    std::unique_ptr<ITEMIDLIST_ABSOLUTE, Free> folder(raw);
    if (FAILED(hr) || FAILED(hr = browser->BrowseToIDList(folder.get(), SBSP_ABSOLUTE))) {
        std::cerr << "Browse=" << std::hex << hr; return false;
    }
    Com<IShellView> shell;
    Com<IFolderView> view;
    HWND view_window = nullptr;
    int count = 0;
    for (int n = 0; n < 200; ++n) {
        pump();
        if (SUCCEEDED(browser->GetCurrentView(IID_IShellView, reinterpret_cast<void**>(shell.out()))) &&
            SUCCEEDED(shell->GetWindow(&view_window)) &&
            SUCCEEDED(shell->QueryInterface(IID_IFolderView, reinterpret_cast<void**>(view.out()))) &&
            SUCCEEDED(view->ItemCount(SVGIO_ALLVIEW, &count)) && count == 2) break;
        Sleep(20);
    }
    if (count != 2 || !view_window || !view.p) { std::cerr << "view not ready"; return false; }
    EnumChildWindows(view_window, dump_class, 0);
    HWND surface = nullptr;
    EnumChildWindows(view_window, enum_surface, LPARAM(&surface));
    if (!surface) { std::cerr << "no DirectUI surface"; return false; }
    const auto observed = observe_pumping(surface);
    if (!observed.ready) return false;
    const auto classify = [path](const std::optional<std::wstring>& result) {
        if (!result) return L"reject";
        if (*result == path) return L"fixture";
        if (*result == std::wstring(path) + wchar_t(92) + L"Child") return L"Child";
        return L"unexpected-path";
    };
    const auto emit = [&](const wchar_t* name, POINT p, const std::optional<std::wstring>& label) {
        RECT rect{};
        auto dest = fixture_top(host, p) == host && GetWindowRect(surface, &rect) && PtInRect(&rect, p) && label
            ? resolve(view.p, *label) : std::nullopt;
        std::wcout << L"CASE " << name << L"=" << classify(dest) << std::endl;
    };
    if (!observed.hit_child || !observed.hit_file || !observed.hit_blank) return false;
    emit(L"folder-item", observed.child, observed.hit_child);
    emit(L"file-item", observed.file, observed.hit_file);
    POINT blank = observed.blank;
    emit(L"view-blank", blank, observed.hit_blank);
    HWND cover = CreateWindowExW(WS_EX_TOPMOST, L"Static", L"cover", WS_POPUP | WS_VISIBLE,
                                 blank.x - 10, blank.y - 10, 30, 30, nullptr, nullptr, nullptr, nullptr);
    if (cover) SetWindowPos(cover, HWND_TOPMOST, 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE | SWP_SHOWWINDOW);
    if (!cover || fixture_top(host, blank) != cover) {
        std::cerr << "cover=" << cover << " top=" << fixture_top(host, blank) << std::endl;
        if (cover) DestroyWindow(cover);
        return false;
    }
    emit(L"covered", blank, observed.hit_blank);
    DestroyWindow(cover);
    emit(L"outside", {-10, -10}, observed.hit_blank);
    return true;
}

static bool run(const wchar_t* path) {
    auto pt = map_point({799,674}, {0,225,800,675}, {-1920,-100,0,980});
    auto tl = map_point({0,225}, {0,225,800,675}, {-1920,-100,0,980});
    bool geometry = pt && pt->x == -3 && pt->y == 977 && tl && tl->x == -1920 && tl->y == -100 &&
        !map_point({0,224}, {0,225,800,675}, {-1920,-100,0,980}) &&
        !map_point({0,675}, {0,225,800,675}, {-1920,-100,0,980}) &&
        !map_point({800,225}, {0,225,800,675}, {-1920,-100,0,980}) &&
        !map_point({0,225}, {0,225,800,675}, {0,0,0,10});
    std::cout << "CASE geometry=" << (geometry ? "pass" : "fail") << std::endl;
    std::cout << "CASE reparse=" << (!is_plain_directory(FILE_ATTRIBUTE_DIRECTORY | FILE_ATTRIBUTE_REPARSE_POINT)
        && !is_plain_directory(INVALID_FILE_ATTRIBUTES) ? "reject" : "fail") << std::endl;
    PWSTR desktop = nullptr;
    const HRESULT hr = SHGetKnownFolderPath(FOLDERID_Desktop, KF_FLAG_DONT_VERIFY, nullptr, &desktop);
    std::unique_ptr<wchar_t, Free> free_desktop(desktop);
    std::cout << "CASE desktop-known-folder=" << (SUCCEEDED(hr) && desktop && *desktop ? "pass" : "fail") << std::endl;
    WNDCLASSW cls{};
    cls.hInstance = GetModuleHandleW(nullptr);
    cls.lpfnWndProc = DefWindowProcW;
    cls.lpszClassName = L"S72Fixture";
    if (!RegisterClassW(&cls)) return false;
    HWND hwnd = CreateWindowExW(0, cls.lpszClassName, L"Isolated Shell fixture", WS_POPUP | WS_VISIBLE,
                               20, 20, 640, 400, nullptr, nullptr, cls.hInstance, nullptr);
    if (!hwnd) return false;
    const bool ok = check_browser(hwnd, path);
    DestroyWindow(hwnd);
    return ok;
}

int wmain(int argc, wchar_t** argv) {
    if (argc != 2) return 2;
    // Do not initialize OLE or create windows until isolated. Never switch the input desktop.
    auto old_station = GetProcessWindowStation();
    auto old_desktop = GetThreadDesktop(GetCurrentThreadId());
    const std::wstring name = L"RTCHit-" + std::to_wstring(GetCurrentProcessId()) + L"-" + std::to_wstring(GetTickCount64());
    auto station = CreateWindowStationW(name.c_str(), 0, WINSTA_ALL_ACCESS, nullptr);
    HDESK desk = nullptr;
    bool ok = false;
    if (station && SetProcessWindowStation(station) &&
        (desk = CreateDesktopW(L"HitTest", nullptr, nullptr, 0, 0x1ff, nullptr)) && SetThreadDesktop(desk)) {
        if (SUCCEEDED(OleInitialize(nullptr))) {
            ok = run(argv[1]);
            OleUninitialize();
        }
    } else std::cerr << "private GUI setup failed: " << GetLastError() << std::endl;
    if (desk) { SetThreadDesktop(old_desktop); CloseDesktop(desk); }
    if (station) { SetProcessWindowStation(old_station); CloseWindowStation(station); }
    return ok ? 0 : 1;
}
