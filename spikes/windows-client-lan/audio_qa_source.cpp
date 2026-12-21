// QA only. Captures the process tree rooted at this process, never the endpoint mix.
#include <windows.h>
#include <mmdeviceapi.h>
#include <audioclient.h>
#include <mmsystem.h>
#include <wrl/client.h>
#include <atomic>
#include <cmath>
#include <cstdio>
#include <cwchar>
#include <fcntl.h>
#include <io.h>
#include <vector>
using Microsoft::WRL::ComPtr;
using Activate = HRESULT(WINAPI*)(LPCWSTR, REFIID, PROPVARIANT*, IActivateAudioInterfaceCompletionHandler*, IActivateAudioInterfaceAsyncOperation**);

class Completion final : public IActivateAudioInterfaceCompletionHandler {
    std::atomic<ULONG> refs{1};
public:
    HANDLE event = CreateEventW(nullptr, TRUE, FALSE, nullptr);
    HRESULT result = E_PENDING;
    ComPtr<IUnknown> audio;
    ~Completion() { if (event) CloseHandle(event); }
    HRESULT STDMETHODCALLTYPE QueryInterface(REFIID iid, void** out) override {
        *out = nullptr;
        if (iid != IID_IUnknown && iid != __uuidof(IActivateAudioInterfaceCompletionHandler) && iid != __uuidof(IAgileObject)) return E_NOINTERFACE;
        *out = static_cast<IActivateAudioInterfaceCompletionHandler*>(this);
        AddRef();
        return S_OK;
    }
    ULONG STDMETHODCALLTYPE AddRef() override { return ++refs; }
    ULONG STDMETHODCALLTYPE Release() override { ULONG n = --refs; if (!n) delete this; return n; }
    HRESULT STDMETHODCALLTYPE ActivateCompleted(IActivateAudioInterfaceAsyncOperation* op) override {
        HRESULT hr = op->GetActivateResult(&result, audio.GetAddressOf());
        if (FAILED(hr)) result = hr;
        SetEvent(event);
        return S_OK;
    }
};

static constexpr DWORD rate = 48000;
static std::vector<BYTE> tone(int left, int right) {
    std::vector<BYTE> wav;
    auto tag = [&](const char* s) { wav.insert(wav.end(), s, s + 4); };
    auto put = [&](DWORD value, int count) {
        for (int i = 0; i < count; ++i) { wav.push_back(BYTE(value & 255)); value >>= 8; }
    };
    tag("RIFF"); put(36 + rate * 4, 4); tag("WAVE"); tag("fmt "); put(16, 4);
    put(1, 2); put(2, 2); put(rate, 4); put(rate * 4, 4); put(4, 2); put(16, 2);
    tag("data"); put(rate * 4, 4);
    constexpr double tau = 6.283185307179586;
    for (DWORD i = 0; i < rate; ++i) {
        put(WORD(int(1200 * std::sin(tau * left * i / rate))), 2);
        put(WORD(int(1000 * std::sin(tau * right * i / rate))), 2);
    }
    return wav;
}

static int capture(const std::vector<BYTE>& wav) {
    const auto dll = LoadLibraryExW(L"Mmdevapi.dll", nullptr, LOAD_LIBRARY_SEARCH_SYSTEM32);
    if (!dll) return 4;
    const auto activate = reinterpret_cast<Activate>(GetProcAddress(dll, "ActivateAudioInterfaceAsync"));
    if (!activate) return 5;
    // AUDIOCLIENT_ACTIVATION_PARAMS: PROCESS_LOOPBACK (1), INCLUDE_TARGET_PROCESS_TREE (0).
    struct { DWORD type, pid, mode; } args{1, GetCurrentProcessId(), 0};
    PROPVARIANT prop{};
    prop.vt = VT_BLOB; prop.blob.cbSize = sizeof(args); prop.blob.pBlobData = reinterpret_cast<BYTE*>(&args);
    ComPtr<Completion> completion;
    completion.Attach(new Completion);
    ComPtr<IActivateAudioInterfaceAsyncOperation> op;
    ComPtr<IAudioClient> client;
    if (!completion->event || FAILED(activate(L"VAD\\Process_Loopback", __uuidof(IAudioClient), &prop, completion.Get(), op.GetAddressOf())) ||
        WaitForSingleObject(completion->event, 4000) != WAIT_OBJECT_0 || FAILED(completion->result) ||
        !completion->audio || FAILED(completion->audio.As(&client))) return 6;
    WAVEFORMATEX fmt{WAVE_FORMAT_PCM, 2, rate, rate * 4, 4, 16, 0};
    const DWORD flags = AUDCLNT_STREAMFLAGS_LOOPBACK | AUDCLNT_STREAMFLAGS_EVENTCALLBACK;
    if (FAILED(client->Initialize(AUDCLNT_SHAREMODE_SHARED, flags, 0, 0, &fmt, nullptr))) return 7;
    HANDLE ready = CreateEventW(nullptr, FALSE, FALSE, nullptr);
    ComPtr<IAudioCaptureClient> packets;
    if (!ready || FAILED(client->SetEventHandle(ready)) ||
        FAILED(client->GetService(IID_PPV_ARGS(packets.GetAddressOf()))) || FAILED(client->Start())) {
        if (ready) CloseHandle(ready);
        return 8;
    }
    const auto cleanup = [&] {
        PlaySoundW(nullptr, nullptr, 0);
        client->Stop();
        CloseHandle(ready);
    };
    if (!PlaySoundW(reinterpret_cast<LPCWSTR>(wav.data()), nullptr, SND_MEMORY | SND_ASYNC | SND_LOOP | SND_NODEFAULT)) {
        cleanup();
        return 9;
    }
    std::vector<BYTE> silence(rate * 4, 0);
    const auto deadline = GetTickCount64() + 45000;
    int result = 0;
    while (!result && GetTickCount64() < deadline) {
        if (WaitForSingleObject(ready, 60) == WAIT_FAILED) { result = 10; break; }
        for (;;) {
            UINT32 frames = 0;
            if (FAILED(packets->GetNextPacketSize(&frames))) { result = 11; break; }
            if (!frames) break;
            BYTE* pcm = nullptr;
            DWORD state = 0;
            if (FAILED(packets->GetBuffer(&pcm, &frames, &state, nullptr, nullptr))) { result = 12; break; }
            if (state & AUDCLNT_BUFFERFLAGS_SILENT) pcm = silence.data();
            const auto size = size_t(frames) * 4;
            if (!pcm || size > silence.size() || std::fwrite(pcm, 1, size, stdout) != size || std::fflush(stdout)) result = 13;
            if (FAILED(packets->ReleaseBuffer(frames))) result = 14;
            if (result) break;
        }
    }
    cleanup();
    return result;
}

// Query only endpoint availability; never open a stream or read the endpoint mix.
static int render_check() {
    ComPtr<IMMDeviceEnumerator> devices;
    auto hr = CoCreateInstance(__uuidof(MMDeviceEnumerator), nullptr, CLSCTX_INPROC_SERVER,
                               IID_PPV_ARGS(devices.GetAddressOf()));
    ComPtr<IMMDevice> output;
    if (SUCCEEDED(hr)) hr = devices->GetDefaultAudioEndpoint(eRender, eMultimedia, output.GetAddressOf());
    std::printf("QA_RENDER_DEFAULT 0x%08lx%c", static_cast<unsigned long>(hr), 10);
    return FAILED(hr) ? 15 : 0;
}

int wmain(int argc, wchar_t** argv) {
    if (argc != 2) return 2;
    if (!std::wcscmp(argv[1], L"--build-check")) { std::puts("AUDIO_QA_SOURCE_V2"); return 0; }
    if (!std::wcscmp(argv[1], L"--render-check")) {
        if (FAILED(CoInitializeEx(nullptr, COINIT_MULTITHREADED))) return 3;
        const int rc = render_check();
        CoUninitialize();
        return rc;
    }
    const bool local = !std::wcscmp(argv[1], L"local");
    if (!local && std::wcscmp(argv[1], L"peer")) return 2;
    if (_setmode(_fileno(stdout), _O_BINARY) == -1 || FAILED(CoInitializeEx(nullptr, COINIT_MULTITHREADED))) return 3;
    const int rc = capture(local ? tone(697, 1209) : tone(941, 1477));
    CoUninitialize();
    if (rc) std::fprintf(stderr, "AUDIO_QA_SOURCE rc=%d%c", rc, 10);
    return rc;
}
