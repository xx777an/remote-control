"""One authorized frame over the offline Hyper-V link, never written to disk."""
import base64
import socket
import sys
from pathlib import Path
from time import monotonic
from uuid import UUID
from vm_frame import receive
from vm_preview import display


def preview(vm, service, proof, *, loopback=False, seconds=300):
    if len(proof) != 32:
        raise ValueError('invalid proof size')
    family = (socket.AF_HYPERV, socket.SOCK_STREAM, socket.HV_PROTOCOL_RAW)
    with socket.socket(*family) as listener:
        listener.bind((socket.HV_GUID_LOOPBACK if loopback else socket.HV_GUID_CHILDREN, str(service)))
        listener.listen(1)
        print('PRELOGIN_RECEIVER_READY', flush=True)
        deadline = monotonic() + seconds
        while (left := deadline - monotonic()) > 0:
            listener.settimeout(left)
            try:
                peer, address = listener.accept()
            except TimeoutError:
                break
            with peer:
                if UUID(address[0]) != vm:
                    continue
                left = deadline - monotonic()
                if left <= 0:
                    break
                peer.settimeout(min(4, left))
                peer.sendall(proof)
                frame = receive(peer, min(6, deadline - monotonic()))
            listener.close()
            try:
                if not any(frame[0::4]) and not any(frame[1::4]) and not any(frame[2::4]):
                    raise ValueError('black frame rejected')
                print('PRELOGIN_FRAME_RECEIVED', flush=True)
                display(frame, fixture=loopback)
                print('PRELOGIN_PREVIEW_COMPLETE', flush=True)
                return
            finally:
                frame[:] = bytes(len(frame))
    raise TimeoutError('prelogin frame not received')


if __name__ == '__main__':
    if len(sys.argv) != 3 or socket.gethostname().lower() != 'xj-f':
        raise SystemExit('host guard')
    v = UUID(sys.argv[1]); path = Path(sys.argv[2]); sid, key = path.read_text(encoding='ascii').splitlines()
    preview(v, UUID(sid), base64.b64decode(key, validate=True))
