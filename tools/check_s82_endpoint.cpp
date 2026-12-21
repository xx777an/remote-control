#include <windows.h>
#include <mmdeviceapi.h>
#include <audioclient.h>
#include <wrl/client.h>
#include <cstdio>
using Microsoft::WRL::ComPtr;
static void check(IMMDevice* device, bool pcm) {
    ComPtr<IAudioClient> audio;
    HRESULT hr=device->Activate(__uuidof(IAudioClient),CLSCTX_ALL,nullptr,(void**)audio.GetAddressOf());
    if (FAILED(hr)) {printf("activate=0x%08lx\n",(unsigned long)hr);return;}
    WAVEFORMATEX* mix=nullptr;
    hr=audio->GetMixFormat(&mix);
    if (FAILED(hr)) {printf("mix=0x%08lx\n",(unsigned long)hr);return;}
    printf("mix_rate=%lu mix_channels=%u bits=%u test=%s ",mix->nSamplesPerSec,mix->nChannels,mix->wBitsPerSample,pcm?"pcm":"mix");
    WAVEFORMATEX f{WAVE_FORMAT_PCM,2,48000,192000,4,16,0};
    hr=audio->Initialize(AUDCLNT_SHAREMODE_SHARED,pcm?AUDCLNT_STREAMFLAGS_AUTOCONVERTPCM:0,200000,0,pcm?&f:mix,nullptr);
    printf("initialize=0x%08lx ",(unsigned long)hr);
    if (SUCCEEDED(hr)) {hr=audio->Start();printf("start=0x%08lx",(unsigned long)hr);if(SUCCEEDED(hr))audio->Stop();}
    printf("\n");CoTaskMemFree(mix);
}
int main(){
    HRESULT hr=CoInitializeEx(nullptr,COINIT_MULTITHREADED);
    if (FAILED(hr)) return 2;
    ComPtr<IMMDeviceEnumerator> e;
    hr=CoCreateInstance(__uuidof(MMDeviceEnumerator),nullptr,CLSCTX_ALL,IID_PPV_ARGS(e.GetAddressOf()));
    if (FAILED(hr)) return 3;
    ComPtr<IMMDevice> d;
    hr=e->GetDefaultAudioEndpoint(eRender,eMultimedia,d.GetAddressOf());
    printf("default=0x%08lx\n",(unsigned long)hr);
    if (SUCCEEDED(hr)){check(d.Get(),false);check(d.Get(),true);}
    ComPtr<IMMDeviceCollection> collection;UINT n=0;
    if(SUCCEEDED(e->EnumAudioEndpoints(eRender,DEVICE_STATE_ACTIVE,collection.GetAddressOf())))collection->GetCount(&n);
    printf("active_render=%u\n",n);
}
