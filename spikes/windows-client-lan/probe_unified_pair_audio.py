"""Opt-in audio-only acceptance for the isolated unified LAN candidate."""
import argparse
import array
import asyncio
import contextlib
import hashlib
import json
import math
import os
from pathlib import Path
import re
import secrets
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import wave
import zipfile

HERE = Path(__file__).resolve().parent
ARCHIVE = HERE / 'out/RemoteClientLanTrial-two-way-audio-drop-game-1x1.zip'
HELPER = HERE / 'out/audio-qa/rtc_audio_qa_source.exe'
APP = 'RemoteClientLanTrial'
FILES = ('lan_backend.py', 'runtime/python.exe', 'features/rtc_audio.py', 'features/rtc_audio_capture.exe',
         'features/rtc_audio_volume.exe', 'features/ffmpeg.exe', 'features/ffplay.exe')
RATE = 48000
CAP = 192000  # Maximum in-memory compressed sample, never saved to disk.
CLEAN = 'stage=False processes=0 listeners=0 rules=0 tasks=0'


def require(ok, message):
    if not ok:
        raise RuntimeError(message)


def choose_frequencies(host_side):
    return {'local': (697, 1209), 'peer': (941, 1477)}[host_side]


def write_tone(path, hz):
    with wave.open(str(path), 'wb') as out:
        out.setparams((2, 2, RATE, 0, 'NONE', 'not compressed'))
        pcm = array.array('h', (int(amp * math.sin(math.tau * freq * i / RATE))
                               for i in range(RATE) for freq, amp in zip(hz, (1200, 1000))))
        out.writeframes(pcm.tobytes())


def pcm_summary(pcm, hz):
    step = RATE // 10
    require(len(pcm) % 4 == 0, 'PCM 不是完整双声道帧')
    samples = array.array('h', pcm)
    tables = [(tuple(math.cos(i * math.tau * f / RATE) for i in range(step)),
               tuple(math.sin(i * math.tau * f / RATE) for i in range(step))) for f in hz]

    def amplitude(values, k):
        return 2 * math.hypot(*(sum(v * ref for v, ref in zip(values, table)) for table in tables[k])) / step

    good = 0
    for off in range(0, len(samples) - 2 * step + 1, 2 * step):
        l = samples[off:off + 2 * step:2]
        r = samples[off + 1:off + 2 * step:2]
        a, b = amplitude(l, 0), amplitude(r, 1)
        if min(a, b) >= 60 and amplitude(l, 1) <= a / 5 and amplitude(r, 0) <= b / 5:
            good += 1
    return {'frames': len(samples) // 2, 'matched_windows': good}


def config_for_audio(cfg):
    # No managed engine and no listeners owned by these placeholder downstream ports.
    return dict(cfg, clipboard=False, drop=False, audio=True, channels=dict(http=1, input=2, cursor=3))


def ogg_prefix(data):
    """Return a whole-page Opus prefix once at least ~1.6 s is available."""
    offset = 0
    while offset + 27 <= len(data):
        require(data[offset:offset + 5] == b'OggS' + bytes(1), 'Ogg 页头无效')
        end_table = offset + 27 + data[offset + 26]
        if end_table > len(data):
            return None
        end_page = end_table + sum(data[offset + 27:end_table])
        if end_page > len(data):
            return None
        if offset == 0:
            require(end_page - end_table >= 19 and data[end_table:end_table + 8] == b'OpusHead'
                    and data[end_table + 9] == 2, '未收到 Opus 双声道头')
        if int.from_bytes(data[offset + 6:offset + 14], 'little', signed=True) >= 76800:
            return bytes(data[:end_page])
        offset = end_page
    return None


def quiet_kwargs():
    return {'creationflags': subprocess.CREATE_NO_WINDOW} if os.name == 'nt' else {}


def ffmpeg_decode(ffmpeg, prefix, hz):
    raw = subprocess.check_output([str(ffmpeg), '-nostdin', '-v', 'error', '-xerror', '-f', 'ogg', '-i', 'pipe:0',
                                   '-ar', str(RATE), '-ac', '2', '-f', 's16le', 'pipe:1'], input=prefix,
                                  timeout=8, **quiet_kwargs())
    evidence = pcm_summary(raw, hz)
    require(evidence['frames'] >= 72000 and evidence['matched_windows'] >= 10,
            f'解码样本/声道频率不达标：{evidence}')
    return evidence


class Tap:
    def __init__(self, reader):
        self.reader = reader
        self.prefix = None
        self.data = bytearray()

    async def read(self, count):
        chunk = await self.reader.read(count)
        if self.prefix is None and chunk:
            self.data.extend(chunk)
            require(len(self.data) <= CAP, '音频取证超过内存上限')
            self.prefix = ogg_prefix(self.data)
            if self.prefix:
                self.data.clear()
        return chunk


async def until(predicate, message, seconds=10):
    deadline = asyncio.get_running_loop().time() + seconds
    while not (value := predicate()):
        if asyncio.get_running_loop().time() >= deadline:
            raise TimeoutError(message)
        await asyncio.sleep(.04)
    return value


async def worker(root, role, host_side, windowed=False):
    # The packaged isolated ._pth excludes the script directory.
    import ctypes
    from ctypes import wintypes

    kernel = ctypes.WinDLL('kernel32')
    kernel.ProcessIdToSessionId.argtypes = (wintypes.DWORD, ctypes.POINTER(wintypes.DWORD))
    kernel.ProcessIdToSessionId.restype = wintypes.BOOL
    kernel.WTSGetActiveConsoleSessionId.restype = wintypes.DWORD
    session = wintypes.DWORD()
    require(kernel.ProcessIdToSessionId(os.getpid(), ctypes.byref(session)) and session.value != 0
            and session.value == kernel.WTSGetActiveConsoleSessionId(), '没有在已授权的活动控制台音频会话中运行')
    print('QA_AUDIO_SESSION', session.value, flush=True)
    sys.path.insert(0, str(root))
    import lan_backend as lan
    cfg = lan.load_config(root / 'device/config.json')
    require(cfg.engine is None and cfg.channels == (1, 2, 3) and cfg.audio and not cfg.clipboard and not cfg.drop,
            '拒绝启动：不是隔离音频专用配置')
    require(len(cfg.peers) == 1, '夹具只允许两个临时身份')
    code, peer = next(iter(cfg.peers.items()))
    require(peer.address != cfg.listen[0] and not peer.address.startswith('127.'), '跨机模式地址无效')
    password = (root / 'device/qa.pwd').read_text(encoding='ascii').strip()
    require(re.fullmatch(r'[0-9]{6}', password), '夹具授权配置无效')
    audio = cfg.audio.module
    original_capture = cfg.audio.audio_capture
    cfg.audio.audio_capture = root / 'rtc_audio_qa_source.exe'
    require(cfg.audio.audio_capture.is_file(), '缺少进程环回专用声源')
    endpoint = await asyncio.to_thread(subprocess.run, [str(cfg.audio.audio_capture), '--render-check'],
                                       stdout=subprocess.PIPE, timeout=5, **quiet_kwargs())
    verdict = endpoint.stdout.decode('ascii', errors='replace').strip()
    print('QA_ENDPOINT', role, verdict, flush=True)
    require(endpoint.returncode == 0 and verdict == 'QA_RENDER_DEFAULT 0x00000000',
            '活动控制台没有可用的默认播放端点；没有启动采集或播放')
    # Config loading requires its presence. Remove only this verified disposable copy before binding.
    require(original_capture == root / 'features/rtc_audio_capture.exe', '候选采集器不在本轮暂存目录')
    original_capture.unlink()
    cfg.audio.control = root / 'qa-audio.control' if role == 'controller' else None
    if windowed:
        cfg.audio.windows = role == 'controller'
    history, taps, applied = [], [], []
    started = {name: 0 for name in ('source', 'encoder', 'player')}
    if windowed:
        started['decoder'] = 0
    children = {key: [] for key in started}
    subprocesses = []
    gain_attempts = []
    player_logs = []

    class Observed(lan.Backend):
        def event(self, *parts):
            history.append(parts)
            print(*parts, flush=True)

        async def attach(self, rd, wr, pin, token, index):
            if index == lan.AUDIO:
                await super().attach(rd, wr, pin, token, index)

    backend = Observed(cfg)
    # Keep the production listener/commands/lifecycle; deliver this fixed script in process
    # rather than keeping a console stdin open in a hidden task.
    quit_request = None

    def command_feed(loop, queue):
        nonlocal quit_request
        loop.call_soon_threadsafe(set_quit, queue)

    def set_quit(queue):
        nonlocal quit_request
        quit_request = queue

    lan.read_commands = command_feed
    spawn, play, controls = audio.spawn, audio.play_stream, audio.watch_controls
    play_windows = getattr(audio, 'play_windows', None)
    if windowed:
        require(play_windows is not None, '候选没有逐窗播放处理器')
    allowed = {cfg.audio.audio_capture: 'source', cfg.audio.audio_encoder: 'encoder',
               cfg.audio.audio_player: 'player', cfg.audio.audio_volume: 'gain'}

    async def observed_spawn(path, *args, **kwargs):
        path = Path(path)
        require(path in allowed and path != original_capture, '禁止启动非夹具进程或系统混音采集器')
        name = allowed[path]
        if windowed and name == 'encoder' and role == 'controller':
            name = 'decoder'
        if name == 'source':
            require(role == 'host' and args == ('--endpoint',), '禁止任何非本夹具音源')
            args = (host_side,)
            kwargs['stderr'] = sys.stderr
        if name in started:
            started[name] += 1  # Count attempts, even when CreateProcess is cancelled.
        if name == 'player':
            # Use its own file/offset, rather than letting two processes write
            # through the same diagnostic log handle at different offsets.
            player_log = root / f'qa-ffplay-{started[name]}.log'
            player_logs.append(player_log)
            args = tuple('info' if i and args[i - 1] == '-loglevel' else arg for i, arg in enumerate(args))
            with player_log.open('xb', buffering=0) as sink:
                child = await spawn(path, *args, **dict(kwargs, stderr=sink))
        else:
            child = await spawn(path, *args, **kwargs)
        subprocesses.append(child)
        if name == 'gain':
            gain_attempts.append(child)
        if name in started:
            children[name].append(child)
            print('QA_CHILD', name, child.pid, flush=True)
        return child

    async def observed_play(conf, reader, status, control=None):
        tap = Tap(reader)
        taps.append(tap)
        await play(conf, tap, status, control)

    async def observed_controls(conf, player, path, callback=None, **kwargs):
        def observe(value):
            applied.append((player.pid, value) if windowed else value)
            if callback:
                callback(value)
        await controls(conf, player, path, observe, **kwargs)

    audio.spawn, audio.play_stream, audio.watch_controls = observed_spawn, observed_play, observed_controls
    if windowed:
        async def observe_windows(conf, reader, settings):
            tap = Tap(reader)
            taps.append(tap)
            await play_windows(conf, tap, settings)
        audio.play_windows = observe_windows
    runner = asyncio.create_task(backend.run())

    async def event(name, since=0, seconds=12):
        return await until(lambda: next((p for p in history[since:] if p[0] == name), None), name, seconds)

    async def flag(name, seconds=20):
        await until((root / (name + '.flag')).is_file, name, seconds)

    def reaped(count):
        names = ('source', 'encoder') if role == 'host' else ('player', 'decoder') if windowed else ('player',)
        for key in started:
            expected = count if key in names else 0
            if windowed and key == 'player':
                expected *= 2
            require(started[key] == len(children[key]) == expected, f'进程启动计数异常：{key} {started[key]}/{expected}')
        require(all(p.returncode is not None for p in subprocesses), '租约关闭后子进程仍在')
        print('QA_REAPED', role, count, flush=True)

    async def deny_attach(token):
        # Dial must succeed and verify the pinned host. A connect/handshake failure is not a rejection.
        async with asyncio.timeout(5):
            rd, wr = await backend.dial(peer)
            try:
                await lan.send(wr, lan.ATTACH + token + bytes([lan.AUDIO]))
                try:
                    got = await rd.read(1)
                except (ConnectionResetError, ConnectionAbortedError):
                    got = b''
                require(not got, '应拒绝的音频附件获得回执或媒体字节')
            finally:
                lan.abort(wr)

    async def setting(muted, volume, path=None):
        path = path or cfg.audio.control
        tmp = path.with_name(path.name + '.tmp')
        tmp.write_bytes(f'{int(muted)} {volume}'.encode('ascii'))
        async with asyncio.timeout(2):
            while True:
                try:
                    tmp.replace(path)
                    return
                except PermissionError:
                    await asyncio.sleep(.03)

    async def check_windowed(number):
        base = number * 2 - 2
        await until(lambda: len(children['player']) == base + 1, '主窗播放器未启动', 8)
        main = children['player'][base]
        # A fixture-owned marker exercises the real manifest path without touching UI.
        second = cfg.audio.control.with_name(cfg.audio.control.name + f'.window-{os.getpid()}')
        marker = second.with_name(second.name + '.live')

        async def ack(proc, state):
            await until(lambda: next((item[1] == state for item in reversed(applied) if item[0] == proc.pid), False),
                        f'播放会话没有回读期望的音量/静音状态：{state}', 6)

        async def confirm(proc, wanted):
            mute, value = wanted
            require(proc.returncode is None, '验证前播放器已经退出')
            checker = await spawn(cfg.audio.audio_volume, '--check', str(proc.pid), str(int(mute)), str(value), **quiet_kwargs())
            try:
                rc = await asyncio.wait_for(checker.wait(), 3)
            finally:
                await audio.stop(checker)
            require(rc == 0, f'只读音量检查异常：{rc}')

        await ack(main, (False, 100))
        marker.touch(exist_ok=False)
        try:
            await until(lambda: len(children['player']) == base + 2, '拆窗播放器未启动', 8)
            alt = children['player'][base + 1]
            require(main.pid != alt.pid, '两窗播放器不是独立进程')
            await ack(alt, (True, 100))
            await setting(False, 25)
            await ack(main, (False, 25))
            await confirm(alt, (True, 100))
            await setting(False, 75, second)
            await ack(alt, (False, 75))
            await confirm(main, (False, 25))
            await setting(True, 25)
            await ack(main, (True, 25))
            await confirm(alt, (False, 75))
            await setting(True, 75, second)
            await ack(alt, (True, 75))
            await setting(False, 25)
            await ack(main, (False, 25))
            await confirm(alt, (True, 75))
            print('QA_WINDOW_AUDIO_ISOLATED', number, flush=True)
        finally:
            marker.unlink(missing_ok=True)
            second.unlink(missing_ok=True)
        await until(lambda: alt.returncode is not None, '关闭拆窗后播放器未退出', 5)
        await confirm(main, (False, 25))
        print('QA_WINDOW_AUDIO_DETACH_CLOSED_MAIN_ALIVE', number, flush=True)

    async def check_stream(number):
        await until(lambda: len(taps) >= number and taps[number - 1].prefix, '未收到实时 Opus 媒体页', 18)
        try:
            evidence = await asyncio.to_thread(ffmpeg_decode, cfg.audio.audio_encoder, taps[number - 1].prefix,
                                               choose_frequencies(host_side))
        except (RuntimeError, OSError):
            report_player()
            raise
        require(backend.lease and not backend.lease.closed, '取证时租约已关闭')
        if windowed:
            print('QA_PCM', json.dumps(evidence), flush=True)
            try:
                await check_windowed(number)
            except (RuntimeError, OSError):
                report_player()
                raise
            return
        if len(children['player']) != number or children['player'][-1].returncode is not None:
            report_player()
            raise RuntimeError('ffplay 未持续运行')
        print('QA_PCM', json.dumps(evidence), flush=True)
        base = 0 if number == 1 else 4
        for offset, desired in enumerate(((False, 100), (False, 25), (True, 25), (False, 25)), start=1):
            if offset != 1:
                await setting(*desired)
            try:
                await until(lambda: len(applied) >= base + offset, 'Windows 播放会话的增益/静音读回失败', 8)
            except TimeoutError:
                print('QA_GAIN_FAILURE', int(desired[0]), desired[1],
                      'helper_rc=' + repr([p.returncode for p in gain_attempts[-10:]]),
                      'player_rc=' + repr(children['player'][-1].returncode), flush=True)
                report_player()
                raise
            require(applied[base + offset - 1] == desired, '播放会话读回值有误')
            print('QA_GAIN', int(desired[0]), desired[1], flush=True)
        require(children['player'][-1].returncode is None, '播放进程在撤权前退出')

    def report_player():
        if player_logs:
            with player_logs[-1].open('rb') as log:
                print('QA_FFPLAY_STDERR', repr(log.read(4096).decode('utf-8', errors='replace')), flush=True)

    async def host_script():
        await event('REQUEST', seconds=55)
        await flag('reject')
        backend.command(['REJECT'])
        await event('CLOSED')
        reaped(0)
        marker = next(i for i, p in enumerate(history) if p[0] == 'CLOSED') + 1
        await event('REQUEST', marker)
        backend.command(['ACCEPT'])
        await event('HOST', marker)
        await flag('revoke', 40)
        require(all(len(children[k]) == 1 and children[k][0].returncode is None for k in ('source', 'encoder')),
                '被控端音频进程在主动撤权前未存活')
        backend.command(['END'])
        await event('CLOSED', marker)
        reaped(1)
        marker = max(i for i, p in enumerate(history) if p[0] == 'CLOSED') + 1
        await event('HOST', marker)
        await event('CLOSED', marker, 42)
        reaped(2)
        await flag('stop')

    async def controller_script():
        await flag('start', 50)
        invalid = bytes(32)
        await deny_attach(invalid)
        print('QA_NO_LEASE', flush=True)
        backend.command(['CONNECT', code, '-'])
        await flag('pending')
        await deny_attach(invalid)
        print('QA_REJECT_READY', flush=True)
        require(await event('ERROR') == ('ERROR', 'NOT_ADMITTED'), '申请未按预期被拒绝')
        await event('CLOSED')
        reaped(0)
        await flag('host-closed-0')
        print('QA_PENDING_DENIED', flush=True)
        old = None
        for number, credential in ((1, '-'), (2, password)):
            await setting(False, 100)
            marker = len(history)
            backend.command(['CONNECT', code, credential])
            await event('VIEW', marker)
            token = backend.lease.token
            await deny_attach(invalid)
            if old is not None:
                require(old != token, '不同租约令牌碰撞')
                await deny_attach(old)
                print('QA_STALE_TOKEN', flush=True)
            await check_stream(number)
            await deny_attach(token)  # Real outgoing attachment owns the single slot.
            print('QA_WRONG_AND_DUPLICATE_DENIED', flush=True)
            if number == 1:
                print('QA_HOST_REVOKE_READY', flush=True)
            else:
                backend.command(['END'])
            await event('CLOSED', marker)
            reaped(number)
            await flag(f'host-closed-{number}')
            await deny_attach(token)
            old = token
            print('QA_REVOKED_TOKEN_DENIED', number, flush=True)
        print('QA_CONTROLLER_READY_TO_STOP', flush=True)

    try:
        async with asyncio.timeout(150):
            await event('READY')
            backend.command(['PASSWORD', password])
            print('QA_READY', role, flush=True)
            await (host_script() if role == 'host' else controller_script())
            await until(lambda: quit_request, '退出队列未就绪')
            await quit_request.put(['QUIT'])
            await asyncio.wait_for(asyncio.shield(runner), 8)
        print('QA_DONE', role, flush=True)
    finally:
        if not runner.done():
            runner.cancel()
        await asyncio.gather(runner, return_exceptions=True)


def sha(path):
    with path.open('rb') as handle:
        return hashlib.file_digest(handle, 'sha256').hexdigest()


def make_subset(archive, destination):
    # Read only sanctioned candidate members. Credentials, related feature code and viewer are not staged.
    with zipfile.ZipFile(archive) as z:
        names = [n for n in z.namelist() if n.startswith(APP + '/runtime/') and not n.endswith('/')]
        names.extend(APP + '/' + f for f in FILES if not f.startswith('runtime/'))
        require(len(names) == len({n.casefold() for n in names}) and APP + '/runtime/python.exe' in names,
                '候选运行时清单异常')
        for name in names:
            require(all(part and not part.endswith(('.', ' ')) for part in name.split('/')) and
                    not any(c in name for c in (':', chr(92))), '候选归档路径非法')
            require(z.namelist().count(name) == 1, '候选归档包含重复成员')
        with zipfile.ZipFile(destination, 'x', compression=zipfile.ZIP_STORED) as out:
            for name in names:
                with z.open(name) as src, out.open(name, 'w') as dst:
                    shutil.copyfileobj(src, dst, 1024 * 1024)


def scratch():
    root = Path.home() / 'AppData/Local/hermes/cache/scratch'
    root.mkdir(parents=True, exist_ok=True)
    return tempfile.TemporaryDirectory(prefix='rtc-audio-qa-', dir=root)


def fixture_configs(paths, ips, ports, temp):
    from test_lan_backend import Lan
    with contextlib.ExitStack() as cleanup:
        cleanup.callback(Lan.doClassCleanups)
        # Local one-day signing material never leaves the scratch directory.
        previous = tempfile.tempdir
        try:
            tempfile.tempdir = str(temp)
            Lan.setUpClass()
        finally:
            tempfile.tempdir = previous
        case = Lan()
        case.channels = None
        codes = ('310000002', '310000001')
        password = f'{secrets.randbelow(1000000):06d}'
        for i, device in enumerate(paths):
            cfg = config_for_audio(case.config(codes[i], ports[i], codes[1-i], ports[1-i]))
            cfg['listen']['address'] = ips[i]
            cfg['peers'][codes[1-i]]['address'] = ips[1-i]
            for name in cfg['tls'].values():
                shutil.copy2(case.root / name, device / name)
            (device / 'config.json').write_text(json.dumps(cfg), encoding='ascii')
            (device / 'qa.pwd').write_text(password, encoding='ascii')


def preflight(archive):
    compiler = Path('C:/Program Files/Windhawk/Compiler/bin/clang++.exe')
    require(compiler.is_file(), '缺少 Windhawk clang++')
    HELPER.parent.mkdir(parents=True, exist_ok=True)
    with scratch() as name:
        tmp = Path(name)
        built = tmp / HELPER.name
        subprocess.run([str(compiler), '-target', 'x86_64-w64-mingw32', '-std=c++20', '-O2', '-Wall', '-Wextra',
                        '-municode', '-fms-extensions', '-fuse-ld=lld', '-static', str(HERE / 'audio_qa_source.cpp'),
                        '-lole32', '-lwinmm', '-luuid', '-o', str(built)], check=True, timeout=60)
        require(subprocess.check_output([str(built), '--build-check'], timeout=5).strip() == b'AUDIO_QA_SOURCE_V2',
                '编译产物标记不符')
        refused = subprocess.run([str(built), '--endpoint'], capture_output=True, timeout=5)
        require(refused.returncode == 2 and not refused.stdout, '专用音源没有拒绝系统混音模式')
        subset = tmp / 'assets.zip'
        make_subset(archive, subset)
        with zipfile.ZipFile(subset) as z:
            z.extractall(tmp)
        root = tmp / APP
        device = root / 'device'
        device.mkdir()
        other = tmp / 'other'
        other.mkdir()
        fixture_configs((device, other), ('127.0.0.1', '127.0.0.1'), (49151, 49152), tmp)
        argv = [str(root / 'runtime/python.exe'), '-B', str(HERE / Path(__file__).name), '--check-config', str(root)]
        subprocess.run(argv, check=True, timeout=10, **quiet_kwargs())
        ffmpeg = root / 'features/ffmpeg.exe'
        subprocess.run([str(root / 'features/ffplay.exe'), '-version'], check=True, timeout=10,
                       stdout=subprocess.DEVNULL, **quiet_kwargs())
        hz = choose_frequencies('local')
        tone = tmp / 'synth.wav'
        write_tone(tone, hz)
        ogg = subprocess.check_output([str(ffmpeg), '-nostdin', '-v', 'error', '-stream_loop', '2', '-i', str(tone),
                                       '-c:a', 'libopus', '-application', 'lowdelay', '-frame_duration', '10',
                                       '-page_duration', '10000', '-f', 'opus', 'pipe:1'], timeout=12, **quiet_kwargs())
        prefix = ogg_prefix(ogg)
        require(prefix and len(prefix) < len(ogg), '未生成可判定的实时 Ogg 前缀')
        proof = ffmpeg_decode(ffmpeg, prefix, hz)
        shutil.copy2(built, HELPER)
    print('离线预检通过：候选 SHA-256', sha(archive), flush=True)
    print('专用音源编译/加载通过，拒绝系统混音模式；SHA-256', sha(HELPER), flush=True)
    print('离线合成 Opus 严格解码：', proof, '；跨机未运行', flush=True)


def check_config(root):
    sys.path.insert(0, str(root))
    import lan_backend as lan
    cfg = lan.load_config(root / 'device/config.json')
    require(cfg.engine is None and not cfg.clipboard and not cfg.drop and cfg.audio and len(cfg.contexts) == 2,
            '配置未隔离音频或未加载双向 TLS 上下文')
    print('候选包内 Python 配置加载通过（无监听）', flush=True)


def setup_peer(peer_ip, peer_name='126k-47lp'):
    # The existing staging helper verifies the pinned, pre-enrolled SSH key.
    os.environ['RTC_TRIAL_PEER_NAME'] = peer_name
    os.environ['RTC_TRIAL_PEER_IP'] = peer_ip
    import stage_pair_trial as pair
    require(pair.PEER_NAME == peer_name and peer_name in pair.ISOLATED_AUDIO_PEERS
            and pair.PEER == peer_ip and pair.PEER != '192.168.6.3', '对端必须是明确选择的音频试验机，不使用 147')
    require(os.environ.get('COMPUTERNAME', '').lower() == 'xj-f', '须从 xj-f 启动调度')
    require(pair.ps('$env:COMPUTERNAME', remote=True).lower() == pair.PEER_NAME, '对端主机名与固定身份不一致')
    return pair


def quote(s):
    return "'" + str(s).replace("'", "''") + "'"


def read_log_command(path):
    p = quote(path)
    return ('[Console]::OutputEncoding=[Text.Encoding]::UTF8; '
            f'if (Test-Path -LiteralPath {p}) {{Get-Content -Raw -Encoding UTF8 -LiteralPath {p}}}')


def stage_side(pair, info, side, subset, helper, archive_hash, credentials, role, host_side, windowed):
    root = Path(info['remote' if side else 'local'])
    parent = quote(root.parent.as_posix())
    # Permit only the current elevated staging identity, SYSTEM and the selected audio-session user.
    pair.ps(f"$u=(Get-CimInstance Win32_ComputerSystem).UserName; if (!$u) {{throw 'no console audio session'}}; "
            f"New-Item -ItemType Directory -Path {parent} | Out-Null; " + pair.acl(root.parent.as_posix()) +
            f"; $sid=([Security.Principal.NTAccount]::new($u)).Translate([Security.Principal.SecurityIdentifier]).Value; "
            f"& icacls.exe {parent} /grant ('*'+$sid+':(OI)(CI)M') | Out-Null; "
            "if ($LASTEXITCODE -ne 0) {throw 'console account ACL failed'}", remote=side)
    if side:
        pair.upload([subset], root.parent.as_posix())
        uploaded = quote((root.parent / subset.name).as_posix())
        pair.ps(f"if ((Get-FileHash -LiteralPath {uploaded} -Algorithm SHA256).Hash -ne '{sha(subset)}') "
                f"{{throw 'archive mismatch'}}; Expand-Archive -LiteralPath {uploaded} -DestinationPath {parent}; "
                f"Remove-Item -LiteralPath {uploaded}", remote=True)
    else:
        with zipfile.ZipFile(subset) as z:
            z.extractall(root.parent)
    pair.ps(f"New-Item -ItemType Directory -Path {quote((root / 'device').as_posix())} | Out-Null", remote=side)
    # WScript is a GUI-subsystem wrapper; Run(..., 0, True) suppresses the console entirely.
    launch = subset.parent / ('qa-peer.vbs' if side else 'qa-local.vbs')
    cmd = f'"{root / "runtime/python.exe"}" -B "{root / Path(__file__).name}" --worker {role} {host_side}'
    if windowed:
        cmd += ' --windowed'
    literal = cmd.replace('"', '""')
    launch.write_text('Set sh = CreateObject("WScript.Shell")' + chr(10) +
                      f'rc = sh.Run("{literal}", 0, True)' + chr(10) + 'WScript.Quit rc' + chr(10),
                      encoding='ascii', newline=chr(13) + chr(10))
    payload = [Path(__file__), helper, launch]
    certs = sorted(credentials.iterdir())
    if side:
        pair.upload(payload, root.as_posix())
        pair.upload(certs, (root / 'device').as_posix())
        checks = [*(str(x) for x in FILES), *(p.name for p in payload)]
        expected = [sha(Path(info['local']) / name) for name in FILES] + [sha(p) for p in payload]
        actual = pair.ps('; '.join(f'(Get-FileHash -Algorithm SHA256 -LiteralPath {quote((root / f).as_posix())}).Hash'
                                  for f in checks), remote=True)
        require(actual.lower().splitlines() == expected, '两机候选或夹具资产 SHA-256 不一致')
    else:
        for f in payload:
            shutil.copy2(f, root)
        for f in certs:
            shutil.copy2(f, root / 'device')
    print('暂存与校验通过', pair.PEER_NAME if side else 'xj-f', archive_hash, flush=True)
    return launch.name


def start_side(pair, info, side, launch):
    app = Path(info['remote' if side else 'local'])
    ip, peer = (pair.PEER, pair.HOST) if side else (pair.HOST, pair.PEER)
    port = info['remote_port' if side else 'port']
    tag = info['tag']
    action = quote('//B //NoLogo "' + str(app / launch) + '"')
    program = quote(str(app / 'runtime/python.exe'))
    pair.ps(f"$n='Hermes-Rtc-{tag}'; $r='Hermes-Rtc-Verify-{tag}'; "
            f"New-NetFirewallRule -Name $r -DisplayName $r -Direction Inbound -Action Allow -Program {program} "
            f"-Protocol TCP -LocalPort {port} -LocalAddress '{ip}' -RemoteAddress '{peer}' -Profile Any | Out-Null; "
            "$u=(Get-CimInstance Win32_ComputerSystem).UserName; if (!$u) {throw 'no console audio session'}; "
            f"$a=New-ScheduledTaskAction -Execute \"$env:windir/System32/wscript.exe\" -Argument {action}; "
            "$p=New-ScheduledTaskPrincipal -UserId $u -LogonType Interactive; "
            "$s=New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries "
            "-ExecutionTimeLimit (New-TimeSpan -Seconds 170) -MultipleInstances IgnoreNew; "
            "Register-ScheduledTask -TaskName $n -Action $a -Principal $p -Settings $s | Out-Null; "
            "Start-ScheduledTask -TaskName $n", remote=side)


def run_pair(pair, archive, host_side, windowed=False):
    require(HELPER.is_file(), '请先运行 --preflight 生成专用声源')
    require(subprocess.check_output([str(HELPER), '--build-check'], timeout=5).strip() == b'AUDIO_QA_SOURCE_V2', '专用声源版本不符')
    from clean_pair_trial import recover
    archive_hash = sha(archive)
    host_index = int(host_side == 'peer')
    controller_index = 1 - host_index
    machines = ('xj-f', pair.PEER_NAME)
    roles = tuple('host' if i == host_index else 'controller' for i in (0, 1))
    tag = 'lan-' + secrets.token_hex(4)
    roots = (pair.BASE / tag, Path(pair.REMOTE) / tag)
    apps = tuple(p / APP for p in roots)
    require(not roots[0].exists() and pair.ps(f'Test-Path -LiteralPath {quote(roots[1].as_posix())}', remote=True) == 'False',
            '隔离路径已存在')
    with socket.socket() as port_picker:
        port_picker.bind((pair.HOST, 0))
        local_port = port_picker.getsockname()[1]
    remote_port = int(pair.ps(f"$l=[Net.Sockets.TcpListener]::new([Net.IPAddress]::Parse('{pair.PEER}'),0); "
                              'try {$l.Start(); $l.LocalEndpoint.Port} finally {$l.Stop()}', remote=True))
    info = dict(tag=tag, local=str(apps[0]), remote=apps[1].as_posix(), port=local_port, remote_port=remote_port,
                peer_name=pair.PEER_NAME, peer_ip=pair.PEER, archive_sha256=archive_hash)
    print(json.dumps(info), flush=True)  # Emit recovery metadata before modifying either machine.
    print(f'被控端 {machines[host_index]} → 主控端 {machines[controller_index]}（仅合成音）', flush=True)

    def signal(side, name):
        flag = apps[side] / (name + '.flag')
        if side:
            pair.ps(f'New-Item -ItemType File -Path {quote(flag.as_posix())} | Out-Null', remote=True)
        else:
            flag.touch(exist_ok=False)

    logs = ('', '')
    try:
        with scratch() as name:
            tmp = Path(name)
            subset = tmp / 'audio-candidate.zip'
            make_subset(archive, subset)
            creds = (tmp / 'local-id', tmp / 'peer-id')
            for d in creds:
                d.mkdir()
            fixture_configs(creds, (pair.HOST, pair.PEER), (local_port, remote_port), tmp)
            launch = [stage_side(pair, info, side, subset, HELPER, archive_hash, creds[side], roles[side], host_side, windowed)
                      for side in (False, True)]
        # No packets are sent until both workers announce their isolated listeners.
        for side in (False, True):
            start_side(pair, info, side, launch[side])
        stages = [
            (('QA_READY host', 'QA_READY controller'), controller_index, 'start', '两端专用监听就绪'),
            (('REQUEST ', 'QA_NO_LEASE'), controller_index, 'pending', '未授权附件拒绝，已进入待批'),
            (('', 'QA_REJECT_READY'), host_index, 'reject', '待批附件拒绝，执行拒绝申请'),
            (('QA_REAPED host 0', 'QA_REAPED controller 0'), controller_index, 'host-closed-0', '拒绝申请，两端音频进程启动计数为零'),
            (('', 'QA_HOST_REVOKE_READY'), host_index, 'revoke', '申请批准：实时 Opus、增益/静音读回通过，开始被控端撤权'),
            (('QA_REAPED host 1', 'QA_REAPED controller 1'), controller_index, 'host-closed-1', '申请轮：两端子进程退出'),
            (('QA_REAPED host 2', 'QA_REAPED controller 2'), controller_index, 'host-closed-2', '密码轮：实时 Opus、增益/静音和主控端结束通过'),
            (('', 'QA_CONTROLLER_READY_TO_STOP'), host_index, 'stop', '撤权令牌和换代令牌拒绝'),
        ]
        end = time.monotonic() + 150
        emitted = [0, 0]
        index = 0
        while time.monotonic() < end:
            local = apps[0] / 'qa-audio-result.log'
            remote = (apps[1] / 'qa-audio-result.log').as_posix()
            logs = (local.read_text(encoding='utf-8', errors='replace') if local.is_file() else '',
                    pair.ps(read_log_command(remote), remote=True))
            for side, log in enumerate(logs):
                lines = log.splitlines()
                new = lines[emitted[side]:]
                for line in new:
                    print(f'[{machines[side]}] {line}', flush=True)
                emitted[side] = len(lines)
                require('QA_FAIL' not in log, f'{machines[side]} 夹具失败，查本轮日志')
            while index < len(stages):
                (h, c), side, flag, msg = stages[index]
                if h not in logs[host_index] or c not in logs[controller_index]:
                    break
                signal(side, flag)
                print('通过：' + msg, flush=True)
                index += 1
            if index == len(stages) and 'QA_DONE host' in logs[host_index] and 'QA_DONE controller' in logs[controller_index]:
                break
            time.sleep(.2)
        else:
            raise TimeoutError('到时仍无两端终态；检查计划任务结果、活动音频会话和失败日志')
    finally:
        verify_cleanup(info, recover)
    print('通过：跨机合成音及授权生命周期；双机隔离资源为零', flush=True)


def verify_cleanup(info, recover):
    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(max_workers=2) as pool:
        def remove(side):
            for _ in range(3):
                try:
                    return recover(side, info)
                except (RuntimeError, subprocess.SubprocessError) as problem:
                    last = problem
                    time.sleep(.5)
            raise last

        futures = [pool.submit(remove, s) for s in (False, True)]
        clean = []
        for label, future in zip(('xj-f', info['peer_name']), futures):
            try:
                observed = future.result()
                clean.append(observed == CLEAN)
                print('清理回读', label, observed, flush=True)
            except Exception as error:
                print('清理回读失败', label, type(error).__name__, str(error), flush=True)
        require(clean == [True, True], '清理未证实：按本轮日志用 --recover 精确回收')


def main():
    parser = argparse.ArgumentParser(description='统一候选：隔离跨机音频验收（默认不运行）')
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument('--preflight', action='store_true')
    action.add_argument('--run', action='store_true')
    action.add_argument('--recover', type=Path, metavar='RUN_LOG')
    action.add_argument('--worker', nargs=2, help=argparse.SUPPRESS)
    action.add_argument('--check-config', type=Path, help=argparse.SUPPRESS)
    parser.add_argument('--peer-ip', help='所选对端已核实的当前 LAN 地址')
    parser.add_argument('--peer-name', choices=('126k-47lp', 'ai9h365-880m'), help='明确选择音频试验机')
    parser.add_argument('--host-side', choices=('local', 'peer'), help='被控端：local=xj-f / peer=所选对端')
    parser.add_argument('--archive', type=Path, default=ARCHIVE)
    parser.add_argument('--windowed', action='store_true', help='合成窗标记驱动两个真实播放会话并只读核对相互隔离')
    args = parser.parse_args()
    if args.worker:
        root = Path(__file__).resolve().parent
        with (root / 'qa-audio-result.log').open('x', encoding='utf-8', buffering=1) as out, contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            try:
                role, host_side = args.worker
                require(role in ('host', 'controller') and host_side in ('local', 'peer') and
                        re.fullmatch('lan-[0-9a-f]{8}', root.parent.name) and root.name == APP,
                        '不是本轮专用目录或角色无效')
                asyncio.run(worker(root, role, host_side, args.windowed))
            except Exception as error:
                # Do not print config, wire traffic, credentials or token bytes.
                print('QA_FAIL', type(error).__name__, str(error).split(chr(10))[0], flush=True)
                return 1
        return 0
    if args.check_config:
        check_config(args.check_config)
        return 0
    if args.recover:
        info = next(json.loads(line) for line in args.recover.read_text(encoding='utf-8-sig').splitlines()
                    if line.startswith('{"tag": "lan-'))
        name = info.get('peer_name')
        require(name in ('126k-47lp', 'ai9h365-880m') and args.peer_name in (None, name),
                '拒绝清理不属于指定对端的旧轮次')
        setup_peer(args.peer_ip or info['peer_ip'], name)
        from clean_pair_trial import recover
        verify_cleanup(info, recover)
        return 0
    archive = args.archive.resolve(strict=True)
    require(archive.parent == HERE / 'out' and archive.name.startswith('RemoteClientLanTrial-') and archive.suffix == '.zip',
            '只能选择 out 下明确指定的候选归档')
    if args.preflight:
        preflight(archive)
    else:
        if not (args.peer_ip and args.host_side):
            parser.error('--run 必须同时指定 --peer-ip 与 --host-side')
        run_pair(setup_peer(args.peer_ip, args.peer_name or '126k-47lp'), archive, args.host_side, args.windowed)
    return 0


if __name__ == '__main__':
    if hasattr(sys.stdout, 'reconfigure'):
        sys.stdout.reconfigure(encoding='utf-8')
    try:
        sys.exit(main())
    except (OSError, RuntimeError, ValueError, subprocess.SubprocessError) as exc:
        print('未通过：', type(exc).__name__, str(exc), file=sys.stderr, flush=True)
        sys.exit(1)
