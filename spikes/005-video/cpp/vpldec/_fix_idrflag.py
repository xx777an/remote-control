"""Mark the stream as started as soon as an IDR is fed, not only when we skip to one."""
import pathlib

p = pathlib.Path(r'C:\hermes\projects\remote-control\spikes\005-video\cpp\vpldec\patch_input.py')
s = p.read_text(encoding='utf-8')
if 'feed marks the first keyframe' not in s:
    s = s.replace("""p.write_text(s, encoding='utf-8')""",
"""# feed marks the first keyframe: otherwise an IDR that arrives normally never clears
# got_first_idr and the client keeps skipping forward, dropping perfectly good frames
s = s.replace('''            if (au_has_idr(pending.data)) got_first_idr = true;
            if (FAILED(MFCreateMemoryBuffer''',
'''            if (FAILED(MFCreateMemoryBuffer''', 1)
s = s.replace('''                have_pending = true;''',
'''                have_pending = true;
                if (au_has_idr(pending.data)) got_first_idr = true;   // feed marks the first keyframe''', 1)

p.write_text(s, encoding='utf-8')""", 1)
    p.write_text(s, encoding='utf-8')
    print('persisted')
print('has marker:', 'feed marks the first keyframe' in p.read_text(encoding='utf-8'))
