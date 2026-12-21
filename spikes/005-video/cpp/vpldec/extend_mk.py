import pathlib

p = pathlib.Path('make_mf.py')
s = p.read_text(encoding='utf-8')

extra = '''
# ---------------------------------------------------------------- 8. video processor generation
s = s.replace("    int vp_in_w = 0, vp_in_h = 0;",
              "    int vp_in_w = 0, vp_in_h = 0;\\n    int vp_gen = 0;   // bumped whenever the enumerator is rebuilt")
s = s.replace("""        vp.reset();
        vpe.reset();""",
"""        vp.reset();
        vpe.reset();
        vp_gen++;""")
s = s.replace("    std::vector<Com<ID3D11VideoProcessorOutputView>> ovs(4);",
              "    std::vector<Com<ID3D11VideoProcessorOutputView>> ovs(4);\\n    int last_vp_gen = -1;")
s = s.replace("""            if (!ensure_vp(TEXW, TEXH)) { g_quit = true; break; }""",
"""            if (!ensure_vp(TEXW, TEXH)) { g_quit = true; break; }
            if (vp_gen != last_vp_gen) {
                // the enumerator was rebuilt: every output view made from the old one is stale
                for (auto& v : ovs) v.reset();
                last_vp_gen = vp_gen;
            }""")
'''
marker = "pathlib.Path('main_mf.cpp').write_text(s, encoding='utf-8')"
assert marker in s
s = s.replace(marker, extra + "\n" + marker)
p.write_text(s, encoding='utf-8')
print('make_mf.py extended')
