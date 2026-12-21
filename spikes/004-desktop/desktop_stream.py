"""Real desktop frame source: capture, JPEG encode, split into data-channel sized chunks."""
import io
import struct
import time

from PIL import ImageGrab

HEADER = struct.Struct('>4sIHH')  # magic, frame id, chunk index, chunk count
MAGIC = b'SCR1'
MAX_CHUNK = 12 * 1024


def capture(quality=60, scale=0.5):
    image = ImageGrab.grab()
    if scale != 1.0:
        image = image.resize((int(image.width * scale), int(image.height * scale)))
    buffer = io.BytesIO()
    image.save(buffer, 'JPEG', quality=quality)
    return buffer.getvalue(), image.size


def frames(payload, frame_id, chunk=MAX_CHUNK):
    parts = [payload[at:at + chunk] for at in range(0, len(payload), chunk)]
    for index, part in enumerate(parts):
        yield HEADER.pack(MAGIC, frame_id, index, len(parts)) + part


def stream(deadline_seconds=60.0, fps=5, quality=60, scale=0.5, send=None):
    """Yield chunked frames until the deadline; returns the number of frames produced."""
    sent = 0
    frame_id = 0
    end = time.monotonic() + deadline_seconds
    period = 1.0 / fps
    while time.monotonic() < end:
        started = time.monotonic()
        payload, size = capture(quality=quality, scale=scale)
        frame_id = (frame_id + 1) & 0xFFFFFFFF
        if send is not None:
            for chunk in frames(payload, frame_id):
                send(chunk)
        sent += 1
        yield sent, size, len(payload)
        rest = period - (time.monotonic() - started)
        if rest > 0:
            time.sleep(rest)
    return sent


def parse(buffer):
    """Receiver-side helper used by tests: returns (frame_id, index, count, payload)."""
    if len(buffer) < HEADER.size:
        raise ValueError('short frame')
    magic, frame_id, index, count = HEADER.unpack(buffer[:HEADER.size])
    if magic != MAGIC or count == 0 or index >= count:
        raise ValueError('bad header')
    return frame_id, index, count, buffer[HEADER.size:]
