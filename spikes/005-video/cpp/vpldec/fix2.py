import pathlib

p = pathlib.Path('make_mf.py')
s = p.read_text(encoding='utf-8')

# 1) the enumerator has to exist before ensure_target builds the output view from it
s = s.replace('''s = s.replace("""            if (!ensure_vp(TEXW, TEXH)) { g_quit = true; break; }""",
"""            if (!ensure_vp(TEXW, TEXH)) { g_quit = true; break; }
            if (vp_gen != last_vp_gen) {
                // the enumerator was rebuilt: every output view made from the old one is stale
                for (auto& v : ovs) v.reset();
                last_vp_gen = vp_gen;
            }""")''',
'''s = s.replace("""            UINT idx = sc3->GetCurrentBackBufferIndex();""",
"""            if (!ensure_vp(TEXW, TEXH)) { g_quit = true; break; }
            if (vp_gen != last_vp_gen) {
                // the enumerator was rebuilt: every output view made from the old one is stale
                for (auto& v : ovs) v.reset();
                last_vp_gen = vp_gen;
            }
            UINT idx = sc3->GetCurrentBackBufferIndex();""")
s = s.replace("""            if (!ensure_vp(TEXW, TEXH)) { g_quit = true; break; }
            RECT srcr =""",
"""            RECT srcr =""")''')

# 2) an existing RTV is not enough: the paired output view may belong to an older enumerator
s = s.replace('''s = s.replace("    std::vector<Com<ID3D11VideoProcessorOutputView>> ovs(4);",''',
'''s = s.replace("        if (rtv[idx]) return true;",
              "        if (rtv[idx] && ovs[idx]) return true;")
s = s.replace("    std::vector<Com<ID3D11VideoProcessorOutputView>> ovs(4);",''')

p.write_text(s, encoding='utf-8')
print('make_mf.py fixed')
