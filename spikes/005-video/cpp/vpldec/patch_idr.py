import pathlib

p = pathlib.Path('main_mf.cpp')
s = p.read_text(encoding='utf-8')

# ---------------------------------------------------------------- helpers
helpers = '''static bool au_has_idr(const std::vector<uint8_t>& d) {
    // an IDR slice (NAL type 5) is the only place a decoder can restart without references
    for (size_t i = 0; i + 4 < d.size(); ++i) {
        if (d[i] == 0 && d[i + 1] == 0 && d[i + 2] == 1) {
            if ((d[i + 3] & 0x1F) == 5) return true;
        } else if (d[i] == 0 && d[i + 1] == 0 && d[i + 2] == 0 && d[i + 3] == 1) {
            if (i + 4 < d.size() && (d[i + 4] & 0x1F) == 5) return true;
        }
    }
    return false;
}

static bool request_idr(const std::string& url) {
    // url is .../live; the control endpoint sits next to it
    std::string base = url.substr(0, url.find_last_of('/'));
    std::string full = base + "/idr";
    std::wstring w(full.begin(), full.end());
    URL_COMPONENTS uc = {};
    uc.dwStructSize = sizeof(uc);
    wchar_t host[256] = {}, path[512] = {};
    uc.lpszHostName = host;
    uc.dwHostNameLength = 255;
    uc.lpszUrlPath = path;
    uc.dwUrlPathLength = 511;
    if (!WinHttpCrackUrl(w.c_str(), 0, 0, &uc)) return false;
    HINTERNET hs = WinHttpOpen(L"s42-idr/1.0", WINHTTP_ACCESS_TYPE_AUTOMATIC_PROXY,
                               WINHTTP_NO_PROXY_NAME, WINHTTP_NO_PROXY_BYPASS, 0);
    if (!hs) return false;
    HINTERNET hc = WinHttpConnect(hs, host, uc.nPort, 0);
    if (hc) {
        HINTERNET hr = WinHttpOpenRequest(hc, L"GET", path, nullptr, WINHTTP_NO_REFERER,
                                         WINHTTP_DEFAULT_ACCEPT_TYPES, 0);
        if (hr) {
            WinHttpSendRequest(hr, WINHTTP_NO_ADDITIONAL_HEADERS, 0, WINHTTP_NO_REQUEST_DATA, 0, 0, 0);
            bool ok = false;
            if (WinHttpReceiveResponse(hr, nullptr)) {
                DWORD code = 0, clen = sizeof(code);
                if (WinHttpQueryHeaders(hr, WINHTTP_QUERY_STATUS_CODE | WINHTTP_QUERY_FLAG_NUMBER,
                                        WINHTTP_HEADER_NAME_BY_INDEX, &code, &clen, WINHTTP_NO_HEADER_INDEX))
                    ok = (code == 200);
            }
            DWORD avail = 0;
            char buf[256];
            while (WinHttpQueryDataAvailable(hr, &avail) && avail > 0)
                WinHttpReadData(hr, buf, sizeof(buf), nullptr);
            WinHttpCloseHandle(hr);
            WinHttpCloseHandle(hc);
            WinHttpCloseHandle(hs);
            return ok;
        }
        WinHttpCloseHandle(hc);
    }
    WinHttpCloseHandle(hs);
    return false;
}

'''
marker = "int main(int argc, char** argv) {"
s = s.replace(marker, helpers + marker, 1)

# ---------------------------------------------------------------- state
s = s.replace("    long long loop_iters = 0, feed_empty = 0, surf_null = 0, dropped_au = 0;",
"""    long long loop_iters = 0, feed_empty = 0, surf_null = 0, dropped_au = 0;
    long long idr_requests = 0, idr_resyncs = 0, idr_timeouts = 0;
    bool want_idr_resync = false, idr_unsupported = false, got_first_idr = false;
    clk::time_point stream_t0 = clk::now();
    clk::time_point last_idr_req;""")

# ---------------------------------------------------------------- feed policy
s = s.replace('''            if (!have_pending) {
                if (!src.pop(pending)) {
                    feed_empty++;
                    break;
                }
                have_pending = true;
            }''',
'''            if (!have_pending) {
                // Behind real time? Ask the encoder for a keyframe and jump straight to it.
                // Discarding plain P frames breaks every later reference, an IDR does not.
                size_t depth = src.depth();
                double head_age = 0.0;
                {
                    std::lock_guard<std::mutex> lk(src.m);
                    if (!src.q.empty()) head_age = ms_between(src.q.front().at, clk::now());
                }
                if (!idr_unsupported && !want_idr_resync &&
                    (depth > 16 || head_age > 400.0 ||
                     (!got_first_idr && ms_between(stream_t0, clk::now()) > 400.0))) {
                    clk::time_point now = clk::now();
                    if (last_idr_req == clk::time_point() || ms_between(last_idr_req, now) > 1200.0) {
                        request_idr(o.url);
                        last_idr_req = now;
                        idr_requests++;
                        printf("behind: depth=%zu head_age=%.0f ms -> IDR requested\\n", depth, head_age);
                    }
                    want_idr_resync = true;
                    while (src.pop(pending)) dropped_au++;
                }
                if (!src.pop(pending)) {
                    feed_empty++;
                    break;
                }
                if (want_idr_resync) {
                    if (!au_has_idr(pending.data)) {
                        // give up after 2 s: never livelock waiting for a keyframe that never comes
                        if (ms_between(last_idr_req, clk::now()) > 2000.0) {
                            want_idr_resync = false;
                            idr_timeouts++;
                        } else {
                            dropped_au++;
                            continue;
                        }
                    } else {
                        want_idr_resync = false;
                        idr_resyncs++;
                    }
                }
                have_pending = true;
            }''')

# ---------------------------------------------------------------- report
s = s.replace('''    printf("decoded=%lld presented=%lld dropped_au=%lld  decode_fps=%.1f  present_fps=%.1f\\n", decoded, presented, dropped_au,
           decoded / wall, presented / wall);''',
'''    printf("decoded=%lld presented=%lld dropped_au=%lld idr_requests=%lld idr_resyncs=%lld idr_timeouts=%lld  decode_fps=%.1f  present_fps=%.1f\\n",
           decoded, presented, dropped_au, idr_requests, idr_resyncs, idr_timeouts, decoded / wall, presented / wall);''')

p.write_text(s, encoding='utf-8')
print('idr policy added,', len(s), 'bytes')
