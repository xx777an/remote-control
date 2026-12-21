import re, pathlib

p = pathlib.Path('main_mf.cpp')
s = p.read_text(encoding='utf-8', newline='') if False else p.read_text(encoding='utf-8')

# strip both the intact and the broken (newline-in-literal) trace statements
s = re.sub(r'[ \t]*if \(getenv\("MF_TRACE"\)\) printf\(.*?"\);\r?\n', '', s, flags=re.S)

# puts() keeps the escaping problem out of the picture entirely
s = s.replace('''            clk::time_point t0 = clk::now();
            HRESULT pin = mft->ProcessInput(0, smp.get(), 0);''',
'''            if (getenv("MF_TRACE")) puts("[step] processinput");
            clk::time_point t0 = clk::now();
            HRESULT pin = mft->ProcessInput(0, smp.get(), 0);''')

s = s.replace('''                HRESULT r = mft->ProcessOutput(0, 1, &ob, &st);
                if (r == MF_E_TRANSFORM_NEED_MORE_INPUT) break;''',
'''                HRESULT r = mft->ProcessOutput(0, 1, &ob, &st);
                if (getenv("MF_TRACE")) puts("[step] processoutput");
                if (r == MF_E_TRANSFORM_NEED_MORE_INPUT) break;''')

p.write_text(s, encoding='utf-8')
print('main_mf.cpp traces fixed,', len(s), 'bytes')
