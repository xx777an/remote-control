"""S1.4 stability check: run after a reboot, log device + capture state.

Records one JSON line per run into state/s14_boot_log.jsonl:
  - boot time / uptime
  - PnP state of every display adapter (physical + every third-party VDD)
  - EnumDisplayDevicesW view: which displays are attached, their current mode
  - DXGI capture probe per attached display: fps over N seconds, mean brightness
    (mean < 1.0 means the frame is black -> monitor asleep / no desktop / broken)

    python tools/s14_check.py --label boot1
    python tools/s14_check.py --label boot1 --seconds 3
"""
import argparse
import ctypes as c
import json
import subprocess
import sys
import time
import unicodedata
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SPIKE = ROOT / 'spikes' / '005-video'
sys.path.insert(0, str(SPIKE))
sys.path.insert(0, str(ROOT / 'tools'))

import vdd2  # noqa: E402  (display list + DEVMODE structs)
from pipeline_spike import Duplicator  # noqa: E402

LOG = ROOT / 'state' / 's14_boot_log.jsonl'
DISPLAY_FLAG_ATTACHED = 0x1


def boot_time():
    out = subprocess.run(['powershell', '-NoProfile', '-Command',
                          '(Get-CimInstance Win32_OperatingSystem).LastBootUpTime.ToString("o")'],
                         capture_output=True, text=True, errors='replace')
    return out.stdout.strip() or None


def pnp_displays():
    script = ('Get-PnpDevice -Class Display | Select-Object Status,Problem,FriendlyName,InstanceId'
              ' | ConvertTo-Json -Compress')
    out = subprocess.run(['powershell', '-NoProfile', '-Command', script],
                         capture_output=True, text=True, errors='replace')
    text = out.stdout.strip()
    if not text:
        return []
    data = json.loads(text)
    if isinstance(data, dict):
        data = [data]
    return [{'status': d.get('Status'), 'problem': d.get('Problem'),
             'name': d.get('FriendlyName'), 'instance': d.get('InstanceId')} for d in data]


def display_list():
    displays = []
    index = 0
    while True:
        device = vdd2.DISPLAY_DEVICE()
        device.cb = c.sizeof(vdd2.DISPLAY_DEVICE)
        if not vdd2.user32.EnumDisplayDevicesW(None, index, c.byref(device), 0):
            break
        attached = bool(device.StateFlags & DISPLAY_FLAG_ATTACHED)
        item = {'name': device.DeviceName, 'adapter': device.DeviceString.strip(),
                'attached': attached, 'current': None}
        if attached:
            now = vdd2.current(device.DeviceName)
            if now:
                item['current'] = {'width': now[0], 'height': now[1], 'hz': now[2],
                                   'x': now[3], 'y': now[4]}
        displays.append(item)
        index += 1
    return displays


def brightness(buf, width, height, pitch):
    """Sample every 97th pixel, return mean of the RGB channels (0-255)."""
    total = 0
    count = 0
    for y in range(0, height, 7):
        row = y * pitch
        for x in range(0, width, 13):
            off = row + x * 4
            total += buf[off] + buf[off + 1] + buf[off + 2]
            count += 3
    return round(total / count, 2) if count else 0.0


def probe_capture(display_name, seconds):
    """Return dict(fps, mean, frames) or dict(error)."""
    try:
        dup = Duplicator(target_name=display_name)
    except Exception as exc:  # DuplicateOutput refused (asleep / 0 outputs)
        return {'error': '%s: %s' % (type(exc).__name__, exc)}
    frames = 0
    mean = None
    deadline = time.perf_counter() + seconds
    try:
        while time.perf_counter() < deadline:
            frame = dup.grab(timeout_ms=500)
            if frame is None:
                continue
            frames += 1
            if mean is None:
                mean = brightness(frame['buffer'], frame['width'], frame['height'],
                                  frame.get('pitch') or frame['width'] * 4)
    finally:
        dup.close()
    return {'fps': round(frames / seconds, 2), 'mean': mean, 'frames': frames,
            'output': dup.output_name if hasattr(dup, 'output_name') else display_name}


def main(argv):
    parser = argparse.ArgumentParser()
    parser.add_argument('--label', default='manual')
    parser.add_argument('--seconds', type=float, default=3.0)
    parser.add_argument('--skip-capture', action='store_true')
    parser.add_argument('--pnp-only', action='store_true',
                        help='session-0 safe: PnP device state only, no display/capture probe')
    args = parser.parse_args(argv)

    if args.pnp_only:
        record = {'label': args.label, 'at': datetime.now().astimezone().isoformat(timespec='seconds'),
                  'boot': boot_time(), 'pnp': pnp_displays(), 'session0': True}
        LOG.parent.mkdir(parents=True, exist_ok=True)
        with LOG.open('a', encoding='utf-8') as handle:
            handle.write(json.dumps(record, ensure_ascii=False) + '\n')
        problems = [d for d in record['pnp'] if d['status'] not in ('OK', 'Unknown')]
        print('boot   :', record['boot'])
        for item in record['pnp']:
            print('  %-8s %-34s %s' % (item['status'], item['name'], item['instance']))
        print('problems:', len(problems))
        return 1 if problems else 0

    record = {'label': args.label, 'at': datetime.now().astimezone().isoformat(timespec='seconds'),
              'boot': boot_time(), 'pnp': pnp_displays(), 'displays': display_list(),
              'capture': {}}
    if not args.skip_capture:
        for item in record['displays']:
            if not item['attached']:
                continue
            record['capture'][item['name']] = probe_capture(item['name'], args.seconds)

    LOG.parent.mkdir(parents=True, exist_ok=True)
    with LOG.open('a', encoding='utf-8') as handle:
        handle.write(json.dumps(record, ensure_ascii=False) + '\n')

    ok = True
    print('boot   :', record['boot'])
    print('pnp    :')
    for item in record['pnp']:
        flag = 'OK ' if item['status'] == 'OK' else '!! '
        if 'Virtual Display' in (item['name'] or '') or 'Intel' in (item['name'] or ''):
            print('  %s%-34s %-10s %s' % (flag, item['name'], item['status'], item['problem'] or ''))
    print('display:')
    for item in record['displays']:
        state = 'attached' if item['attached'] else 'detached'
        print('  %-14s %-32s %-9s %s' % (item['name'], item['adapter'], state, item['current']))
    print('capture:')
    for name, res in record['capture'].items():
        if 'error' in res:
            print('  %-14s ERROR %s' % (name, res['error']))
            ok = False
            continue
        black = res['mean'] is not None and res['mean'] < 1.0
        print('  %-14s %-14s fps=%-6.2f mean=%-6s%s' % (name, res['output'], res['fps'], res['mean'],
                                                        '  BLACK' if black else ''))
        if black:
            ok = False
    print('log    :', LOG)
    return 0 if ok else 1


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
