"""Verify private native viewers control their own live Windows player sessions.

Only synthetic silence is decoded; no system capture, input, or device changes.
"""
import asyncio
from contextlib import contextmanager
import ctypes as c
from ctypes import wintypes as w
import os
from pathlib import Path
import subprocess as sp
import sys
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent))
from check_lan_audio_window_commands import run, wait


def console_guard():
    k = c.WinDLL('kernel32', use_last_error=True)
    k.WTSGetActiveConsoleSessionId.restype = w.DWORD
    session = w.DWORD()
    k.ProcessIdToSessionId.argtypes = (w.DWORD, c.POINTER(w.DWORD))
    if (not k.ProcessIdToSessionId(os.getpid(), c.byref(session)) or not session.value
            or session.value != k.WTSGetActiveConsoleSessionId()):
        raise RuntimeError('the silent playback check requires an active local console audio session')


async def play(features, control):
    sys.path.insert(0, str(features))
    import rtc_audio as audio
    root = control.parent
    cfg = SimpleNamespace(audio_encoder=str(features / 'ffmpeg.exe'), audio_player=str(features / 'ffplay.exe'),
                          audio_volume=str(features / 'rtc_audio_volume.exe'))
    old_spawn = audio.spawn
    players = []
    decoder = []

    async def observe(exe, *args, **kwargs):
        child = await old_spawn(exe, *args, **kwargs)
        if exe == cfg.audio_player:
            players.append(child)
        elif exe == cfg.audio_encoder:
            decoder.append(child)
        return child

    audio.spawn = observe
    generator = track = None
    try:
        generator = await old_spawn(cfg.audio_encoder, '-nostdin', '-v', 'error', '-re', '-f', 'lavfi',
                                    '-i', 'anullsrc=r=48000:cl=stereo', '-t', '46', '-c:a', 'libopus',
                                    '-page_duration', '20000', '-flush_packets', '1', '-f', 'opus', 'pipe:1',
                                    stdout=sp.PIPE, stderr=sp.DEVNULL, creationflags=sp.CREATE_NO_WINDOW)
        track = asyncio.create_task(audio.play_windows(cfg, generator.stdout, control))
        async with asyncio.timeout(42):
            last = None
            while not (root / 'stop-playback').exists():
                if track.done():
                    track.result()
                    raise RuntimeError('production playback ended before the stop signal')
                state = ' '.join(str(p.pid if p.returncode is None else -p.pid) for p in players)
                if state != last:
                    (root / 'players-tmp').write_text(state, encoding='ascii')
                    try:
                        (root / 'players-tmp').replace(root / 'players')
                    except PermissionError:
                        pass
                    else:
                        last = state
                await asyncio.sleep(.04)
    finally:
        audio.spawn = old_spawn
        if track is not None:
            track.cancel()
            await asyncio.gather(track, return_exceptions=True)
        await audio.stop(generator)
        if any(p.returncode is None for p in (*players, *decoder)):
            raise RuntimeError('bundled audio child survived cleanup')
    if len(players) != 2 or len(decoder) != 1:
        raise RuntimeError(f'expected one decoder and two players; observed {len(decoder)}/{len(players)}')
    print('QA_PLAYER_TREE_CLOSED decoders=1 players=2', flush=True)


class Playback:
    def __init__(self, features, runtime):
        self.features, self.runtime = features, runtime
        self.control = self.proc = None

    @contextmanager
    def start(self, control):
        self.control = control
        root = control.parent
        env = {k: v for k, v in os.environ.items() if not k.upper().startswith(('RTC_', 'SDL_AUDIO'))}
        with (root / 'playback.log').open('wb') as log:
            self.proc = sp.Popen([str(self.runtime), '-I', '-B', str(Path(__file__).resolve()),
                                 '--play-worker', str(self.features), str(control)], cwd=root,
                                env=env, stdin=sp.DEVNULL, stdout=log, stderr=log, creationflags=sp.CREATE_NO_WINDOW)
            try:
                yield self
            finally:
                (root / 'stop-playback').touch()
                try:
                    rc = self.proc.wait(10)
                except sp.TimeoutExpired:
                    self.proc.terminate()
                    self.proc.wait(4)
                    raise RuntimeError('worker did not complete bounded audio cleanup')
                finally:
                    print((root / 'playback.log').read_text(encoding='utf-8', errors='replace'), end='', flush=True)
                if rc:
                    raise RuntimeError(f'playback worker exit {rc}')

    def pids(self):
        if self.proc.poll() is not None:
            raise RuntimeError('playback worker exited early')
        try:
            return tuple(map(int, (self.control.parent / 'players').read_text(encoding='ascii').split()))
        except OSError:
            return ()

    def check(self, phase):
        states = {'main': ((False, 25),), 'detached-default': ((False, 25), (True, 100)),
                  'detached-75': ((False, 25), (False, 75)), 'detached-mute': ((False, 25), (True, 75)),
                  'detached-restore': ((False, 25), (False, 75)), 'main-after-close': ((False, 25),)}
        expected = states[phase]
        def matches():
            pids = self.pids()
            if phase == 'main-after-close':
                if len(pids) != 2 or pids[0] <= 0 or pids[1] >= 0:
                    return False
            elif len(pids) != len(expected) or any(p <= 0 for p in pids):
                return False
            for pid, (mute, level) in zip(pids, expected):
                result = sp.run([str(self.features / 'rtc_audio_volume.exe'), '--check', str(pid),
                                 str(int(mute)), str(level)], stdout=sp.DEVNULL, stderr=sp.DEVNULL,
                                stdin=sp.DEVNULL, timeout=3, creationflags=sp.CREATE_NO_WINDOW)
                if result.returncode != 0:
                    return False
            return pids
        pids = wait(matches, f'{phase}: actual player session did not match', 6)
        print('QA_NATIVE_AUDIO_GAIN', phase, 'main_pid=' + str(pids[0]),
              'second=' + (str(pids[1]) if len(pids) == 2 else 'none'), flush=True)


def verify(bundle):
    console_guard()
    features = bundle / 'features'
    playback = Playback(features, bundle / 'runtime/python.exe')
    run(bundle / 'viewer/ffdec_client.exe', features / 'ffmpeg.exe', playback=playback)
    print('QA_MENU_TO_LIVE_PLAYERS_PASS source=silent scope=local', flush=True)


if __name__ == '__main__':
    if sys.argv[1:2] == ['--play-worker']:
        console_guard()
        asyncio.run(play(Path(sys.argv[2]), Path(sys.argv[3])))
    else:
        verify(Path(sys.argv[1]).resolve(strict=True))
