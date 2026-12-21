"""Synthetic-only guest-to-host transport check. Never paints or saves data."""
import socket
import sys
from time import monotonic
from uuid import UUID
from vm_frame import SIZE, receive

loopback = sys.argv[1:2] == ['--loopback']
vm, service = (str(UUID(value)) for value in sys.argv[2 if loopback else 1:])
expected = bytes((i * 31 + 7) % 251 for i in range(SIZE))
with socket.socket(socket.AF_HYPERV, socket.SOCK_STREAM, socket.HV_PROTOCOL_RAW) as listen:
    listen.bind((socket.HV_GUID_LOOPBACK if loopback else socket.HV_GUID_CHILDREN, service))
    listen.listen(1)
    print('HV_FIXTURE_READY', flush=True)
    deadline = monotonic() + 300
    while (remaining := deadline - monotonic()) > 0:
        listen.settimeout(remaining)
        try:
            peer, address = listen.accept()
        except TimeoutError:
            break
        with peer:
            if UUID(address[0]) != UUID(vm):
                continue
            frame = receive(peer, min(6, remaining))
            try:
                if frame != expected:
                    raise ValueError('synthetic fixture byte mismatch')
                print('HV_GUEST_FIXTURE_PASS', flush=True)
                from vm_preview import display
                display(frame, fixture=True)
                print('HV_GUEST_TO_HOST_PREVIEW_PASS', flush=True)
                sys.exit(0)
            finally:
                frame[:] = bytes(SIZE)
raise SystemExit('HV_FIXTURE_TIMEOUT')
