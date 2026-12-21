"""Launch the daily xj-f input and video workers without a console."""
import os
from pathlib import Path
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
RUN = ROOT / 'tmp/run'
PYTHON = Path(sys.executable).with_name('python.exe')


def commands(legacy=False):
    encoder = 'vplenc-qpi28.exe' if legacy else 'vplenc-warm.exe'
    video = ['tools/native_stream.py', '--encoder', 'spikes/005-video/cpp/vplenc/bin/' + encoder,
             '--host', '0.0.0.0', '--port', '8860', '--udp-port', '8861', '--cursor-port', '8851',
             '--cursor-default', '0', '--output-file', 'tmp/run/output.txt', '--fps', '144',
             '--kbps', '12000', '--seconds', '86400', '--pointer-file', 'tmp/run/pointer.txt',
             '--idr-file', 'tmp/run/idr.txt', '--log', 'tmp/run/encoder.log']
    if not legacy:
        video.append('--warm-daily')
    return {'video': video, 'input': ['tools/input_server.py', '--port', '8850',
                                     '--output-file', 'tmp/run/output.txt']}


def main():
    jobs = commands(legacy='--legacy' in sys.argv)
    env = dict(os.environ, S32_GAME_CQP='0', S32_CBR_MAX_QPI='28')
    procs = {}
    try:
        while True:
            for name, args in jobs.items():
                process = procs.get(name)
                if process is not None and process.poll() is None:
                    continue
                with (RUN / f'daily-{name}.log').open('ab') as log:
                    log.write(f'{time.time():.3f} launch {name}, previous rc={process.returncode if process else None}\n'.encode())
                    log.flush()
                    procs[name] = subprocess.Popen([str(PYTHON), '-u', *args], cwd=ROOT, env=env,
                                                   stdin=subprocess.DEVNULL, stdout=log, stderr=log,
                                                   creationflags=subprocess.CREATE_NO_WINDOW)
            time.sleep(2)
    finally:
        for process in procs.values():
            if process.poll() is None:
                process.terminate()


if __name__ == '__main__':
    main()
