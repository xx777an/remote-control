"""A desktop viewer for synthetic fixture acknowledgments only."""
import tkinter as tk

from fixture_channel import send_action


class FixtureView:
    def __init__(self, root, sock):
        self._sock = sock
        self._sock.settimeout(2)
        self._next = 1
        self._closed = False
        root.title('Remote control lab | Synthetic fixture')
        self.panel = tk.Label(root, text='', width=24, height=6, background='blue', foreground='white')
        self.panel.pack(fill='both', expand=True)
        self.click = tk.Button(root, text='Toggle color', command=lambda: self._send('fixture:click'))
        self.click.pack()
        self.key = tk.Button(root, text='Send fixed character', command=lambda: self._send('fixture:key-test'))
        self.key.pack()
        self.status = tk.Label(root, text='Ready')
        self.status.pack()

    def _disable(self, status):
        self._closed = True
        self.status.configure(text=status)
        self.click.configure(state='disabled')
        self.key.configure(state='disabled')

    def _send(self, action):
        if self._closed:
            return
        try:
            ack, green, text = send_action(self._sock, self._next, action)
        except (EOFError, OSError, ValueError):
            self._disable('Connection lost')
            return
        if not ack:
            self._disable('Input refused')
            return
        self._next += 1
        self.panel.configure(background='green' if green else 'blue', text=text)
        self.status.configure(text='Acknowledged')
