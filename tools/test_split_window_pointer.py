"""Run the real viewer wheel branch and host input router without desktop input."""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from warm_input import InputRoute, InputOwner

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / 'spikes/005-video/cpp/vpldec/main_ff.cpp'
CXX = Path('C:/Program Files/Windhawk/Compiler/bin/clang++.exe')

class SplitWheel(unittest.TestCase):
    def test_first_wheel_after_switch_hits_window_point_on_three_and_four_screens(self):
        src = SRC.read_text(encoding='utf-8')
        wheel = src[src.index('        case WM_MOUSEWHEEL: {'):].split('        case WM_SYSKEYDOWN:', 1)[0]
        pos = src[src.index('static ', src.index('// Called from the main loop: 2 s')):]
        pos = pos[pos.index('static ', pos.index('input_send("n\\n")')):].split('\n}', 1)[0] + '\n}'
        code = r'''#include <windows.h>
#include <cstdio>
RECT g_dst={0,0,400,200}; bool g_rel_live=false;
bool surface_active(HWND){return true;}
bool input_send(const char* msg){std::fputs(msg, stdout);return true;}
struct clk { static long long now(){return 0;} };
static const long long g_in_t0 = 0;
static double ms_between(long long from, long long to){return double(to - from);}
// Fixture origin on a negative-coordinate monitor. No real HWND or pointer.
#define ScreenToClient test_to_client
BOOL test_to_client(HWND,POINT* pt){pt->x+=800;pt->y-=40;return TRUE;}
''' + pos + '\nint wheel(HWND h, UINT m, WPARAM wp, LPARAM lp){switch(m){\n' + wheel + r'''default:return 0;}}
int main(){return wheel(nullptr,WM_MOUSEWHEEL,MAKEWPARAM(0,120),MAKELPARAM(-700,140));}
'''
        with tempfile.TemporaryDirectory(dir=os.environ['TMPDIR']) as tmp:
            cpp, exe = Path(tmp)/'probe.cpp', Path(tmp)/'probe.exe'
            cpp.write_text(code, encoding='utf-8')
            subprocess.run([str(CXX), '-std=c++20', '-static', str(cpp), '-luser32', '-o', str(exe)], check=True)
            wire = subprocess.check_output([str(exe)], text=True).splitlines()
        for count in (3, 4):
            with self.subTest(count=count):
                rects = {i:(i*700-1000, i*-50, 700, 400) for i in range(count)}
                delivered = []
                route = InputRoute(lambda:0, rects.get, lambda cmd,s: delivered.append((cmd,s.get('_rect'))), lambda s:None)
                owner = InputOwner(route, lambda s:None)
                windows = [{} for _ in rects]
                for i in range(1,count): owner('o '+str(i),windows[i])
                for i in [*range(count), *reversed(range(count-1))]:
                    delivered.clear()
                    for cmd in wire: owner(cmd,windows[i])
                    self.assertEqual(delivered,[('p 2500 5000 0',rects[i]),('w 1',rects[i])])
                    owner('b 0 d',windows[i]); owner('b 0 u',windows[i]);
                    self.assertEqual(delivered[-2:],[('b 0 d',rects[i]),('b 0 u',rects[i])])

if __name__=='__main__': unittest.main()
