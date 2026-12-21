import socket
import tkinter as tk
import unittest
from concurrent.futures import ThreadPoolExecutor
from uuid import UUID, uuid4

from fixture_channel import FixtureState, exchange
from fixture_view import FixtureView


class FixtureViewTest(unittest.TestCase):
    def test_buttons_render_acknowledged_state_and_ignore_denial(self):
        self.check_view(*socket.socketpair(), uuid4())

    @unittest.skipUnless(hasattr(socket, 'AF_HYPERV'), 'Hyper-V sockets unavailable')
    def test_buttons_over_hyperv_loopback(self):
        family = (socket.AF_HYPERV, socket.SOCK_STREAM, socket.HV_PROTOCOL_RAW)
        with socket.socket(*family) as listener, socket.socket(*family) as client:
            listener.settimeout(3)
            client.settimeout(3)
            listener.bind((socket.HV_GUID_LOOPBACK, str(uuid4())))
            listener.listen(1)
            client.connect(listener.getsockname())
            server, remote = listener.accept()
            self.check_view(client, server, UUID(remote[0]))

    def test_disconnected_buttons_disable_without_updating(self):
        root = tk.Tk()
        self.addCleanup(root.destroy)
        root.withdraw()
        client, server = socket.socketpair()
        with client:
            server.close()
            view = FixtureView(root, client)
            view.click.invoke()
            self.assertEqual(view.status.cget('text'), 'Connection lost')
            self.assertEqual(view.panel.cget('background'), 'blue')
            self.assertEqual(str(view.key.cget('state')), 'disabled')

    def check_view(self, client, server, peer):
        desktop, state = ['default'], FixtureState()
        root = tk.Tk()
        self.addCleanup(root.destroy)
        root.withdraw()
        with client, server, ThreadPoolExecutor(1) as pool:
            future = pool.submit(exchange, server, peer, peer, lambda: desktop[0], state)
            client.settimeout(2)
            try:
                view = FixtureView(root, client)
                self.assertEqual(view.panel.cget('background'), 'blue')
                view.click.invoke()
                self.assertEqual(view.panel.cget('background'), 'green')
                view.key.invoke()
                self.assertEqual(view.panel.cget('text'), '中')
                desktop[0] = 'locked'
                view.click.invoke()
                self.assertEqual(view.status.cget('text'), 'Input refused')
                self.assertEqual(view.panel.cget('background'), 'green')
                self.assertEqual(view.panel.cget('text'), '中')
                self.assertEqual(str(view.click.cget('state')), 'disabled')
            finally:
                client.shutdown(socket.SHUT_WR)
            self.assertEqual(future.result(timeout=3), 2)
