// Test-only point oracle: independent UI Automation view of real Shell windows.
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <shlobj.h>
#include <uiautomationclient.h>
#include <cstdio>
#include <cstdlib>
#include <string>
#include <vector>

namespace {
template<class T> struct Com {
    T* p{};
    ~Com() { if (p) p->Release(); }
    T* operator->() const { return p; }
};
bool cls(HWND w, const wchar_t* name) {
    wchar_t buf[128]{};
    return GetClassNameW(w, buf, 128) && std::wstring(buf) == name;
}
struct Item { RECT r; std::wstring label; };
POINT center(RECT r) { return {r.left + (r.right-r.left)/2, r.top + (r.bottom-r.top)/2}; }
void emit(const char* name, POINT p) { std::printf("%s%ld %ld\n", name, p.x, p.y); }
BOOL CALLBACK pick_surface(HWND w, LPARAM arg) {
    if (!IsWindowVisible(w) || !cls(w, L"DirectUIHWND")) return TRUE;
    for (HWND parent = GetParent(w); parent; parent = GetParent(parent)) {
        if (!cls(parent, L"SHELLDLL_DefView")) continue;
        *reinterpret_cast<HWND*>(arg) = w;
        return FALSE;
    }
    return TRUE;
}
bool items_of(HWND surface, bool desktop, std::vector<Item>& items) {
    Com<IUIAutomation> uia;
    Com<IUIAutomationElement> root;
    Com<IUIAutomationCondition> filter;
    Com<IUIAutomationElementArray> found;
    VARIANT kind{};
    kind.vt = VT_I4;
    kind.lVal = UIA_ListItemControlTypeId;
    if (FAILED(CoCreateInstance(CLSID_CUIAutomation, nullptr, CLSCTX_INPROC_SERVER,
                                IID_IUIAutomation, reinterpret_cast<void**>(&uia.p))) ||
        FAILED(uia->ElementFromHandle(surface, &root.p)) || !root.p ||
        FAILED(uia->CreatePropertyCondition(UIA_ControlTypePropertyId, kind, &filter.p)) ||
        FAILED(root->FindAll(TreeScope_Descendants, filter.p, &found.p)) || !found.p) return false;
    int count{};
    if (FAILED(found->get_Length(&count)) || count > 2048) return false;
    for (int i = 0; i < count; ++i) {
        Com<IUIAutomationElement> entry;
        RECT r{};
        if (FAILED(found->GetElement(i, &entry.p)) || !entry.p || FAILED(entry->get_CurrentBoundingRectangle(&r))) return false;
        if (IsRectEmpty(&r)) continue;
        std::wstring name;
        if (!desktop) {
            BSTR label{};
            const HRESULT hr = entry->get_CurrentName(&label);
            if (label) name.assign(label, SysStringLen(label));
            SysFreeString(label);
            if (FAILED(hr)) return false;
        }
        items.push_back({r, name});
    }
    return true;
}
int locate(bool desktop, HWND root) {
    HWND surface{};
    if (desktop) {
        // Find an exposed desktop list via point queries; no Show Desktop.
        RECT r{};
        GetWindowRect(GetDesktopWindow(), &r);
        for (LONG y = r.top+16; !surface && y < r.bottom; y += 30)
            for (LONG x = r.left+16; !surface && x < r.right; x += 30) {
                const POINT p{x,y};
                if (!MonitorFromPoint(p, MONITOR_DEFAULTTONULL)) continue;
                HWND w = WindowFromPoint(p);
                if (cls(w, L"SysListView32") && cls(GetParent(w), L"SHELLDLL_DefView") &&
                    (cls(GetAncestor(w, GA_ROOT), L"Progman") || cls(GetAncestor(w, GA_ROOT), L"WorkerW"))) surface = w;
            }
    } else EnumChildWindows(root, pick_surface, reinterpret_cast<LPARAM>(&surface));
    RECT r{};
    std::vector<Item> items;
    if (!surface || !GetWindowRect(surface, &r) || !items_of(surface, desktop, items)) {
        std::fprintf(stderr, "point oracle: content surface unavailable (handle=%p)%c", static_cast<void*>(surface), 10);
        return 1;
    }
    POINT blank{};
    bool selected = false;
    // Test well inside the view, away from scrollbars and dividers.
    for (LONG y = r.bottom-40; !selected && y > r.top+30; y -= 21)
        for (LONG x = r.right-40; !selected && x > r.left+30; x -= 23) {
            const POINT p{x,y};
            if (!MonitorFromPoint(p, MONITOR_DEFAULTTONULL) || WindowFromPoint(p) != surface) continue;
            bool overlap = false;
            for (const auto& i : items) if (PtInRect(&i.r, p)) { overlap = true; break; }
            if (!overlap) { blank = p; selected = true; }
        }
    if (!selected) {
        const HWND hit = WindowFromPoint(center(r));
        wchar_t hit_class[128]{};
        GetClassNameW(hit, hit_class, 128);
        std::fprintf(stderr, "point oracle: no exposed blank point (rect=%ld,%ld,%ld,%ld items=%zu hit=%ls same_surface=%d same_root=%d)%c",
                     r.left, r.top, r.right, r.bottom, items.size(), hit_class,
                     int(hit == surface), int(GetAncestor(hit, GA_ROOT) == root), 10);
        return 1;
    }
    if (desktop) {
        PWSTR path{};
        if (FAILED(SHGetKnownFolderPath(FOLDERID_Desktop, 0, nullptr, &path)) || !path) return 1;
        const int n = WideCharToMultiByte(CP_UTF8, 0, path, -1, nullptr, 0, nullptr, nullptr);
        if (n <= 0) { CoTaskMemFree(path); return 1; }
        std::string utf8(n, '\0');
        WideCharToMultiByte(CP_UTF8, 0, path, -1, utf8.data(), n, nullptr, nullptr);
        CoTaskMemFree(path);
        std::puts(utf8.c_str());
        emit("", blank);
        for (const auto& i : items) {
            const POINT p = center(i.r);
            if (MonitorFromPoint(p, MONITOR_DEFAULTTONULL) && WindowFromPoint(p) == surface) { emit("", p); break; }
        }
        return 0;
    }
    RECT frame{};
    if (!GetWindowRect(root, &frame)) return 1;
    const POINT chrome = {frame.left+(frame.right-frame.left)/2, frame.top+20};
    const HWND chrome_hit = WindowFromPoint(chrome);
    if (!MonitorFromPoint(chrome, MONITOR_DEFAULTTONULL) || GetAncestor(chrome_hit, GA_ROOT) != root || chrome_hit == surface) {
        std::fprintf(stderr, "point oracle: Explorer chrome not exposed at probe point%c", 10);
        return 1;
    }
    emit("chrome ", chrome);
    emit("blank ", blank);
    unsigned emitted = 0;
    for (const auto& i : items) {
        const POINT p = center(i.r);
        if (!MonitorFromPoint(p, MONITOR_DEFAULTTONULL)) continue;
        HWND hit = WindowFromPoint(p);
        if (hit != surface) {
            wchar_t name[128]{};
            GetClassNameW(hit, name, 128);
            std::fprintf(stderr, "row center=%ld,%ld hit=%ls same_root=%d%c", p.x, p.y, name, int(GetAncestor(hit, GA_ROOT)==root), 10);
            continue;
        }
        if (i.label.starts_with(L"Child-")) { emit("child ", p); ++emitted; }
        else if (i.label == L"File" || i.label == L"File.txt") { emit("file ", p); ++emitted; }
        else if (i.label == L"Junction") { emit("junction ", p); ++emitted; }
    }
    if (emitted != 3) std::fprintf(stderr, "point oracle: items=%zu matched=%u%c", items.size(), emitted, 10);
    return emitted == 3 ? 0 : 1;
}
}
int wmain(int argc, wchar_t** argv) {
    const auto set_dpi = reinterpret_cast<BOOL (WINAPI*)(DPI_AWARENESS_CONTEXT)>(
        GetProcAddress(GetModuleHandleW(L"user32.dll"), "SetProcessDpiAwarenessContext"));
    if (argc < 2 || argc > 3 || !set_dpi || !set_dpi(DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2) ||
        FAILED(CoInitializeEx(nullptr, COINIT_MULTITHREADED))) return 2;
    const bool desktop = argc == 2 && std::wstring(argv[1]) == L"desktop";
    const HWND root = argc == 3 ? reinterpret_cast<HWND>(std::wcstoull(argv[2], nullptr, 10)) : nullptr;
    const int rc = locate(desktop, root);
    CoUninitialize();
    return rc;
}
