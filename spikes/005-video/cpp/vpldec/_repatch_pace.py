"""Rework the present pacing so the present block stays in one piece for patch_present."""
import pathlib

base = pathlib.Path(r'C:\hermes\projects\remote-control\spikes\005-video\cpp\vpldec')
p = base / 'main.cpp'
s = p.read_text(encoding='utf-8')

# 1. drop the loop-local version inserted earlier
bad = """        static clk::time_point last_pace;
        clk::time_point now_pace = clk::now();
        bool pace_due = last_pace == clk::time_point() || ms_between(last_pace, now_pace) >= 15.5;
        bool want_present = !o.nopresent && latest_tex && (new_video || g_mouse_dirty || pace_due);"""
good = """        bool want_present = !o.nopresent && latest_tex && (new_video || g_mouse_dirty || pace_due());"""
if bad in s:
    s = s.replace(bad, good, 1)
elif "bool want_present = !o.nopresent && latest_tex && (new_video || g_mouse_dirty);" in s:
    s = s.replace("bool want_present = !o.nopresent && latest_tex && (new_video || g_mouse_dirty);", good.strip(), 1)

# 2. a free function keeps the state out of the lambda that patch_present builds
if 'static bool pace_due()' not in s:
    s = s.replace("int main(int argc, char** argv) {",
"""// Present at display cadence: a change-driven capture can sit at 20 fps, and presenting
// only when a frame arrives makes the picture stutter and the pointer blink.
static bool pace_due() {
    static clk::time_point last;
    clk::time_point now = clk::now();
    if (last == clk::time_point() || ms_between(last, now) >= 15.5) { last = now; return true; }
    return false;
}

int main(int argc, char** argv) {""", 1)

p.write_text(s, encoding='utf-8')
print('main.cpp', 'pace_due()' in s)

# 3. patch_present must look for the new line
q = base / 'patch_present.py'
t = q.read_text(encoding='utf-8')
t = t.replace('bool want_present = !o.nopresent && latest_tex && (new_video || g_mouse_dirty);',
              'bool want_present = !o.nopresent && latest_tex && (new_video || g_mouse_dirty || pace_due());')
q.write_text(t, encoding='utf-8')
print('patch_present anchor updated')
