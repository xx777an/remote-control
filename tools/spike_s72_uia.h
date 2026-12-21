// Included by the isolated S7.2 fixture. UIA calls run on a separate MTA.
#include <uiautomationclient.h>
#include <oleauto.h>
#include <oleacc.h>
#include <future>

static std::wstring name_of(IUIAutomationElement* elem) {
    BSTR str = nullptr;
    HRESULT hr = elem->get_CurrentName(&str);
    std::wstring name = SUCCEEDED(hr) && str ? std::wstring(str, SysStringLen(str)) : L"";
    SysFreeString(str);
    return name;
}

struct Observation {
    POINT child{}, file{}, blank{};
    std::optional<std::wstring> hit_child, hit_file, hit_blank;
    bool ready = false;
};

static Observation observe(HWND surface, HDESK desk) {
    Observation result;
    if (!SetThreadDesktop(desk)) {
        std::cerr << "worker desktop=" << GetLastError() << std::endl; return result;
    }
    if (FAILED(CoInitializeEx(nullptr, COINIT_MULTITHREADED))) return result;
    struct End { ~End() { CoUninitialize(); } } end;
    Com<IUIAutomation> uia;
    Com<IUIAutomationElement> root;
    if (FAILED(CoCreateInstance(CLSID_CUIAutomation, nullptr, CLSCTX_INPROC_SERVER, IID_IUIAutomation,
                                reinterpret_cast<void**>(uia.out()))) ||
        FAILED(uia->ElementFromHandle(surface, root.out())) || !root.p) return result;
    Com<IUIAutomationTreeWalker> walker;
    if (FAILED(uia->get_ControlViewWalker(walker.out()))) return result;
    Com<IUIAutomationCondition> cond;
    VARIANT type{};
    type.vt = VT_I4;
    type.lVal = UIA_ListItemControlTypeId;
    Com<IUIAutomationElementArray> items;
    if (FAILED(uia->CreatePropertyCondition(UIA_ControlTypePropertyId, type, cond.out())) ||
        FAILED(root->FindAll(TreeScope_Descendants, cond.p, items.out()))) return result;
    int n{};
    if (!items.p || FAILED(items->get_Length(&n)) || n != 2) {
        std::cerr << "UIA item count=" << n << std::endl; return result;
    }
    Com<IUIAutomationElement> list;
    for (int i = 0; i < n; ++i) {
        Com<IUIAutomationElement> item, parent;
        RECT r{};
        if (FAILED(items->GetElement(i, item.out())) ||
            FAILED(item->get_CurrentBoundingRectangle(&r)) || IsRectEmpty(&r) ||
            FAILED(walker->GetParentElement(item.p, parent.out())) || !parent.p) return result;
        CONTROLTYPEID id = 0;
        if (FAILED(parent->get_CurrentControlType(&id)) || id != UIA_ListControlTypeId) {
            std::cerr << "parent control type=" << id << std::endl; return result;
        }
        if (list.p) {
            BOOL same = FALSE;
            if (FAILED(uia->CompareElements(list.p, parent.p, &same)) || !same) return result;
        } else { list.p = parent.p; list.p->AddRef(); }
        POINT center{r.left + (r.right - r.left) / 2, r.top + (r.bottom - r.top) / 2};
        auto label = name_of(item.p);
        std::wcout << L"UIA item=" << label << L" @ " << center.x << L"," << center.y << std::endl;
        if (label == L"Child") result.child = center;
        else if (label == L"File" || label == L"File.txt") result.file = center;
        else return result;
    }
    if (result.child.x == result.file.x && result.child.y == result.file.y) return result;
    RECT rect{};
    if (FAILED(list->get_CurrentBoundingRectangle(&rect)) || IsRectEmpty(&rect)) return result;
    result.blank = {rect.right - 30, rect.bottom - 30};
    Com<IAccessible> list_acc;
    if (FAILED(AccessibleObjectFromWindow(surface, DWORD(OBJID_CLIENT), IID_IAccessible,
        reinterpret_cast<void**>(list_acc.out()))) || !list_acc.p) {
        std::cerr << "no list IAccessible" << std::endl; return result;
    }
    auto point_hit = [&](POINT p) -> std::optional<std::wstring> {
        if (!PtInRect(&rect, p)) return {};
        struct Value { VARIANT v{}; ~Value() { VariantClear(&v); } } hit, role;
        if (list_acc->accHitTest(p.x, p.y, &hit.v) != S_OK) return {};
        Com<IAccessible> object;
        IAccessible* item = list_acc.p;
        VARIANT id{};
        id.vt = VT_I4;
        if (hit.v.vt == VT_I4) id.lVal = hit.v.lVal;
        else if (hit.v.vt == VT_DISPATCH && hit.v.pdispVal && SUCCEEDED(hit.v.pdispVal->QueryInterface(
            IID_IAccessible, reinterpret_cast<void**>(object.out())))) item = object.p;
        else return {};
        if (!item || item->get_accRole(id, &role.v) != S_OK || role.v.vt != VT_I4) return {};
        std::cout << "MSAA point=" << p.x << ',' << p.y << " role=" << role.v.lVal << std::endl;
        if (item == list_acc.p && id.lVal == CHILDID_SELF) {
            if (role.v.lVal != ROLE_SYSTEM_LIST && role.v.lVal != ROLE_SYSTEM_CLIENT &&
                role.v.lVal != ROLE_SYSTEM_PANE) return {};
            // Do not interpret SELF as blank over an item that the provider failed to hit.
            for (int i = 0; i < n; ++i) {
                Com<IUIAutomationElement> el;
                RECT bounds{};
                if (FAILED(items->GetElement(i, el.out())) || !el.p ||
                    FAILED(el->get_CurrentBoundingRectangle(&bounds)) || PtInRect(&bounds, p)) return {};
            }
            return std::wstring();
        }
        if (role.v.lVal != ROLE_SYSTEM_LISTITEM) return {};
        BSTR label = nullptr;
        HRESULT hr = item->get_accName(id, &label);
        std::wstring name = hr == S_OK && label ? std::wstring(label, SysStringLen(label)) : L"";
        SysFreeString(label);
        return name.empty() ? std::nullopt : std::optional<std::wstring>(name);
    };
    result.hit_child = point_hit(result.child);
    result.hit_file = point_hit(result.file);
    result.hit_blank = point_hit(result.blank);
    result.ready = true;
    return result;
}

static Observation observe_pumping(HWND hwnd) {
    const HDESK desk = GetThreadDesktop(GetCurrentThreadId());
    auto future = std::async(std::launch::async, [=] { return observe(hwnd, desk); });
    while (future.wait_for(std::chrono::milliseconds(3)) != std::future_status::ready) pump();
    return future.get();
}
