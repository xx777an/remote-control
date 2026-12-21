"""Drop/jitter outgoing UDP toward one host — real packet loss without touching the app.

Uses WinDivert (pydivert) on the sender side; TCP (SSH) is untouched. Needs Administrator.

    .venv\\Scripts\\python.exe tools\\lossy_udp.py --dst 192.168.6.3 --pct 1 --seconds 200
"""
import argparse, os, random, threading, time

ap = argparse.ArgumentParser()
ap.add_argument('--dst', default='', help='destination IPv4 (outbound peer)')
ap.add_argument('--src', default='', help='source IPv4 (inbound peer) for --dir inbound')
ap.add_argument('--dir', choices=['outbound', 'inbound'], default='outbound', help='which direction to filter (inbound matches ip.SrcAddr)')
ap.add_argument('--pct', type=float, default=1.0, help='percent of packets to drop')
ap.add_argument('--jitter-ms', type=float, default=0.0, help='uniform extra delay 0..N ms')
ap.add_argument('--seconds', type=float, default=120.0)
ap.add_argument('--seed', type=int, default=7)
ap.add_argument('--port', type=int, default=0, help='only this UDP destination port (0 = any)')
a = ap.parse_args()

import pydivert  # noqa: E402

if a.dir == 'inbound':
    if not a.src:
        ap.error('--src is required with --dir inbound')
    flt = 'inbound and udp and ip.SrcAddr == %s' % a.src
    if a.port:
        flt += ' and udp.SrcPort == %d' % a.port
else:
    if not a.dst:
        ap.error('--dst is required with --dir outbound')
    flt = 'outbound and udp and ip.DstAddr == %s' % a.dst
    if a.port:
        flt += ' and udp.DstPort == %d' % a.port

rnd = random.Random(a.seed)
seen = dropped = 0
t0 = time.perf_counter()
next_report = t0 + 5
print('filter: %s  drop=%.2f%% jitter=%.1fms seconds=%s' % (flt, a.pct, a.jitter_ms, a.seconds), flush=True)
w = pydivert.WinDivert(flt)
w.open()
stop = threading.Event()


def killer():
    # recv() blocks while the peer is idle, so the deadline closes the handle instead.
    if not stop.wait(a.seconds):
        try:
            w.close()
        except Exception:
            pass


threading.Thread(target=killer, daemon=True).start()
try:
    while True:
        try:
            pkt = w.recv()
        except Exception:
            break
        seen += 1
        if rnd.random() * 100.0 < a.pct:
            dropped += 1
        else:
            if a.jitter_ms:
                time.sleep(rnd.random() * a.jitter_ms / 1000.0)
            try:
                w.send(pkt)
            except Exception:
                break
        now = time.perf_counter()
        if now >= next_report:
            next_report = now + 5
            print('t=%3.0fs seen=%d dropped=%d (%.2f%%)' % (now - t0, seen, dropped, 100.0 * dropped / max(1, seen)), flush=True)
finally:
    stop.set()
    print('SUMMARY seen=%d dropped=%d ratio=%.3f%% over %.1fs' % (seen, dropped, 100.0 * dropped / max(1, seen), time.perf_counter() - t0), flush=True)
    os._exit(0)
