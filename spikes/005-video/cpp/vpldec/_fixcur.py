import pathlib

p = pathlib.Path(r'C:\hermes\projects\remote-control\spikes\005-video\cpp\vpldec\main.cpp')
lines = p.read_text(encoding='utf-8').replace(chr(13) + chr(10), chr(10)).split(chr(10))
out = []
i = 0
while i < len(lines):
    ln = lines[i]
    if 'cursor sprite: srv=%d' in ln:
        # skip the broken multi-line printf entirely
        i += 3
        out.append('        printf("cursor sprite: srv=%d vs=%d ps=%d cbuf=%d smp=%d blend=%d %dx%d", ')
        out.append('               cur.srv.p != nullptr, vs.p != nullptr, ps.p != nullptr,')
        out.append('               cbuf.p != nullptr, smp.p != nullptr, blend.p != nullptr, cur.w, cur.h);')
        out.append('        puts("");')
        continue
    out.append(ln)
    i += 1
p.write_text(chr(10).join(out), encoding='utf-8')
print('fixed')
