"""Build and exercise the viewer's release path without the input desktop."""
import os
from pathlib import Path
import socket
import subprocess
import sys
from tempfile import TemporaryDirectory

HERE = Path(__file__).resolve().parent
SCRATCH = Path(os.environ['LOCALAPPDATA']) / 'hermes/cache/scratch'


def main():
    wh = Path(os.environ['ProgramFiles']) / 'Windhawk/Compiler'
    ff = SCRATCH / 'ffm/ffmpeg-master-latest-win64-gpl-shared'
    with TemporaryDirectory(prefix='rtc-reverse-event-', dir=SCRATCH) as temp:
        root = Path(temp)
        mailbox = root / 'mailbox'
        mailbox.mkdir()
        (mailbox / 'ready').touch()
        exe = root / 'event.exe'
        subprocess.run([str(wh / 'bin/clang++.exe'), '-target', 'x86_64-w64-mingw32',
            '-std=c++20', '-fms-extensions', '-fuse-ld=lld', '-municode', '-static', '-O2',
            '-ffunction-sections', '-fdata-sections', '-Wl,--gc-sections',
            '-I'+str(HERE/'vendor/libvpl/api'), '-I'+str(wh/'include'), '-I'+str(ff/'include'),
            '-L'+str(ff/'lib'), str(HERE/'check_rtc_reverse_release_event.cpp'), '-o', str(exe),
            '-lavcodec', '-lavutil', '-ld3d11', '-ldxgi', '-ld3dcompiler_47', '-ldxguid', '-lole32',
            '-loleaut32', '-luuid', '-lwinmm', '-lwinhttp', '-lws2_32', '-limm32', '-luser32',
            '-lgdi32', '-lshell32'], check=True, timeout=90)
        def wire_trace(enabled, scenario=None):
            with socket.socket() as listener:
                listener.bind(('127.0.0.1', 0))
                listener.listen()
                args = [str(exe), str(listener.getsockname()[1]), str(mailbox)]
                if scenario or not enabled:
                    args.append(scenario or 'disabled')
                subprocess.run(args, env=dict(os.environ, RTC_REVERSE_DRAG_EXPERIMENTAL=str(int(enabled)),
                    RTC_REVERSE_DRAG_PINNED=str(int(bool(scenario))),
                    RTC_DROP_MAILBOX=str(mailbox), PATH=str(ff/'bin') + os.pathsep + os.environ['PATH']),
                    check=True, timeout=12)
                listener.settimeout(2)
                with listener.accept()[0] as peer:
                    peer.settimeout(2)
                    return peer.makefile('rb').read().splitlines()

        lines = wire_trace(True)
        origin = [b'p 937 1328', b'b 0 d']
        assert lines == (
            origin + [b'p 1171 1406', b'b 0 u']   # quick inside release
            + origin + [b'p 1171 1406', b'p 0 78', b'b 0 u']  # held timeout, late offer ignored
            + origin + [b'p 1171 1406', b'b 0 u']  # rejected offer
            + origin + [b'p 1171 1406', b'k 17 d', b'b 0 u', b'k 17 u']  # modifier arrives mid-press
            + origin + [b'b 0 u', b'k 27 d', b'k 27 u']  # modified input, physical Esc
            + [b'z']  # ordinary focus reset only; no reserved button edges
        ), lines
        assert wire_trace(False) == origin + [b'b 0 u']
        for case in ('unconfirmed', 'repeat', 'held-enter', 'covered', 'destroyed', 'bidi', 'oversize'):
            assert wire_trace(False, 'pinned-fixture-' + case) == [], case
            assert {p.name for p in mailbox.iterdir()} == {'ready'}, case
            print('PASS native pinned marker:', case, flush=True)
        trace = wire_trace(False, 'pinned-reservation')
        assert trace == origin + [b'p 1171 1406', b'b 0 u'], trace
        assert {p.name for p in mailbox.iterdir()} == {'ready'}
        print('Win32 message wire trace matched: ordinary paired edges, no local/cancelled edges; mailbox clean', flush=True)
        subprocess.run([sys.executable, '-B', '-m', 'unittest', 'discover', '-s', str(HERE),
                        '-p', 'test_rtc_reverse_bridge.py', '-v'], check=True, timeout=45,
                       env=dict(os.environ, RTC_REVERSE_EVENT_TEST=str(exe),
                                PATH=str(ff/'bin') + os.pathsep + os.environ['PATH']))


if __name__ == '__main__':
    main()
