import pathlib

p = pathlib.Path('main_mf.cpp')
s = p.read_text(encoding='utf-8')

start_marker = "        // 1. feed one access unit, then take every picture the decoder has ready"
end_marker = "        // 2. present when there is something new (video frame or cursor move)"
i = s.index(start_marker)
j = s.index(end_marker)

# Same flow the probe proved: feed an AU, and drain only when the decoder's queue is full.
# ProcessOutput answers MF_E_TRANSFORM_NEED_MORE_INPUT until it really has a picture, so asking
# it after every accepted AU just parks the pipeline without ever producing anything.
new_feed = '''        // 1. feed every access unit that is already waiting (bounded), so presenting cannot
        // throttle decoding; the loop presents once per iteration with the newest picture
        int fed = 0;
        int want = (int)src.depth();
        if (want < 1) want = 1;
        if (want > 4) want = 4;
        t_src_depth.push_back((double)src.depth());
        while (fed < want) {
            if (!have_pending) {
                if (!src.pop(pending)) {
                    feed_empty++;
                    break;
                }
                have_pending = true;
            }
            Com<IMFMediaBuffer> ib;
            if (FAILED(MFCreateMemoryBuffer((DWORD)pending.data.size(), &ib))) {
                have_pending = false;
                continue;
            }
            BYTE* dp = nullptr;
            DWORD dmax = 0;
            ib->Lock(&dp, &dmax, nullptr);
            memcpy(dp, pending.data.data(), pending.data.size());
            ib->Unlock();
            ib->SetCurrentLength((DWORD)pending.data.size());
            Com<IMFSample> smp;
            MFCreateSample(&smp);
            smp->AddBuffer(ib.get());
            smp->SetSampleTime((LONGLONG)pending.pts * 10);
            smp->SetSampleDuration(10000000LL / 60);

            clk::time_point t0 = clk::now();
            HRESULT pin = mft->ProcessInput(0, smp.get(), 0);
            t_decode.push_back(ms_between(t0, clk::now()));
            if (pin == S_OK) {
                have_pending = false;
                fed++;
                if (pending.pts <= last_pts) pts_nonmono++;
                else last_pts = pending.pts;
                continue;
            }
            if (pin != MF_E_NOTACCEPTING) {
                printf("ProcessInput -> 0x%08lX\\n", (unsigned long)pin);
                if (pin == (HRESULT)0xC00D3704) {
                    g_quit = true;
                    break;
                }
                have_pending = false;
                continue;
            }
            // queue full: take what is ready, then retry the same AU
            MFT_OUTPUT_DATA_BUFFER ob = {};
            DWORD st = 0;
            HRESULT r = mft->ProcessOutput(0, 1, &ob, &st);
            if (r == MF_E_TRANSFORM_STREAM_CHANGE) {
                HRESULT rr = neg_out();
                printf("stream change -> 0x%08lX surface %dx%d\\n", (unsigned long)rr, TEXW, TEXH);
                if (ob.pSample) ob.pSample->Release();
                if (ob.pEvents) ob.pEvents->Release();
                if (FAILED(rr)) {
                    g_quit = true;
                    break;
                }
                continue;
            }
            if (r == MF_E_TRANSFORM_NEED_MORE_INPUT) continue;
            if (FAILED(r)) {
                printf("ProcessOutput -> 0x%08lX\\n", (unsigned long)r);
                have_pending = false;
                continue;
            }
            if (ob.pSample) {
                Com<IMFMediaBuffer> mb;
                Com<IMFDXGIBuffer> dxb;
                if (SUCCEEDED(ob.pSample->GetBufferByIndex(0, &mb)) && mb &&
                    SUCCEEDED(mb->QueryInterface(__uuidof(IMFDXGIBuffer), (void**)&dxb)) && dxb) {
                    Com<ID3D11Texture2D> tex;
                    dxb->GetResource(__uuidof(ID3D11Texture2D), (void**)&tex);
                    UINT sub = 0;
                    dxb->GetSubresourceIndex(&sub);
                    if (tex) {
                        D3D11_TEXTURE2D_DESC td = {};
                        tex->GetDesc(&td);
                        if (g_decode_mode[0] == 'u') {
                            g_decode_mode = "d3d11";   // IMFDXGIBuffer + ID3D11Texture2D: hardware
                            printf("decode_mode=d3d11 (IMFDXGIBuffer, %ux%u texture array)\\n", td.Width, td.Height);
                        }
                        TEXW = (int)td.Width;
                        TEXH = (int)td.Height;
                        // Snapshot the decoded picture into a texture this process owns. The MFT
                        // hands out one slice of its own DXGI array texture and AddRef'ing that
                        // texture is not ownership: its pool recycles the slice for a later picture
                        // as soon as the sample is released, which is before our VideoProcessorBlt
                        // has executed (Present only queues it). The blit then samples whatever the
                        // decoder has written there since, so the screen alternates between the
                        // frame we think we are showing and one from ~0.2 s earlier.
                        if (snap_w != (int)td.Width || snap_h != (int)td.Height) {
                            for (auto& sn : own_nv12) sn.reset();
                            snap_w = (int)td.Width;
                            snap_h = (int)td.Height;
                            snap_idx = 0;
                        }
                        if (!own_nv12[snap_idx]) {
                            D3D11_TEXTURE2D_DESC nd = {};
                            nd.Width = td.Width;
                            nd.Height = td.Height;
                            nd.MipLevels = 1;
                            nd.ArraySize = 1;
                            nd.Format = td.Format;
                            nd.SampleDesc.Count = 1;
                            nd.Usage = D3D11_USAGE_DEFAULT;
                            nd.BindFlags = D3D11_BIND_DECODER;
                            if (FAILED(dev->CreateTexture2D(&nd, nullptr, &own_nv12[snap_idx])))
                                printf("snapshot texture %ux%u failed\\n", td.Width, td.Height);
                        }
                        if (use_snap && own_nv12[snap_idx]) {
                            clk::time_point tsnap = clk::now();
                            ctx->CopySubresourceRegion(own_nv12[snap_idx].get(), 0, 0, 0, 0, tex.get(), sub, nullptr);
                            t_snap.push_back(ms_between(tsnap, clk::now()));
                            latest_tex.p = own_nv12[snap_idx].p;
                            latest_tex.p->AddRef();
                            latest_sub = 0;
                            snap_idx = (snap_idx + 1) & 3;
                        } else {
                            // direct: the decoded slice goes straight into VideoProcessorBlt. The
                            // sample owns the surface, so keeping it until the presents that read it
                            // are done is the whole lifetime rule; no copy and no fence needed.
                            latest_tex.reset();
                            latest_tex.p = tex.p;
                            latest_tex.p->AddRef();
                            latest_sub = sub;
                        }
                        clk::time_point thold = clk::now();
                        held_smp.push_back(ob.pSample);
                        ob.pSample->AddRef();
                        while (held_smp.size() > hold_smp_n) {
                            held_smp.front()->Release();
                            held_smp.pop_front();
                        }
                        t_hold.push_back(ms_between(thold, clk::now()));
                        latest_sample.reset();
                        latest_sample.p = ob.pSample;
                        latest_sample.p->AddRef();
                        LONGLONG stime = 0;
                        if (SUCCEEDED(ob.pSample->GetSampleTime(&stime))) latest_pts = (uint64_t)(stime / 10);
                        latest_arrive = pending.at;
                        decoded++;
                        new_video = true;
                    }
                }
                if (g_decode_mode[0] == 'u' && ob.pSample && !dxb) {
                    sysmem_samples++;
                    g_decode_mode = "sysmem";   // CPU decode: the sample carries raw bytes, no DXGI texture
                    printf("decode_mode=sysmem (sample has no IMFDXGIBuffer)\\n");
                }
                ob.pSample->Release();
            }
            if (ob.pEvents) ob.pEvents->Release();
        }

'''
s = s[:i] + new_feed + s[j:]

# counters + reporting for the drop policy
s = s.replace("    long long loop_iters = 0, feed_empty = 0, surf_null = 0;",
              "    long long loop_iters = 0, feed_empty = 0, surf_null = 0, dropped_au = 0;")
s = s.replace('    printf("decoded=%lld presented=%lld  decode_fps=%.1f  present_fps=%.1f\\n", decoded, presented,',
              '    printf("decoded=%lld presented=%lld dropped_au=%lld  decode_fps=%.1f  present_fps=%.1f\\n", decoded, presented, dropped_au,')
s = s.replace("           decoded / wall, presented / wall);",
              "           decoded / wall, presented / wall);")

# state for the snapshot ring: own_nv12[] already exists in the run section
s = s.replace("    int snap_idx = 0;\n",
              "    int snap_idx = 0;\n"
              "    std::deque<IMFSample*> held_smp;   // decoded surfaces the GPU may still be reading\n"
              "    size_t hold_smp_n = 3;          // decoded frames to hold before handing a surface back\n"
              "    if (const char* hv0 = getenv(\"S42_HOLD\")) hold_smp_n = (size_t)std::max(0, atoi(hv0));\n"
              "    int snap_w = 0, snap_h = 0;\n"
              "    // S42_SNAP=1 copies every picture into a private texture (fallback path); the\n"
              "    // default presents the decoded slice itself and relies on the sample hold\n"
              "    bool use_snap = false;\n"
              "    if (const char* sv = getenv(\"S42_SNAP\")) use_snap = atoi(sv) != 0;\n", 1)

# release the held decode surfaces before MF shuts down
s = s.replace('''    latest_sample.reset();
    mft.reset();''', '''    while (!held_smp.empty()) {
        held_smp.front()->Release();
        held_smp.pop_front();
    }
    latest_sample.reset();
    mft.reset();''', 1)

p.write_text(s, encoding='utf-8')
print('feed loop replaced', len(s), 'bytes')
