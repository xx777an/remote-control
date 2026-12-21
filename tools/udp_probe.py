"""Verify the UDP path: reassemble frames exactly as the client will and check integrity."""
import socket, struct, time, sys

MAGIC = 0x4F534D32
HDR = 24   # magic | epoch | frame_id | frag | cnt | pts | wall_us
sk = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
sk.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 8 << 20)
sk.settimeout(2.0)
sk.sendto(b'HELLO', ('127.0.0.1', int(sys.argv[1]) if len(sys.argv) > 1 else 8861))

buf = {}
done = 0
incomplete = 0
bad = 0
total = 0
first_pts = None
last_pts = None
t0 = time.time()
seen = set()
epoch = None
while time.time() - t0 < 5.0:
    try:
        data, _ = sk.recvfrom(2048)
    except socket.timeout:
        break
    if len(data) < HDR:
        continue
    magic, epoch, fid, idx, cnt, pts, wall_us = struct.unpack('<IIIHHII', data[:HDR])
    if magic != MAGIC:
        continue
    payload = data[HDR:]
    if cnt == 1:
        done += 1
        total += len(payload)
        if first_pts is None:
            first_pts = pts
        last_pts = pts
        if not payload.startswith(b'\x00\x00\x00\x01'):
            bad += 1
        continue
    key = fid
    e = buf.get(key)
    if e is None:
        e = buf[key] = [None] * cnt
    if e[idx] is None:
        e[idx] = payload
    if all(x is not None for x in e):
        au = b''.join(e)
        del buf[key]
        done += 1
        total += len(au)
        if first_pts is None:
            first_pts = pts
        last_pts = pts
        if not au.startswith(b'\x00\x00\x00\x01'):
            bad += 1

incomplete = len(buf)
print('AUs reassembled: %d, bytes: %d, bad start: %d, still incomplete: %d' % (done, total, bad, incomplete))
print('pts span: %s -> %s (%.2f s)' % (first_pts, last_pts, ((last_pts or 0) - (first_pts or 0)) / 90000.0))
print('epoch: 0x%08X' % (epoch or 0))
print('rate: %.1f AUs/s' % (done / max(0.001, min(5.0, time.time() - t0))))
