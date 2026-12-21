"""Two usability fixes for the native client:

1. DPI awareness — without it Windows virtualises WM_MOUSEMOVE coordinates, so the
   injected pointer lands somewhere proportional to (but not equal to) the click.
2. Only hide the OS cursor when our own sprite actually made it to the backbuffer,
   otherwise a failed sprite leaves the user with no pointer at all.
"""
import pathlib

base = pathlib.Path(r'C:\hermes\projects\remote-control\spikes\005-video\cpp\vpldec')

# ---- source of truth (main.cpp, regenerated into main_mf.cpp by make_mf.py)
p = base / 'main.cpp'
s = p.read_text(encoding='utf-8')

if 'g_sprite_ok' not in s:
    s = s.replace("static bool g_quit = false;",
                  "static bool g_quit = false;\nstatic bool g_sprite_ok = false;   // sprite really reached the backbuffer", 1)

s = s.replace("""        case WM_SETCURSOR:
            if (g_opt.sprite_cursor) {""",
"""        case WM_SETCURSOR:
            if (g_opt.sprite_cursor && g_sprite_ok) {""", 1)

if 'SetProcessDpiAwarenessContext' not in s:
    s = s.replace("int main(int argc, char** argv) {",
"""int main(int argc, char** argv) {
    // must run before the window exists: otherwise WM_MOUSEMOVE reports DPI-virtualised
    // coordinates and every injected pointer lands at the wrong place on the host
    SetProcessDpiAwarenessContext((DPI_AWARENESS_CONTEXT)-4);   // PER_MONITOR_AWARE_V2
""", 1)

p.write_text(s, encoding='utf-8')
print('main.cpp patched')

# ---- tell main_mf.cpp generator about the flag: same edit applied after generation
pipe = base / 'patch_input.py'
t = pipe.read_text(encoding='utf-8')
if 'g_sprite_ok = true' not in t:
    t = t.replace("""p.write_text(s, encoding='utf-8')""",
"""# sprite readiness must be visible to the window proc
s = s.replace('''        ctx->OMSetBlendState(nullptr, nullptr, 0xffffffff);
            }''', '''        ctx->OMSetBlendState(nullptr, nullptr, 0xffffffff);
                g_sprite_ok = true;
            }''', 1)

p.write_text(s, encoding='utf-8')""")
    pipe.write_text(t, encoding='utf-8')
    print('patch_input.py extended')
