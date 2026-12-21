// Test-only WASAPI process loopback. No microphone or desktop-wide capture.
#include <windows.h>
#include <mmdeviceapi.h>
#include <audioclient.h>
#include <mmsystem.h>
#include <atomic>
#include <cstdio>
#include <cwchar>
#include <fcntl.h>
#include <io.h>
#include <vector>
using MicrosoftActivate = HRESULT(WINAPI*)(LPCWSTR, REFIID, PROPVARIANT*, IActivateAudioInterfaceCompletionHandler*, IActivateAudioInterfaceAsyncOperation**);

class Completion final : public IActivateAudioInterfaceCompletionHandler {
    std::atomic<ULONG> refs{1};
public:
    HANDLE event = CreateEventW(nullptr, TRUE, FALSE, nullptr);
    HRESULT result = E_PENDING;
    IUnknown* object = nullptr;
    ~Completion() { if (object) object->Release(); if (event) CloseHandle(event); }
    HRESULT STDMETHODCALLTYPE QueryInterface(REFIID iid, void** out) override {
        *out = nullptr;
        if (iid != IID_IUnknown && iid != __uuidof(IActivateAudioInterfaceCompletionHandler) && iid != __uuidof(IAgileObject)) return E_NOINTERFACE;
        *out = static_cast<IActivateAudioInterfaceCompletionHandler*>(this); AddRef(); return S_OK;
    }
    ULONG STDMETHODCALLTYPE AddRef() override { return ++refs; }
    ULONG STDMETHODCALLTYPE Release() override { ULONG n = --refs; if (!n) delete this; return n; }
    HRESULT STDMETHODCALLTYPE ActivateCompleted(IActivateAudioInterfaceAsyncOperation* op) override {
        HRESULT hr = op->GetActivateResult(&result, &object);
        if (FAILED(hr)) result = hr;
        SetEvent(event);
        return S_OK;
    }
};

static bool check(HRESULT hr, const char* stage) {
    if (SUCCEEDED(hr)) return true;
    std::fprintf(stderr, "%s: 0x%08lx", stage, (unsigned long)hr);
    return false;
}

int wmain(int argc, wchar_t** argv) {
    const bool endpoint = argc == 2 && std::wcscmp(argv[1], L"--endpoint") == 0;
    const bool measure = argc == 4 && std::wcscmp(argv[1], L"--measure-pid") == 0;
    if (!endpoint && !measure && argc != 3) return 2;
    const DWORD target_pid = measure ? DWORD(std::wcstoul(argv[2], nullptr, 10)) : GetCurrentProcessId();
    const auto duration = measure ? std::wcstoul(argv[3], nullptr, 10) : 1500;
    if (!target_pid || !duration || duration > 60000) return 2;
    const bool streaming = endpoint || (!measure && std::wcscmp(argv[2], L"-") == 0);
    if (streaming && _setmode(_fileno(stdout), _O_BINARY) == -1) return 2;
    if (!check(CoInitializeEx(nullptr, COINIT_MULTITHREADED), "COM")) return 3;
    IAudioClient* client = nullptr;
    if (endpoint) {
        IMMDeviceEnumerator* enumerator = nullptr;
        IMMDevice* device = nullptr;
        if (!check(CoCreateInstance(__uuidof(MMDeviceEnumerator), nullptr, CLSCTX_INPROC_SERVER, __uuidof(IMMDeviceEnumerator), reinterpret_cast<void**>(&enumerator)), "enumerator")) return 4;
        if (!check(enumerator->GetDefaultAudioEndpoint(eRender, eMultimedia, &device), "default-output")) return 5;
        enumerator->Release();
        if (!check(device->Activate(__uuidof(IAudioClient), CLSCTX_INPROC_SERVER, nullptr, reinterpret_cast<void**>(&client)), "endpoint")) return 7;
        device->Release();
    } else {
    auto dll = LoadLibraryExW(L"Mmdevapi.dll", nullptr, LOAD_LIBRARY_SEARCH_SYSTEM32);
    if (!dll) return 4;
    auto activate = reinterpret_cast<MicrosoftActivate>(GetProcAddress(dll, "ActivateAudioInterfaceAsync"));
    if (!activate) return 4;
    // ABI of AUDIOCLIENT_ACTIVATION_PARAMS for PROCESS_LOOPBACK / INCLUDE_TARGET_PROCESS_TREE.
    struct { DWORD activation_type, pid, mode; } args{1, target_pid, 0};
    PROPVARIANT prop{}; prop.vt = VT_BLOB; prop.blob.cbSize = sizeof(args); prop.blob.pBlobData = reinterpret_cast<BYTE*>(&args);
    auto* complete = new Completion;
    IActivateAudioInterfaceAsyncOperation* op = nullptr;
    if (!complete->event || !check(activate(L"VAD\\Process_Loopback", __uuidof(IAudioClient), &prop, complete, &op), "activate")) return 5;
    if (WaitForSingleObject(complete->event, 3000) != WAIT_OBJECT_0 || !check(complete->result, "activate-result")) return 6;
    if (!check(complete->object->QueryInterface(__uuidof(IAudioClient), reinterpret_cast<void**>(&client)), "client")) return 7;
    op->Release(); complete->Release();
    }
    WAVEFORMATEX format{WAVE_FORMAT_PCM, 2, 48000, 192000, 4, 16, 0};
    DWORD stream_flags = AUDCLNT_STREAMFLAGS_LOOPBACK | AUDCLNT_STREAMFLAGS_EVENTCALLBACK;
    if (endpoint) stream_flags |= AUDCLNT_STREAMFLAGS_AUTOCONVERTPCM | AUDCLNT_STREAMFLAGS_SRC_DEFAULT_QUALITY;
    if (!check(client->Initialize(AUDCLNT_SHAREMODE_SHARED, stream_flags, 0, 0, &format, nullptr), "initialize")) return 8;
    HANDLE ready = CreateEventW(nullptr, FALSE, FALSE, nullptr);
    IAudioCaptureClient* capture = nullptr;
    if (!ready || !check(client->SetEventHandle(ready), "event") || !check(client->GetService(__uuidof(IAudioCaptureClient), reinterpret_cast<void**>(&capture)), "capture")) return 9;
    if (!check(client->Start(), "start")) return 10;
    if (!endpoint && !measure && !PlaySoundW(argv[1], nullptr, SND_FILENAME | SND_NODEFAULT | SND_ASYNC)) return 11;
    const ULONGLONG end = GetTickCount64() + duration;
    std::vector<BYTE> pcm;
    pcm.reserve(48000 * 2 * 4);
    unsigned packets = 0, gaps = 0, bad_timestamps = 0;
    size_t total_bytes = 0;
    bool tone = false;
    while (endpoint || GetTickCount64() < end) {
        if (WaitForSingleObject(ready, 40) == WAIT_FAILED) return 12;
        UINT32 count = 0;
        for (;;) {
            if (!check(capture->GetNextPacketSize(&count), "next-packet")) return 13;
            if (!count) break;
            BYTE* bytes = nullptr;
            DWORD flags = 0;
            UINT64 stamp = 0;
            if (!check(capture->GetBuffer(&bytes, &count, &flags, nullptr, &stamp), "get-buffer")) return 14;
            if (measure) {
                if (!(flags & AUDCLNT_BUFFERFLAGS_TIMESTAMP_ERROR)) {
                    const auto* samples = reinterpret_cast<const short*>(bytes);
                    for (UINT32 i = 0; i < count; ++i) {
                        const bool audible = !(flags & AUDCLNT_BUFFERFLAGS_SILENT) && samples &&
                            (samples[2*i] > 350 || samples[2*i] < -350);
                        if (audible && !tone) {
                            std::printf("%llu\n", (unsigned long long)(stamp + i*10000000ull/48000));
                            std::fflush(stdout);
                        }
                        // Nine consecutive silent packets (below) arm the next onset.
                        if (audible) tone = true;
                    }
                    static UINT64 last_signal = 0;
                    bool nonzero = false;
                    if (!(flags & AUDCLNT_BUFFERFLAGS_SILENT) && samples)
                        for (UINT32 i=0; i<count; ++i) if (samples[2*i] > 350 || samples[2*i] < -350) {nonzero=true; break;}
                    if (nonzero) last_signal = stamp;
                    if (stamp > last_signal + 1000000) tone = false;
                }
                if (!check(capture->ReleaseBuffer(count), "release-buffer")) return 17;
                continue;
            }
            if ((flags & AUDCLNT_BUFFERFLAGS_DATA_DISCONTINUITY) && packets) ++gaps;
            if (flags & AUDCLNT_BUFFERFLAGS_TIMESTAMP_ERROR) ++bad_timestamps;
            ++packets;
            const auto size = size_t(count) * format.nBlockAlign;
            if (size > 48000 * 2 * 4 || (!endpoint && size > 48000 * 2 * 4 - total_bytes)) return 15;
            if (flags & AUDCLNT_BUFFERFLAGS_SILENT) pcm.resize(pcm.size() + size, 0);
            else if (bytes) pcm.insert(pcm.end(), bytes, bytes + size);
            else return 16;
            if (!check(capture->ReleaseBuffer(count), "release-buffer")) return 17;
            total_bytes += size;
            if (streaming) {
                if (std::fwrite(pcm.data(), 1, pcm.size(), stdout) != pcm.size() || std::fflush(stdout)) return 20;
                pcm.clear();
            }
        }
    }
    if (!measure && !endpoint) PlaySoundW(nullptr, nullptr, 0);
    if (!check(client->Stop(), "stop")) return 18;
    capture->Release(); client->Release(); CloseHandle(ready); CoUninitialize();
    if (measure) return 0;
    if (!streaming) {
        FILE* file = _wfopen(argv[2], L"wb");
        if (!file) return 19;
        const auto written = std::fwrite(pcm.data(), 1, pcm.size(), file);
        if (std::fclose(file) || written != pcm.size()) return 20;
    }
    std::fprintf(streaming ? stderr : stdout, "{\"frames\":%zu,\"capture_packets\":%u,\"discontinuities\":%u,\"timestamp_errors\":%u}", total_bytes/4, packets, gaps, bad_timestamps);
    return 0;
}
