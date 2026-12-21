"""Wire format for the desktop session (xj-f -> 147 picture, 147 -> xj-f input).

The frame source stays in ``desktop_stream.py``; this module adds framing, a mutual
token handshake, an ACKed frame loop and the input messages the viewer sends back.
Chunks carry an explicit length because JPEG payloads vary in size, and messages stay
<= 12 KiB so the same framing can later run over a WebRTC data channel.
"""
import hashlib
import hmac
import struct
import time

from desktop_stream import capture

MAGIC = b'SCR2'
HEADER = struct.Struct('>4sIHHH')  # magic, frame id, chunk index, chunk count, chunk length
MAX_CHUNK = 12 * 1024
MAX_PAYLOAD = 4 * 1024 * 1024
END = b'~'
ACCEPT = b'\x01'
REJECT = b'\x00'

# viewer -> xj-f messages
ACK = b'\x01'         # + uint8 frame sequence
MOUSE_MOVE = b'\x10'  # + uint16 x, uint16 y (frame pixels)
BUTTON = b'\x11'      # + uint8 button (1 left, 2 middle, 3 right), uint8 down
WHEEL = b'\x12'       # + int16 clicks (120 per notch)
KEY = b'\x20'         # + uint16 vk, uint16 scan, uint16 char, uint8 down

ACK_MSG = struct.Struct('>cB')
MOVE_MSG = struct.Struct('>cHH')
BUTTON_MSG = struct.Struct('>cBB')
WHEEL_MSG = struct.Struct('>ch')
KEY_MSG = struct.Struct('>cHHHB')
MAX_COORD = 8192


def read_exact(sock, count):
    out = bytearray()
    while len(out) < count:
        part = sock.recv(count - len(out))
        if not part:
            raise EOFError('unexpected disconnect')
        out.extend(part)
    return bytes(out)


def token_digest(token):
    return hashlib.sha256(token).digest()


def chunks(payload, frame_id, chunk_size=MAX_CHUNK):
    """Split one JPEG payload into length-prefixed chunk messages."""
    parts = [payload[at:at + chunk_size] for at in range(0, len(payload), chunk_size)]
    if not parts:
        raise ValueError('empty payload')
    for index, part in enumerate(parts):
        yield HEADER.pack(MAGIC, frame_id & 0xFFFFFFFF, index, len(parts), len(part)) + part


class Reassembler:
    """Receiver-side mirror of ``chunks``; enforces order and a hard size cap."""

    def __init__(self, max_payload=MAX_PAYLOAD):
        self.max_payload = max_payload
        self.reset()

    def reset(self):
        self.frame_id = None
        self.count = 0
        self.expected = 0
        self.parts = []

    def feed(self, message):
        """Feed one chunk message; return the complete payload once, else None."""
        if len(message) < HEADER.size:
            raise ValueError('short chunk')
        magic, frame_id, index, count, length = HEADER.unpack(message[:HEADER.size])
        body = message[HEADER.size:]
        if magic != MAGIC:
            raise ValueError('bad magic')
        if count == 0 or count > MAX_PAYLOAD // 1024 or index >= count:
            raise ValueError('bad chunk header')
        if length != len(body) or not body:
            raise ValueError('bad chunk length')
        if self.count == 0:
            if index != 0:
                raise ValueError('frame must start with chunk 0')
            self.frame_id, self.count = frame_id, count
        elif frame_id != self.frame_id:
            if index != 0:
                raise ValueError('new frame without its first chunk')
            self.frame_id, self.count, self.expected, self.parts = frame_id, count, 0, []
        if index != self.expected:
            raise ValueError('chunk out of order')
        self.parts.append(body)
        self.expected = index + 1
        if len(self.parts) < self.count:
            return None
        payload = b''.join(self.parts)
        if len(payload) > self.max_payload:
            raise ValueError('payload too large')
        self.reset()
        return payload


def ack(sequence):
    return ACK_MSG.pack(ACK, sequence & 0xFF)


def mouse_move(x, y):
    if not (0 <= x < MAX_COORD and 0 <= y < MAX_COORD):
        raise ValueError('mouse coordinate out of range')
    return MOVE_MSG.pack(MOUSE_MOVE, x, y)


def button(number, down):
    if number not in (1, 2, 3) or down not in (0, 1):
        raise ValueError('bad button message')
    return BUTTON_MSG.pack(BUTTON, number, down)


def wheel(delta):
    if not -32768 <= delta <= 32767:
        raise ValueError('bad wheel delta')
    return WHEEL_MSG.pack(WHEEL, delta)


def key(vk, scan, char, down):
    if not (0 <= vk < 256 and 0 <= scan < 65536 and 0 <= char < 65536 and down in (0, 1)):
        raise ValueError('bad key message')
    return KEY_MSG.pack(KEY, vk, scan, char, down)


def read_message(sock):
    """Read one viewer message; input messages are validated before they are returned."""
    head = read_exact(sock, 1)
    if head == ACK:
        return {'type': 'ack', 'sequence': read_exact(sock, 1)[0]}
    if head == MOUSE_MOVE:
        x, y = struct.unpack('>HH', read_exact(sock, 4))
        if not (0 <= x < MAX_COORD and 0 <= y < MAX_COORD):
            raise ValueError('mouse coordinate out of range')
        return {'type': 'mouse_move', 'x': x, 'y': y}
    if head == BUTTON:
        number, down = struct.unpack('>BB', read_exact(sock, 2))
        if number not in (1, 2, 3) or down not in (0, 1):
            raise ValueError('bad button message')
        return {'type': 'button', 'button': number, 'down': down}
    if head == WHEEL:
        delta, = struct.unpack('>h', read_exact(sock, 2))
        return {'type': 'wheel', 'delta': delta}
    if head == KEY:
        vk, scan, char, down = struct.unpack('>HHHB', read_exact(sock, 7))
        if not (0 <= vk < 256 and 0 <= char < 65536 and down in (0, 1)):
            raise ValueError('bad key message')
        return {'type': 'key', 'vk': vk, 'scan': scan, 'char': char, 'down': down}
    raise ValueError(f'unknown message {head!r}')


def sender_handshake(sock, token, timeout=8.0):
    """Viewer proves it holds the token, then accepts or rejects ours."""
    sock.settimeout(timeout)
    if not hmac.compare_digest(read_exact(sock, 32), token_digest(token)):
        raise PermissionError('viewer token digest mismatch')
    sock.sendall(token)
    if read_exact(sock, 1) != ACCEPT:
        raise PermissionError('viewer rejected token')


def receiver_handshake(sock, token, timeout=8.0):
    """Test-side mirror used by the unit tests."""
    sock.settimeout(timeout)
    sock.sendall(token_digest(token))
    if not hmac.compare_digest(read_exact(sock, 32), token):
        sock.sendall(REJECT)
        raise PermissionError('sender token mismatch')
    sock.sendall(ACCEPT)


def wait_for_ack(sock, expected, on_input=None):
    """Read until the ACK for ``expected`` arrives, handing input to the callback."""
    while True:
        message = read_message(sock)
        if message['type'] == 'ack':
            if message['sequence'] != expected & 0xFF:
                raise RuntimeError(f'ack mismatch: {message["sequence"]} != {expected & 0xFF}')
            return
        if on_input is None:
            raise PermissionError('viewer sent input but the session does not accept input')
        on_input(message)


def stream_desktop(sock, token, *, deadline_seconds=60.0, fps=5, quality=60, scale=0.5,
                   capture_fn=capture, clock=time.monotonic, max_frames=None, on_frame=None,
                   on_input=None):
    """Hand the real desktop to the viewer until the deadline; returns frames ACKed."""
    sender_handshake(sock, token)
    end = clock() + deadline_seconds
    period = 1.0 / fps
    sent = 0
    frame_id = 0
    while clock() < end and (max_frames is None or sent < max_frames):
        started = clock()
        payload, size = capture_fn(quality=quality, scale=scale)
        if not payload or len(payload) > MAX_PAYLOAD:
            raise ValueError('capture produced an unsupported payload')
        frame_id = (frame_id + 1) & 0xFFFFFFFF
        for chunk in chunks(payload, frame_id):
            sock.sendall(chunk)
        wait_for_ack(sock, frame_id, on_input=on_input)
        sent += 1
        if on_frame is not None:
            on_frame(sent, size, payload, frame_id)
        rest = period - (clock() - started)
        if rest > 0:
            time.sleep(rest)
    sock.sendall(END)
    return sent
