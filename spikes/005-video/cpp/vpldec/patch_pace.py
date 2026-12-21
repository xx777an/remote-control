"""Present at display cadence, not only when a frame arrives.

With a change-driven capture the host can sit at 20 fps, so presenting only on new
video made the picture stutter and the local cursor blink (a present happened only
when a mouse message arrived). Presenting the last decoded frame every refresh gives
a steady 60 Hz picture with a smoothly moving pointer, which is what a normal remote
desktop does.
"""
import pathlib

p = pathlib.Path(r'C:\hermes\projects\remote-control\spikes\005-video\cpp\vpldec\main.cpp')
s = p.read_text(encoding='utf-8')

old = """        bool want_present = !o.nopresent && latest_tex && (new_video || g_mouse_dirty);"""
new = """        static clk::time_point last_pace;
        clk::time_point now_pace = clk::now();
        bool pace_due = last_pace == clk::time_point() || ms_between(last_pace, now_pace) >= 15.5;
        bool want_present = !o.nopresent && latest_tex && (new_video || g_mouse_dirty || pace_due);"""
if old in s and 'pace_due' not in s:
    s = s.replace(old, new, 1)
    s = s.replace("""            if (new_video) t_arrive_to_present.push_back(ms_between(latest_arrive, tp1));""",
                  """            last_pace = clk::now();
            if (new_video) t_arrive_to_present.push_back(ms_between(latest_arrive, tp1));""", 1)
    p.write_text(s, encoding='utf-8')
    print('present pacing added')
else:
    print('already patched or anchor missing')
