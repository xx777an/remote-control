import pathlib

p = pathlib.Path('patch_feed.py')
s = p.read_text(encoding='utf-8')

extra = '''
# latency guard: drop stale AUs instead of letting the backlog grow
s = s.replace("""            if (!have_pending) {
                if (!src.pop(pending)) {
                    feed_empty++;
                    break;
                }
                have_pending = true;
            }""",
"""            if (!have_pending) {
                while (src.depth() > 3) {
                    AU junk;
                    if (!src.pop(junk)) break;
                    dropped_au++;
                }
                if (!src.pop(pending)) {
                    feed_empty++;
                    break;
                }
                have_pending = true;
            }""")

s = s.replace("    long long loop_iters = 0, feed_empty = 0, surf_null = 0;",
              "    long long loop_iters = 0, feed_empty = 0, surf_null = 0, dropped_au = 0;")

s = s.replace('''    printf("decoded=%lld presented=%lld  decode_fps=%.1f  present_fps=%.1f\\\\n", decoded, presented,
           decoded / wall, presented / wall);''',
'''    printf("decoded=%lld presented=%lld dropped_au=%lld  decode_fps=%.1f  present_fps=%.1f\\\\n", decoded, presented,
           dropped_au, decoded / wall, presented / wall);''')
'''
marker = "p.write_text(s, encoding='utf-8')"
s = s.replace(marker, extra + "\n" + marker)
p.write_text(s, encoding='utf-8')
print('patch_feed.py extended with drop policy')
