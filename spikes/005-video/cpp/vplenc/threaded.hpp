// S2.4: producer owns DXGI; the calling thread owns all VPL operations.
#pragma once
#include <mmsystem.h>
#include <chrono>
struct BenchTimer {
    bool active = timeBeginPeriod(1)==TIMERR_NOERROR;
    ~BenchTimer() { if (active) timeEndPeriod(1); }
};
static LONGLONG ticks() { LARGE_INTEGER n; QueryPerformanceCounter(&n); return n.QuadPart; }
static bool env_on(const char* n){const char* v=getenv(n);return v && *v && v[0]!='0';}
struct Captured { int slot; mfxU64 pts; LONGLONG present, acquired, queued; };
static int run_threaded(const Opts& o, ID3D11Device* dev, ID3D11DeviceContext* ctx,
        Duplicator& dup, PointerRenderer& pr, ID3D11Texture2D* prototype, auto& input_view,
        ID3D11VideoContext* vc, ID3D11VideoProcessor* vp, auto& ovs, auto& surfaces, mfxSession session,
        mfxVideoParam* parP) {
    D3D11_TEXTURE2D_DESC d; prototype->GetDesc(&d);
    printf("encode target %ux%u format %d\n", d.Width, d.Height, d.Format);
    // One buffer each for the producer and consumer, in addition to queued buffers.
    std::vector<Com<ID3D11Texture2D>> pool(o.queue+2);
    std::vector<Com<ID3D11VideoProcessorInputView>> views(pool.size());
    std::vector<Com<ID3D11RenderTargetView>> rtvs(pool.size());  // pointer compositing target
    CaptureToBgra rotator;
    rotator.dev = dev;
    rotator.ctx = ctx;
    std::vector<int> free;
    for (int i=0; i<(int)pool.size(); ++i) {
        if (FAILED(dev->CreateTexture2D(&d,nullptr,&pool[i])) || FAILED(input_view(pool[i].get(),views[i]))) return 3;
        if (FAILED(dev->CreateRenderTargetView(pool[i].get(),nullptr,&rtvs[i]))) {
            printf("pointer: no RTV on pool[%d], compositing disabled\n", i); rtvs[i].reset();
        }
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
    int captured=0, dropped=0, peak=0, idle=0, submitted=0, flushed=0, ceil_drop=0;
    bool capture_ok=true, ok=true;
    unsigned long long capture_switches=0;
    std::map<mfxU64,Captured> pending;
    std::vector<double> end2end, from_acquire, queue_ms;
    // Bitstream capacity must cover the CBR VBV (1 s of payload) plus frame overhead;
    // 300 Mbps needs ~37.5 MB, so size it from the requested bitrate.
    std::vector<mfxU8> buffer(std::max<size_t>(16u << 20, (size_t)o.kbps * 128 + (8u << 20)));
    BenchTimer timer; // Sleep(1) should not cost a whole display refresh.
    auto start=ticks();
    std::thread producer([&]{
        struct Apartment {
            bool active = false;
            ~Apartment() { if (active) RoUninitialize(); }
        } apartment;
        if (dup.cursorless) {
            const auto hr = RoInitialize(RO_INIT_MULTITHREADED);
            if (FAILED(hr)) {
                printf("WGC producer apartment hr=0x%08lX\n", (unsigned long)hr);
                { std::lock_guard lock(mu); capture_ok=false; done=true; }
                cv.notify_one();
                return;
            }
            apartment.active = true;
        }
        mfxU64 last=0; LONGLONG lastPush=0; int repeats=0; bool keep=live && env_on("S32_IDLE_KEEPALIVE");
        double ptr_ms=0; int ptr_n=0;
        const int rot = dup.rotation();
        bool rot_logged = false;
        auto copy_capture = [&](ID3D11Texture2D* dst, ID3D11Texture2D* s) -> bool {
            if (!rot) { ctx->CopyResource(dst, s); return true; }
            D3D11_TEXTURE2D_DESC sd{};
            s->GetDesc(&sd);
            if (!rot_logged) {
                D3D11_TEXTURE2D_DESC dd{};
                dst->GetDesc(&dd);
                printf("capture: rotated output (rotation %d) on GPU %ux%u -> %ux%u\n",
                       rot, sd.Width, sd.Height, dd.Width, dd.Height);
                rot_logged = true;
            }
            return rotator.convert(s, dst, sd, rot);
        };
        while (ms(ticks()-start)<o.seconds*1000) {
            { std::lock_guard lock(mu); if (stop) break; }
            ID3D11Texture2D* src=nullptr;
            // Blocking inside DXGI while sharing a protected D3D device can starve the blit.
            // Poll without holding the device across a vblank; back off only on idle.
            int r=dup.acquire(&src,0);
            int cap_fps=o.fps;
            if(dup.refresh_hz>0 && (cap_fps<=0 || dup.refresh_hz<cap_fps)) cap_fps=dup.refresh_hz;
            if(r>0 && cap_fps>0){ // hard fps ceiling: never exceed the display refresh either
                static LONGLONG lastEmit=0;
                LONGLONG now=ticks();
                if(lastEmit && ms(now-lastEmit) < 1000.0/cap_fps - 1.5){ dup.release(); ++ceil_drop; continue; }
                lastEmit=now;
            }
            if(r>0 && env_on("S32_HALF_REFRESH")){static unsigned seq=0;if(++seq%2==0){dup.release();continue;}}
            auto acquired=ticks();
            if (r<0) { capture_ok=false; break; }
            // Static desktop: DXGI still wakes for pointer-only changes that are not
            // composited into the frame (S32_NO_POINTER=1). Keep the stream alive and
            // let forced IDRs / viewer reconnects work at ~4 fps instead of going silent.
            if (!r) { ++idle; if(!keep || !lastPush || ms(acquired-lastPush)<250.0){Sleep(1);continue;} src=prototype; ++repeats; }
            D3D11_TEXTURE2D_DESC sd; src->GetDesc(&sd);
            if (sd.Width!=d.Width || sd.Height!=d.Height || sd.Format!=d.Format) {
                // Never end the session over a surface the capture backend got wrong: WGC can hand
                // back a 16-bit or scaled surface. DXGI duplication always matches the output's own
                // back buffer, so demote and keep streaming.
                if (dup.wgc_active() && dup.switch_to_dxgi("frame did not match the encode target")) {
                    dup.release();
                    ++capture_switches;
                    continue;
                }
                printf("unsupported DXGI texture %ux%u format %d (want %ux%u format %d)\n",
                       sd.Width,sd.Height,sd.Format,d.Width,d.Height,d.Format);
                dup.release(); capture_ok=false; break;
            }
            int slot;
            { std::lock_guard lock(mu); slot=free.back(); free.pop_back(); }
            if (!copy_capture(pool[slot].get(), src)) {
                printf("FATAL: cannot rotate capture surface\n");
                dup.release(); capture_ok=false; break;
            }
            ctx->Flush();   // submit the copy before ReleaseFrame frees the surface
            if(r&&keep)copy_capture(prototype,src);
            // DXGI hands out queued desktop updates: when encoding is slower than the desktop
            // changes, each AcquireNextFrame returns the next buffered image, so the stream
            // runs hundreds of ms behind reality. Drain to the newest frame instead.
            if(r && !dup.gdi_active()){
                for(int guard=0;guard<8;++guard){
                    dup.release();
                    ID3D11Texture2D* newer=nullptr;
                    int r2=dup.acquire(&newer,0);
                    if(r2<=0){break;}
                    src=newer;
                    if (!copy_capture(pool[slot].get(), src)) {
                        printf("FATAL: cannot rotate capture surface\n");
                        dup.release(); capture_ok=false; break;
                    }
                    ctx->Flush();
                    ++coalesced;
                }
            }
            auto present=last_present;
            if(r){
                // pointer-only frames carry no present time: keep the last real one so the
                // present-to-bitstream metric stays meaningful instead of reading 0.
                if (dup.present) { present=dup.present; if (!first_present) first_present=present; last_present=present; }
                if (dup.accumulated>1) coalesced+=dup.accumulated-1;
                dup.release();
            }
            lastPush=acquired;
            { double pms=0;
              if(g_ptr_switch.want() && rtvs[slot] && pr.draw(rtvs[slot].get(),dup.ptr,(int)d.Width,(int)d.Height,&pms)){ ptr_ms+=pms; ++ptr_n; } }
            // Unique 90 kHz timestamp relative to the run. Preserve identity across drops and MORE_DATA.
            auto pts=std::max<mfxU64>(last+1, mfxU64(ms(acquired-start)*90)); last=pts;
            { std::lock_guard lock(mu);
              if ((int)q.size()==o.queue) { free.push_back(q.front().slot); q.pop_front(); ++dropped; }
              q.push_back({slot,pts,present,acquired,ticks()}); peak=std::max(peak,(int)q.size()); ++captured;
            }
            cv.notify_one();
            if (o.paced) {
                // Skip missed ticks rather than replaying them as a burst.
                auto tick=(ticks()-start)*(o.fps>0?o.fps:60)/freq.QuadPart+1;
                double left=ms(start+tick*freq.QuadPart/(o.fps>0?o.fps:60)-ticks());
                if (left>0) std::this_thread::sleep_for(std::chrono::duration<double,std::milli>(left));
            }
        }
        if(keep)printf("idle_repeat=%d unique=%d\n",repeats,captured-repeats);
        printf("pointer composite draws=%d avg=%.3fms visible_frames=%llu pointer_only=%llu shapes=%llu\n",
               ptr_n, ptr_n?ptr_ms/ptr_n:0.0, dup.ptr_frames, dup.ptr_only_frames, dup.shape_fetches);
        { std::lock_guard lock(mu); done=true; } cv.notify_one();
    });
    // Sync immediately on the consumer, not at ring reuse. VPL may still buffer input
    // internally; the returned bitstream timestamp (not the current input) identifies it.
    long long idr_forced=0;
    auto encode=[&](mfxFrameSurface1* s,bool force_idr=false)->int {
        mfxBitstream bs={}; bs.Data=buffer.data(); bs.MaxLength=(mfxU32)buffer.size();
        mfxStatus st; mfxSyncPoint sp=nullptr;
        mfxEncodeCtrl ctrl={};
        if (force_idr) { ctrl.FrameType=MFX_FRAMETYPE_I|MFX_FRAMETYPE_IDR|MFX_FRAMETYPE_REF; ++idr_forced;
                         printf("IDR on request (forced=%lld)\n",idr_forced); fflush(stdout); }
        do { st=p_MFXVideoENCODE_EncodeFrameAsync(session,force_idr?&ctrl:nullptr,s,&bs,&sp);
             if (st==MFX_WRN_DEVICE_BUSY && !sp) Sleep(1);
        } while (st==MFX_WRN_DEVICE_BUSY && !sp);
        if (st==MFX_ERR_MORE_DATA) return 0;
        if (st<0 || !sp) { printf("submit status=%d\n",st); return -1; }
        st=p_MFXVideoCORE_SyncOperation(session,sp,5000);
        auto ready=ticks();
        auto it=pending.find(bs.TimeStamp);
        if (st || it==pending.end() || !bs.DataLength) { printf("sync=%d pts=%llu bytes=%u\n",st,(unsigned long long)bs.TimeStamp,bs.DataLength); return -1; }
        if(live && env_on("S32_TIMING")) printf("frame %llu %.4f\n",(unsigned long long)bs.TimeStamp,ms(it->second.present));
        uint64_t held_us = it->second.acquired ? (uint64_t)(ms(ticks()-it->second.acquired)*1000.0) : 0;
        if(live && (fwrite(&bs.DataLength,4,1,out)!=1 || fwrite(&bs.TimeStamp,8,1,out)!=1 ||
                    fwrite(&held_us,8,1,out)!=1)) return -1;
        if (fwrite(bs.Data+bs.DataOffset,1,bs.DataLength,out)!=bs.DataLength || (live && fflush(out))) return -1;
        end2end.push_back(ms(ready-it->second.present)); from_acquire.push_back(ms(ready-it->second.acquired));
        pending.erase(it); return 1;
    };
    bool restart_encoder = false;
    while (ok) {
        Captured f;
        { std::unique_lock lock(mu); cv.wait(lock,[&]{return done || !q.empty();});
          if (q.empty()) break; f=q.front(); q.pop_front(); }
        queue_ms.push_back(ms(ticks()-f.queued));
        { static LONGLONG lastLog=0; LONGLONG nowT=ticks();
          if (!lastLog) lastLog=nowT;
          if (ms(nowT-lastLog)>=10000) { lastLog=nowT;
            printf("live fresh=%d idle=%d encoded=%zu dropped=%d queue_peak=%d wall=%.1fs",
                   captured,idle,end2end.size(),dropped,peak,ms(nowT-start)/1000.0);
            putchar(10); fflush(stdout); } }
        if (o.kbps_file && *o.kbps_file && submitted > 0) {
            static LONGLONG lastChk = 0;
            static int applied = o.kbps;
            if (!lastChk || ms(ticks()-lastChk) > 250) {
                lastChk = ticks();
                if (FILE* kf = fopen(o.kbps_file, "rb")) {
                    int v = 0; int got = fscanf(kf, "%d", &v); fclose(kf);
                    if (got == 1 && v >= 100 && v <= 500000 && v != applied) {
                        // Driver Reset rejects changed rate-control params on this stack;
                        // hand the change to warm_route, which respawns the worker with
                        // the new --kbps while keeping the Feed and viewer attached.
                        printf("kbps change %d -> %d, restarting encoder\n", applied, v);
                        fflush(stdout);
                        restart_encoder = true;
                        ok = false;
                        break;
                    }
                }
            }
        }
        bool want_idr=false;
        if (o.idr_file && *o.idr_file) {
            static LONGLONG lastIdrChk=0; static long long idrSeen=-1;
            if (!lastIdrChk || ms(ticks()-lastIdrChk)>100) {
                lastIdrChk=ticks();
                if (FILE* idf=fopen(o.idr_file,"rb")) {
                    long long v=-1;
                    if (fscanf(idf,"%lld",&v)==1) {
                        if (idrSeen<0) idrSeen=v;
                        else if (v!=idrSeen) { idrSeen=v; want_idr=true; }
                    }
                    fclose(idf);
                }
            }
        }
        // a keyframe on a wall-clock cadence, not on a frame count: this encoder only
        // produces frames when the desktop changes, so a frame-based GOP can leave a
        // static desktop without any keyframe for a minute and a joining client cannot
        // start decoding at all
        {
            static LONGLONG last_idr_at = 0;
            LONGLONG now_ticks = ticks();
            if (!last_idr_at) last_idr_at = now_ticks;
            if (ms(now_ticks - last_idr_at) > 1000) { want_idr = true; last_idr_at = now_ticks; }
            else if (want_idr) last_idr_at = now_ticks;
        }
        if (o.delay_ms) Sleep(o.delay_ms);
        size_t i=0; while (i<surfaces.size() && surfaces[i].Data.Locked) ++i;
        if (i==surfaces.size()) { printf("no unlocked encoder surface\n"); ok=false; break; }
        D3D11_VIDEO_PROCESSOR_STREAM stream={}; stream.Enable=TRUE; stream.pInputSurface=views[f.slot].get();
        HRESULT hr=vc->VideoProcessorBlt(vp,ovs[i].get(),0,1,&stream);
        { std::lock_guard lock(mu); free.push_back(f.slot); } // immediate context preserves command order
        if (FAILED(hr)) { ok=false; break; }
        surfaces[i].Data.TimeStamp=f.pts; pending.emplace(f.pts,f); ++submitted;
        ok=encode(&surfaces[i],want_idr)>=0;
        if (env_on("S32_AUDIT")) {
            // all four stamps are QPC ticks relative to this thread's start
            printf("AUDIT pts=%llu present=%.1f acquired=%.1f queued=%.1f enc=%.1f\n",
                   (unsigned long long)f.pts, ms(f.present-start), ms(f.acquired-start),
                   ms(f.queued-start), ms(ticks()-start));
            fflush(stdout);
        }
    }
    { std::lock_guard lock(mu); stop=true; } producer.join();
    while (ok) { int r=encode(nullptr); if (!r) break; if (r<0) ok=false; else ++flushed; }
    double wall=ms(ticks()-start)/1000;
    if (fclose(out)) ok=false;
    printf("source coalesced=%llu fresh_present_hz=%.3f\n",coalesced,last_present>first_present?(captured-1)*1000.0/ms(last_present-first_present):0.0);
    if (capture_switches) printf("capture demoted WGC -> DXGI duplication %llu time(s)\n", capture_switches);
    printf("threaded dxgi fresh=%d idle=%d ceildrop=%d dropped_oldest=%d queue_peak=%d/%d delay_ms=%d submitted=%d encoded=%zu flushed=%d pending=%zu wall=%.3fs fps=%.3f\n",
           captured,idle,ceil_drop,dropped,peak,o.queue,o.delay_ms,submitted,end2end.size(),flushed,pending.size(),wall,end2end.size()/wall);
    for (auto pair : {std::pair{"present_to_bitstream",&end2end},{"acquired_to_bitstream",&from_acquire},{"queue_wait",&queue_ms}})
        printf("%s p50=%.3fms p95=%.3fms n=%zu\n",pair.first,pct(*pair.second,.5),pct(*pair.second,.95),pair.second->size());
    if (restart_encoder) return 73;
    return ok && capture_ok && submitted>0 && captured==submitted+dropped && pending.empty() && submitted==(int)end2end.size() ? 0 : 4;
}
