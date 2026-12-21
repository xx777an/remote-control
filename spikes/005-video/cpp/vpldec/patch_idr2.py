"""Post-generation fix: never drain the queue for a server that cannot produce an IDR."""
import pathlib

p = pathlib.Path(r'C:\hermes\projects\remote-control\spikes\005-video\cpp\vpldec\main_mf.cpp')
s = p.read_text(encoding='utf-8')

old_req = """                        request_idr(o.url);
                        last_idr_req = now;
                        idr_requests++;"""
new_req = """                        if (!request_idr(o.url)) {
                            // server without /idr: keep decoding instead of draining forever
                            idr_unsupported = true;
                            printf("server has no /idr endpoint: catch-up disabled\\n");
                        } else {
                            last_idr_req = now;
                            idr_requests++;
                            want_idr_resync = true;
                        }"""
if old_req in s:
    s = s.replace(old_req, new_req, 1)
    print('request site fixed')

old_drain = """                    want_idr_resync = true;
                    while (src.pop(pending)) dropped_au++;"""
if old_drain in s:
    s = s.replace(old_drain, """                    if (!idr_unsupported) while (src.pop(pending)) dropped_au++;""", 1)
    print('drain gated')

s2 = s.replace('(depth > 16 || head_age > 400.0 ||', '(head_age > 400.0 ||', 1)
if s2 != s:
    print('threshold raised')
    s = s2

p.write_text(s, encoding='utf-8')
print('bytes', len(s))
