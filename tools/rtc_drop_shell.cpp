// S7.2 read-only, one-shot Shell hit resolver. Run in the controlled user's
// interactive session; the caller must impose a process deadline around COM.
#define WIN32_LEAN_AND_MEAN
#define STRICT_TYPED_ITEMIDS
#include <windows.h>
#include <dwmapi.h>
#include <shlobj.h>
#include <shlguid.h>
#include <exdisp.h>
#include <servprov.h>
#include <oleacc.h>
#include <algorithm>
#include <cerrno>
#include <cstdio>
#include <cwchar>
#include <memory>
#include <optional>
#include <string>
#include <vector>

namespace {
#ifdef S72_TRACE
#define TRACE(...) std::fprintf(stderr, __VA_ARGS__)
#else
#define TRACE(...) ((void)0)
#endif
template<class T> struct Com {
    T* p = nullptr;
    Com() = default;
    Com(const Com&) = delete;
    Com& operator=(const Com&) = delete;
    ~Com() { if (p) p->Release(); }
    T* operator->() const { return p; }
    void** out() { return reinterpret_cast<void**>(&p); } // only on empty owners
};
struct Value {
    VARIANT v{};
    explicit Value(LONG id = 0) { v.vt = VT_I4; v.lVal = id; }
    ~Value() { VariantClear(&v); }
};
struct Free { void operator()(void* p) const { CoTaskMemFree(p); } };
struct FreeBstr { void operator()(BSTR p) const { SysFreeString(p); } };

bool cls(HWND w, const wchar_t* name) {
    wchar_t buf[128]{};
    return GetClassNameW(w, buf, 128) && std::wcscmp(buf, name) == 0;
}
DWORD pid(HWND w) {
    DWORD value{};
    GetWindowThreadProcessId(w, &value);
    return value;
}
bool in(HWND w, POINT p) {
    RECT r{};
    return GetWindowRect(w, &r) && PtInRect(&r, p);
}
bool visibly_at(HWND surface, HWND root, POINT p) {
    if (!IsWindowVisible(surface) || IsIconic(root) || !in(surface, p) ||
        WindowFromPoint(p) != surface || GetAncestor(surface, GA_ROOT) != root) return false;
    // Catch overlays skipped by WindowFromPoint, except deliberately
    // click-through layered windows (e.g. a cursor visualization window).
    unsigned scanned = 0;
    for (HWND w = GetWindow(root, GW_HWNDPREV); w; w = GetWindow(w, GW_HWNDPREV)) {
        if (++scanned > 2048) return false;
        if (!IsWindowVisible(w) || IsIconic(w) || !in(w, p)) continue;
        constexpr LONG_PTR pass_through = WS_EX_LAYERED | WS_EX_TRANSPARENT;
        if ((GetWindowLongPtrW(w, GWL_EXSTYLE) & pass_through) == pass_through) continue;
        DWORD cloaked{};
        if (SUCCEEDED(DwmGetWindowAttribute(w, DWMWA_CLOAKED, &cloaked, sizeof cloaked)) && cloaked) continue;
        RECT frame{};
        if (SUCCEEDED(DwmGetWindowAttribute(w, DWMWA_EXTENDED_FRAME_BOUNDS, &frame, sizeof frame)) &&
            !IsRectEmpty(&frame) && !PtInRect(&frame, p)) continue;
        TRACE("occluded by hwnd=%p\n", reinterpret_cast<void*>(w));
        return false;
    }
    return true;
}

bool active_view(IDispatch* dispatch, Com<IShellView>& view) {
    Com<IServiceProvider> provider;
    Com<IShellBrowser> browser;
    return dispatch && SUCCEEDED(dispatch->QueryInterface(IID_IServiceProvider, provider.out())) && provider.p &&
        SUCCEEDED(provider->QueryService(SID_STopLevelBrowser, IID_IShellBrowser, browser.out())) && browser.p &&
        SUCCEEDED(browser->QueryActiveShellView(&view.p)) && view.p;
}
bool bound_view(IShellWindows* windows, HWND root, HWND surface, bool desktop, Com<IShellView>& result) {
    auto accept = [&](IDispatch* disp) {
        Com<IShellView> candidate;
        HWND view{};
        if (!active_view(disp, candidate) || FAILED(candidate->GetWindow(&view)) || !view ||
            !IsWindowVisible(view) || pid(view) != pid(surface) || !cls(view, L"SHELLDLL_DefView") ||
            !IsChild(view, surface) || GetAncestor(view, GA_ROOT) != root) {
            TRACE("view bind mismatch root=%p surface=%p view=%p\n", static_cast<void*>(root), static_cast<void*>(surface), static_cast<void*>(view));
            return true;
        }
        if (result.p) return false; // multiple matching registrations: reject
        result.p = candidate.p;
        result.p->AddRef();
        return true;
    };
    if (desktop) {
        VARIANT empty{};
        long registered{};
        Com<IDispatch> disp;
        return windows->FindWindowSW(&empty, &empty, SWC_DESKTOP, &registered, SWFO_NEEDDISPATCH, &disp.p) == S_OK &&
            accept(disp.p) && result.p;
    }
    long count{};
    if (FAILED(windows->get_Count(&count)) || count < 1 || count > 512) return false;
    for (long i = 0; i < count; ++i) {
        Value index(i);
        Com<IDispatch> disp;
        Com<IWebBrowserApp> app;
        SHANDLE_PTR hwnd{};
        if (windows->Item(index.v, &disp.p) != S_OK || !disp.p ||
            FAILED(disp->QueryInterface(IID_IWebBrowserApp, app.out())) || !app.p ||
            FAILED(app->get_HWND(&hwnd)) || reinterpret_cast<HWND>(hwnd) != root) continue;
        if (!accept(disp.p)) return false;
    }
    return result.p != nullptr;
}

// Empty string means positively hit list background. No value means unknown.
std::optional<std::wstring> hit_list(HWND surface, POINT p) {
    Com<IAccessible> list, child;
    if (AccessibleObjectFromWindow(surface, DWORD(OBJID_CLIENT), __uuidof(IAccessible), list.out()) != S_OK || !list.p) return {};
    Value hit, role, id(CHILDID_SELF);
    if (list->accHitTest(p.x, p.y, &hit.v) != S_OK) return {};
    IAccessible* acc = list.p;
    if (hit.v.vt == VT_I4 && hit.v.lVal >= 0) id.v.lVal = hit.v.lVal;
    else if (hit.v.vt == VT_DISPATCH && hit.v.pdispVal &&
             SUCCEEDED(hit.v.pdispVal->QueryInterface(__uuidof(IAccessible), child.out())) && child.p) acc = child.p;
    else return {};
    if (acc->get_accRole(id.v, &role.v) != S_OK || role.v.vt != VT_I4) return {};
    TRACE("MSAA hit type=%u id=%ld role=%ld\n", hit.v.vt, id.v.lVal, role.v.lVal);
    LONG x{}, y{}, w{}, h{};
    const auto poshr = acc->accLocation(&x, &y, &w, &h, id.v);
    TRACE("location hr=%08lx rect=%ld,%ld,%ld,%ld\n", static_cast<unsigned long>(poshr), x, y, w, h);
    if (poshr != S_OK || w <= 0 || h <= 0 ||
        p.x < x || p.y < y || static_cast<long long>(p.x) >= static_cast<long long>(x) + w ||
        static_cast<long long>(p.y) >= static_cast<long long>(y) + h) return {};
    if (acc == list.p && id.v.lVal == CHILDID_SELF) {
        if (role.v.lVal != ROLE_SYSTEM_LIST) return {};
        // The native desktop ListView returns SELF for blank and an item ID
        // for an icon. Its child enumeration can include non-exposed items.
        if (cls(surface, L"SysListView32")) return std::wstring{};
        long count{};
        if (list->get_accChildCount(&count) != S_OK || count < 0 || count > 2048) return {};
        // SELF is not proof of blank if an exposed child rectangle overlaps.
        for (long k = 0; k < count; ++k) {
            Value entry(CHILDID_SELF), entryId(CHILDID_SELF);
            long got{};
            if (AccessibleChildren(list.p, k, 1, &entry.v, &got) != S_OK || got != 1) {
                TRACE("children k=%ld got=%ld\n", k, got);
                return {};
            }
            Com<IAccessible> obj;
            IAccessible* parent = list.p;
            if (entry.v.vt == VT_I4 && entry.v.lVal > 0) entryId.v.lVal = entry.v.lVal;
            else if (entry.v.vt == VT_DISPATCH && entry.v.pdispVal &&
                     SUCCEEDED(entry.v.pdispVal->QueryInterface(__uuidof(IAccessible), obj.out())) && obj.p) parent = obj.p;
            else return {};
            if (parent->accLocation(&x, &y, &w, &h, entryId.v) != S_OK) { TRACE("child location k=%ld id=%ld\n", k, entryId.v.lVal); return {}; }
            if (w > 0 && h > 0 && p.x >= x && p.y >= y &&
                static_cast<long long>(p.x) < static_cast<long long>(x) + w &&
                static_cast<long long>(p.y) < static_cast<long long>(y) + h) { TRACE("child overlaps: k=%ld rect=%ld,%ld,%ld,%ld\n", k, x, y, w, h); return {}; }
        }
        return std::wstring{};
    }
    // In Details view the text of a cell may be the deepest MSAA hit.
    // Use only its direct ListItem parent, never interpret cell text as a
    // filesystem name (size/date columns are cells too).
    Com<IDispatch> dispatchParent;
    Com<IAccessible> row;
    if (role.v.lVal == ROLE_SYSTEM_TEXT && acc != list.p && id.v.lVal == CHILDID_SELF) {
        Value rowRole;
        if (acc->get_accParent(&dispatchParent.p) != S_OK || !dispatchParent.p ||
            FAILED(dispatchParent->QueryInterface(__uuidof(IAccessible), row.out())) || !row.p ||
            row->get_accRole(id.v, &rowRole.v) != S_OK || rowRole.v.vt != VT_I4 ||
            rowRole.v.lVal != ROLE_SYSTEM_LISTITEM) return {};
        acc = row.p;
    } else if (role.v.lVal != ROLE_SYSTEM_LISTITEM) return {};
    BSTR raw{};
    const HRESULT hr = acc->get_accName(id.v, &raw);
    std::unique_ptr<OLECHAR, FreeBstr> name(raw);
    if (hr != S_OK || !name || !SysStringLen(raw)) return {};
    return std::wstring(raw, SysStringLen(raw));
}

bool local_plain_path(const std::wstring& path, bool directory = true) {
    // Accept only ordinary drive-qualified paths on a fixed local volume.
    if (path.size() < 3 || !((path[0] >= L'A' && path[0] <= L'Z') ||
        (path[0] >= L'a' && path[0] <= L'z')) || path[1] != L':' || path[2] != L'\\' ||
        path.find_first_of(L":/<>\"|?*", 2) != std::wstring::npos ||
        std::any_of(path.begin(), path.end(), [](wchar_t c) { return c < 32; }) ||
        (!directory && path.size() == 3) || GetDriveTypeW(path.substr(0, 3).c_str()) != DRIVE_FIXED) return false;
    // SUBST can hide a path prefix from this component walk.
    wchar_t device[1024]{};
    const std::wstring drive = path.substr(0, 2);
    constexpr wchar_t volume[] = L"\\Device\\HarddiskVolume";
    constexpr size_t prefixLen = sizeof(volume) / sizeof(*volume) - 1;
    if (!QueryDosDeviceW(drive.c_str(), device, 1024) || std::wcsncmp(device, volume, prefixLen) != 0 ||
        !device[prefixLen] || std::wcsspn(device + prefixLen, L"0123456789") != std::wcslen(device + prefixLen)) return false;
    auto plain = [](const std::wstring& part, bool dir) {
        DWORD a = GetFileAttributesW(part.c_str());
        return a != INVALID_FILE_ATTRIBUTES && !(a & (FILE_ATTRIBUTE_REPARSE_POINT | FILE_ATTRIBUTE_DEVICE)) &&
            !!(a & FILE_ATTRIBUTE_DIRECTORY) == dir;
    };
    if (!plain(path.substr(0, 3), true)) return false;
    for (size_t i = 3; i < path.size();) {
        size_t end = path.find(L'\\', i);
        if (end == std::wstring::npos) end = path.size();
        if (end == i || path[end - 1] == L'.' || path[end - 1] == L' ' ||
            !plain(path.substr(0, end), directory || end != path.size())) return false;
        i = end + 1;
        if (end < path.size() && i == path.size()) return false;
    }
    return true;
}
std::optional<std::wstring> filesystem_path(IShellItem* item, bool directory = true) {
    constexpr SFGAOF requested = SFGAO_FILESYSTEM | SFGAO_FOLDER | SFGAO_LINK;
    SFGAOF flags{};
    if (!item || FAILED(item->GetAttributes(requested, &flags)) ||
        flags != (directory ? SFGAO_FILESYSTEM | SFGAO_FOLDER : SFGAO_FILESYSTEM)) return {};
    PWSTR raw{};
    HRESULT hr = item->GetDisplayName(SIGDN_FILESYSPATH, &raw);
    std::unique_ptr<wchar_t, Free> name(raw);
    if (FAILED(hr) || !name || !local_plain_path(raw, directory)) return {};
    return std::wstring(raw);
}
using Child = std::unique_ptr<ITEMID_CHILD, Free>;
bool item_for(IShellFolder* folder, PCUITEMID_CHILD child, Com<IShellItem>& item) {
    return SHCreateItemWithParent(nullptr, folder, child, IID_IShellItem, item.out()) == S_OK && item.p;
}
Child unique_hit(IFolderView* folderView, IShellFolder* folder, const std::wstring& label) {
    int count{};
    if (folderView->ItemCount(SVGIO_ALLVIEW, &count) != S_OK || count < 1 || count > 2048) return {};
    Child match;
    for (int i = 0; i < count; ++i) {
        PITEMID_CHILD raw{};
        HRESULT hr = folderView->Item(i, &raw);
        Child child(raw);
        Com<IShellItem> item;
        if (hr != S_OK || !child || !item_for(folder, raw, item)) return {};
        PWSTR text{};
        hr = item->GetDisplayName(SIGDN_NORMALDISPLAY, &text);
        std::unique_ptr<wchar_t, Free> name(text);
        if (FAILED(hr) || !name) return {};
        if (label != text) continue;
        if (match) return {};
        match = std::move(child);
    }
    return match;
}
bool same_path(const std::wstring& a, const std::wstring& b) {
    return CompareStringOrdinal(a.c_str(), -1, b.c_str(), -1, TRUE) == CSTR_EQUAL;
}
bool immediate_child(const std::wstring& path, const std::optional<std::wstring>& parent) {
    const size_t sep = path.find_last_of(L'\\');
    return parent && sep != std::wstring::npos && same_path(*parent, path.substr(0, sep == 2 ? 3 : sep));
}
std::optional<std::wstring> view_dir(IFolderView* view) {
    Com<IShellItem> folder;
    if (FAILED(view->GetFolder(IID_IShellItem, folder.out()))) return {};
    return filesystem_path(folder.p);
}
std::optional<std::wstring> explorer_dir(IShellView* view, const std::wstring& label) {
    Com<IFolderView> fv;
    if (FAILED(view->QueryInterface(IID_IFolderView, fv.out())) || !fv.p) return {};
    auto parent = view_dir(fv.p);
    if (!parent || label.empty()) return parent;
    Com<IShellFolder> folder;
    if (FAILED(fv->GetFolder(IID_IShellFolder, folder.out())) || !folder.p) return {};
    const auto child = unique_hit(fv.p, folder.p, label);
    Com<IShellItem> item;
    if (!child || !item_for(folder.p, child.get(), item)) return {};
    auto path = filesystem_path(item.p);
    return path && immediate_child(*path, parent) ? path : std::nullopt;
}
std::optional<std::wstring> desktop_dir(REFKNOWNFOLDERID id = FOLDERID_Desktop) {
    PWSTR raw{};
    HRESULT hr = SHGetKnownFolderPath(id, KF_FLAG_DONT_VERIFY, nullptr, &raw);
    std::unique_ptr<wchar_t, Free> name(raw);
    if (FAILED(hr) || !name || !local_plain_path(raw)) return {};
    return std::wstring(raw);
}
using Paths = std::vector<std::wstring>;
std::optional<Paths> source_files(IShellView* view, bool desktop, const std::wstring& label) {
    if (label.empty()) return {};
    Com<IFolderView2> fv;
    Com<IShellFolder> folder;
    if (FAILED(view->QueryInterface(IID_IFolderView2, fv.out())) || !fv.p ||
        FAILED(fv->GetFolder(IID_IShellFolder, folder.out())) || !folder.p) return {};
    const auto parent = desktop ? desktop_dir() : view_dir(fv.p);
    const auto publicParent = desktop ? desktop_dir(FOLDERID_PublicDesktop) : std::nullopt;
    if (!parent && !publicParent) return {};
    auto candidate = [&](IShellItem* item) -> std::optional<std::wstring> {
        auto path = filesystem_path(item, false);
        return path && (immediate_child(*path, parent) || immediate_child(*path, publicParent)) ? path : std::nullopt;
    };
    const auto child = unique_hit(fv.p, folder.p, label);
    Com<IShellItem> item;
    if (!child || !item_for(folder.p, child.get(), item)) return {};
    const auto hit = candidate(item.p);
    DWORD state{};
    if (!hit || fv->GetSelectionState(child.get(), &state) != S_OK) return {};
    if (!(state & SVSI_SELECT)) return Paths{*hit};

    Com<IShellItemArray> selected;
    DWORD count{};
    if (fv->GetSelection(FALSE, &selected.p) != S_OK || !selected.p ||
        selected->GetCount(&count) != S_OK || count < 1 || count > 2048) return {};
    Paths paths;
    bool includesHit = false;
    for (DWORD i = 0; i < count; ++i) {
        Com<IShellItem> entry;
        if (selected->GetItemAt(i, &entry.p) != S_OK) return {};
        auto path = candidate(entry.p);
        if (!path || std::any_of(paths.begin(), paths.end(), [&](const auto& seen) { return same_path(seen, *path); })) return {};
        includesHit |= *hit == *path;
        paths.push_back(std::move(*path));
    }
    if (!includesHit) return {};
    std::sort(paths.begin(), paths.end());
    return paths;
}
std::optional<Paths> resolve(POINT p, bool source) {
    if (!MonitorFromPoint(p, MONITOR_DEFAULTTONULL)) { TRACE("point outside attached monitors\n"); return {}; }
    const HWND surface = WindowFromPoint(p);
    const HWND root = GetAncestor(surface, GA_ROOT);
    const HWND shell = GetShellWindow();
    if (!surface || !root || !shell || pid(root) != pid(surface)) { TRACE("missing Shell surface or window owner mismatch\n"); return {}; }
#ifdef S72_TRACE
    wchar_t surface_class[128]{}, root_class[128]{};
    GetClassNameW(surface, surface_class, 128);
    GetClassNameW(root, root_class, 128);
    TRACE("hit surface=%ls root=%ls shell_owner=%d\n", surface_class, root_class, int(pid(root)==pid(shell)));
#endif
    const bool desktop = cls(root, L"Progman") || cls(root, L"WorkerW");
    if (desktop) {
        if (pid(root) != pid(shell) || !cls(surface, L"SysListView32")) return {};
    } else if (!cls(root, L"CabinetWClass") || !cls(surface, L"DirectUIHWND")) return {};
    if (!visibly_at(surface, root, p)) { TRACE("Shell surface not visibly hit\n"); return {}; }
    Com<IShellWindows> windows;
    if (FAILED(CoCreateInstance(CLSID_ShellWindows, nullptr, CLSCTX_ALL, IID_IShellWindows, windows.out())) || !windows.p) { TRACE("ShellWindows unavailable\n"); return {}; }
    Com<IShellView> view;
    if (!bound_view(windows.p, root, surface, desktop, view)) { TRACE("no bound view\n"); return {}; }
    auto label = hit_list(surface, p);
    if (!label) { TRACE("no accepted list hit\n"); return {}; }
    auto sample = [&](IShellView* current) -> std::optional<Paths> {
        if (source) return source_files(current, desktop, *label);
        const auto dir = desktop ? (label->empty() ? desktop_dir() : std::nullopt) : explorer_dir(current, *label);
        return dir ? std::optional<Paths>(Paths{*dir}) : std::nullopt;
    };
    auto paths = sample(view.p);
    if (!paths) { TRACE("no accepted filesystem path\n"); return {}; }
    // Sample again to reject observable navigation, hit or visibility changes.
    Com<IShellView> again;
    Com<IUnknown> beforeIdentity, afterIdentity;
    if (!bound_view(windows.p, root, surface, desktop, again) ||
        FAILED(view->QueryInterface(IID_IUnknown, beforeIdentity.out())) ||
        FAILED(again->QueryInterface(IID_IUnknown, afterIdentity.out())) ||
        beforeIdentity.p != afterIdentity.p || hit_list(surface, p) != label ||
        sample(again.p) != paths || !visibly_at(surface, root, p)) { TRACE("recheck failed\n"); return {}; }
    return paths;
}
bool coordinate(const wchar_t* text, LONG& value) {
    const wchar_t* digits = *text == L'-' ? text + 1 : text;
    if (!*digits || std::wcsspn(digits, L"0123456789") != std::wcslen(digits)) return false;
    errno = 0;
    value = std::wcstol(text, nullptr, 10);
    return errno != ERANGE;
}
}

int wmain(int argc, wchar_t** argv) {
    POINT p{};
    const bool source = argc == 4 && std::wcscmp(argv[1], L"--source") == 0;
    const int first = source ? 2 : 1;
    if (argc != first + 2 || !coordinate(argv[first], p.x) || !coordinate(argv[first + 1], p.y)) return 2;
    const auto set_dpi = reinterpret_cast<BOOL (WINAPI*)(DPI_AWARENESS_CONTEXT)>(
        GetProcAddress(GetModuleHandleW(L"user32.dll"), "SetProcessDpiAwarenessContext"));
    if (!set_dpi || !set_dpi(DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2) ||
        FAILED(CoInitializeEx(nullptr, COINIT_APARTMENTTHREADED | COINIT_DISABLE_OLE1DDE))) return 1;
    const auto paths = resolve(p, source);
    CoUninitialize();
    if (!paths) return 1;
    // Encode the entire answer before publishing any path.
    std::string utf8;
    for (const auto& path : *paths) {
        const auto len = static_cast<int>(path.size());
        const int n = WideCharToMultiByte(CP_UTF8, WC_ERR_INVALID_CHARS, path.data(), len, nullptr, 0, nullptr, nullptr);
        if (n <= 0) return 1;
        const auto offset = utf8.size();
        utf8.resize(offset + n);
        if (!WideCharToMultiByte(CP_UTF8, WC_ERR_INVALID_CHARS, path.data(), len, utf8.data() + offset, n, nullptr, nullptr)) return 1;
        utf8 += '\n';
    }
    return std::fwrite(utf8.data(), 1, utf8.size(), stdout) != utf8.size() || std::fflush(stdout) != 0 ? 1 : 0;
}
