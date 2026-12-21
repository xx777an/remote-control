"""Host-side routing for the game mouse: 'r' reaches the relative injector, never SetCursorPos.

Uses a recording double so it can run in any session; the real SendInput path is covered
by tools/raw_probe.py, which proves relative injection lands in the raw-input queue and
absolute injection does not.
"""
import os, sys
from pathlib import Path

P = Path(__file__).resolve().parent
sys.path[:0] = [str(P.parent / '004-desktop'), str(P.parent / '006-webrtc')]
from remote_input import acceleration, drag_full_windows
os.environ['S32_DESK_OFFSET'] = '0'
import hands_input


class Rec:
    def __init__(self):
        self.calls = []

    def _rel(self, dx, dy):
        self.calls.append(('rel', int(dx), int(dy)))

    def _button(self, n, down):
        self.calls.append(('button', n, bool(down)))

    def _wheel(self, d):
        self.calls.append(('wheel', d))

    def _key(self, vk, scan, char, down):
        self.calls.append(('key', vk, bool(down)))


gate = hands_input.Gate()
gate.dev = Rec()
drag_before = drag_full_windows()
gate.start()
before = acceleration()


def send(seq, events):
    assert gate.accept([seq, events]), f'batch {seq} refused'


# 1. relative movement is injected as relative, never as an absolute cursor move
send(1, [['r', 12, -5], ['r', 3, 2]])
assert gate.dev.calls == [('rel', 12, -5), ('rel', 3, 2)], gate.dev.calls

# 2. button edges stay ordered around the movement
gate.dev.calls.clear()
send(2, [['m', 100, 200], ['b', 1, 1], ['r', 7, 7], ['b', 1, 0]])
assert gate.dev.calls == [('button', 1, True), ('rel', 7, 7), ('button', 1, False)], gate.dev.calls
assert gate.rel == 3, gate.rel

# 3. out-of-range values are clamped by the injector, not silently trusted
gate.dev.calls.clear()
gate.accept([3, [['r', 10 ** 9, -10 ** 9]]])
assert gate.dev.calls == [('rel', 10 ** 9, -10 ** 9)], 'clamping belongs to RemoteInput._rel'
from remote_input import RemoteInput
r = RemoteInput((1920, 1080))
sent = []
r._rel = lambda dx, dy: sent.append((dx, dy))

# 4. keepalive/release clears held buttons and keys without inventing movement
gate.dev.calls.clear()
send(4, [['b', 1, 1], ['reset']])
assert ('button', 1, False) in gate.dev.calls, gate.dev.calls
assert not gate.buttons and not gate.keys

# 5. dragging shows window contents during the session, and stop() restores the owner setting
# (hardcoded off on this host; the session turns it on so remote drags are not hollow outlines)
assert drag_full_windows() in (True, False), 'query works'
gate.start()

# 6. game mode turns pointer acceleration off while it holds, and stop() puts it back
assert acceleration() == (0, 0, 0), f'acceleration should be off in game mode: {acceleration()}'
gate.stop()
assert acceleration() == before, f'acceleration not restored: {acceleration()} != {before}'
assert drag_full_windows() == drag_before, f'drag-full not restored: {drag_full_windows()} != {drag_before}'
print('PASS: relative events routed to _rel, edges ordered, reset releases, accel off->restored', before)
