"""Simpler catch-up: never drop AUs. Only ask for one IDR when nothing has decoded yet.

Dropping P-frames in the middle of a GOP destroys the reference chain, which is what
made the live path decode 3 of 302 frames. Feeding everything in order is correct;
if the decoder falls behind, that is a latency problem to solve with the encoder,
not by discarding the stream.
"""
import pathlib

p = pathlib.Path(r'C:\hermes\projects\remote-control\spikes\005-video\cpp\vpldec\main_mf.cpp')
s = p.read_text(encoding='utf-8')

start = s.find('                if (!idr_unsupported && !want_idr_resync &&')
end = s.find('                if (!src.pop(pending)) {', start)
if start < 0 or end < 0:
    raise SystemExit('block not found')

new_block = """                if (!got_first_idr && ms_between(stream_t0, clk::now()) > 500.0 &&
                    (last_idr_req == clk::time_point() ||
                     ms_between(last_idr_req, clk::now()) > 1200.0)) {
                    if (!request_idr(o.url)) {
                        idr_unsupported = true;
                    } else {
                        last_idr_req = clk::now();
                        idr_requests++;
                    }
                }
"""
s = s[:start] + new_block + s[end:]

# the resync gate no longer exists: feed every AU untouched
gate_start = s.find('                if (want_idr_resync) {')
if gate_start > 0:
    gate_end = s.find('                have_pending = true;', gate_start)
    s = s[:gate_start] + s[gate_end:]

p.write_text(s, encoding='utf-8')
print('rewritten, bytes', len(s))
