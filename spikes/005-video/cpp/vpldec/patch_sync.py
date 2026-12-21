"""Catch-up that is safe for H.264: skip whole GOPs, never single P-frames.

Symptom it fixes: the picture trails the input by ~1 s. Without any dropping the
client decodes 40 of 60 frames per second, so the backlog grows until it fills the
server ring buffer and stays there for ever.

Rule: when more than ~0.3 s of frames is queued, throw the queue away up to the
next IDR (and ask the encoder for one if the queue has none). An IDR restarts the
reference chain, so everything after it decodes normally; discarding P-frames in
the middle of a GOP is what broke decoding earlier.
"""
import pathlib

NL = chr(92) + 'n'
p = pathlib.Path(r'C:\hermes\projects\remote-control\spikes\005-video\cpp\vpldec\main_mf.cpp')
s = p.read_text(encoding='utf-8')

start = s.find('                if (!got_first_idr && ms_between(stream_t0, clk::now()) > 500.0 &&')
end = s.find('                if (!src.pop(pending)) {', start)
if start < 0 or end < 0:
    raise SystemExit('anchor not found')

block = f"""                long long depth_now = (long long)src.depth();
                double head_age_now = 0.0;
                {{
                    std::lock_guard<std::mutex> lk(src.m);
                    if (!src.q.empty()) head_age_now = ms_between(src.q.front().at, clk::now());
                }}
                if (depth_now > 20 || head_age_now > 120.0) {{
                    // behind: drop to the next keyframe so the reference chain stays intact
                    bool reached = false;
                    while (src.pop(pending)) {{
                        if (au_has_idr(pending.data)) {{ reached = true; break; }}
                        dropped_au++;
                    }}
                    if (reached) {{
                        got_first_idr = true;
                        have_pending = true;
                        if (last_idr_req == clk::time_point() ||
                            ms_between(last_idr_req, clk::now()) > 900.0) {{
                            if (request_idr(o.url)) {{ last_idr_req = clk::now(); idr_requests++; }}
                            else idr_unsupported = true;
                        }}
                        goto have_au;
                    }}
                    if (last_idr_req == clk::time_point() ||
                        ms_between(last_idr_req, clk::now()) > 500.0) {{
                        if (request_idr(o.url)) {{ last_idr_req = clk::now(); idr_requests++; }}
                        else idr_unsupported = true;
                    }}
                }}
"""
s = s[:start] + block + s[end:]

# the popped IDR has to skip the normal pop below
s = s.replace("""                if (!src.pop(pending)) {
                    feed_empty++;
                    break;
                }""",
"""                if (!have_pending) {
                    if (!src.pop(pending)) {
                        feed_empty++;
                        break;
                    }
                }
            have_au:;""", 1)

p.write_text(s, encoding='utf-8')
print('sync policy written, bytes', len(s))
