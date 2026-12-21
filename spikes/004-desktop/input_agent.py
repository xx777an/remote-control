"""Fixture window plus guarded real-input hook; all Tk work stays on the main thread."""
import json
import threading
import time
import tkinter as tk
from uuid import uuid4

from real_input import GuardedInput, claim_foreground


class InputAgent:
    def __init__(self):
        self.title = '远控输入靶窗-' + uuid4().hex[:6]
        self.root = tk.Tk()
        self.root.title(self.title)
        self.root.geometry('360x200+120+120')
        self.entry = tk.Entry(self.root, width=40)
        self.entry.pack(pady=30)
        self.seen = {'clicks': [], 'keys': []}
        self.root.bind('<Button-1>', lambda event: self.seen['clicks'].append((event.x, event.y)))
        self.entry.bind('<KeyRelease>', lambda event: self.seen['keys'].append(event.char))
        self.root.deiconify()
        self.root.attributes('-topmost', True)
        self.root.focus_force()
        self.entry.focus_set()
        self.guard = GuardedInput(self.title, click_point=(60, 40))
        self.requested = threading.Event()
        self.done = threading.Event()
        self.finished = False
        self.trace = {}

    def frame(self):
        return int(self.root.wm_frame(), 16)

    def claim(self, deadline=3.0):
        end = time.time() + deadline
        while time.time() < end:
            self.root.update()
            if claim_foreground(self.frame()) and self.title in self.guard.foreground_title()[1]:
                self.root.update()
                return True
            time.sleep(0.05)
        return False

    def run_once(self, action='run'):
        """Server-thread entry point: ask the Tk thread to perform the single authorized input."""
        if self.guard.used:
            return {'error': 'already used'}
        self.requested.set()
        if not self.done.wait(20):
            return {'error': 'timed out waiting for the fixture thread'}
        return self.trace

    def _perform(self):
        result = {}
        try:
            claim_foreground(self.frame())
            self._pump(0.15)
            result['click'] = self.guard.click()
            self._pump(0.4)
            result['text'] = self.guard.type_sample()
            self._pump(0.6)
            result['trace'] = self.guard.finish()
            result['entry'] = self.entry.get()
            result['clicks_seen'] = list(self.seen['clicks'])
            result['keys_seen'] = ''.join(self.seen['keys'])
            result['foreground'] = self.guard.foreground_title()[1]
        except Exception as error:
            result['error'] = f'{type(error).__name__}: {error}'
        finally:
            self.trace = result
            self.finished = True
            self.done.set()

    def _pump(self, seconds):
        end = time.time() + seconds
        while time.time() < end:
            self.root.update()
            time.sleep(0.02)

    def pump_until(self, predicate, timeout):
        end = time.time() + timeout
        while time.time() < end:
            self.root.update()
            if self.requested.is_set() and not self.finished:
                self._perform()
            if predicate():
                self.root.update()
                return True
            time.sleep(0.02)
        return False

    def close(self):
        try:
            self.root.destroy()
        except tk.TclError:
            pass

    def write(self, path):
        path.write_text(json.dumps(self.trace, ensure_ascii=False), encoding='utf-8')
