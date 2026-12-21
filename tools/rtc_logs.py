"""Always-on diagnostic logs for the remote-control stack.

Logging is a product feature, not a debugging leftover: when a session shows an
empty window or the pointer lands on the other display, the session is often gone
by the time anyone looks, and the per-session workspace is deleted with it.

Every component writes to %LOCALAPPDATA%\\HermesRemote\\logs\\<name>.log. Files are
appended, rotated at 4 MB, and kept for 7 days.
"""
import os
import time

MAX_BYTES = 4 * 1024 * 1024
KEEP_DAYS = 7

_ready = False


def log_dir():
    base = os.environ.get('LOCALAPPDATA') or os.path.expanduser('~')
    path = os.path.join(base, 'HermesRemote', 'logs')
    os.makedirs(path, exist_ok=True)
    return path


def path(name):
    return os.path.join(log_dir(), '%s.log' % name)


def _rotate(target):
    try:
        if os.path.getsize(target) < MAX_BYTES:
            return
        stamp = time.strftime('%Y%m%d-%H%M%S')
        os.replace(target, target[:-4] + '-' + stamp + '.log')
        cutoff = time.time() - KEEP_DAYS * 86400
        folder = os.path.dirname(target)
        for entry in os.listdir(folder):
            full = os.path.join(folder, entry)
            try:
                if entry.endswith('.log') and os.path.getmtime(full) < cutoff:
                    os.remove(full)
            except OSError:
                pass
    except OSError:
        pass


def log(name, message):
    """Append one timestamped line. Never raises: logging must not break a session."""
    try:
        target = path(name)
        _rotate(target)
        with open(target, 'a', encoding='utf-8') as handle:
            handle.write(time.strftime('%Y-%m-%d %H:%M:%S ') + message.rstrip('\r\n') + '\n')
        return True
    except OSError:
        return False
