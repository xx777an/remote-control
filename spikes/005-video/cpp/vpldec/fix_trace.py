import pathlib
p = pathlib.Path('make_mf.py')
s = p.read_text(encoding='utf-8')

# undo the mangled trace insertions (they broke C string literals)
bad1 = '''            if (getenv("MF_TRACE")) printf("[in] au=%zu len=%zu
", pending.data.size(), pending.data.size());
'''
s = s.replace(bad1, '')
bad2 = '''            if (getenv("MF_TRACE")) printf("[in] hr=0x%08lX
", (unsigned long)pin);
'''
s = s.replace(bad2, '')
bad3 = '''                if (getenv("MF_TRACE")) printf("[out] hr=0x%08lX sample=%p
", (unsigned long)r, (void*)ob.pSample);
'''
s = s.replace(bad3, '')

# add traces with correct escaping
s = s.replace('''            clk::time_point t0 = clk::now();
            HRESULT pin = mft->ProcessInput(0, smp.get(), 0);''',
'''            if (getenv("MF_TRACE")) printf("[in] au len=%zu\\n", pending.data.size());
            clk::time_point t0 = clk::now();
            HRESULT pin = mft->ProcessInput(0, smp.get(), 0);
            if (getenv("MF_TRACE")) printf("[in] hr=0x%08lX\\n", (unsigned long)pin);''')

s = s.replace('''                HRESULT r = mft->ProcessOutput(0, 1, &ob, &st);
                if (r == MF_E_TRANSFORM_NEED_MORE_INPUT) break;''',
'''                HRESULT r = mft->ProcessOutput(0, 1, &ob, &st);
                if (getenv("MF_TRACE")) printf("[out] hr=0x%08lX sample=%p\\n", (unsigned long)r, (void*)ob.pSample);
                if (r == MF_E_TRANSFORM_NEED_MORE_INPUT) break;''')

p.write_text(s, encoding='utf-8')
print('make_mf.py cleaned and traced')
