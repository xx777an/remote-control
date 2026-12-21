// Test helper only; never deploy. All entry points require a private station.
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <shellapi.h>
#include <shlobj.h>
#include <shobjidl.h>
#include <cwchar>

#define EXPORT extern "C" __declspec(dllexport)
static bool isolated() {
    wchar_t name[256]{};
    return GetUserObjectInformationW(GetProcessWindowStation(), UOI_NAME, name, sizeof(name), nullptr)
        && std::wcsncmp(name, L"RTCClip-", 8) == 0;
}
EXPORT HRESULT WINAPI fixture_copy(const wchar_t* path) {
    if (!isolated()) return E_ACCESSDENIED;
    PIDLIST_ABSOLUTE full = nullptr;
    HRESULT hr = SHParseDisplayName(path, nullptr, &full, 0, nullptr);
    if (FAILED(hr)) return hr;
    PCUITEMID_CHILD child = nullptr;
    IShellFolder* folder = nullptr;
    hr = SHBindToParent(full, IID_IShellFolder, reinterpret_cast<void**>(&folder), &child);
    if (SUCCEEDED(hr)) {
        IDataObject* object = nullptr;
        hr = folder->GetUIObjectOf(nullptr, 1, &child, IID_IDataObject, nullptr, reinterpret_cast<void**>(&object));
        if (SUCCEEDED(hr)) {
            hr = OleSetClipboard(object);
            object->Release();
        }
        folder->Release();
    }
    CoTaskMemFree(full);
    return hr;
}
EXPORT HRESULT WINAPI fixture_paste(const wchar_t* path) {
    if (!isolated()) return E_ACCESSDENIED;
    PIDLIST_ABSOLUTE full = nullptr;
    HRESULT hr = SHParseDisplayName(path, nullptr, &full, 0, nullptr);
    if (FAILED(hr)) return hr;
    PCUITEMID_CHILD child = nullptr;
    IShellFolder* folder = nullptr;
    hr = SHBindToParent(full, IID_IShellFolder, reinterpret_cast<void**>(&folder), &child);
    if (SUCCEEDED(hr)) {
        IShellFolder* target = nullptr;
        hr = folder->BindToObject(child, nullptr, IID_IShellFolder, reinterpret_cast<void**>(&target));
        if (SUCCEEDED(hr)) {
            IContextMenu* menu = nullptr;
            hr = target->CreateViewObject(nullptr, IID_IContextMenu, reinterpret_cast<void**>(&menu));
            if (SUCCEEDED(hr)) {
                CMINVOKECOMMANDINFOEX info{};
                info.cbSize = sizeof(info);
                info.fMask = CMIC_MASK_UNICODE | CMIC_MASK_NOASYNC | CMIC_MASK_FLAG_NO_UI;
                info.lpVerb = "paste";
                info.lpVerbW = L"paste";
                info.nShow = SW_HIDE;
                hr = menu->InvokeCommand(reinterpret_cast<CMINVOKECOMMANDINFO*>(&info));
                menu->Release();
            }
            target->Release();
        }
        folder->Release();
    }
    CoTaskMemFree(full);
    return hr;
}