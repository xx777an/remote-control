"""Add a UDP video path to the streamer: the same AUs, fragmented into datagrams.

Why: every mature remote-desktop project (Sunshine, Osmium, RustDesk) sends video over
UDP. With TCP, one lost packet stalls everything behind it and then the backlog arrives
as a burst - exactly the "freeze, then catch up" the user sees. UDP drops the damaged
frame and keeps the rest flowing.

Datagram header (little endian, 24 bytes):
    u32 magic 0x4F534D32 ('OSM2')
    u32 epoch (random per streamer run; the client resets on change)
    u32 frame_id
    u16 frag_index
    u16 frag_count
    u32 pts (low 32 bits of the 90 kHz timestamp)
    -- payload up to 1300 bytes --

Control datagrams from the client:
    b'HELLO'   register this address
    b'REQIDR'  ask the encoder for a keyframe
"""
import pathlib

p = pathlib.Path(r'C:\hermes\projects\remote-control\tools\native_stream.py')
s = p.read_text(encoding='utf-8')

if 'udp_sender' in s:
    print('already patched')
else:
    # 1. argparse
    s = s.replace("ap.add_argument('--file-fps', type=float, default=60.0)",
                  "ap.add_argument('--file-fps', type=float, default=60.0)\n"
                  "ap.add_argument('--udp-port', type=int, default=0, help='also serve the AUs over UDP on this port')", 1)

    # 2. Feed: notify listeners for every AU
    s = s.replace("""    def __init__(self, maxlen=400):
        self.aus = collections.deque(maxlen=maxlen)
        self.cond = threading.Condition()
        self.next_idx = 0
        self.done = False""",
"""    def __init__(self, maxlen=400):
        self.aus = collections.deque(maxlen=maxlen)
        self.cond = threading.Condition()
        self.next_idx = 0
        self.done = False
        self.listeners = []""", 1)

    s = s.replace("""        with self.cond:
            self.aus.append((self.next_idx, pts, au))
            self.next_idx += 1
            self.cond.notify_all()""",
"""        with self.cond:
            self.aus.append((self.next_idx, pts, au))
            self.next_idx += 1
            self.cond.notify_all()
            listeners = list(self.listeners)
        for fn in listeners:
            try:
                fn(pts, au)
            except Exception:
                pass""", 1)

    # 3. the sender itself
    s = s.replace("feed = Feed()", '''feed = Feed()

MAGIC = 0x4F534D32
EPOCH = struct.unpack('<I', os.urandom(4))[0]
FRAG = 1300
udp_clients = {}
udp_lock = threading.Lock()


def udp_sender():
    """One datagram per 1300-byte fragment; nothing is retransmitted."""
    global _udp_frame
    _udp_frame = 0
    sk = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sk.setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, 4 << 20)
    sk.bind(('0.0.0.0', a.udp_port))
    print('udp video on 0.0.0.0:%d' % a.udp_port, flush=True)

    def send(pts, au):
        global _udp_frame
        with udp_lock:
            targets = [addr for addr, t in udp_clients.items() if time.time() - t < 15.0]
        if not targets:
            return
        _udp_frame = (_udp_frame + 1) & 0xFFFFFFFF
        fid = _udp_frame
        n = (len(au) + FRAG - 1) // FRAG
        if n == 0 or n > 65535:
            return
        pts32 = int(pts) & 0xFFFFFFFF
        for i in range(n):
            chunk = au[i * FRAG:(i + 1) * FRAG]
            head = struct.pack('<IIIHHII', MAGIC, EPOCH, fid, i, n, pts32, int(time.time() * 1000000) & 0xFFFFFFFF)
            for addr in targets:
                try:
                    sk.sendto(head + chunk, addr)
                except OSError:
                    pass

    feed.listeners.append(send)

    while True:
        try:
            data, addr = sk.recvfrom(2048)
        except OSError:
            break
        if data.startswith(b'HELLO'):
            with udp_lock:
                udp_clients[addr] = time.time()
        elif data.startswith(b'REQIDR'):
            with udp_lock:
                udp_clients[addr] = time.time()
            request_idr()
        else:
            with udp_lock:
                udp_clients[addr] = time.time()''', 1)

    # 4. start it
    s = s.replace("""    srv = http.server.ThreadingHTTPServer((a.host, a.port), H)""",
"""    if a.udp_port:
        threading.Thread(target=udp_sender, daemon=True).start()
    srv = http.server.ThreadingHTTPServer((a.host, a.port), H)""", 1)

    # 5. socket import
    if 'import socket' not in s:
        s = s.replace('import argparse, collections, http.server, os, struct, subprocess as sp, sys, threading, time, pathlib',
                      'import argparse, collections, http.server, os, socket, struct, subprocess as sp, sys, threading, time, pathlib', 1)

    p.write_text(s, encoding='utf-8')
    print('udp path added')
