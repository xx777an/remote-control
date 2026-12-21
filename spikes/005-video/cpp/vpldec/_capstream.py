"""Capture the live HTTP stream to an Annex B file for the dump-vs-ffmpeg check.
Read-only consumer: just GETs the same /live endpoint the client uses.
"""
import struct, sys, time, urllib.request

url = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8860/live"
secs = float(sys.argv[2]) if len(sys.argv) > 2 else 20.0
path = sys.argv[3] if len(sys.argv) > 3 else "out/cap.h264"

t0 = time.time()
n = 0
with urllib.request.urlopen(url, timeout=5) as r, open(path, "wb") as f:
    while time.time() - t0 < secs:
        hdr = r.read(12)
        if len(hdr) < 12:
            break
        ln, pts = struct.unpack("<IQ", hdr)
        au = r.read(ln)
        if len(au) < ln:
            break
        f.write(au)
        n += 1
print("captured %d AUs -> %s" % (n, path))
