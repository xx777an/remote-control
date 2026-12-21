"""Real SendInput acceptance against a throwaway Tk target window (one click, one fixed text)."""
import sys
import time
import tkinter as tk
from uuid import uuid4

from real_input import GuardedInput, claim_foreground


def build(title):
    root = tk.Tk()
    root.title(title)
    root.geometry('360x200+120+120')
    entry = tk.Entry(root, width=40)
    entry.pack(pady=30)
    seen = {'clicks': [], 'keys': []}
    root.bind('<Button-1>', lambda event: seen['clicks'].append((event.x, event.y)))
    entry.bind('<KeyRelease>', lambda event: seen['keys'].append(event.char))
    root.deiconify()
    root.lift()
    root.attributes('-topmost', True)
    root.focus_force()
    entry.focus_set()
    frame = int(root.wm_frame(), 16)
    for _ in range(40):
        root.update()
        if claim_foreground(frame) and title in GuardedInput(title).foreground_title()[1]:
            break
        time.sleep(0.05)
    root.update()
    return root, entry, seen


def main():
    title = '远控输入靶窗-' + uuid4().hex[:6]
    root, entry, seen = build(title)
    results = []
    try:
        guard = GuardedInput(title, click_point=(60, 40))
        guard.click()
        for _ in range(20):
            root.update()
            time.sleep(0.05)
        assert seen['clicks'], 'no click reached the target window'
        results.append(f'CLICK_AT {seen["clicks"][0]}')

        guard.type_sample()
        for _ in range(40):
            root.update()
            time.sleep(0.05)
        value = entry.get()
        assert value == guard.SAMPLE, f'entry holds {value!r}'
        results.append(f'TEXT_OK {value}')
        guard.finish()
        try:
            guard.click()
            raise AssertionError('second injection was allowed')
        except PermissionError as error:
            results.append(f'SINGLE_SHOT {error}')

        stranger = GuardedInput('不会存在的窗口-' + uuid4().hex[:6], click_point=(10, 10))
        try:
            stranger.click()
            raise AssertionError('guard accepted an unrelated foreground window')
        except PermissionError as error:
            results.append(f'GUARD_OK {error}')
    finally:
        root.destroy()
    print('\n'.join(results))
    print('REAL_INPUT_PASS')


if __name__ == '__main__':
    if sys.argv[1:] != ['--authorized-fixture-input'] or not __debug__:
        raise SystemExit('requires --authorized-fixture-input')
    main()
