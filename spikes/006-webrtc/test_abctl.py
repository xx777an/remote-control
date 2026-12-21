"""Deterministic checks for the ABR controller: cut on stall, rise when idle, clamp, quantise."""
import sys, pathlib, tempfile
sys.path.insert(0, str(pathlib.Path(__file__).parent))
from abctl import ABR

fails = []
def check(name, got, want, tol=1e-6):
    ok = abs(got - want) <= tol if isinstance(want, float) else got == want
    print(f"{'PASS' if ok else 'FAIL'} {name}: got={got} want={want}")
    if not ok:
        fails.append(name)

with tempfile.TemporaryDirectory() as d:
    p = pathlib.Path(d) / 'kbps.txt'
    a = ABR(p, 20000, floor=2500, ceil=25000)
    check('initial file', p.read_text(), '20000')

    # severe congestion -> x0.7
    for _ in range(6):
        a.report_write(60)
    check('severe cut', a.tick(), 14000.0, 1.0)

    # continued stall keeps cutting, never below floor
    for _ in range(60):
        for _ in range(6):
            a.report_write(80)
        a.tick()
    check('floor clamp', a.kbps, 2500)

    # idle link -> rises, never above ceiling
    a.ewma = 0.0
    for _ in range(400):
        a.report_write(1)
        a.tick()
    check('ceiling clamp', a.kbps, 25000)

    # mild congestion band cuts gently
    a.ewma = 0.0
    for _ in range(6):
        a.report_write(20)
    before = a.kbps
    check('mild cut', a.tick(), before * 0.85, 1.0)

    # noise must not rewrite the file: ewma 10 ms is inside the dead band
    n = len(a.changes)
    a.ewma = 0.0
    for _ in range(6):
        a.report_write(10)
    a.tick()
    check('dead band no rewrite', len(a.changes), n)

    # file is a plain integer the encoder can fscanf
    check('file numeric', p.read_text().isdigit(), True)

print('\nFAILED: ' + ', '.join(fails) if fails else '\nALL PASS')
sys.exit(1 if fails else 0)
