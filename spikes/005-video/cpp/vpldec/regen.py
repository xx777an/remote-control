import pathlib, importlib, sys

mk = pathlib.Path('make_mf.py')
lines = mk.read_text(encoding='utf-8').split('\n')
out = []
skip_next = False
removed = 0
for ln in lines:
    if skip_next:
        skip_next = False
        if ln.lstrip().startswith('",'):
            removed += 1
            continue
    if 'MF_TRACE' in ln:
        removed += 1
        skip_next = True
        continue
    out.append(ln)
mk.write_text('\n'.join(out), encoding='utf-8')
print('removed', removed, 'trace lines from make_mf.py')

# regenerate main_mf.cpp from the clean generator
sys.path.insert(0, '.')
if 'make_mf' in sys.modules:
    del sys.modules['make_mf']
import make_mf  # noqa: F401  (executes the generator)

# single-line, escape-free traces
p = pathlib.Path('main_mf.cpp')
s = p.read_text(encoding='utf-8')
a1 = '''            clk::time_point t0 = clk::now();
            HRESULT pin = mft->ProcessInput(0, smp.get(), 0);'''
b1 = '''            if (getenv("MF_TRACE")) puts("[step] processinput");
            clk::time_point t0 = clk::now();
            HRESULT pin = mft->ProcessInput(0, smp.get(), 0);'''
assert a1 in s
s = s.replace(a1, b1, 1)

a2 = '''            HRESULT pin = mft->ProcessInput(0, smp.get(), 0);
            t_decode.push_back(ms_between(t0, clk::now()));'''
b2 = '''            HRESULT pin = mft->ProcessInput(0, smp.get(), 0);
            if (getenv("MF_TRACE")) printf("[step] processinput hr=0x%08lX", (unsigned long)pin), puts("");
            t_decode.push_back(ms_between(t0, clk::now()));'''
assert a2 in s
s = s.replace(a2, b2, 1)

a3 = '''                    HRESULT r = mft->ProcessOutput(0, 1, &ob, &st);
                    if (ob.pSample) ob.pSample->Release();'''
b3 = '''                    HRESULT r = mft->ProcessOutput(0, 1, &ob, &st);
                    if (getenv("MF_TRACE")) printf("[step] drain hr=0x%08lX", (unsigned long)r), puts("");
                    if (ob.pSample) ob.pSample->Release();'''
s = s.replace(a3, b3, 1)

a4 = '''                HRESULT r = mft->ProcessOutput(0, 1, &ob, &st);
                if (r == MF_E_TRANSFORM_NEED_MORE_INPUT) break;
                if (r == MF_E_TRANSFORM_STREAM_CHANGE) {
                    HRESULT rr = neg_out();'''
b4 = '''                HRESULT r = mft->ProcessOutput(0, 1, &ob, &st);
                if (getenv("MF_TRACE")) printf("[step] drain hr=0x%08lX sample=%p", (unsigned long)r, (void*)ob.pSample), puts("");
                if (r == MF_E_TRANSFORM_NEED_MORE_INPUT) break;
                if (r == MF_E_TRANSFORM_STREAM_CHANGE) {
                    HRESULT rr = neg_out();'''
if a4 in s:
    s = s.replace(a4, b4, 1)

p.write_text(s, encoding='utf-8')
print('regenerated main_mf.cpp', len(s), 'bytes')
