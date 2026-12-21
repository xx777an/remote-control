"""Add S32_NO_POINTER: keep pointer-driven frames but do not draw the host cursor.

Needed for the two cursor modes every remote-desktop tool has:
  - host-cursor mode: composite the real pointer (accurate, but it trails by the
    round trip)
  - client-cursor mode: draw the local pointer instead, which feels instant
"""
import pathlib

base = pathlib.Path(r'C:\hermes\projects\remote-control\spikes\005-video\cpp\vplenc')

ph = base / 'pointer.hpp'
t = ph.read_text(encoding='utf-8')
if 'S32_NO_POINTER' not in t:
    t = t.replace("struct PointerRenderer {",
"""static bool ptr_composite_enabled() {
    const char* v = getenv("S32_NO_POINTER");
    return !(v && *v && v[0] != '0');   // 1/anything -> draw, 0 -> skip drawing
}

struct PointerRenderer {""", 1)
    ph.write_text(t, encoding='utf-8')
    print('pointer.hpp: switch added')

m = base / 'main.cpp'
s = m.read_text(encoding='utf-8')
old = "                pr.draw(bounce_rtv.get(), dup.ptr, W, H, &pms);"
if 'ptr_composite_enabled()' not in s:
    s = s.replace(old, "                if (ptr_composite_enabled()) pr.draw(bounce_rtv.get(), dup.ptr, W, H, &pms);", 1)
    m.write_text(s, encoding='utf-8')
    print('main.cpp: guarded')

th = base / 'threaded.hpp'
u = th.read_text(encoding='utf-8')
old2 = "if(rtvs[slot] && pr.draw(rtvs[slot].get(),dup.ptr,(int)d.Width,(int)d.Height,&pms))"
if 'ptr_composite_enabled()' not in u:
    u = u.replace(old2, "if(ptr_composite_enabled() && rtvs[slot] && pr.draw(rtvs[slot].get(),dup.ptr,(int)d.Width,(int)d.Height,&pms))", 1)
    th.write_text(u, encoding='utf-8')
    print('threaded.hpp: guarded')
