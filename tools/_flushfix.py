"""Release the duplicated frame only after the copy is actually submitted.

DXGI guarantees the acquired surface's contents only until ReleaseFrame(). CopyResource
onto the immediate context is queued, not executed, so releasing straight after made the
next AcquireNextFrame free to overwrite pixels the copy had not read yet -> whole regions
of the picture (an always-on-top clock window, for example) vanish for a few frames and
come back. That is the flicker.
"""
import pathlib

base = pathlib.Path(r'C:\hermes\projects\remote-control\spikes\005-video\cpp\vplenc')

th = base / 'threaded.hpp'
t = th.read_text(encoding='utf-8')
old = "            ctx->CopyResource(pool[slot].get(),src);"
if 'ctx->Flush();' not in t:
    t = t.replace(old, old + "\n            ctx->Flush();   // submit the copy before ReleaseFrame frees the surface", 1)
    th.write_text(t, encoding='utf-8')
    print('threaded.hpp: flush added')
else:
    print('threaded.hpp: already')

m = base / 'main.cpp'
s = m.read_text(encoding='utf-8')
import re
hits = [l for l in s.split(chr(10)) if 'CopyResource' in l]
print('main.cpp CopyResource lines:', len(hits))
