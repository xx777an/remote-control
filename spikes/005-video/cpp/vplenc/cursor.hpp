// CURS channel: the host's REAL cursor shape and position on a socket of its own.
//
// 位置取主控端（零延迟），形状取被控端（可以慢）. The video stream cannot carry the pointer:
// the client draws the shape at its own pointer position so movement has no latency at all,
// while the shape (arrow / I-beam / resize / hand) is whatever the host really has. Shapes
// change rarely, positions change every frame -- they travel on different cadences, so they
// get different messages on one connection that is independent of the video.
//
// Wire format, little endian, every message starts with u32 magic 0x43555253 then u8 type:
//   SHAPE (1): u32 shape_id | u32 shape_type (1 = COLOR, 2 = MONOCHROME, 3 = MASKED_COLOR)
//              | u16 w | u16 h | u16 pitch | i16 hotspot_x | i16 hotspot_y | u32 len
//              | len bytes of the raw shape
//   DEFAULT(4): u32 shape_id only -- the host cursor is the plain system arrow, the client
//              must fall back to its own default cursor instead of rendering a bitmap
//              (the "pointer default" message of MS-RDPEMSC; it is what stops a missed shape
//              from leaving a wrong cursor on screen forever)
//   POS   (2): i16 x | i16 y | u8 visible | u32 shape_id
//
// x/y are the top-left of the shape in output coordinates. The bitmap can start
// outside the display while the hotspot is inside; the renderer clips it to the video.
//
// Nothing is sent until a client connects. The capture thread only writes a "latest value"
// slot (CursorPub); a sender thread owns the sockets and never blocks either the producer or
// the encoder: every socket is non-blocking and a send that would block is simply dropped
// (a position that cannot be delivered now is worthless once the next one exists).
#pragma once
#include <winsock2.h>
#include <ws2tcpip.h>
#include <atomic>
#include <chrono>
#include <thread>

#define CURS_MAGIC 0x43555253u
#define CURS_SHAPE 1
#define CURS_POS 2
#define CURS_DEFAULT 4          // "pointer default": use the OS arrow, do not render a bitmap
#define CURS_DEFAULT_ID 0x44454654u   // 'DEFT'

// ---- the slot the capture thread writes and the sender thread reads ---------------------
struct CursorPub {
    std::mutex m;
    bool have_pos = false;
    int16_t px = 0, py = 0;
    uint8_t pvis = 0;
    uint64_t pos_seq = 0;
    bool have_shape = false;
    bool sdef = false;          // true: the host cursor IS the standard arrow
    uint32_t sid = 0, stype = 0;
    uint16_t sw = 0, sh = 0, spitch = 0;
    int16_t shx = 0, shy = 0;
    std::vector<uint8_t> sbytes;
    uint64_t shape_seq = 0;
};
static CursorPub g_cpub;
static bool g_curs_enabled = false;
// When the host cursor is the plain scheme arrow, sending DEFAULT lets the client use its own
// arrow instead of nine kilobytes of bitmap. Turn it off with --cursor-default 0 when the
// client must show the host's exact arrow bitmap (e.g. a custom scheme on the host only).
static bool g_curs_send_default = true;

// shape_id = hash of type + w + h + pitch + bytes: the same shape seen twice keeps its id, so
// the client caches one HCURSOR per id and the wire only carries the bytes once.
// Wire shape types are the channel's own codes (1 = COLOR, 2 = MONOCHROME, 3 = MASKED_COLOR).
// DXGI's enum is NOT the same numbering -- DXGI_OUTDUPL_POINTER_SHAPE_TYPE_MONOCHROME is 1,
// COLOR is 2 and MASKED_COLOR is 4 -- so it is translated here, once, on the host.
static inline uint32_t curs_wire_type(uint32_t dxgi) {
    switch (dxgi) {
        case 2: return 1;   // DXGI COLOR
        case 1: return 2;   // DXGI MONOCHROME
        case 4: return 3;   // DXGI MASKED_COLOR
        default: return 0;
    }
}

static inline uint32_t curs_hash(uint32_t type, uint32_t w, uint32_t h, uint32_t pitch,
                                 int hx, int hy, const void* p, size_t n) {
    uint32_t x = 2166136261u;
    auto eat = [&](uint32_t v) { x = (x ^ v) * 16777619u; };
    eat(type); eat(w); eat(h); eat(pitch); eat((uint32_t)hx); eat((uint32_t)hy); eat((uint32_t)n);
    const uint8_t* b = (const uint8_t*)p;
    for (size_t i = 0; i < n; i++) eat(b[i]);
    return x ? x : 1u;
}

struct CursorServer {
    int port = 0;
    SOCKET ls = INVALID_SOCKET;
    std::thread th;
    std::atomic<bool> stop{false};
    std::atomic<long long> shapes_sent{0}, pos_sent{0}, connects{0}, send_drops{0};
    CursorPub* pub = nullptr;

    static long long now_ms() {
        return (long long)std::chrono::duration_cast<std::chrono::milliseconds>(
                   std::chrono::steady_clock::now().time_since_epoch())
            .count();
    }

    bool start(int p, CursorPub* cp) {
        pub = cp;
        port = p;
        WSADATA wsa;
        int we = WSAStartup(MAKEWORD(2, 2), &wsa);
        if (we != 0) {
            printf("cursor: WSAStartup failed %d\n", we);
            return false;
        }
        ls = socket(AF_INET, SOCK_STREAM, IPPROTO_TCP);
        if (ls == INVALID_SOCKET) {
            printf("cursor: socket() failed %d\n", WSAGetLastError());
            return false;
        }
        int one = 1;
        setsockopt(ls, SOL_SOCKET, SO_REUSEADDR, (const char*)&one, sizeof(one));
        sockaddr_in sa = {};
        sa.sin_family = AF_INET;
        const char* local = getenv("S32_CURSOR_LOOPBACK");
        sa.sin_addr.s_addr = local && local[0] == '1' ? htonl(INADDR_LOOPBACK) : INADDR_ANY;
        sa.sin_port = htons((u_short)p);
        if (bind(ls, (sockaddr*)&sa, sizeof(sa)) != 0) {
            printf("cursor: bind(0.0.0.0:%d) failed %d\n", p, WSAGetLastError());
            closesocket(ls);
            ls = INVALID_SOCKET;
            return false;
        }
        if (listen(ls, 4) != 0) {
            printf("cursor: listen(%d) failed %d\n", p, WSAGetLastError());
            closesocket(ls);
            ls = INVALID_SOCKET;
            return false;
        }
        {   // non-blocking listener: accept() must return at once when nothing is pending,
            // otherwise the second pass of the accept loop parks the whole thread
            u_long nb = 1;
            ioctlsocket(ls, FIONBIO, &nb);
        }
        th = std::thread([this] { run(); });
        printf("cursor: listening on 0.0.0.0:%d (magic 0x%08X, SHAPE=1 POS=2)\n", p, CURS_MAGIC);
        fflush(stdout);
        return true;
    }

    void shutdown() {
        if (!th.joinable()) return;
        stop = true;
        th.join();
        if (ls != INVALID_SOCKET) {
            closesocket(ls);
            ls = INVALID_SOCKET;
        }
        WSACleanup();
    }

    static bool send_all(SOCKET s, const char* p, int n) {
        int off = 0;
        while (off < n) {
            int w = send(s, p + off, n - off, 0);
            if (w <= 0) return false;   // WSAEWOULDBLOCK included: the packet is dropped, never waited on
            off += w;
        }
        return true;
    }

    void run() {
        std::vector<SOCKET> cl;
        std::vector<uint64_t> last_shape, last_pos;
        std::vector<long long> last_pos_at;
        // local snapshot of the slot, so the bytes are copied once per shape, not per client
        uint64_t snap = ~0ull;
        bool hshape = false, hpos = false, sdef = false;
        uint32_t sid = 0, stype = 0, sseq = 0, pseq = 0;
        uint16_t sw = 0, sh = 0, spitch = 0, px = 0, py = 0;
        int16_t shx = 0, shy = 0;
        uint8_t vis = 0;
        std::vector<uint8_t> bytes;

        auto drop_client = [&](size_t i, const char* why) {
            closesocket(cl[i]);
            cl.erase(cl.begin() + i);
            last_shape.erase(last_shape.begin() + i);
            last_pos.erase(last_pos.begin() + i);
            last_pos_at.erase(last_pos_at.begin() + i);
            printf("cursor: client gone (%s, %d left)\n", why, (int)cl.size());
            fflush(stdout);
        };

        while (!stop) {
            fd_set rs;
            FD_ZERO(&rs);
            FD_SET(ls, &rs);
            for (SOCKET s : cl) FD_SET(s, &rs);
            timeval tv = {0, 4000};   // 4 ms: ~120 Hz positions with room left over
            int n = select(0, &rs, nullptr, nullptr, &tv);
            if (getenv("CURS_DEBUG")) {
                static long long lastdbg = 0;
                long long t = now_ms();
                if (t - lastdbg > 1000) {
                    lastdbg = t;
                    printf("cursor-dbg: select=%d clients=%d hpos=%d hshape=%d pos_sent=%lld\n", n,
                           (int)cl.size(), (int)hpos, (int)hshape, pos_sent.load());
                    fflush(stdout);
                }
            }
            if (n > 0) {
                if (FD_ISSET(ls, &rs)) {
                    for (;;) {
                        SOCKET c = accept(ls, nullptr, nullptr);
                        if (c == INVALID_SOCKET) break;
                        u_long nb = 1;
                        ioctlsocket(c, FIONBIO, &nb);
                        int one = 1;
                        setsockopt(c, IPPROTO_TCP, TCP_NODELAY, (const char*)&one, sizeof(one));
                        cl.push_back(c);
                        last_shape.push_back(0);
                        last_pos.push_back(0);
                        last_pos_at.push_back(0);   // sends a POS at once, and the shape below
                        ++connects;
                        printf("cursor: client connected (%d now)\n", (int)cl.size());
                        fflush(stdout);
                    }
                }
                for (size_t i = 0; i < cl.size();) {
                    bool ready = cl.size() && FD_ISSET(cl[i], &rs);
                    if (!ready) {
                        ++i;
                        continue;
                    }
                    char tmp[64];
                    int r = recv(cl[i], tmp, sizeof(tmp), 0);
                    if (r <= 0) {   // orderly close (0) or reset: both mean the client is gone
                        int e = (r < 0) ? WSAGetLastError() : 0;
                        char why[48];
                        snprintf(why, sizeof(why), r == 0 ? "closed" : "err %d", e);
                        drop_client(i, why);
                        continue;
                    }
                    ++i;   // bytes from a client are ignored
                }
            }

            // ---- snapshot the slot (bytes copied only when the shape actually changed)
            {
                std::lock_guard<std::mutex> lk(pub->m);
                hshape = pub->have_shape;
                hpos = pub->have_pos;
                if (hshape && pub->shape_seq != snap) {
                    snap = pub->shape_seq;
                    sseq = (uint32_t)pub->shape_seq;
                    sid = pub->sid;
                    sdef = pub->sdef;
                    stype = pub->stype;
                    sw = pub->sw;
                    sh = pub->sh;
                    spitch = pub->spitch;
                    shx = pub->shx;
                    shy = pub->shy;
                    bytes = pub->sbytes;
                }
                pseq = (uint32_t)pub->pos_seq;
                px = pub->px;
                py = pub->py;
                vis = pub->pvis;
            }
            if (cl.empty()) continue;

            // ---- SHAPE once per client per id, then POS at ~120 Hz / 100 ms heartbeat
            std::vector<char> pkt;
            for (size_t i = 0; i < cl.size();) {
                if (hshape && last_shape[i] != (uint64_t)sseq) {
                    bool sent;
                    if (sdef) {   // "pointer default": 13 bytes, no bitmap at all
                        char b[13];
                        uint32_t magic = CURS_MAGIC;
                        uint8_t type = CURS_DEFAULT;
                        memcpy(b, &magic, 4);
                        memcpy(b + 4, &type, 1);
                        memcpy(b + 5, &sid, 4);
                        sent = send_all(cl[i], b, 13);
                    } else {
                        uint32_t len = (uint32_t)bytes.size();
                        pkt.resize(4 + 1 + 4 + 4 + 2 + 2 + 2 + 2 + 2 + 4 + len);
                        char* w = pkt.data();
                        auto put = [&](const void* s, int nb) { memcpy(w, s, nb); w += nb; };
                        uint32_t magic = CURS_MAGIC;
                        uint8_t type = CURS_SHAPE;
                        put(&magic, 4); put(&type, 1); put(&sid, 4); put(&stype, 4);
                        put(&sw, 2); put(&sh, 2); put(&spitch, 2); put(&shx, 2); put(&shy, 2);
                        put(&len, 4); put(bytes.data(), (int)len);
                        sent = send_all(cl[i], pkt.data(), (int)pkt.size());
                    }
                    if (!sent) { ++send_drops; drop_client(i, "send failed"); continue; }
                    last_shape[i] = sseq;
                    ++shapes_sent;
                }
                long long now = now_ms();
                bool due = (last_pos[i] != (uint64_t)pseq && now - last_pos_at[i] >= 8) ||
                           (now - last_pos_at[i] >= 100);
                if (hpos && due) {
                    char b[14];
                    char* w = b;
                    uint32_t magic = CURS_MAGIC;
                    uint8_t type = CURS_POS;
                    memcpy(w, &magic, 4); w += 4;
                    memcpy(w, &type, 1); w += 1;
                    memcpy(w, &px, 2); w += 2;
                    memcpy(w, &py, 2); w += 2;
                    memcpy(w, &vis, 1); w += 1;
                    memcpy(w, &sid, 4); w += 4;
                    if (!send_all(cl[i], b, (int)(w - b))) { ++send_drops; drop_client(i, "send failed"); continue; }
                    last_pos[i] = pseq;
                    last_pos_at[i] = now;
                    ++pos_sent;
                }
                ++i;
            }
        }
        for (SOCKET s : cl) closesocket(s);
        printf("cursor: server stopped (clients_served=%lld shapes_sent=%lld pos_sent=%lld drops=%lld)\n",
               connects.load(), shapes_sent.load(), pos_sent.load(), send_drops.load());
        fflush(stdout);
    }
};
