"""Probe the CURS cursor channel (vplenc --cursor-port) without a client.

    python tools/cursor_probe.py --host 192.168.6.2:8851 --seconds 10 [--save DIR]

Prints one line per SHAPE (id, type, size, pitch, hotspot, bytes) and a /s rate for POS, so
the channel can be checked on its own.  Wire format (little endian):
    u32 magic 0x43555253 | u8 type
      SHAPE(1): u32 id | u32 shape_type | u16 w | u16 h | u16 pitch | i16 hx | i16 hy | u32 len | bytes
      POS(2):   u16 x | u16 y | u8 visible | u32 shape_id
"""
import argparse
import os
import socket
import struct
import time

MAGIC = 0x43555253
TYPE = {1: 'COLOR', 2: 'MONOCHROME', 3: 'MASKED_COLOR', 4: 'DEFAULT'}

ap = argparse.ArgumentParser()
ap.add_argument('--host', default='127.0.0.1:8851')
ap.add_argument('--seconds', type=float, default=10)
ap.add_argument('--save', default='')
a = ap.parse_args()
host, _, port = a.host.partition(':')
if a.save:
    os.makedirs(a.save, exist_ok=True)

sk = socket.create_connection((host, int(port or 8851)), timeout=5)
sk.settimeout(0.5)
print('connected %s:%s' % (host, port))

buf = b''
shapes = []
pos = 0
pos_win = 0
t0 = last_rate = time.time()
last = None
while time.time() - t0 < a.seconds:
    try:
        chunk = sk.recv(65536)
    except socket.timeout:
        chunk = b''
    if chunk:
        buf += chunk
    off = 0
    while len(buf) - off >= 5:
        magic, typ = struct.unpack_from('<IB', buf, off)
        if magic != MAGIC:
            off += 1
            continue
        if typ == 2:
            if len(buf) - off < 14:
                break
            x, y, vis, sid = struct.unpack_from('<HHBI', buf, off + 5)
            off += 14
            pos += 1
            pos_win += 1
            last = (x, y, vis, sid)
        elif typ == 1:
            if len(buf) - off < 25:
                break
            sid, st, w, h, pitch, hx, hy, ln = struct.unpack_from('<IIHHHhhI', buf, off + 5)
            if len(buf) - off < 25 + ln:
                break
            data = buf[off + 25: off + 25 + ln]
            off += 25 + ln
            print('SHAPE id=%08X type=%s(%d) %dx%d pitch=%d hotspot=%d,%d bytes=%d'
                  % (sid, TYPE.get(st, '?'), st, w, h, pitch, hx, hy, ln))
            if a.save:
                p = os.path.join(a.save, 'shape_%08X_%s_%dx%d_hot%d_%d.bin'
                                 % (sid, TYPE.get(st, '?'), w, h, hx, hy))
                with open(p, 'wb') as f:
                    f.write(data)
                print('   saved', p)
            shapes.append((sid, st, w, h, pitch, hx, hy, ln))
        elif typ == 4:
            if len(buf) - off < 13:
                break
            (did,) = struct.unpack_from('<I', buf, off + 5)
            off += 13
            print('SHAPE id=%08X type=DEFAULT (host uses the plain system arrow)' % did)
            shapes.append((did, 4, 0, 0, 0, 0, 0, 0))
        else:
            off += 1
            continue
    if off:
        buf = buf[off:]
    now = time.time()
    if now - last_rate >= 1.0:
        print('POS %.1f/s  last=%s' % (pos_win / (now - last_rate), last))
        pos_win = 0
        last_rate = now
    elif not chunk:
        time.sleep(0.01)

print('shapes=%d distinct=%d pos=%d' % (len(shapes), len({s[0] for s in shapes}), pos))
sk.close()
