"""Log where each button press actually lands, so client and server coordinates can be compared."""
import pathlib

p = pathlib.Path(r'C:\hermes\projects\remote-control\tools\input_server.py')
s = p.read_text(encoding='utf-8')

if 'last_norm' not in s:
    s = s.replace("""def handle(line, stats):""", """LAST = {'nx': None, 'ny': None, 'px': None, 'py': None}


def handle(line, stats):""", 1)

    s = s.replace("""            user32.SetCursorPos(x0 + nx * (w - 1) // 10000, y0 + ny * (h - 1) // 10000)
            stats['move'] += 1""",
"""            px, py = x0 + nx * (w - 1) // 10000, y0 + ny * (h - 1) // 10000
            user32.SetCursorPos(px, py)
            LAST.update(nx=nx, ny=ny, px=px, py=py)
            stats['move'] += 1""", 1)

    s = s.replace("""            down, up = BUTTONS.get(int(parts[1]), (0, 0))
            mouse(down if parts[2] == 'd' else up)
            stats['btn'] += 1""",
"""            down, up = BUTTONS.get(int(parts[1]), (0, 0))
            mouse(down if parts[2] == 'd' else up)
            if parts[2] == 'd':
                pt = ctypes.wintypes.POINT()
                user32.GetCursorPos(ctypes.byref(pt))
                print('btn %s norm=%s cursor=%d,%d' % (parts[1], (LAST['nx'], LAST['ny']), pt.x, pt.y),
                      flush=True)
            stats['btn'] += 1""", 1)

    p.write_text(s, encoding='utf-8')
    print('server logging added')
else:
    print('already present')
