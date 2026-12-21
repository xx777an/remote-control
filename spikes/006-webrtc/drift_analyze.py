"""Summarise a drift run: per-minute fps / bitrate / latency, plus encoder queue health."""
import json, re, statistics as st, sys
from collections import defaultdict
from pathlib import Path

D = Path(__file__).resolve().parent
rows = [json.loads(l) for l in (D / 'drift-s32.jsonl').read_text(encoding='utf-8').splitlines() if l.strip()]
prog = [(r['t'], r['v']) for r in rows if r['k'] in ('rxProgress', 'rx')]
abr = [(r['t'], r['v']) for r in rows if r['k'] == 'abr']
if not prog:
    sys.exit('no rxProgress in jsonl')

first_page = prog[0][1]['rows'][0][0]
pulses = []
for _, v in prog:
    for p in v.get('pulses', []):
        pulses.append(p)
dedup = {p.get('id'): p for p in pulses}
pulses = sorted(dedup.values(), key=lambda p: p['at'])

# fps buckets from cumulative frame counter rows
fps_b = defaultdict(list)
for _, v in prog:
    rr = v['rows']
    for (t0, f0), (t1, f1) in zip(rr, rr[1:]):
        b = int((t0 - first_page) // 60000)
        fps_b[b].append((f1 - f0) * 1000.0 / (t1 - t0))

# bitrate buckets from cumulative byte counter
bit_b = defaultdict(float)
bit_n = defaultdict(int)
for (t0, v0), (t1, v1) in zip(abr, abr[1:]):
    if t1 - t0 > 5:  # skip long gaps
        continue
    b = int((t0 - abr[0][0]) // 60)
    bit_b[b] += (v1['bytes'] - v0['bytes']) * 8 / 1e6
    bit_n[b] += 1
for b in bit_b:  # average rate over the minute, not the minute total
    bit_b[b] /= max(1, bit_n[b]) * 0.4

lat_b = defaultdict(list)
for p in pulses:
    lat_b[int((p['at'] - first_page) // 60000)].append(p.get('ms'))

print('== per-minute ==')
print('min  fps(dec)  Mbps    latency p50/p95 (n)')
allf, alll, allb = [], [], []
for b in sorted(set(fps_b) | set(bit_b) | set(lat_b)):
    f = fps_b[b]
    l = [x for x in lat_b[b] if x]
    bps = bit_b[b]
    med = st.median(l) if l else float('nan')
    p95 = sorted(l)[max(0, int(0.95 * len(l)) - 1)] if l else float('nan')
    allf += f
    alll += l
    allb.append(bps)
    print('%3d  %7.2f  %5.2f   %6.1f / %6.1f (%d)' % (b, st.mean(f) if f else float('nan'), bps, med, p95, len(l)))
print('\nfps  overall mean %.2f  p5 %.2f  max %.2f  (n=%d)' % (
    st.mean(allf), sorted(allf)[max(0, int(0.05 * len(allf)) - 1)], max(allf), len(allf)))
if alll:
    half = len(alll) // 2
    a, z = alll[:half], alll[half:]
    print('latency p50 first half %.1f  second half %.1f  all %.1f  max %.1f  timeouts %d' % (
        st.median(a), st.median(z), st.median(alll), max(alll),
        sum(1 for p in pulses if p.get('timeout'))))
print('bitrate Mbps overall mean %.2f  (min bucket %.2f, max bucket %.2f)' % (
    st.mean(allb), min(allb), max(allb)))

enc = (D / 'probe-encoder.log').read_text(encoding='utf-8', errors='replace')
live = re.findall(r'fresh=(\d+) idle=(\d+)(?: ceildrop=(\d+) dropped_oldest=(\d+))?[^\n]*queue_peak=(\S+)[^\n]*wall=([\d.]+)s fps=([\d.]+)', enc)
print('\n== encoder (per 10 s) ==')
print('wall  fresh/s  enc/s  drop_old  queue')
for f, idle, cd, do, qp, wall, fps in live:
    print('%5s  %7.1f  %6s  %8s  %s' % (wall, float(f) / 10, fps, do, qp))
summ = re.findall(r'(present_to_bitstream|acquired_to_bitstream|queue_wait) p50=([\d.]+)ms p95=([\d.]+)ms n=(\d+)', enc)
print()
for name, p50, p95, n in summ:
    print('%s p50 %s p95 %s n=%s' % (name, p50, p95, n))
