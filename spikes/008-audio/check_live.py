"""Fail unless real captured audio is encoded while capture is still active."""
import array
import json
import math
from pathlib import Path
import queue
import subprocess
import tempfile
import threading
import wave
from check import ROOT, RATE, power, run


def pages(pipe, out):
    try:
        while header := pipe.read(27):
            assert len(header) == 27 and header[:4] == b'OggS'
            sizes = pipe.read(header[26])
            assert len(sizes) == header[26]
            payload = pipe.read(sum(sizes))
            assert len(payload) == sum(sizes)
            out.put((header + sizes + payload, payload.startswith((b'OpusHead', b'OpusTags'))))
    finally:
        out.put(None)


def main():
    with tempfile.TemporaryDirectory(prefix='rtc-s81-live-') as directory:
        fixture = Path(directory) / 'fixture.wav'
        with wave.open(str(fixture), 'wb') as w:
            w.setparams((2, 2, RATE, 0, 'NONE', 'not compressed'))
            w.writeframes(array.array('h', (int(3200 * math.sin(2 * math.pi * f * j / RATE))
                                           for j in range(RATE) for f in (697, 1209))).tobytes())
        with subprocess.Popen([str(ROOT/'capture_probe.exe'), str(fixture), '-'], stdout=subprocess.PIPE, stderr=subprocess.PIPE) as capture:
            try:
                with subprocess.Popen(['ffmpeg', '-nostdin', '-v', 'error', '-probesize', '32', '-analyzeduration', '1', '-f', 's16le', '-ar', str(RATE), '-ac', '2', '-i', 'pipe:0', '-c:a', 'libopus', '-application', 'lowdelay', '-frame_duration', '10', '-b:a', '96k', '-page_duration', '10000', '-flush_packets', '1', '-f', 'opus', 'pipe:1'], stdin=capture.stdout, stdout=subprocess.PIPE) as encoder:
                    capture.stdout.close()
                    try:
                        out = queue.Queue()
                        threading.Thread(target=pages, args=(encoder.stdout, out), daemon=True).start()
                        ogg = bytearray()
                        active_pages = 0
                        while (page := out.get(timeout=5)) is not None:
                            raw, metadata = page
                            if not metadata and capture.poll() is None:
                                active_pages += 1
                            ogg.extend(raw)
                        err = capture.stderr.read()
                        assert capture.wait(timeout=3) == 0, err
                        assert encoder.wait(timeout=3) == 0
                        assert active_pages >= 10, ('no sustained Opus output during capture', active_pages)
                    finally:
                        if encoder.poll() is None:
                            encoder.kill()
            finally:
                if capture.poll() is None:
                    capture.kill()
        stats = json.loads(err)
        decoded = run('ffmpeg', '-nostdin', '-v', 'error', '-xerror', '-f', 'ogg', '-i', 'pipe:0', '-f', 's16le', 'pipe:1', input=ogg, capture_output=True).stdout
        data = array.array('h', decoded)
        windows = sum(min(power(data[i:i+9600:2], 697), power(data[i+1:i+9600:2], 1209)) > 300 for i in range(0, len(data)-9600, 9600))
        assert len(data) == 2*stats['frames'] and windows >= 7 and stats['discontinuities'] == 0, (stats, windows)
        print(json.dumps({**stats, 'opus_pages_before_capture_exit': active_pages, 'decoded_frames': len(data)//2, 'stereo_tone_windows_100ms': windows}))

if __name__ == '__main__':
    main()
