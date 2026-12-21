"""Game-mode trial: same LAN harness, but the primary screen and no fixture window.

The viewer opens on '#game', which starts in relative (client-cursor) mouse mode:
pointer lock, per-frame summed deltas, F10/F11 sensitivity, F9 back to desktop mode.
Nothing here touches the virtual display, so the guest can play on the physical screen.
"""
from pathlib import Path
import subprocess as s, sys, os
p = Path(__file__).resolve().parent
sys.path[:0] = [str(p.parents[1] / 'tools'), str(p.parent / '005-video')]
from wake_probe import wake_display

wake_display()
print(f"game trial on {p.name}, peer={os.environ.get('S32_PEER', '147')}, seconds={os.environ.get('S32_SECONDS', '120')}", flush=True)
s.run([sys.executable, str(p / 'immediate_peer.py')],
      env=dict(os.environ, S32_GAME='1', S32_DESK_OFFSET='0',
               S32_SECONDS=os.environ.get('S32_SECONDS', '120'),
               S32_INPUT_SECONDS=os.environ.get('S32_INPUT_SECONDS', '120'),
               S32_IDLE_KEEPALIVE=os.environ.get('S32_IDLE_KEEPALIVE', '0'), S32_TIMING=os.environ.get('S32_TIMING', '0'),
               S32_KBPS=os.environ.get('S32_KBPS', '20000'),
               S32_KBPS_CEIL=os.environ.get('S32_KBPS_CEIL', '25000'),
               S32_FPS=os.environ.get('S32_FPS', '144'),
               S32_ASYNC_DEPTH=os.environ.get('S32_ASYNC_DEPTH', '1')),
      check=True, timeout=int(os.environ.get('S32_TIMEOUT', '900')))
