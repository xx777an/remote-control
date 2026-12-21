// S2.4: producer owns DXGI; the calling thread owns all VPL operations.
#pragma once
#include <mmsystem.h>
struct BenchTimer {
    bool active = timeBeginPeriod(1)==TIMERR_NOERROR;
    ~BenchTimer() { if (active) timeEndPeriod(1); }
};
static LONGLONG ticks() { LARGE_INTEGER n; QueryPerformanceCounter(&n); return n.QuadPart; }
struct Captured { int slot; mfxU64 pts; LONGLONG present, acquired, queued; };
static int run_threaded(const Opts& o, ID3D11Device* dev, ID3D11DeviceContext* ctx,
        Duplicator& dup, ID3D11Texture2D* prototype, auto& input_view,
        ID3D11VideoContext* vc, ID3D11VideoProcessor* vp, auto& ovs, auto& surfaces) {
    D3D11_TEXTURE2D_DESC d; prototype->GetDesc(&d);
    // One buffer each for the producer and consumer, in addition to queued buffers.
    std::vector<Com<ID3D11Texture2D>> pool(o.queue+2);
    std::vector<Com<ID3D11VideoProcessorInputView>> views(pool.size());
    std::vector<int> free;
    for (int i=0; i<(int)pool.size(); ++i) {
        if (FAILED(dev->CreateTexture2D(&d,nullptr,&pool[i])) || FAILED(input_view(pool[i].get(),views[i]))) return 3;
        free.push_back(i);
    }
    bool live=std::string(o.out)=="s32:pipe";
    FILE* out=live?stderr:fopen(o.out,"wb"); if (!out) return 3;
    if(live && _setmode(_fileno(out),_O_BINARY)<0) return 3;
    LARGE_INTEGER freq; QueryPerformanceFrequency(&freq);
    auto ms=[&](LONGLONG delta){return delta*1000.0/freq.QuadPart;};
    std::deque<Captured> q;
    std::mutex mu; std::condition_variable cv; bool done=false, stop=false;
    unsigned long long coalesced=0; LONGLONG first_present=0,last_present=0;
    int captured=0, dropped=0, peak=0, idle=0, submitted=0, flushed=0;
    bool capture_ok=true, ok=true;
    std::map<mfxU64,Captured> pending;
    std::vector<double> end2end, from_acquire, queue_ms;
    std::vector<mfxU8> buffer(4u<<20);
    BenchTimer timer; // Sleep(1) should not cost a whole display refresh.
    auto start=ticks();
    std::thread producer([&]{
        mfxU64 last=0; LONGLONG lastPush=0; int repeats=0; bool keep=live && getenv("S32_IDLE_KEEPALIVE");
        while (ms(ticks()-start)<o.seconds*1000) {
            { std::lock_guard lock(mu); if (stop) break; }
            ID3D11Texture2D* src=nullptr;
            // Blocking inside DXGI while sharing a protected D3D device can starve the blit.
            // Poll without holding the device across a vblank; back off only on idle.
            int r=dup.acquire(&src,0);
            if(r>0 && getenv("S32_HALF_REFRESH")){static unsigned seq=0;if(++seq%2==0){dup.release();continue;}}
            auto acquired=ticks();
            if (r<0) { capture_ok=false; break; }
            if (!r) { ++idle; if(!keep || !lastPush || ms(acquired-lastPush)<16.4){Sleep(1);continue;} src=prototype; ++repeats; }
            D3D11_TEXTURE2D_DESC sd; src->GetDesc(&sd);
            if (sd.Width!=d.Width || sd.Height!=d.Height || sd.Format!=d.Format) {
                printf("unsupported DXGI texture %ux%u format %d\n",sd.Width,sd.Height,sd.Format);
                dup.release(); capture_ok=false; break;
            }
            int slot;
            { std::lock_guard lock(mu); slot=free.back(); free.pop_back(); }
            ctx->CopyResource(pool[slot].get(),src);
            auto present=last_present; if(r){ if(keep)ctx->CopyResource(prototype,src); present=dup.present; if (!first_present) first_present=present; last_present=present; if (dup.accumulated>1) coalesced+=dup.accumulated-1; dup.release(); } lastPush=acquired;
            // Unique 90 kHz timestamp relative to the run. Preserve identity across drops and MORE_DATA.
            auto pts=std::max<mfxU64>(last+1, mfxU64(ms(acquired-start)*90)); last=pts;
            { std::lock_guard lock(mu);
              if ((int)q.size()==o.queue) { free.push_back(q.front().slot); q.pop_front(); ++dropped; }
              q.push_back({slot,pts,present,acquired,ticks()}); peak=std::max(peak,(int)q.size()); ++captured;
            }
            cv.notify_one();
            if (o.paced) {
                // Skip missed ticks rather than replaying them as a burst.
                auto tick=(ticks()-start)*60/freq.QuadPart+1;
                double left=ms(start+tick*freq.QuadPart/60-ticks());
                if (left>0) std::this_thread::sleep_for(std::chrono::duration<double,std::milli>(left));
            }
        }
        if(keep)printf("idle_repeat=%d unique=%d\n",repeats,captured-repeats);
        { std::lock_guard lock(mu); done=true; } cv.notify_one();
    });
    // Sync immediately on the consumer, not at ring reuse. VPL may still buffer input
    // internally; the returned bitstream timestamp (not the current input) identifies it.
    auto encode=[&](mfxFrameSurface1* s)->int {
        mfxBitstream bs={}; bs.Data=buffer.data(); bs.MaxLength=(mfxU32)buffer.size();
        mfxStatus st; mfxSyncPoint sp=nullptr;
        do { st=p_MFXVideoENCODE_EncodeFrameAsync(session,nullptr,s,&bs,&sp);
             if (st==MFX_WRN_DEVICE_BUSY && !sp) Sleep(1);
        } while (st==MFX_WRN_DEVICE_BUSY && !sp);
        if (st==MFX_ERR_MORE_DATA) return 0;
        if (st<0 || !sp) { printf("submit status=%d\n",st); return -1; }
        st=p_MFXVideoCORE_SyncOperation(session,sp,5000);
        auto ready=ticks();
        auto it=pending.find(bs.TimeStamp);
        if (st || it==pending.end() || !bs.DataLength) { printf("sync=%d pts=%llu bytes=%u\n",st,(unsigned long long)bs.TimeStamp,bs.DataLength); return -1; }
        if(live && getenv("S32_TIMING")) printf("frame %llu %.4f\n",(unsigned long long)bs.TimeStamp,ms(it->second.present));
        if(live && (fwrite(&bs.DataLength,4,1,out)!=1 || fwrite(&bs.TimeStamp,8,1,out)!=1)) return -1;
        if (fwrite(bs.Data+bs.DataOffset,1,bs.DataLength,out)!=bs.DataLength || (live && fflush(out))) return -1;
        end2end.push_back(ms(ready-it->second.present)); from_acquire.push_back(ms(ready-it->second.acquired));
        pending.erase(it); return 1;
    };
    while (ok) {
        Captured f;
        { std::unique_lock lock(mu); cv.wait(lock,[&]{return done || !q.empty();});
          if (q.empty()) break; f=q.front(); q.pop_front(); }
        queue_ms.push_back(ms(ticks()-f.queued));
        if (o.kbps_file && *o.kbps_file && submitted > 0) {
            static LONGLONG lastChk = 0;
            static int applied = o.kbps;
            if (!lastChk || ms(ticks()-lastChk) > 250) {
                lastChk = ticks();
                if (FILE* kf = fopen(o.kbps_file, "rb")) {
                    int v = 0; int got = fscanf(kf, "%d", &v); fclose(kf);
                    if (got == 1 && v >= 100 && v != applied) {
                        mfxVideoParam np = *parP;
                        np.mfx.TargetKbps = (mfxU16)v;
                        mfxStatus rs = p_MFXVideoENCODE_Reset(session, &np);
                        if (rs == MFX_ERR_NONE) { *parP = np; applied = v; printf("kbps -> %d\n", v); }
                        else printf("kbps reset %d -> status=%d\n", v, (int)rs);
                    }
                }
            }
        }
        if (o.delay_ms) Sleep(o.delay_ms);
        size_t i=0; while (i<surfaces.size() && surfaces[i].Data.Locked) ++i;
        if (i==surfaces.size()) { printf("no unlocked encoder surface\n"); ok=false; break; }
        D3D11_VIDEO_PROCESSOR_STREAM stream={}; stream.Enable=TRUE; stream.pInputSurface=views[f.slot].get();
        HRESULT hr=vc->VideoProcessorBlt(vp,ovs[i].get(),0,1,&stream);
        { std::lock_guard lock(mu); free.push_back(f.slot); } // immediate context preserves command order
        if (FAILED(hr)) { ok=false; break; }
        surfaces[i].Data.TimeStamp=f.pts; pending.emplace(f.pts,f); ++submitted;
        ok=encode(&surfaces[i])>=0;
    }
    { std::lock_guard lock(mu); stop=true; } producer.join();
    while (ok) { int r=encode(nullptr); if (!r) break; if (r<0) ok=false; else ++flushed; }
    double wall=ms(ticks()-start)/1000;
    if (fclose(out)) ok=false;
    printf("source coalesced=%llu fresh_present_hz=%.3f\n",coalesced,last_present>first_present?(captured-1)*1000.0/ms(last_present-first_present):0.0);
    printf("threaded dxgi fresh=%d idle=%d dropped_oldest=%d queue_peak=%d/%d delay_ms=%d submitted=%d encoded=%zu flushed=%d pending=%zu wall=%.3fs fps=%.3f\n",
           captured,idle,dropped,peak,o.queue,o.delay_ms,submitted,end2end.size(),flushed,pending.size(),wall,end2end.size()/wall);
    for (auto pair : {std::pair{"present_to_bitstream",&end2end},{"acquired_to_bitstream",&from_acquire},{"queue_wait",&queue_ms}})
        printf("%s p50=%.3fms p95=%.3fms n=%zu\n",pair.first,pct(*pair.second,.5),pct(*pair.second,.95),pair.second->size());
    return ok && capture_ok && submitted>0 && captured==submitted+dropped && pending.empty() && submitted==(int)end2end.size() ? 0 : 4;
}
