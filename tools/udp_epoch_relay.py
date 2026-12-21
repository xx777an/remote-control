"""Forward the streamer's UDP video to a client while rewriting the epoch field, so a "the sender
restarted" can be simulated without touching the live stream.

The client subscribes by sending text control datagrams (HELLO / REQIDR) to the streamer and then
receives video on the same socket, so this is a two-way relay: anything that is not a video
datagram is forwarded to the streamer, video is forwarded back to the client that spoke last.

The client treats an epoch change as a reconnect: it flushes the decoder, waits for a keyframe and
re-asserts its state (cursor mode, and now `g 1` for game mode). That is what this exercises.

    python tools/udp_epoch_relay.py --listen 8871 --to 127.0.0.1:8861 --epoch-file out/epoch.ctl
    echo 0xA2 > out/epoch.ctl          # the client now sees a new sender epoch
"""
import argparse
import socket
import sys
import time

MAGIC = (0x4F534D32).to_bytes(4, 'little')


def read_epoch(path, default):
    try:
        with open(path) as f:
            return int(f.read().strip(), 0) & 0xFFFFFFFF
    except (OSError, ValueError):
        return default


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--listen', type=int, default=8871)
    ap.add_argument('--to', default='127.0.0.1:8861')
    ap.add_argument('--epoch-file', default='out/epoch.ctl')
    ap.add_argument('--default-epoch', default='0xBEEF')
    ap.add_argument('--seconds', type=float, default=600.0)
    a = ap.parse_args()
    host, port = a.to.rsplit(':', 1)
    dst = (host, int(port))
    default = int(a.default_epoch, 0)
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    sock.bind(('0.0.0.0', a.listen))
    sock.settimeout(1.0)
    print('relay on %d <-> %s, epoch from %s (default 0x%08X)'
          % (a.listen, a.to, a.epoch_file, default), flush=True)
    t0 = time.perf_counter()
    epoch = default
    last_read = 0.0
    client = None
    vid = ctrl = 0
    while time.perf_counter() - t0 < a.seconds:
        now = time.perf_counter()
        if now - last_read > 0.05:
            new = read_epoch(a.epoch_file, epoch)
            if new != epoch:
                print('epoch 0x%08X -> 0x%08X after %d video packets' % (epoch, new, vid), flush=True)
                epoch = new
            last_read = now
        try:
            pkt, addr = sock.recvfrom(65536)
        except socket.timeout:
            continue
        except OSError:                 # a dead client makes Windows raise 10054 here
            continue
        try:
            if len(pkt) >= 8 and pkt[:4] == MAGIC:        # video, streamer -> client
                client = client or addr
                sock.sendto(pkt[:4] + epoch.to_bytes(4, 'little') + pkt[8:], client)
                vid += 1
            else:                                        # control (HELLO/REQIDR), client -> streamer
                client = addr
                sock.sendto(pkt, dst)
                ctrl += 1
                if ctrl <= 3:
                    print('control %r -> streamer' % pkt[:16], flush=True)
        except OSError:
            continue
    print('relay done: %d video, %d control packets' % (vid, ctrl), flush=True)
    return 0


if __name__ == '__main__':
    sys.exit(main())
