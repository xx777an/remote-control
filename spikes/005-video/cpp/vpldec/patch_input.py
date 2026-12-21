import pathlib

p = pathlib.Path('main_mf.cpp')
s = p.read_text(encoding='utf-8')

# ---------------------------------------------------------------- option field
s = s.replace("""    bool borderless = false;
};""", """    bool borderless = false;
    std::string input;       // host:port of the input sink on the host
};""", 1)

# ---------------------------------------------------------------- includes
s = s.replace('''#define WIN32_LEAN_AND_MEAN
#include <windows.h>''', '''#define WIN32_LEAN_AND_MEAN
#include <winsock2.h>
#include <ws2tcpip.h>
#include <windows.h>''', 1)

# ---------------------------------------------------------------- globals + helpers
s = s.replace('''static bool g_quit = false;''', '''static bool g_quit = false;

// ---- input forwarding: the client is also the control surface (S5 spike)
static SOCKET g_in = INVALID_SOCKET;
static RECT g_dst = {0, 0, 1, 1};   // where the video is drawn inside the window
static long long g_in_events = 0;

static bool input_open(const char* hostport) {
    std::string hp = hostport;
    size_t c = hp.find(':');
    std::string host = c == std::string::npos ? hp : hp.substr(0, c);
    std::string port = c == std::string::npos ? "8850" : hp.substr(c + 1);
    WSADATA wsa = {};
    if (WSAStartup(MAKEWORD(2, 2), &wsa) != 0) return false;
    addrinfo hints = {}, *res = nullptr;
    hints.ai_family = AF_INET;
    hints.ai_socktype = SOCK_STREAM;
    if (getaddrinfo(host.c_str(), port.c_str(), &hints, &res) != 0 || !res) return false;
    SOCKET sk = socket(AF_INET, SOCK_STREAM, IPPROTO_TCP);
    bool ok = sk != INVALID_SOCKET && connect(sk, res->ai_addr, (int)res->ai_addrlen) == 0;
    freeaddrinfo(res);
    if (!ok) {
        if (sk != INVALID_SOCKET) closesocket(sk);
        return false;
    }
    { int one = 1; setsockopt(sk, IPPROTO_TCP, TCP_NODELAY, (const char*)&one, sizeof(one)); }
    g_in = sk;
    printf("input sink connected: %s:%s\\n", host.c_str(), port.c_str());
    return true;
}

static void input_send(const char* line) {
    if (g_in == INVALID_SOCKET) return;
    g_in_events++;
    send(g_in, line, (int)strlen(line), 0);
}

static void input_pos(int x, int y) {
    int w = g_dst.right - g_dst.left, h = g_dst.bottom - g_dst.top;
    if (w <= 8 || h <= 8) return;   // not laid out yet: never send a garbage position
    int nx = (int)((long long)(x - g_dst.left) * 10000 / w);
    int ny = (int)((long long)(y - g_dst.top) * 10000 / h);
    if (nx < 0) nx = 0;
    if (nx > 10000) nx = 10000;
    if (ny < 0) ny = 0;
    if (ny > 10000) ny = 10000;
    char b[64];
    snprintf(b, sizeof(b), "p %d %d\\n", nx, ny);
    input_send(b);
}''', 1)

# ---------------------------------------------------------------- wndproc: forward mouse + keys
# the old Esc-only handler is replaced by the forwarding block below
s = s.replace('''        case WM_KEYDOWN:
            if (wp == VK_ESCAPE) {
                g_quit = true;
                return 0;
            }
            break;
''', '', 1)

s = s.replace('''        case WM_MOUSEMOVE: {
            int x = (short)LOWORD(lp), y = (short)HIWORD(lp);
            if (x != g_mouse_x || y != g_mouse_y) {''', '''        case WM_MOUSEMOVE: {
            int x = (short)LOWORD(lp), y = (short)HIWORD(lp);
            input_pos(x, y);
            if (x != g_mouse_x || y != g_mouse_y) {''', 1)

s = s.replace('''        case WM_SETCURSOR:''', '''        case WM_LBUTTONDOWN: case WM_LBUTTONUP:
        case WM_RBUTTONDOWN: case WM_RBUTTONUP:
        case WM_MBUTTONDOWN: case WM_MBUTTONUP: {
            int btn = (m == WM_LBUTTONDOWN || m == WM_LBUTTONUP) ? 0
                    : (m == WM_RBUTTONDOWN || m == WM_RBUTTONUP) ? 1 : 2;
            bool down = (m == WM_LBUTTONDOWN || m == WM_RBUTTONDOWN || m == WM_MBUTTONDOWN);
            SetCapture(h);
            if (!down) ReleaseCapture();
            if (down) {
                int mx = (short)LOWORD(lp), my = (short)HIWORD(lp);
                int dw = g_dst.right - g_dst.left, dh = g_dst.bottom - g_dst.top;
                int nx = dw > 0 ? (int)((long long)(mx - g_dst.left) * 10000 / dw) : 0;
                int ny = dh > 0 ? (int)((long long)(my - g_dst.top) * 10000 / dh) : 0;
                RECT cr = {}; GetClientRect(h, &cr);
                POINT sp = {mx, my}; ClientToScreen(h, &sp);
                printf("btn %d client=(%d,%d) screen=(%ld,%ld) clientarea=(%ldx%ld) dst=(%ld,%ld,%ld,%ld) norm=(%d,%d)\\n",
                       btn, mx, my, sp.x, sp.y, cr.right, cr.bottom,
                       g_dst.left, g_dst.top, g_dst.right, g_dst.bottom, nx, ny);
            }
            char b[32];
            snprintf(b, sizeof(b), "b %d %c\\n", btn, down ? 'd' : 'u');
            input_send(b);
            return 0;
        }
        case WM_MOUSEWHEEL: {
            int d = GET_WHEEL_DELTA_WPARAM(wp) / 120;
            char b[32];
            snprintf(b, sizeof(b), "w %d\\n", d);
            input_send(b);
            return 0;
        }
        case WM_SYSKEYDOWN: case WM_SYSKEYUP:
        case WM_KEYDOWN: case WM_KEYUP: {
            if (wp == VK_ESCAPE && m == WM_KEYDOWN) {
                g_quit = true;
                return 0;
            }
            bool up = (m == WM_KEYUP || m == WM_SYSKEYUP);
            char b[32];
            snprintf(b, sizeof(b), "k %u %c\\n", (unsigned)wp, up ? 'u' : 'd');
            input_send(b);
            break;
        }
        case WM_SETCURSOR:''', 1)

# ---------------------------------------------------------------- option + connect
s = s.replace('''        else if (a == "--borderless") o.borderless = true;''',
              '''        else if (a == "--borderless") o.borderless = true;
        else if (a == "--input") o.input = next();''', 1)

s = s.replace('''    g_opt = o;''',
'''    g_opt = o;
    if (!o.input.empty()) input_open(o.input.c_str());''', 1)

# ---------------------------------------------------------------- publish the dest rect
s = s.replace('''            RECT srcr = {CROPX, CROPY, CROPX + CROPW, CROPY + CROPH};''',
'''            g_dst = dst;   // mouse mapping needs the letterboxed rectangle
            RECT srcr = {CROPX, CROPY, CROPX + CROPW, CROPY + CROPH};''', 1)

# ---------------------------------------------------------------- report
s = s.replace('''    printf("cpu: %.0f ms over %.2f s = %.2f%% of one core\\n", cpu_ms, wall, cpu_pct);''',
'''    printf("cpu: %.0f ms over %.2f s = %.2f%% of one core\\n", cpu_ms, wall, cpu_pct);
    if (g_in != INVALID_SOCKET) printf("input events sent: %lld\\n", g_in_events);''', 1)

# ---------------------------------------------------------------- empty AUs are legal
s = s.replace('''            if (n == 0 || n > 8u << 20) {''',
'''            if (n == 0) { off += 12; continue; }   // header-only AU: the encoder had nothing to emit
            if (n > 8u << 20) {''', 1)

# sprite readiness must be visible to the window proc
s = s.replace('''        ctx->OMSetBlendState(nullptr, nullptr, 0xffffffff);
            }''', '''        ctx->OMSetBlendState(nullptr, nullptr, 0xffffffff);
                g_sprite_ok = true;
            }''', 1)

# feed marks the first keyframe: otherwise an IDR that arrives normally never clears
# got_first_idr and the client keeps skipping forward, dropping perfectly good frames
s = s.replace('''            if (au_has_idr(pending.data)) got_first_idr = true;
            if (FAILED(MFCreateMemoryBuffer''',
'''            if (FAILED(MFCreateMemoryBuffer''', 1)
s = s.replace('''                have_pending = true;''',
'''                have_pending = true;
                if (au_has_idr(pending.data)) got_first_idr = true;   // feed marks the first keyframe''', 1)

p.write_text(s, encoding='utf-8')
print('input forwarding added,', len(s), 'bytes')
