// Metadata-only fixture: reaching the timestamp means the frame was admitted for copying.
#include <windows.h>
#include <d3d11.h>
#include <cstdio>
#include <initializer_list>
#include "wgc_capture.hpp"
using Size = ABI::Windows::Graphics::SizeInt32;
struct Frame {
    Size content;
    bool admitted = false;
    HRESULT get_ContentSize(Size* out) { *out = content; return S_OK; }
    HRESULT get_SystemRelativeTime(ABI::Windows::Foundation::TimeSpan*) { admitted=true; return E_ABORT; }
    HRESULT get_Surface(wgdx::Direct3D11::IDirect3DSurface**) { return E_UNEXPECTED; }
};
int main() {
    for (auto size : {Size{3840,2160}, Size{1280,720}, Size{1920,1080}, Size{0,0}}) {
        Frame frame{size}; ID3D11Texture2D* tex=nullptr; LONGLONG pts=0;
        auto hr=WgcCapture::read_frame(&frame, {1920,1080}, &tex, &pts);
        bool same=size.Width==1920, valid=size.Width>0;
        if (frame.admitted != same || hr != (same ? E_ABORT : valid ? DXGI_ERROR_MODE_CHANGE_IN_PROGRESS : S_FALSE)) {
            printf("content %dx%d pool 1920x1080 admitted=%d hr=%08lx\n",size.Width,size.Height,frame.admitted,hr); return 1;
        }
    }
    puts("WGC grow/shrink/unchanged/empty OK");
}
