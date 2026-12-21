"""Capture only this probe's own playback, then strictly decode the Opus result."""
import array
import json
import math
from pathlib import Path
import subprocess
import tempfile
import wave

ROOT = Path(__file__).resolve().parent
RATE = 48000

def run(*args, **kwargs):
    return subprocess.run(args, timeout=15, check=True, **kwargs)

def power(samples, freq):
    a = 2 * math.pi * freq / RATE
    n = len(samples)
    return (sum(s * math.cos(i * a) for i, s in enumerate(samples)) ** 2 +
            sum(s * math.sin(i * a) for i, s in enumerate(samples)) ** 2) ** .5 * 2 / n

def main():
    exe = ROOT / 'capture_probe.exe'
    assert exe.exists(), 'missing process-isolated WASAPI capture probe'
    with tempfile.TemporaryDirectory(prefix='rtc-s81-') as directory:
        d = Path(directory)
        with wave.open(str(d / 'fixture.wav'), 'wb') as w:
            w.setparams((2, 2, RATE, 0, 'NONE', 'not compressed'))
            pcm = array.array('h', (int(3200 * math.sin(2 * math.pi * freq * j / RATE))
                                    for j in range(RATE) for freq in (697, 1209)))
            w.writeframes(pcm.tobytes())
        info = json.loads(run(str(exe), str(d/'fixture.wav'), str(d/'capture.pcm'), capture_output=True).stdout)
        assert info['frames'] > RATE and info['discontinuities'] == 0, info
        run('ffmpeg', '-nostdin', '-v', 'error', '-f', 's16le', '-ar', str(RATE), '-ac', '2', '-i', str(d/'capture.pcm'), '-c:a', 'libopus', '-application', 'lowdelay', '-frame_duration', '10', '-b:a', '96k', str(d/'out.opus'))
        data = run('ffmpeg', '-nostdin', '-v', 'error', '-xerror', '-i', str(d/'out.opus'), '-f', 's16le', '-', capture_output=True).stdout
        samples = array.array('h', data)
        assert len(samples) == 2 * info['frames']
        windows = 0
        for i in range(0, len(samples)-9600, 9600):
            l, r = samples[i:i+9600:2], samples[i+1:i+9600:2]
            if min(power(l, 697), power(r, 1209)) > 300:
                assert power(l, 1209) < power(l, 697) / 8
                assert power(r, 697) < power(r, 1209) / 8
                windows += 1
        assert windows >= 7, (windows, info)
        packets = json.loads(run('ffprobe', '-v', 'error', '-select_streams', 'a:0', '-show_entries', 'packet=duration_time:stream=codec_name,sample_rate,channels', '-of', 'json', str(d/'out.opus'), capture_output=True).stdout)
        durations = [float(p['duration_time']) for p in packets['packets']]
        assert durations and all(t == .01 for t in durations[:-1]) and 0 < durations[-1] <= .01
        assert packets['streams'] == [{'codec_name':'opus','sample_rate':'48000','channels':2}]
        print(json.dumps({**info, 'decoded_frames': len(samples)//2, 'stereo_tone_windows_100ms': windows, 'opus_packets': len(durations), 'opus_frame_ms': 10}))

if __name__ == '__main__':
    main()
