"""Add a UDP video path to the client: datagram receive, fragment reassembly, order guard.

Why: with HTTP-over-TCP every lost or late segment stalls the whole stream and then
delivers the backlog as a burst, which is exactly the "freeze then jump" the user sees.
Sunshine/Osmium/RustDesk all carry video on UDP and simply drop a damaged frame.

Rules kept deliberately strict:
  * a frame is only decoded if every fragment arrived (no partial bitstream, ever);
  * a frame newer than the one already emitted is required - anything older is discarded,
    which makes "the picture rewinds" structurally impossible on this path;
  * a missing frame triggers REQIDR so the encoder sends a keyframe instead of the client
    waiting through a broken reference chain.
"""
import pathlib, sys

p = pathlib.Path(r'C:\hermes\projects\remote-control\spikes\005-video\cpp\vpldec\main_mf.cpp')
s = p.read_text(encoding='utf-8')

if 'reader_udp' in s:
    print('already patched')
    sys.exit(0)

# 1. option field
s = s.replace("    std::string url;", "    std::string url;\n    std::string udp;", 1)

# 2. option parsing
s = s.replace('        if (a == "--url") o.url = next();',
              '        if (a == "--url") o.url = next();\n'
              '        else if (a == "--udp") o.udp = next();', 1)

# 3. the receiver, placed just before reader_url
anchor = 'static void reader_url(Source* src, std::string url, double seconds) {'
recv = r'''static void reader_udp(Source* src, std::string addr, double seconds) {
    WSADATA wsa;
    if (WSAStartup(MAKEWORD(2, 2), &wsa) != 0) { printf("FATAL: WSAStartup\n"); src->finish(); return; }
    std::string host = addr;
    int port = 8861;
    auto colon = addr.rfind(':');
    if (colon != std::string::npos) { host = addr.substr(0, colon); port = atoi(addr.c_str() + colon + 1); }

    SOCKET sk = socket(AF_INET, SOCK_DGRAM, 0);
    if (sk == INVALID_SOCKET) { printf("FATAL: udp socket %d\n", WSAGetLastError()); src->finish(); return; }
    int rcv = 8 << 20;
    setsockopt(sk, SOL_SOCKET, SO_RCVBUF, (const char*)&rcv, sizeof(rcv));
    DWORD tv = 300;
    setsockopt(sk, SOL_SOCKET, SO_RCVTIMEO, (const char*)&tv, sizeof(tv));

    sockaddr_in sa = {};
    sa.sin_family = AF_INET;
    sa.sin_port = htons((u_short)port);
    if (inet_pton(AF_INET, host.c_str(), &sa.sin_addr) != 1) {
        printf("FATAL: bad udp address '%s'\n", host.c_str());
        src->finish(); return;
    }
    sendto(sk, "HELLO", 5, 0, (sockaddr*)&sa, sizeof(sa));
    printf("udp: %s:%d\n", host.c_str(), port);

    struct Frag { unsigned int n = 0; std::vector<std::vector<uint8_t>> parts; };
    std::unordered_map<unsigned int, Frag> re;
    std::vector<uint8_t> buf(65536);
    auto t0 = std::chrono::steady_clock::now();
    auto last_ctrl = t0;
    auto last_data = t0;
    bool have_newest = false;
    unsigned int newest = 0;
    int pushed = 0, dropped_partial = 0, dropped_old = 0, requested = 0;

    while (true) {
        auto now = std::chrono::steady_clock::now();
        if (std::chrono::duration<double>(now - t0).count() > seconds) break;
        if (std::chrono::duration<double>(now - last_ctrl).count() > 1.0) {
            last_ctrl = now;
            sendto(sk, "HELLO", 5, 0, (sockaddr*)&sa, sizeof(sa));
        }
        int n = recv(sk, (char*)buf.data(), (int)buf.size(), 0);
        if (n < 16) continue;
        unsigned int magic = 0, fid = 0, pts = 0;
        unsigned short idx = 0, cnt = 0;
        memcpy(&magic, buf.data() + 0, 4);
        memcpy(&fid, buf.data() + 4, 4);
        memcpy(&idx, buf.data() + 8, 2);
        memcpy(&cnt, buf.data() + 10, 2);
        memcpy(&pts, buf.data() + 12, 4);
        if (magic != 0x4F534D31u || cnt == 0 || idx >= cnt) continue;
        last_data = std::chrono::steady_clock::now();

        std::vector<uint8_t> full;
        if (cnt == 1) {
            full.assign(buf.begin() + 16, buf.begin() + n);
        } else {
            Frag& f = re[fid];
            if (f.parts.empty()) f.parts.resize(cnt);
            if (f.parts[idx].empty()) { f.parts[idx].assign(buf.begin() + 16, buf.begin() + n); f.n++; }
            bool complete = (f.n == cnt);
            if (complete) {
                size_t total = 0;
                for (auto& part : f.parts) total += part.size();
                full.reserve(total);
                for (auto& part : f.parts) full.insert(full.end(), part.begin(), part.end());
                re.erase(fid);
            }
        }
        if (full.empty()) {
            if (re.size() > 64) {
                for (auto it = re.begin(); it != re.end();) {
                    if (it->first + 4 < fid) it = re.erase(it); else ++it;
                }
            }
            continue;
        }
        // order guard: never emit a frame older than the newest already emitted
        if (have_newest && fid <= newest) { dropped_old++; continue; }
        if (have_newest && fid > newest + 1) {
            // a frame was lost or arrived incomplete; ask for a keyframe instead of
            // decoding against a broken reference chain
            sendto(sk, "REQIDR", 6, 0, (sockaddr*)&sa, sizeof(sa));
            requested++;
        }
        newest = fid;
        have_newest = true;
        AU a;
        a.data = std::move(full);
        a.pts = pts;
        a.at = clk::now();
        src->push(std::move(a));
        pushed++;
    }
    printf("udp: pushed=%d dropped_old=%d idr_requests=%d\n", pushed, dropped_old, requested);
    src->finish();
    closesocket(sk);
    WSACleanup();
}

'''
s = s.replace(anchor, recv + anchor, 1)

# 4. start the reader
s = s.replace('    else reader = std::thread(reader_url, &src, o.url, o.seconds + 30.0);',
              '    else if (!o.udp.empty()) reader = std::thread(reader_udp, &src, o.udp, o.seconds + 30.0);\n'
              '    else reader = std::thread(reader_url, &src, o.url, o.seconds + 30.0);', 1)

# 5. includes
if '#include <winsock2.h>' not in s:
    s = s.replace('#include <windows.h>', '#include <winsock2.h>\n#include <ws2tcpip.h>\n#include <windows.h>', 1)
if '#include <unordered_map>' not in s:
    s = s.replace('#include <deque>', '#include <deque>\n#include <unordered_map>', 1)
if '#include <chrono>' not in s:
    s = s.replace('#include <deque>', '#include <chrono>\n#include <deque>', 1)

p.write_text(s, encoding='utf-8')
print('udp client path added, %d bytes' % len(s))
