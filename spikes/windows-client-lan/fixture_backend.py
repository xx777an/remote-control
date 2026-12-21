"""Offline UI fixture: no sockets, credentials, or desktop input."""
import base64
import os
from pathlib import Path
from queue import Empty, Queue
import sys
from threading import Thread
import time


def numeric(config):
    """Synthetic protocol peer; no network or persistent user state."""
    events = config.with_name('events')
    inject = config.with_name('emit')
    commands = Queue()

    def read_commands():
        for raw in sys.stdin:
            commands.put(raw.split())
        commands.put(['QUIT'])

    Thread(target=read_commands, daemon=True).start()
    pin_file = config.with_name('local-pin')
    print('READY', pin_file.read_text() if pin_file.exists() else '1' * 64, flush=True)
    while True:
        try:
            command = commands.get(timeout=.01)
        except Empty:
            command = None
        if command:
            op = command[0]
            if op == 'QUIT':
                return
            with events.open('a', encoding='ascii') as log:
                if op == 'PASSWORD':
                    print(op, 'disabled' if command[2] == '-' else 'enabled', file=log)
                elif op == 'CONNECT':
                    # Fixture values are synthetic; never write any password to the trace.
                    print(op, *command[1:3], 'approval' if command[3] == '-' else 'password', *command[4:], file=log)
                else:
                    print(*command, file=log)
            if op == 'PASSWORD' and not config.with_name('hold-password-ack').exists():
                print('PASSWORD_APPLIED', command[1], int(command[2] != '-'), flush=True)
        if inject.exists():
            lines = inject.read_text(encoding='ascii').splitlines()
            inject.unlink()
            for line in lines:
                print(line, flush=True)


config = Path(sys.argv[1])
assert len(sys.argv) == 2
if config.read_text() == 'numeric':
    numeric(config)
    raise SystemExit(0)
assert config.read_text() == 'offline'
trace = config.with_name('events')
control = os.environ.get('RTC_LAN_AUDIO_CONTROLS')
if control:
    config.with_name('backend-audio-path').write_text(control, encoding='utf-8')
mailbox = os.environ.get('RTC_LAN_DROP_MAILBOX')
if mailbox:
    config.with_name('backend-drop-path').write_text(mailbox, encoding='utf-8')
approval = False
disabled = False
label = base64.b64encode('测试工作站'.encode('utf-8')).decode('ascii')
peer_label = base64.b64encode('接入工作站'.encode('utf-8')).decode('ascii')
print('READY', '1' * 64, flush=True)
for raw in sys.stdin:
    command = raw.split()
    if not command:
        continue
    op = command[0]
    with trace.open('a') as log:
        print(op, file=log)
    if op == 'CONNECT':
        assert len(command) == 3
        if command[1] == '310000002' and command[2] in ('654321', '-'):
            print('VIEW 41001 41002 41003', '310000002', '2' * 64, label, flush=True)
        elif command[1] == '310000004' and command[2] == '-':
            print('VIEW 41001 41002 41003', flush=True)
            for _ in range(100):
                if config.with_name('viewer.started').exists():
                    break
                time.sleep(.03)
            config.with_name('crash').write_text(str(os.getpid()))
            sys.exit(3)
        elif command[1] == '310000003':
            print('VIEW invalid 41002 41003', flush=True)
        else:
            print('ERROR NOT_ADMITTED', flush=True)
            print('CLOSED', flush=True)
    elif op == 'PASSWORD':
        assert len(command) == 2
        value = command[1]
        assert value == '-' or (len(value) == 6 and value.isascii() and value.isdigit())
        if value == '-' and not disabled and not config.with_name('late-approval').exists():
            approval = True
            print('REQUEST 310000002', flush=True)
        disabled = value == '-'
    elif op == 'ACCEPT':
        assert command == ['ACCEPT'] and approval and disabled
        approval = False
        print('HOST', '310000003', '3' * 64, peer_label, flush=True)
    elif op in ('REJECT', 'END'):
        assert len(command) == 1
        print('CLOSED', flush=True)
        if op == 'REJECT' and disabled and approval:
            print('REQUEST 310000003', flush=True)
        if op == 'END' and config.with_name('late-approval').exists():
            print('ERROR NO_REQUEST', flush=True)
    elif command == ['QUIT']:
        config.with_name('quit').write_text(str(os.getpid()))
        break
    else:
        raise AssertionError('unexpected command')
