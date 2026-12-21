"""S3.2 long-run closing test: 10+ min 1080p stream xj-f -> peer with in-session latency probes.

VDD (1920x1080@144 at x=1920) is the capture surface.  A detailed motion band
runs on the lower half of that screen so the encoder keeps producing frames,
while the latency-probe fixture sits at 2200,200 (video pixel 400,330 is inside
it and outside the motion band).

Outputs: drift-s32.jsonl (rxProgress / rx / tx / abr series), probe-encoder.log,
immediate-result.json.  Restores VDD in finally.
"""
from pathlib import Path
import subprocess as s, sys, time, os
import subprocess as s_mod

p = Path(__file__).resolve().parent
sys.path[:0] = [str(p.parents[1] / 'tools'), str(p.parent / '005-video')]
import vdd2
from wake_probe import wake_display
import ctypes as c, threading


def keep_awake(stop):
    k = c.WinDLL('kernel32')
    while not stop.is_set():
        k.SetThreadExecutionState(0x80000000 | 1 | 2)   # CONTINUOUS|SYSTEM|DISPLAY
        stop.wait(15)


def problem():
    return int(s.check_output(['powershell', '-NoProfile', '-Command',
                               "(Get-PnpDeviceProperty -InstanceId 'ROOT\\DISPLAY\\0003' -KeyName DEVPKEY_Device_ProblemCode).Data"]).strip())


def monitor(stop):
    log = open(str(Path(__file__).resolve().parent / 'drift-monitor.log'), 'w', buffering=1)
    while not stop.is_set():
        try:
            n, active = vdd2.find_display()
            log.write('%s active=%s mode=%s\n' % (time.strftime('%H:%M:%S'), (n, active), vdd2.current(n) if n else None))
        except Exception as e:
            log.write('%s monitor error %s\n' % (time.strftime('%H:%M:%S'), e))
        stop.wait(5)


if problem() != 22 or vdd2.find_display()[1]:
    print('VDD left enabled by a previous run; disabling', flush=True)
    vdd2._pnp('disable')
    time.sleep(3)
    assert problem() == 22 and not vdd2.find_display()[1], 'VDD still enabled'
wake_display()
if os.environ.get('PROBE', '1') != '1':
    os.environ['S32_AUTO_START'] = '1'
stop_ka = threading.Event()
threading.Thread(target=keep_awake, args=(stop_ka,), daemon=True).start()
if os.environ.get('MON')=='1':
    threading.Thread(target=monitor, args=(stop_ka,), daemon=True).start()
hold = os.environ.get('DUR', '660')
loss = None
jsonl = p / 'drift-s32.jsonl'
if jsonl.exists():
    jsonl.unlink()
try:
    assert vdd2._pnp('enable') == 0
    time.sleep(3)
    n, active = vdd2.find_display()
    assert n and vdd2.set_mode(n, 1920, 1080, 144, 1920, 0) == 0
    time.sleep(2)
    assert vdd2.current(n) == (1920, 1080, 144, 1920, 0)
    if os.environ.get('MOTION', 'pan') == 'pan':
        anim = s.Popen([sys.executable, str(p.parents[1] / 'tools' / 'pan_image.py'),
                        '--img', str(p.parents[1] / 'tools' / 'quality_chart.png'),
                        '--pos', '1920,430', '--size', os.environ.get('BAND', '1700,520'),
                        '--seconds', str(int(hold) + 60)] + (['--speed', os.environ['PAN_SPEED']] if os.environ.get('PAN_SPEED') else []))
    else:
        anim = s.Popen([sys.executable, str(p.parents[1] / 'tools' / 'anim_window.py'),
                        '--pos', '1920,460', '--size', os.environ.get('BAND', '1500,420'), '--seconds', str(int(hold) + 60)])
    loss = None
    if os.environ.get('LOSS'):
        lv = p / '.venv/Scripts/python.exe'
        loss = s_mod.Popen([str(lv), str(p.parents[1] / 'tools' / 'lossy_udp.py'),
                            '--dst', os.environ.get('LOSS_DST', '192.168.6.3'),
                            '--pct', os.environ['LOSS'],
                            '--seconds', str(int(hold) + 60)] +
                           (['--jitter-ms', os.environ['JITTER']] if os.environ.get('JITTER') else []),
                           stdout=open(str(p / ('loss-%s.log' % os.environ['LOSS'].replace('.', '_'))), 'w'),
                           stderr=s_mod.STDOUT)
        time.sleep(3)
        print('loss injector pid=%s pct=%s jitter=%s' % (loss.pid, os.environ['LOSS'], os.environ.get('JITTER', '0')), flush=True)
    print('pre-peer display=%s mode=%s' % (vdd2.find_display(), vdd2.current(n)), flush=True)
    try:
        s.run([sys.executable, str(p / 'immediate_peer.py')],
              env=dict(os.environ,
                       S32_IDLE_KEEPALIVE='1', S32_TIMING='1', S32_ASYNC_DEPTH=os.environ.get('ASYNC','1'),
                       **({'S32_VIEW_PREFLIGHT': '1'} if os.environ.get('PROBE', '1') == '1' else {'S32_AUTO_START': '1'}),
                       S32_PROBE_N=os.environ.get('N', '30'),
                       S32_PROBE_GAP=os.environ.get('GAP', '20000'),
                       S32_PROBE_SECONDS=hold,
                       S32_HOLD=hold,
                       S32_PAGE_DUR=str(int(hold) + 40),
                       S32_FIXTURE_MS=str((int(hold) + 60) * 1000),
                       S32_JSONL=str(jsonl),
                       S32_KBPS=os.environ.get('KBPS', '8000'),
                       S32_KBPS_CEIL=os.environ.get('CEIL', '25000')),
              check=True, timeout=int(hold) + 240)
    finally:
        if loss and loss.poll() is None:
            loss.terminate()
            try:
                loss.wait(8)
            except Exception:
                loss.kill()
        if anim.poll() is None:
            anim.terminate()
        anim.wait(10)
finally:
    stop_ka.set()
    assert vdd2._pnp('disable') == 0
    time.sleep(2)
    assert problem() == 22 and not vdd2.find_display()[1]
    print('VDD restored')
