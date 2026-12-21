"""Keep the present call site paced even after regeneration."""
import pathlib

p = pathlib.Path(r'C:\hermes\projects\remote-control\spikes\005-video\cpp\vpldec\patch_input.py')
s = p.read_text(encoding='utf-8')
if 'pace_due()' not in s:
    s = s.replace("""p.write_text(s, encoding='utf-8')""",
"""# present at display cadence, not only when a frame arrives
s = s.replace("        if (!o.nopresent && (new_video || g_mouse_dirty)) present_now();",
              "        if (!o.nopresent && (new_video || g_mouse_dirty || pace_due())) present_now();", 1)

p.write_text(s, encoding='utf-8')""", 1)
    p.write_text(s, encoding='utf-8')
    print('persisted')
else:
    print('already there')
