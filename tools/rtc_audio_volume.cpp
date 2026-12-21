// Change only the audio session of the viewer's own playback child.
#include <windows.h>
#include <mmdeviceapi.h>
#include <audiopolicy.h>
#include <wrl/client.h>
#include <cstdio>
#include <cwchar>
using Microsoft::WRL::ComPtr;
static int apply(DWORD pid, bool mute, int volume, bool read_only) {
    ComPtr<IMMDeviceEnumerator> devices;
    ComPtr<IMMDeviceCollection> endpoints;
    if (FAILED(CoCreateInstance(__uuidof(MMDeviceEnumerator), nullptr, CLSCTX_INPROC_SERVER,
                                IID_PPV_ARGS(devices.GetAddressOf()))) ||
        FAILED(devices->EnumAudioEndpoints(eRender, DEVICE_STATE_ACTIVE, endpoints.GetAddressOf()))) return 4;
    UINT count = 0;
    if (FAILED(endpoints->GetCount(&count))) return 4;
    int changed = 0;
    for (UINT i = 0; i < count; ++i) {
        ComPtr<IMMDevice> device;
        ComPtr<IAudioSessionManager2> manager;
        ComPtr<IAudioSessionEnumerator> sessions;
        int n = 0;
        if (FAILED(endpoints->Item(i, device.GetAddressOf())) ||
            FAILED(device->Activate(__uuidof(IAudioSessionManager2), CLSCTX_INPROC_SERVER, nullptr,
                                   reinterpret_cast<void**>(manager.GetAddressOf()))) ||
            FAILED(manager->GetSessionEnumerator(sessions.GetAddressOf())) ||
            FAILED(sessions->GetCount(&n))) continue;
        for (int j = 0; j < n; ++j) {
            ComPtr<IAudioSessionControl> control;
            ComPtr<IAudioSessionControl2> control2;
            ComPtr<ISimpleAudioVolume> gain;
            DWORD owner = 0;
            if (FAILED(sessions->GetSession(j, control.GetAddressOf())) || FAILED(control.As(&control2)) ||
                control2->GetProcessId(&owner) != S_OK || owner != pid || FAILED(control.As(&gain))) continue;
            if (!read_only) {
                if (mute && FAILED(gain->SetMute(TRUE, nullptr))) continue;
                if (FAILED(gain->SetMasterVolume(float(volume) / 100, nullptr))) continue;
                if (!mute && FAILED(gain->SetMute(FALSE, nullptr))) continue;
            }
            float actual = -1; BOOL muted = FALSE;
            if (FAILED(gain->GetMasterVolume(&actual)) || FAILED(gain->GetMute(&muted)) ||
                int(actual * 100 + .5f) != volume || bool(muted) != mute) continue;
            ++changed;
        }
    }
    return changed ? 0 : 3;
}
int wmain(int argc, wchar_t** argv) {
    const bool read_only = argc == 5 && !std::wcscmp(argv[1], L"--check");
    if (read_only) { --argc; ++argv; }
    if (argc != 4) return 2;
    wchar_t* end = nullptr;
    const DWORD pid = std::wcstoul(argv[1], &end, 10);
    if (*end || !pid || (std::wcscmp(argv[2], L"0") && std::wcscmp(argv[2], L"1"))) return 2;
    const auto level = std::wcstol(argv[3], &end, 10);
    if (*end || end == argv[3] || level < 0 || level > 100) return 2;
    if (FAILED(CoInitializeEx(nullptr, COINIT_MULTITHREADED))) return 4;
    const int rc = apply(pid, *argv[2] == L'1', int(level), read_only);
    CoUninitialize();
    return rc;
}
