"""TLS gateway for the native Android controller.

Protocol (one TCP/TLS connection per channel):
  client -> LOGIN <device_code> <6-digit-password>\n
  server -> {"ok":true,"token":"...","device":"..."}\n
  client -> STREAM <token>\n     then receives raw H264 AUs in the same
           20-byte-stamped format that native_stream /live emits:
           <I len|0x80000000> <Q pts> <Q cap_us> <Q queue_us> + AnnexB AU
  client -> QUALITY <token> <output> get|auto|original|ultra|hd|low|fps <n>|adapt <kbps>|phone <w> <h>|host|custom <Mbps>|mode <w> <h> <Hz>|scale <pct>\n
  client -> INPUT <token>\n      then sends input_server line commands
           (p nx ny, b btn d/u, k vk d/u, w steps)

The gateway reuses the host's SYSTEM service password (DPAPI machine scope) and
starts the same ManagedEngine used by the Windows host.  Only the first LAN
milestone: no LAN discovery/relay yet; the TCP port is meant for private LAN or
an explicitly forwarded port.
"""
import argparse
import asyncio
import base64
import json
import os
import secrets
import re
import socket
import sys
import time
from contextlib import suppress

import win32crypt


def load_service(path):
    cfg = json.loads(open(path, encoding='utf-8').read())
    pwd = None
    if cfg.get('password_enabled', True):
        raw = base64.b64decode(cfg['password_dpapi'])
        _d, data = win32crypt.CryptUnprotectData(raw, None, None, None, 4)
        pwd = data if isinstance(data, str) else data.decode('ascii')
    return cfg, pwd


def input_desktop_name():
    try:
        import ctypes
        u = ctypes.windll.user32
        h = u.OpenInputDesktop(0, False, 0x0001)
        if not h:
            return ''
        try:
            buf = ctypes.create_unicode_buffer(256)
            need = ctypes.c_ulong()
            if not u.GetUserObjectInformationW(h, 2, buf, ctypes.sizeof(buf), ctypes.byref(need)):
                return ''
            return buf.value
        finally:
            u.CloseDesktop(h)
    except Exception:
        return ''


def use_gdi_capture():
    """GDI on Winlogon/secure desktop or non-console service sessions; DXGI otherwise."""
    try:
        import ctypes
        k = ctypes.windll.kernel32
        sid = ctypes.c_ulong()
        if not k.ProcessIdToSessionId(os.getpid(), ctypes.byref(sid)):
            return True
        active = k.WTSGetActiveConsoleSessionId()
        if active == 0xFFFFFFFF or sid.value != active:
            return True
        name = input_desktop_name()
        return name != 'Default'
    except Exception:
        return True


def log(log_path, msg):
    try:
        with open(log_path, 'a', encoding='utf-8') as f:
            f.write('%s %s\n' % (time.strftime('%Y-%m-%d %H:%M:%S'), msg))
    except OSError:
        pass


def mobile_ticket(secret, code, role, now=None):
    import hmac, secrets
    tag = '%d.%s' % (int(time.time() if now is None else now), secrets.token_hex(12))
    msg = ('rtc-mobile-1:%s:%s:%s' % (role, code, tag)).encode('ascii')
    return tag + '.' + hmac.digest(secret, msg, 'sha256').hex()


import hmac, struct, ipaddress
try:
    import rtc_server_config as _server_cfg_mod
    _SERVER_CFG = _server_cfg_mod.cached_config()
except Exception:
    _SERVER_CFG = {}


def _mobile_relay_from_config():
    env = os.environ.get('RTC_RELAY_ENDPOINTS', '').strip()
    entries = [x.strip() for x in env.split(',') if x.strip()] if env else []
    entries += [str(x) for x in (_SERVER_CFG.get('relay') or [])]
    for item in entries:
        host, _, port = item.rpartition(':')
        if host and port.isdigit():
            return host.strip('[]'), int(port)
    return None


MOBILE_RELAY = _mobile_relay_from_config()


def mobile_endpoint(secret, body):
    if not secret or len(body)!=42 or body[:4]!=b'MB45': return None
    if not hmac.compare_digest(body[-16:],hmac.digest(secret,body[:-16],'sha256')[:16]): return None
    port,stamp = struct.unpack('!HI',body[20:26])
    ip = ipaddress.IPv4Address(body[16:20])
    if port<1024 or abs(time.time()-stamp)>25 or ip.is_multicast or ip.is_unspecified or ip.is_loopback: return None
    return str(ip),port


class Attempts:
    def __init__(self): self.times=[]
    def failed(self, now): self.times=(self.times+[now])[-15:]
    def blocked(self, now):
        return sum(t>now-90 for t in self.times)>=5 or sum(t>now-900 for t in self.times)>=15


class FastVideo:
    # TLS carries sequencing and bounded recovery. UDP never carries input or credentials.
    def __init__(self, sock, peer, key, writer):
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM
        self.cipher=AESGCM(key)
        self.sock,self.peer,self.writer=sock,peer,writer
        self.seq=0
        self.pending={}
        self.buffered=0
        self.lock=asyncio.Lock()

    def tcp(self,seq,data):
        self.writer.write(struct.pack('!II',seq,len(data))+data)

    def close(self):
        if self.sock is not None: self.sock.close()
        self.sock=None
        self.pending.clear()
        self.buffered=0

    async def repair(self,first):
        async with self.lock:
            if self.sock is None: return
            if first not in self.pending: raise ConnectionError('invalid resume point')
            for seq,data in self.pending.items():
                if seq>=first: self.tcp(seq,data)
            self.close()
            await self.writer.drain()

    async def resend_udp(self,num):
        async with self.lock:
            if self.sock is None: return
            data=self.pending.get(num)
            if not data: return
            for off in range(0,len(data),1152):
                nonce=struct.pack('!III',num,off,len(data))
                packet=nonce+self.cipher.encrypt(nonce,data[off:off+1152],None)
                try: self.sock.sendto(packet,self.peer)
                except OSError: return
                if (off//1152)%24==23: await asyncio.sleep(0)

    async def feedback(self,reader):
        while True:
            op,num=struct.unpack('!BI',await reader.readexactly(5))
            if op==1:
                await self.repair(num)
                return
            if op==3:
                await self.resend_udp(num)
                continue
            if op!=0 or num>self.seq: raise ConnectionError('bad feedback')
            async with self.lock:
                while self.pending:
                    first=next(iter(self.pending))
                    if first>num: break
                    self.buffered-=len(self.pending.pop(first))

    async def send(self,data):
        if self.sock is not None and (len(self.pending)>=96 or self.buffered+len(data)>6*1024*1024):
            if self.pending: await self.repair(next(iter(self.pending)))
            else: self.close()
        async with self.lock:
            self.seq+=1
            if self.sock is None:
                self.tcp(self.seq,data)
            else:
                self.pending[self.seq]=data
                self.buffered+=len(data)
                parity=None
                if len(data)>6*1152:
                    parity=bytearray(1152)
                    for off in range(0,len(data),1152):
                        chunk=data[off:off+1152]
                        for j,b in enumerate(chunk):
                            parity[j]^=b
                for off in range(0,len(data),1152):
                    nonce=struct.pack('!III',self.seq,off,len(data))
                    packet=nonce+self.cipher.encrypt(nonce,data[off:off+1152],None)
                    try: self.sock.sendto(packet,self.peer)
                    except OSError: break  # receiver requests replay over TLS
                    if (off//1152)%24==23: await asyncio.sleep(0)
                if parity is not None and self.sock is not None:
                    nonce=struct.pack('!III',self.seq,0xFFFFFFFF,len(data))
                    packet=nonce+self.cipher.encrypt(nonce,bytes(parity),None)
                    try: self.sock.sendto(packet,self.peer)
                    except OSError: pass
                self.writer.write(struct.pack('!II',self.seq,0))
            await self.writer.drain()


def wake_login_fields():
    try:
        import rtc_wake
        mac = rtc_wake.local_mac()
        if mac:
            return {'wake_mac': mac, 'wake_token': rtc_wake.wake_token()}
    except Exception:
        pass
    return {}


class Gateway:
    def __init__(self, args):
        self.args = args
        self.cfg, self.password = load_service(args.service_json)
        self.code = str(self.cfg.get('device_code') or '')
        self.app_root = os.path.abspath(args.app_root)
        self.tokens = {}
        self.file_sessions = {}
        self.prefs = {}
        self.cursor_port = None
        self.engine_config = None
        self.engine = None
        self.engine_lock = asyncio.Lock()
        self.display_lock = asyncio.Lock()
        self.http_port = None
        self.keys_port = None
        self.current_output = None
        self.approve_lock = None
        self.attempts=Attempts()
        self.next_request=0
        self.mobile_key=None
        self.reverse_tasks=set()
        self.active_clients = 0
        self.idle_task = None
        self.session_opts = {}
        self.privacy = None
        self.privacy_token = None
        self.privacy_lock = asyncio.Lock()

    async def http_get(self, port, path):
        r, w = await asyncio.open_connection('127.0.0.1', port)
        try:
            w.write(('GET %s HTTP/1.1\r\nHost: 127.0.0.1\r\nConnection: close\r\n\r\n' % path).encode())
            await w.drain()
            raw = await asyncio.wait_for(r.read(), 35 if path.startswith(('/virtual-display', '/stream-profile')) else 5)
        finally:
            with suppress(Exception):
                w.close()
        return raw.split(b'\r\n\r\n', 1)[1] if b'\r\n\r\n' in raw else b''

    def session_begin(self):
        self.active_clients += 1
        if self.idle_task is not None and not self.idle_task.done():
            self.idle_task.cancel()
        self.idle_task = None

    def session_end(self):
        self.active_clients = max(0, self.active_clients - 1)
        if self.active_clients == 0:
            if self.idle_task is not None and not self.idle_task.done():
                self.idle_task.cancel()
            try:
                loop = asyncio.get_running_loop()
                self.idle_task = loop.create_task(self._stop_when_idle())
            except RuntimeError:
                self.idle_task = None

    async def _stop_when_idle(self):
        try:
            await asyncio.sleep(6)
        except asyncio.CancelledError:
            return
        if self.active_clients > 0:
            return
        await self.stop_engine()

    async def stop_engine(self):
        async with self.engine_lock:
            if self.active_clients > 0:
                return
            eng = self.engine
            if eng and getattr(self, 'phone_fit', None):
                # Detach only our extension. No saved physical topology is involved.
                self.idle_task = None
                with suppress(Exception):
                    await self.leave_phone(self.http_port)
                if self.active_clients > 0:
                    return
            self.engine = None
            self.http_port = None
            self.keys_port = None
            self.cursor_port = None
            if eng is not None:
                with suppress(Exception):
                    eng.close()
                log(self.args.log, 'engine stopped (idle)')

    async def ensure_engine(self, token=None):
        async with self.engine_lock:
            prefs = self.prefs.get(token or '', {'codecs': ['h264'], 'hdr_codecs': []})
            gdi = use_gdi_capture()
            codec = 'h264' if gdi else self.select_codec(prefs)
            allow_hdr = (not gdi) and codec in prefs.get('hdr_codecs', [])
            cfg = (codec, allow_hdr, gdi)
            if self.engine is not None and self.engine.healthy() and self.engine_config == cfg:
                return self.http_port, self.keys_port
            if self.engine is not None:
                with suppress(Exception):
                    self.engine.close()
                self.engine = None
                self.engine_config = None
            if self.app_root not in sys.path:
                sys.path.insert(0, self.app_root)
            if gdi:
                os.environ['RTC_HEADLESS_GDI'] = '1'
            else:
                os.environ.pop('RTC_HEADLESS_GDI', None)
            hp = False
            os.environ['yuankong_video_codec'] = codec
            os.environ['yuankong_allow_hdr'] = '1' if allow_hdr else '0'
            os.environ['yuankong_nvenc_sdr'] = '0'
            os.environ['yuankong_low_latency'] = '1'
            os.environ['yuankong_host_pointer'] = '1' if hp else '0'
            from lan_engine import ManagedEngine
            tools = os.path.join(self.app_root, 'engine', 'tools')
            encoder = os.path.join(self.app_root, 'viewer', 'vplenc-combined.exe')
            if not os.path.isfile(encoder):
                encoder = os.path.join(self.app_root, 'engine', 'vplenc-trial.exe')
            fps = int(os.environ.get('RTC_ANDROID_FPS', '60') or 60)
            kbps = int(os.environ.get('RTC_ANDROID_KBPS', '12000') or 12000)
            engine = ManagedEngine(tools, encoder, fps=fps, kbps=kbps)
            http_port, keys_port, _cursor = await engine.start()
            if hp:
                try:
                    (engine.workspace / 'pointer').write_text('1', encoding='ascii')
                except Exception:
                    pass
                asyncio.create_task(self.force_pointer_later(engine))
            self.engine = engine
            self.fps = fps
            self.rate, self.quality_kind = kbps, "custom"
            self.original_modes = {}
            self.phone_fit = None
            self.current_output = None
            self.engine_config = cfg
            self.http_port = http_port
            self.keys_port = keys_port
            self.cursor_port = _cursor
            with suppress(Exception):
                tabs = (await self.http_get(http_port, '/display-tabs')).decode('ascii', 'replace').split()
                if tabs:
                    self.current_output = int(tabs[0])
            log(self.args.log, 'engine started http=%d input=%d output=%r codec=%s hdr=%d' % (http_port, keys_port, self.current_output, codec, 1 if allow_hdr else 0))
            return http_port, keys_port

    async def force_pointer_later(self, engine):
        try:
            await asyncio.sleep(0.9)
            if self.engine is engine:
                (engine.workspace / 'pointer').write_text('1', encoding='ascii')
        except Exception:
            pass

    def issue_token(self, prefs=None):
        token = secrets.token_urlsafe(24)
        self.tokens[token] = time.time() + 12 * 3600
        self.prefs[token] = prefs or {'codecs': ['h264'], 'hdr_codecs': []}
        if len(self.prefs) > 64:
            for k in list(self.prefs)[:-64]:
                self.prefs.pop(k, None)
        return token

    def nvenc_host(self):
        if use_gdi_capture():
            return False
        sysroot = os.environ.get('SystemRoot', r'C:\Windows')
        return (os.path.exists(os.path.join(sysroot, 'System32', 'nvEncodeAPI64.dll')) or
                os.path.exists(os.path.join(sysroot, 'System32', 'amfrt64.dll')))

    def host_codecs(self):
        if use_gdi_capture():
            return ['h264']
        return ['av1', 'hevc', 'h264'] if self.nvenc_host() else ['h264']

    def select_codec(self, prefs):
        host = self.host_codecs()
        for c in (prefs or {}).get('codecs', []):
            if c in host:
                return c
        return 'h264' if 'h264' in host else host[0]

    def parse_prefs(self, tokens):
        codecs = []
        for c in (tokens[0] if tokens else 'h264').split(','):
            c = c.strip().lower()
            if c in ('av1', 'hevc', 'h264') and c not in codecs:
                codecs.append(c)
        if not codecs:
            codecs = ['h264']
        hdr = []
        if len(tokens) > 1 and tokens[1] != '-':
            for c in tokens[1].split(','):
                c = c.strip().lower()
                if c in ('av1', 'hevc', 'h264') and c not in hdr:
                    hdr.append(c)
        return {'codecs': codecs, 'hdr_codecs': hdr}

    def check_token(self, token):
        exp = self.tokens.get(token)
        if not exp or exp < time.time():
            self.tokens.pop(token, None)
            return False
        return True

    def get_name(self):
        name = 'Windows'
        try:
            if self.app_root not in sys.path:
                sys.path.insert(0, self.app_root)
            from lan_backend import device_name_bytes
            import socket
            host = (os.environ.get('COMPUTERNAME') or socket.gethostname() or 'Windows').strip() or 'Windows'
            name = device_name_bytes(host).decode('utf-8', 'replace')
        except Exception:
            with suppress(Exception):
                import socket
                name = (os.environ.get('COMPUTERNAME') or socket.gethostname() or 'Windows').strip()[:128] or 'Windows'
        return name

    def ask_approval(self, code):
        try:
            import ctypes
            from ctypes import wintypes
            session = int(ctypes.windll.kernel32.WTSGetActiveConsoleSessionId())
            if session == 0xFFFFFFFF:
                return False, 'no_session'
            title = '远控 连接申请'
            msg = '设备码 %s 请求连接这台电脑。\n\n是否接受这次申请？' % code
            wts = ctypes.windll.wtsapi32
            wts.WTSSendMessageW.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, wintypes.DWORD,
                                           wintypes.LPWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.DWORD,
                                           ctypes.POINTER(wintypes.DWORD), wintypes.BOOL]
            wts.WTSSendMessageW.restype = wintypes.BOOL
            res = wintypes.DWORD(0)
            ok = wts.WTSSendMessageW(None, session, title, len(title) * 2, msg, len(msg) * 2,
                                     0x4 | 0x20 | 0x40000 | 0x10000, 30, ctypes.byref(res), True)
            return bool(ok and res.value == 6), ('yes' if res.value == 6 else ('timeout' if res.value == 32000 else 'no'))
        except Exception as exc:
            return False, repr(exc)

    async def leave_phone(self, port):
        fit = getattr(self, 'phone_fit', None)
        if not fit:
            return True
        dest, slot, source = fit
        path = '/virtual-display?action=remove&phone=1&index=%d&output=%d' % (slot, dest)
        if not json.loads(await self.http_get(port, path)).get('ok'):
            return False
        self.phone_fit = None
        self.original_modes.pop(dest, None)
        tabs = (await self.http_get(port, '/display-tabs')).split()
        self.current_output = int(tabs[0])
        if self.current_output != source and str(source).encode() in tabs[1:]:
            reply = json.loads(await self.http_get(port, '/output?n=%d' % source))
            self.current_output = int(reply.get('output', self.current_output))
        return self.current_output == source

    async def quality(self, port, request):
        parts = request.split()
        if len(parts) < 2 or not parts[0].isdigit():
            return dict(ok=False, error='bad_request')
        out, action = int(parts[0]), parts[1:]
        tabs = (await self.http_get(port, '/display-tabs')).split()
        if not tabs or out != self.current_output or out != int(tabs[0]):
            return dict(ok=False, error='display_changed')

        async def modes():
            rows, current = [], []
            for line in (await self.http_get(port, '/display-modes')).decode('ascii', 'replace').splitlines():
                m = re.fullmatch(r'([0-9]+)x([0-9]+)@([0-9]+)( current)?', line.strip())
                if not m:
                    continue
                w, h, hz = map(int, m.groups()[:3])
                if 640 <= w <= 16384 and 480 <= h <= 16384 and 24 <= hz <= 480:
                    rows.append([w, h, hz])
                    if m[4]:
                        current = rows[-1]
            return rows, current

        async def scale_info():
            try:
                return json.loads(await self.http_get(port, '/display-scale'))
            except (ValueError, OSError, asyncio.TimeoutError):
                return {}

        rows, current = await modes()
        scale = await scale_info()
        options = [v for v in (100, 125, 150, 175, 200) if v in scale.get('options', [])]
        if current:
            self.original_modes.setdefault(out, current)
        fit = getattr(self, 'phone_fit', None)
        if action == ['host'] and fit:
            if not await self.leave_phone(port):
                return dict(ok=False, error='restore_failed')
            return await self.quality(port, '%d get' % self.current_output)
        if action[:1] == ['phone'] and len(action)==3 and all(re.fullmatch('[0-9]{3,4}', x) for x in action[1:]):
            w, h = map(int, action[1:])
            if not (640 <= w <= 4096 and 480 <= h <= 4096 and w*h <= 9000000 and not (w%2 or h%2)):
                return dict(ok=False,error='unsupported')
            if fit:
                if fit[0] != out or not current or current[:2] != [w,h]:
                    return dict(ok=False,error='already_virtual')
            elif any(m[:2]==[w,h] for m in rows):
                return dict(ok=False,error='use_physical_mode')
            else:
                path = '/virtual-display?action=create&phone=1&close_source=0&w=%d&h=%d&hz=144' % (w,h)
                result = json.loads(await self.http_get(port, path))
                if not result.get('ok') or not result.get('created') or result.get('vdd_index') is None:
                    return dict(ok=False,error='virtual_failed')
                dest = int(result['output'])
                self.phone_fit = (dest, int(result['vdd_index']), out)
                self.current_output = dest
                try:
                    r = await self.quality(port, '%d get' % dest)
                    if r.get('ok') and r['current'][:2] == [w,h]:
                        return r
                except (OSError, ValueError, asyncio.TimeoutError):
                    pass
                await self.leave_phone(port)
                return dict(ok=False,error='virtual_failed')
            action = ['get']
        kind, rate = self.quality_kind, self.rate
        fps = self.fps
        presets = dict(original=30000, ultra=14000, hd=8000, low=2000)
        if len(action) == 1 and action[0] in presets:
            kind, rate = action[0], presets[action[0]]
        elif (len(action) == 2 and action[0] == 'custom' and re.fullmatch('[0-9]{1,3}', action[1])
              and 1 <= int(action[1]) <= 300):
            kind, rate = 'custom', int(action[1]) * 1000
        elif len(action) == 2 and action[0] == 'fps' and action[1] in ('24','30','45','60','90','120','144'):
            fps = int(action[1])
        elif (kind == 'auto' and len(action) == 2 and action[0] == 'adapt'
              and re.fullmatch('[0-9]{4,5}', action[1]) and 1000 <= int(action[1]) <= 30000):
            rate = int(action[1])
        elif action == ['auto']:
            kind = 'auto'
        elif action[:1] == ['mode'] and len(action) == 4 and all(re.fullmatch('[0-9]{1,5}', x) for x in action[1:]):
            target = list(map(int, action[1:]))
            if not current or target not in rows:
                return dict(ok=False, error='unsupported')
            if target != current:
                path = '/display-mode?w=%d&h=%d&hz=%d' % tuple(target)
                if not json.loads(await self.http_get(port, path)).get('ok'):
                    return dict(ok=False, error='mode_failed')
                for _ in range(12):
                    rows, current = await modes()
                    if current == target:
                        break
                    await asyncio.sleep(.2)
                if current != target:
                    return dict(ok=False, error='mode_failed')
                scale = await scale_info()
        elif action[:1] == ['scale'] and len(action) == 2 and action[1] in map(str, options):
            target = int(action[1])
            if target != scale.get('current'):
                path = '/display-scale?pct=%d' % target
                if not json.loads(await self.http_get(port, path)).get('ok'):
                    return dict(ok=False, error='scale_failed')
                for _ in range(40):
                    await asyncio.sleep(.25)
                    scale = await scale_info()
                    if not scale.get('busy') and scale.get('current') == target:
                        break
                else:
                    return dict(ok=False, error='scale_failed')
        elif action != ['get']:
            return dict(ok=False, error='bad_request')
        base = 8000
        if current:
            w, h, _ = current
            base = max(4, min(30, int(w * h * fps * 0.065 / 1e6 + 0.5))) * 1000
        if kind == 'auto':
            if action[0] == 'adapt':
                rate = min(base, rate)
            elif action[0] != 'get' or getattr(self, 'rate_display', None) != (out, current):
                rate = base
        if fps != self.fps:
            ack = json.loads(await self.http_get(port, '/stream-profile?fps=%d&k=%d' % (fps, rate)))
            if not ack.get('ok') or ack.get('fps') != fps or ack.get('kbps') != rate:
                return dict(ok=False, error='fps_failed')
            self.fps = fps
        elif rate != self.rate:
            ack = json.loads(await self.http_get(port, '/kbps?k=%d' % rate))
            if not ack.get('ok') or ack.get('kbps') != rate:
                return dict(ok=False, error='rate_failed')
        options = [v for v in (100, 125, 150, 175, 200) if v in scale.get('options', [])]
        self.rate_display = (out, current)
        self.rate, self.quality_kind = rate, kind
        return dict(ok=True, output=out, modes=rows, current=current,
                    virtual=bool(fit and fit[0] == out), hasFit=bool(fit),
                    original=self.original_modes.get(fit[2] if fit and fit[0] == out else out, []), scale=scale.get('current', 0),
                    scales=options, rate=rate, kind=kind, fps=fps, base=base)

    async def _stop_privacy_locked(self):
        item, self.privacy = self.privacy, None
        self.privacy_token = None
        if item is not None:
            child, hr, hw = item
            if hw is not None:
                with suppress(Exception):
                    hw.close()
                with suppress(Exception):
                    await hw.wait_closed()
            if child is not None:
                await asyncio.to_thread(child.stop)
            log(self.args.log, 'privacy overlay off')

    async def start_privacy(self, token):
        async with self.privacy_lock:
            if self.privacy is not None:
                if self.privacy_token == token:
                    return
                await self._stop_privacy_locked()
            child, hr, hw = await self.open_console_channel('privacy')
            self.privacy = (child, hr, hw)
            self.privacy_token = token
            log(self.args.log, 'privacy overlay on')

    async def stop_privacy(self, token=None):
        async with self.privacy_lock:
            if token is not None and self.privacy_token != token:
                return
            await self._stop_privacy_locked()

    async def finish_session(self, token):
        await self.stop_privacy(token)
        opt = self.session_opts.pop(token, {})
        self.tokens.pop(token, None)
        if opt.get('lockon'):
            child = hr = hw = None
            try:
                child, hr, hw = await self.open_console_channel('lock')
            except Exception as exc:
                log(self.args.log, 'lock on disconnect failed ' + type(exc).__name__)
            finally:
                if hw is not None:
                    with suppress(Exception):
                        hw.close()
                    with suppress(Exception):
                        await hw.wait_closed()
                if child is not None:
                    await asyncio.to_thread(child.stop)
            log(self.args.log, 'lock on disconnect requested')

    async def open_console_channel(self, mode, extra=()):
        """Launch a console-user helper and authenticate its loopback link."""
        loop = asyncio.get_running_loop()
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.bind(('127.0.0.1', 0))
        sock.listen(1)
        sock.setblocking(False)
        port = sock.getsockname()[1]
        key = secrets.token_hex(24)
        if self.app_root not in sys.path:
            sys.path.insert(0, self.app_root)
        import rtc_mobile_console as helper
        script = os.path.join(self.app_root, 'rtc_mobile_console.py')
        try:
            child = await asyncio.to_thread(
                helper.spawn_console, script, ['--mode', mode, '--port', str(port), *extra],
                {'RTC_MOBILE_KEY': key}, self.app_root)
        except PermissionError:
            sock.close()
            raise
        except Exception as exc:
            sock.close()
            log(self.args.log, 'console helper unavailable ' + type(exc).__name__)
            raise PermissionError('console') from None
        rr = ww = None
        try:
            conn, _addr = await asyncio.wait_for(loop.sock_accept(sock), 10)
            sock.close()
            rr, ww = await asyncio.open_connection(sock=conn)
            hello = await asyncio.wait_for(rr.readline(), 5)
            if not hmac.compare_digest(hello, ('HELLO ' + key + '\n').encode('ascii')):
                raise PermissionError('console auth')
            return child, rr, ww
        except Exception:
            if ww is not None:
                with suppress(Exception):
                    ww.close()
            child.stop()
            raise
        finally:
            with suppress(Exception):
                sock.close()

    async def handle(self, reader, writer):
        peer = writer.get_extra_info('peername')
        with suppress(Exception):
            writer.get_extra_info('socket').setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        try:
            line = await asyncio.wait_for(reader.readline(), 15)
            if not line or len(line) > 2048:
                return
            text = line.decode('utf-8', 'replace').rstrip('\r\n')
            parts = text.split(' ', 2)
            op = parts[0] if parts else ''
            if op=='ROUTE' and len(parts)==2:
                await self.send_json(writer,dict(ok=parts[1]==self.code))
                return
            if op == 'LOGIN' and len(parts) >= 3:
                if self.attempts.blocked(time.monotonic()):
                    await self.send_json(writer,dict(ok=False,error='too_many'))
                    return
                code = parts[1]
                rest = parts[2].split()
                password = rest[0] if rest else ''
                ok = (code == self.code and bool(self.password) and password.isascii() and
                      secrets.compare_digest(password, self.password))
                if not ok:
                    self.attempts.failed(time.monotonic())
                    await self.send_json(writer, {'ok': False, 'error': 'code_or_password'})
                    return
                if rest[1:]==['files-v1']:
                    # Separate, short-lived capability. No control session or video engine.
                    if self.app_root not in sys.path:sys.path.insert(0,self.app_root)
                    import rtc_mobile_files as files
                    self.file_sessions={k:v for k,v in self.file_sessions.items() if v.end>time.monotonic()}
                    if len(self.file_sessions)>=32:
                        await self.send_json(writer,dict(ok=False,error='busy'));return
                    try:session=await asyncio.to_thread(files.FileSession)
                    except Exception as exc:
                        log(self.args.log,'file session unavailable '+type(exc).__name__)
                        await self.send_json(writer,dict(ok=False,error='console'));return
                    key=secrets.token_urlsafe(32);self.file_sessions[key]=session
                    if len(self.file_sessions)>32:self.file_sessions.pop(next(iter(self.file_sessions)))
                    await self.send_json(writer,dict(ok=True,files=1,token=key));return
                prefs = self.parse_prefs(rest[1:])
                token = self.issue_token(prefs)
                sel = self.select_codec(prefs)
                name = self.get_name()
                log(self.args.log, 'login ok peer=%s codec=%s prefs=%s hdr=%s' % (peer, sel, ','.join(prefs['codecs']), ','.join(prefs['hdr_codecs'])))
                reply = {'ok': True, 'token': token, 'device': name, 'code': self.code, 'codec': sel, 'hp': False}; reply.update(wake_login_fields())
                await self.send_json(writer, reply)
                # Keep login connection open as a control heartbeat channel.
                while True:
                    more = await reader.readline()
                    if not more:
                        break
                    if more.strip() == b'PING':
                        writer.write(b'PONG\n')
                        await writer.drain()
                await self.finish_session(token)
                return
            if op == 'REQUEST' and len(parts) >= 2:
                rq = parts[1].strip().split()
                code = rq[0] if rq else ''
                req_prefs = self.parse_prefs(rq[1:])
                if code != self.code:
                    await self.send_json(writer, {'ok': False, 'error': 'no_such_device'})
                    return
                if self.approve_lock is None:
                    self.approve_lock = asyncio.Lock()
                if self.approve_lock.locked() or time.monotonic()<self.next_request:
                    await self.send_json(writer,dict(ok=False,error='too_many'))
                    return
                self.next_request=time.monotonic()+60
                async with self.approve_lock:
                    log(self.args.log, 'request pending peer=%s code=%s' % (peer, code))
                    allowed, why = await asyncio.to_thread(self.ask_approval, code)
                if not allowed:
                    log(self.args.log, 'request denied why=%s' % (why,))
                    await self.send_json(writer, {'ok': False, 'error': 'rejected'})
                    return
                if rq[1:]==['files-v1']:
                    if self.app_root not in sys.path:sys.path.insert(0,self.app_root)
                    import rtc_mobile_files as files
                    try:session=await asyncio.to_thread(files.FileSession)
                    except Exception as exc:
                        log(self.args.log,'file session unavailable '+type(exc).__name__)
                        await self.send_json(writer,dict(ok=False,error='console'));return
                    key=secrets.token_urlsafe(32);self.file_sessions[key]=session
                    if len(self.file_sessions)>32:self.file_sessions.pop(next(iter(self.file_sessions)))
                    await self.send_json(writer,dict(ok=True,files=1,token=key));return
                token = self.issue_token(req_prefs)
                sel = self.select_codec(req_prefs)
                log(self.args.log, 'request approved peer=%s code=%s codec=%s' % (peer, code, sel))
                reply = {'ok': True, 'token': token, 'device': self.get_name(), 'code': self.code, 'codec': sel, 'hp': False}; reply.update(wake_login_fields())
                await self.send_json(writer, reply)
                while True:
                    more = await reader.readline()
                    if not more:
                        break
                    if more.strip() == b'PING':
                        writer.write(b'PONG\n')
                        await writer.drain()
                await self.finish_session(token)
                return
            if op=='FILES' and len(parts)==2:
                session=self.file_sessions.pop(parts[1],None)
                if not session or session.end<=time.monotonic():
                    await self.send_json(writer,dict(ok=False,error='unauthorized'));return
                import rtc_mobile_files as files
                await self.send_json(writer,dict(ok=True))
                await files.serve(reader,writer,session)
                return
            if op == 'PRIVACY' and len(parts) >= 2:
                token = parts[1].split(' ', 1)[0]
                state = parts[2] if len(parts) >= 3 else 'on'
                if not self.check_token(token):
                    await self.send_json(writer, {'ok': False, 'error': 'unauthorized'})
                    return
                if state == 'off':
                    await self.stop_privacy(token)
                    await self.send_json(writer, {'ok': True, 'privacy': 0})
                    return
                try:
                    await self.start_privacy(token)
                except PermissionError:
                    await self.send_json(writer, {'ok': False, 'error': 'console'})
                    return
                except Exception as exc:
                    log(self.args.log, 'privacy failed ' + type(exc).__name__)
                    await self.send_json(writer, {'ok': False, 'error': 'unavailable'})
                    return
                await self.send_json(writer, {'ok': True, 'privacy': 1})
                try:
                    while True:
                        data = await reader.read(64)
                        if not data:
                            break
                finally:
                    await self.stop_privacy(token)
                return
            if op == 'LOCKON' and len(parts) >= 2:
                token = parts[1].split(' ', 1)[0]
                state = parts[2] if len(parts) >= 3 else 'off'
                if not self.check_token(token):
                    await self.send_json(writer, {'ok': False, 'error': 'unauthorized'})
                    return
                opt = self.session_opts.setdefault(token, {})
                opt['lockon'] = (state == 'on')
                await self.send_json(writer, {'ok': True, 'lockon': 1 if opt['lockon'] else 0})
                log(self.args.log, 'lock on disconnect ' + ('enabled' if opt['lockon'] else 'disabled'))
                return
            if op == 'CLIP' and len(parts) >= 2:
                token = parts[1].split(' ', 1)[0]
                if not self.check_token(token):
                    await self.send_json(writer, {'ok': False, 'error': 'unauthorized'})
                    return
                child = hr = hw = None
                try:
                    child, hr, hw = await self.open_console_channel('clip')
                except PermissionError:
                    await self.send_json(writer, {'ok': False, 'error': 'console'})
                    return
                except Exception:
                    await self.send_json(writer, {'ok': False, 'error': 'unavailable'})
                    return
                await self.send_json(writer, {'ok': True, 'clip': 1})
                log(self.args.log, 'clipboard channel opened')
                try:
                    async def clip_c2h():
                        while True:
                            data = await reader.read(65536)
                            if not data:
                                return
                            hw.write(data)
                            await hw.drain()

                    async def clip_h2c():
                        while True:
                            data = await hr.read(65536)
                            if not data:
                                return
                            writer.write(data)
                            await writer.drain()

                    a = asyncio.create_task(clip_c2h())
                    b = asyncio.create_task(clip_h2c())
                    await asyncio.wait((a, b), return_when=asyncio.FIRST_COMPLETED)
                    for task in (a, b):
                        task.cancel()
                    await asyncio.gather(a, b, return_exceptions=True)
                finally:
                    if hw is not None:
                        with suppress(Exception):
                            hw.close()
                        with suppress(Exception):
                            await hw.wait_closed()
                    if child is not None:
                        await asyncio.to_thread(child.stop)
                    log(self.args.log, 'clipboard channel closed')
                return
            if op == 'AUDIO' and len(parts) >= 2:
                token = parts[1].split(' ', 1)[0]
                if not self.check_token(token):
                    await self.send_json(writer, {'ok': False, 'error': 'unauthorized'})
                    return
                child = hr = hw = None
                try:
                    child, hr, hw = await self.open_console_channel('audio')
                except PermissionError:
                    await self.send_json(writer, {'ok': False, 'error': 'console'})
                    return
                except Exception:
                    await self.send_json(writer, {'ok': False, 'error': 'unavailable'})
                    return
                await self.send_json(writer, {'ok': True, 'audio': 1})
                log(self.args.log, 'audio channel opened')
                try:
                    async def audio_c2h():
                        while True:
                            data = await reader.read(65536)
                            if not data:
                                return
                            hw.write(data)
                            await hw.drain()

                    async def audio_h2c():
                        while True:
                            data = await hr.read(65536)
                            if not data:
                                return
                            writer.write(data)
                            await writer.drain()

                    a = asyncio.create_task(audio_c2h())
                    b = asyncio.create_task(audio_h2c())
                    await asyncio.wait((a, b), return_when=asyncio.FIRST_COMPLETED)
                    for task in (a, b):
                        task.cancel()
                    await asyncio.gather(a, b, return_exceptions=True)
                finally:
                    if hw is not None:
                        with suppress(Exception):
                            hw.close()
                        with suppress(Exception):
                            await hw.wait_closed()
                    if child is not None:
                        await asyncio.to_thread(child.stop)
                    log(self.args.log, 'audio channel closed')
                return
            if op == 'CURSOR' and len(parts) >= 2:
                token = parts[1].split(' ', 1)[0]
                if not self.check_token(token):
                    return
                await self.pipe_cursor(reader, writer, token)
                return
            if op=='FAST' and len(parts)==3:
                if not self.check_token(parts[1]) or not re.fullmatch('[a-f0-9]{84}',parts[2]): return
                await self.direct_stream(reader,writer,parts[1],bytes.fromhex(parts[2]))
                return
            if op == 'STREAM' and len(parts) >= 2:
                token = parts[1].split(' ', 1)[0]
                if not self.check_token(token):
                    await self.send_json(writer, {'ok': False, 'error': 'unauthorized'})
                    return
                out = None
                if len(parts) >= 3 and parts[2].isdigit() and len(parts[2]) <= 2:
                    out = int(parts[2])
                await self.stream_video(writer, token, None, out)
                return
            if op == 'INPUT' and len(parts) >= 2:
                token = parts[1].split(' ', 1)[0]
                if not self.check_token(token):
                    await self.send_json(writer, {'ok': False, 'error': 'unauthorized'})
                    return
                await self.pipe_input(reader, writer, token)
                return
            if op in ('VERSION', 'UPDATE') and len(parts) >= 2:
                token = parts[1].split(' ', 1)[0]
                if not self.check_token(token):
                    await self.send_json(writer, {'ok': False, 'error': 'unauthorized'})
                    return
                try:
                    import rtc_remote_update as remote_update
                    result = remote_update.check() if op == 'VERSION' else remote_update.trigger_update()
                except Exception as exc:
                    result = {'ok': False, 'error': str(exc)[:160]}
                log(self.args.log, 'remote update op=%s ok=%s' % (op, result.get('ok')))
                await self.send_json(writer, result)
                return
            if op == 'POWER' and len(parts) >= 3:
                token = parts[1].split(' ', 1)[0]
                if not self.check_token(token):
                    await self.send_json(writer, {'ok': False, 'error': 'unauthorized'})
                    return
                action = parts[2].strip().split(' ')[0]
                ok = False
                detail = ''
                try:
                    if action == 'lock':
                        import ctypes
                        ok = bool(ctypes.windll.user32.LockWorkStation())
                    elif action in ('reboot', 'shutdown'):
                        import subprocess
                        subprocess.Popen(['shutdown', '/r' if action == 'reboot' else '/s', '/t', '0'],
                                         creationflags=0x08000000)
                        ok = True
                    else:
                        detail = 'bad_request'
                except Exception as exc:
                    detail = repr(exc)
                log(self.args.log, 'power action=%s ok=%s detail=%s' % (action, ok, detail))
                await self.send_json(writer, {'ok': ok, 'action': action, 'error': detail})
                return
            if op == 'QUALITY' and len(parts) == 3:
                token = parts[1]
                if not self.check_token(token):
                    await self.send_json(writer, dict(ok=False, error='unauthorized'))
                    return
                self.session_begin()
                try:
                    async with self.display_lock:
                        port, _ = await self.ensure_engine(token)
                        obj = await self.quality(port, parts[2])
                except (ValueError, OSError, asyncio.TimeoutError, RuntimeError):
                    obj = dict(ok=False, error='unavailable')
                finally:
                    self.session_end()
                await self.send_json(writer, obj)
                return
            if op == 'SWITCH' and len(parts) >= 2:
                token = parts[1].split(' ', 1)[0]
                if not self.check_token(token):
                    await self.send_json(writer, {'ok': False, 'error': 'unauthorized'})
                    return
                want = parts[2].strip().split(' ')[0] if len(parts) > 2 else 'next'
                if want != 'next' and not want.isdigit():
                    await self.send_json(writer, {'ok': False, 'error': 'bad_request'})
                    return
                obj = {'ok': False, 'error': 'bad_response'}
                self.session_begin()
                try:
                    http_port, _ = await self.ensure_engine(token)
                    async with self.display_lock:
                        if want == 'next':
                            tabs = (await self.http_get(http_port, '/display-tabs')).decode('ascii', 'replace').split()
                            outputs = [int(t) for t in tabs[1:]] if len(tabs) > 1 else [int(tabs[0])]
                            cur = self.current_output if self.current_output in outputs else outputs[0]
                            target = outputs[(outputs.index(cur) + 1) % len(outputs)]
                        else:
                            target = int(want)
                        body = await self.http_get(http_port, '/output?n=%d' % target)
                        obj = json.loads(body.decode('utf-8'))
                        if 'output' in obj:
                            obj['ok'] = True
                            self.current_output = int(obj['output'])
                finally:
                    self.session_end()
                log(self.args.log, 'switch want=%s current=%r result=%r' % (want, self.current_output, obj))
                await self.send_json(writer, obj)
                return
            if op == 'DISPLAYS' and len(parts) >= 2:
                token = parts[1].split(' ', 1)[0]
                if not self.check_token(token):
                    await self.send_json(writer, {'ok': False, 'error': 'unauthorized'})
                    return
                obj = {'ok': False, 'error': 'bad_response'}
                self.session_begin()
                try:
                    with suppress(Exception):
                        http_port, _ = await self.ensure_engine(token)
                        tabs = (await self.http_get(http_port, '/display-tabs')).decode('ascii', 'replace').split()
                        outputs = [int(t) for t in tabs[1:]] if len(tabs) > 1 else ([int(tabs[0])] if tabs else [])
                        labels = {}
                        raw = (await self.http_get(http_port, '/display-labels')).decode('utf-8', 'replace')
                        for line in raw.splitlines():
                            if '=' in line:
                                k, v = line.split('=', 1)
                                try:
                                    labels[int(k)] = v.strip()
                                except ValueError:
                                    pass
                        cur = self.current_output if self.current_output in outputs else (outputs[0] if outputs else 0)
                        displays = [{'id': o, 'name': labels.get(o) or ('显示屏%d' % (i + 1))} for i, o in enumerate(outputs)]
                        obj = {'ok': True, 'current': cur, 'displays': displays}
                finally:
                    self.session_end()
                await self.send_json(writer, obj)
                return
            await self.send_json(writer, {'ok': False, 'error': 'bad_request'})
        except (OSError, asyncio.TimeoutError, ConnectionResetError):
            pass
        except Exception as exc:
            log(self.args.log, 'handler error %r' % (exc,))
        finally:
            with suppress(Exception):
                writer.close()

    async def send_json(self, writer, obj):
        writer.write((json.dumps(obj, ensure_ascii=False) + '\n').encode('utf-8'))
        await writer.drain()

    async def direct_stream(self,reader,writer,token,proof):
        peer=mobile_endpoint(self.mobile_key,proof)
        sock=route=feedback=None
        offer=False
        try:
            if peer and MOBILE_RELAY:
                try:
                    sock=socket.socket(socket.AF_INET,socket.SOCK_DGRAM)
                    sock.setsockopt(socket.SOL_SOCKET,socket.SO_SNDBUF,2<<20)
                    sock.bind(('0.0.0.0',0));sock.setblocking(False)
                    loop=asyncio.get_running_loop()
                    hub=(await asyncio.wait_for(loop.getaddrinfo(*MOBILE_RELAY,family=socket.AF_INET,type=socket.SOCK_DGRAM),1))[0][4]
                    nonce=secrets.token_bytes(12)
                    sock.sendto(b'MB45'+nonce+bytes(26),hub)
                    resp,src=await asyncio.wait_for(loop.sock_recvfrom(sock,128),.65)
                    dest=mobile_endpoint(self.mobile_key,resp)
                    if src!=hub or not dest or resp[4:16]!=nonce: raise OSError('binding')
                    # Hairpin NAT can reflect a site address. Never induce an off-site LAN scan.
                    host=dest[0]
                    if not ipaddress.ip_address(host).is_global and ipaddress.ip_address(peer[0]).is_global: host=hub[0]
                    if not ipaddress.ip_address(peer[0]).is_global and ipaddress.ip_address(dest[0]).is_global: raise OSError('scope')
                    tag=secrets.token_bytes(24);key=secrets.token_bytes(32)
                    await self.send_json(writer,dict(ip=host,port=dest[1],key=key.hex()))
                    offer=True
                    async def knock():
                        for _ in range(12):
                            sock.sendto(b'MV45'+tag,peer)
                            await asyncio.sleep(.07)
                    k=asyncio.create_task(knock())
                    try:
                        recv=await asyncio.wait_for(reader.readline(),1.7)
                        if secrets.compare_digest(recv,b'OK '+tag.hex().encode()+b'\n'):
                            route=FastVideo(sock,peer,key,writer)
                    finally:
                        k.cancel();await asyncio.gather(k,return_exceptions=True)
                except (OSError,asyncio.TimeoutError,ImportError): pass
            if not offer: await self.send_json(writer,dict(direct=False))
            await self.send_json(writer,dict(udp=route is not None))
            if route:
                feedback=asyncio.create_task(route.feedback(reader))
                def finish(t):
                    if not t.cancelled() and t.exception() is not None: writer.close()
                feedback.add_done_callback(finish)
            await self.stream_video(writer,token,route)
        finally:
            if feedback:
                feedback.cancel();await asyncio.gather(feedback,return_exceptions=True)
            if sock: sock.close()

    async def stream_video(self, writer, token=None, route=None, output=None):
        self.session_begin()
        r = w = None
        try:
            http_port, _ = await self.ensure_engine(token)
            r, w = await asyncio.open_connection('127.0.0.1', http_port)
            with suppress(Exception):
                w.get_extra_info('socket').setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            wanted = output if output is not None else self.current_output
            if output is not None:
                with suppress(Exception):
                    await self.http_get(http_port, '/idr?n=%d' % output)
            live_path = ('/live?n=%d' % wanted) if wanted is not None else '/live'
            w.write(('GET %s HTTP/1.1\r\nHost: 127.0.0.1\r\nConnection: close\r\n\r\n' % live_path).encode())
            await w.drain()
            status = await r.readline()
            if not status:
                log(self.args.log, 'stream: empty response')
                return
            while True:
                h = await r.readline()
                if not h:
                    return
                if h in (b'\r\n', b'\n'):
                    break
            if b' 200 ' not in status:
                log(self.args.log, 'stream: bad status %r' % (status[:80],))
                return
            while True:
                size_line = await r.readline()
                if not size_line:
                    break
                size_line = size_line.strip().split(b';', 1)[0]
                try:
                    size = int(size_line, 16)
                except ValueError:
                    break
                if size == 0:
                    break
                data = await r.readexactly(size)
                await r.readexactly(2)
                if route is not None: await route.send(data)
                else:
                    writer.write(data)
                    await writer.drain()
        finally:
            with suppress(Exception):
                if w is not None:
                    w.close()
            self.session_end()

    async def pipe_input(self, reader, writer, token=None):
        self.session_begin()
        iw = None
        try:
            _, keys_port = await self.ensure_engine(token)
            ir, iw = await asyncio.open_connection('127.0.0.1', keys_port)
            with suppress(Exception):
                iw.get_extra_info('socket').setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            async def c2h():
                while True:
                    chunk = await reader.read(65536)
                    if not chunk:
                        break
                    iw.write(chunk)
                    await iw.drain()
            async def h2c():
                with suppress(Exception):
                    while await ir.read(4096):
                        pass
            await asyncio.wait([asyncio.create_task(c2h()), asyncio.create_task(h2c())], return_when=asyncio.FIRST_COMPLETED)
        finally:
            with suppress(Exception):
                if iw is not None:
                    iw.close()
            self.session_end()

    async def pipe_cursor(self, reader, writer, token):
        self.session_begin()
        try:
            await self.ensure_engine(token)
            cp = self.cursor_port
            if not cp:
                return
            closed = asyncio.Event()

            async def h2c():
                with suppress(Exception):
                    while await reader.read(1024):
                        pass
                closed.set()

            ht = asyncio.create_task(h2c())
            got = False
            while not closed.is_set():
                cr = cw = None
                try:
                    cr, cw = await asyncio.wait_for(asyncio.open_connection('127.0.0.1', cp), 1.5)
                    with suppress(Exception):
                        cw.get_extra_info('socket').setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
                except Exception:
                    await asyncio.sleep(0.25)
                    continue
                try:
                    while not closed.is_set():
                        try:
                            data = await asyncio.wait_for(cr.read(65536), 0.5)
                        except asyncio.TimeoutError:
                            if cr.at_eof():
                                break
                            continue
                        if not data:
                            break
                        got = True
                        writer.write(data)
                        await writer.drain()
                except Exception:
                    pass
                finally:
                    with suppress(Exception):
                        if cw is not None:
                            cw.close()
                if not closed.is_set():
                    await asyncio.sleep(0.15 if got else 0.3)
            ht.cancel()
        except Exception as exc:
            log(self.args.log, 'cursor error %r' % (exc,))
        finally:
            self.session_end()

    async def reverse_slot(self,ctx,delay):
        # This process is the TLS server even on the outbound transport. Only
        # a signed registration crosses the relay before the end-to-end handshake.
        await asyncio.sleep(delay)
        if not MOBILE_RELAY:
            return
        loop=asyncio.get_running_loop()
        while True:
            sock=socket.socket(socket.AF_INET,socket.SOCK_STREAM)
            sock.setblocking(False)
            sock.setsockopt(socket.IPPROTO_TCP,socket.TCP_NODELAY,1)
            started=time.monotonic()
            try:
                addr=(await loop.getaddrinfo(*MOBILE_RELAY,family=socket.AF_INET,type=socket.SOCK_STREAM))[0][4]
                await asyncio.wait_for(loop.sock_connect(sock,addr),5)
                proof=mobile_ticket(self.mobile_key,self.code,'MHOST')
                await loop.sock_sendall(sock,('MHOST '+self.code+' '+proof+'\n').encode())
                async def ready():
                    data=b''
                    while len(data)<3:
                        part=await loop.sock_recv(sock,3-len(data))
                        if not part: return False
                        data+=part
                    return data==b'GO\n'
                if await asyncio.wait_for(ready(),60):
                    task=asyncio.create_task(loop.connect_accepted_socket(
                        lambda:asyncio.StreamReaderProtocol(asyncio.StreamReader(limit=4096),self.handle),
                        sock,ssl=ctx,ssl_handshake_timeout=6))
                    sock=None
                    self.reverse_tasks.add(task)
                    task.add_done_callback(self.reverse_done)
                    continue
            except (OSError,asyncio.TimeoutError): pass
            finally:
                if sock is not None: sock.close()
            if time.monotonic()-started<5: await asyncio.sleep(5)

    def reverse_done(self,task):
        self.reverse_tasks.discard(task)
        if not task.cancelled(): task.exception()

    async def run(self):
        import ssl
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.minimum_version = ssl.TLSVersion.TLSv1_2
        ctx.load_cert_chain(self.args.cert, self.args.key)
        server = await asyncio.start_server(self.handle,self.args.host,self.args.port,ssl=ctx,ssl_handshake_timeout=6)
        v6=None
        if self.args.host=='0.0.0.0':
            with suppress(OSError):
                v6=await asyncio.start_server(self.handle,'::',self.args.port,ssl=ctx,ssl_handshake_timeout=6)
        with suppress(OSError):
            secret = os.environ.get('RTC_RELAY_SECRET', '') or str(_SERVER_CFG.get('relay_secret') or '')
            if secret:
                self.mobile_key = secret.encode('ascii')
        workers=[]
        if self.mobile_key and re.fullmatch('[0-9]{9}',self.code):
            workers=[asyncio.create_task(self.reverse_slot(ctx,i*.35)) for i in range(6)]
        log(self.args.log, 'gateway listening %s:%d' % (self.args.host, self.args.port))
        async with server:
            await server.serve_forever()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--host', default='0.0.0.0')
    ap.add_argument('--port', type=int, default=9460)
    ap.add_argument('--cert', required=True)
    ap.add_argument('--key', required=True)
    ap.add_argument('--service-json', default=r'C:\ProgramData\yuankong\service\service.json')
    ap.add_argument('--app-root', default=r'C:\rtc-numeric\RemoteClientLanTrial')
    ap.add_argument('--log', default=r'C:\ProgramData\yuankong\service\android-gateway.log')
    args = ap.parse_args()
    gw = Gateway(args)
    asyncio.run(gw.run())


if __name__ == '__main__':
    main()
