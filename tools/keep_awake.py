import ctypes, time, sys
k = ctypes.windll.kernel32
u = ctypes.windll.user32
ES_CONTINUOUS, ES_SYSTEM, ES_DISPLAY = 0x80000000, 0x00000001, 0x00000002
u.mouse_event(0x0001, 1, 0, 0, 0)          # nudge the cursor so the session counts as active
k.SetThreadExecutionState(ES_CONTINUOUS | ES_SYSTEM | ES_DISPLAY)
secs = float(sys.argv[1]) if len(sys.argv) > 1 else 300
end = time.time() + secs
while time.time() < end:
    k.SetThreadExecutionState(ES_CONTINUOUS | ES_SYSTEM | ES_DISPLAY)
    time.sleep(20)
print('keepawake done')
