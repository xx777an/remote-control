"""Add click diagnostics: what the client thinks it is pointing at."""
import pathlib

NL = chr(92) * 2 + 'n'          # a literal \n in the generated C source

p = pathlib.Path(r'C:\hermes\projects\remote-control\spikes\005-video\cpp\vpldec\patch_input.py')
s = p.read_text(encoding='utf-8')

old = """            char b[32];
            snprintf(b, sizeof(b), "b %d %c""" + NL + """", btn, down ? 'd' : 'u');
            input_send(b);"""
new = """            if (down) {
                int mx = (short)LOWORD(lp), my = (short)HIWORD(lp);
                int dw = g_dst.right - g_dst.left, dh = g_dst.bottom - g_dst.top;
                int nx = dw > 0 ? (int)((long long)(mx - g_dst.left) * 10000 / dw) : 0;
                int ny = dh > 0 ? (int)((long long)(my - g_dst.top) * 10000 / dh) : 0;
                RECT cr = {}; GetClientRect(h, &cr);
                POINT sp = {mx, my}; ClientToScreen(h, &sp);
                printf("btn %d client=(%d,%d) screen=(%ld,%ld) clientarea=(%ldx%ld) dst=(%ld,%ld,%ld,%ld) norm=(%d,%d)""" + NL + """",
                       btn, mx, my, sp.x, sp.y, cr.right, cr.bottom,
                       g_dst.left, g_dst.top, g_dst.right, g_dst.bottom, nx, ny);
            }
            char b[32];
            snprintf(b, sizeof(b), "b %d %c""" + NL + """", btn, down ? 'd' : 'u');
            input_send(b);"""

if 'clientarea=' in s:
    print('already present')
else:
    assert old in s, 'button block not found'
    s = s.replace(old, new, 1)
    p.write_text(s, encoding='utf-8')
    print('click diagnostics added')
