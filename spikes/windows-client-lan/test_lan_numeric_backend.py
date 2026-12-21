"""Exercise the Python lifecycle with a scripted local broker contract and synthetic worker."""
import asyncio
from contextlib import suppress
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch


class Lifecycle(unittest.IsolatedAsyncioTestCase):
    async def test_clipboard_requires_this_admitted_stream_and_live_lease(self):
        from lan_backend import CLIPBOARD
        from lan_numeric_backend import NumericBackend

        calls = []
        async def exchange(rd, wr, *, authorized, images):
            self.assertTrue(images and authorized())
            calls.append((rd, wr, authorized))

        class Broker:
            async def send(self, op, **args):
                pass

        cfg = SimpleNamespace(device_code='100000001', pins={}, auto=None, device_name=b'Host',
                              clipboard=True, broker_clipboard=exchange, audio=None, drop=None, engine=None)
        backend = NumericBackend(cfg)
        backend.broker = Broker()
        lease = backend.new_lease(incoming=False, generation=2)
        lease.pin = bytes(range(32))
        lease.published = True
        class Writer:
            pass
        reader, writer = asyncio.StreamReader(), Writer()
        with self.assertRaises(ConnectionError):
            await backend.exchange_clipboard(lease, reader, writer, lease.pin)
        async def proven(announce, valid, **kw):
            self.assertTrue(valid())
            reader.feed_data(backend.attached_marker)
            return reader, writer
        with patch('lan_numeric_backend.rendezvous', proven):
            self.assertEqual(await backend.open_attachment(lease, SimpleNamespace(pin=lease.pin), CLIPBOARD),
                             (reader, writer))
        with self.assertRaises(ConnectionError):
            await backend.exchange_clipboard(lease, asyncio.StreamReader(), writer, lease.pin)
        await backend.exchange_clipboard(lease, reader, writer, lease.pin)
        with self.assertRaises(ConnectionError):
            await backend.exchange_clipboard(lease, reader, writer, lease.pin)
        self.assertEqual(len(calls), 1)
        lease.revoke()
        self.assertFalse(calls[0][2]())

    async def test_unrelated_close_does_not_retire_discovery(self):
        from lan_numeric_backend import NumericBackend
        cfg = SimpleNamespace(device_code='100000001', pins={}, auto=None, device_name=b'Host',
                              clipboard=None, audio=None, drop=None, engine=None)
        backend = NumericBackend(cfg)
        events = []
        backend.event = lambda *event: events.append(event)
        outgoing = backend.new_lease(incoming=False, generation=2)
        await backend.receipt(dict(event='closed', generation=1))
        self.assertIs(backend.lease, outgoing)
        self.assertEqual(events, [])

    async def test_revocation_during_host_start_never_publishes_a_lease(self):
        from lan_numeric_backend import NumericBackend
        entered = asyncio.Event()
        stopped = asyncio.Event()
        committed = asyncio.Event()
        events, commands = [], []
        class Engine:
            async def start(self):
                entered.set()
                await committed.wait()
                return 1001, 1002, 1003
            def healthy(self):
                return True
            def close(self):
                stopped.set()
        class Broker:
            async def send(self, op, **fields):
                commands.append((op, fields))
        cfg = SimpleNamespace(device_code='100000001', listen=('127.0.0.1', 0), pins={}, auto=None,
                              device_name=b'Host', clipboard=None, audio=None, drop=None,
                              engine=Engine, numeric=SimpleNamespace(broker=Path('unused')))
        backend = NumericBackend(cfg)
        backend.broker = Broker()
        backend.state = SimpleNamespace(expected=lambda _: None)
        backend.local_pin = 'a' * 64
        backend.event = lambda *event: events.append(event)
        await backend.receipt(dict(event='host_pending', generation=1, code='100000002', pin='b'*64, name='Station B'))
        self.assertFalse(entered.is_set())
        await backend.command(['HOST_READY', '1'])
        await asyncio.wait_for(entered.wait(), 2)
        await backend.receipt(dict(event='closed', generation=1))
        self.assertTrue(stopped.is_set())
        self.assertEqual(commands, [])
        self.assertEqual(events, [('HOST_PREPARE', 1), ('CLOSED', 1)])
        self.assertIsNone(backend.lease)

    async def test_host_capture_starts_only_after_grant_and_publication_needs_ready_receipt(self):
        from lan_numeric_backend import NumericBackend
        captured = asyncio.Event()
        ready = asyncio.Event()
        pins, events = [], []
        class Engine:
            async def start(self):
                captured.set()
                return 1001, 1002, 1003
            def healthy(self):
                return True
            def close(self):
                pass
        class Broker:
            async def send(self, op, **fields):
                if op == 'host_ready':
                    ready.set()
        cfg = SimpleNamespace(device_code='100000001', listen=('127.0.0.1', 0), pins={}, auto=None,
                              device_name=b'Host', clipboard=None, audio=None, drop=None,
                              engine=Engine, numeric=SimpleNamespace(broker=Path('unused')))
        backend = NumericBackend(cfg)
        backend.broker = Broker()
        backend.state = SimpleNamespace(expected=lambda _: None, bind_success=lambda *args: pins.append(args) or True)
        backend.local_pin = 'a' * 64
        backend.event = lambda *event: events.append(event)
        try:
            await backend.receipt(dict(event='prompt', generation=1, id=5, role='host', comparison='A'*26))
            self.assertFalse(captured.is_set())
            self.assertEqual(events, [('REQUEST', 1, 'A'*26, 5)])
            await backend.command(['CONFIRM', '1', '5', 'A'*26])
            data = dict(code='100000002', pin='b'*64, name='Station B')
            await backend.receipt(dict(event='host_pending', generation=1, **data))
            await backend.command(['HOST_READY', '3'])
            self.assertIsNone(backend.lease.task)
            await backend.command(['HOST_READY', '1'])
            await asyncio.wait_for(ready.wait(), 2)
            self.assertTrue(captured.is_set())
            self.assertEqual(events[-1], ('HOST_PREPARE', 1))
            self.assertEqual(pins, [])
            await backend.receipt(dict(event='host_commit', generation=3, **data))
            self.assertEqual(pins, [])
            await backend.receipt(dict(event='host_commit', generation=1, **data))
            self.assertEqual(events[-1], ('HOST_PREPARE', 1))
            self.assertEqual(pins, [])
            await backend.receipt(dict(event='host', generation=1, **data))
            self.assertEqual(events[-1][:4], ('HOST', 1, data['code'], data['pin']))
            self.assertEqual(pins, [(data['code'], data['pin'])])
            # A published session must keep its generation and both video endpoints.
            live = backend.lease
            live.engine.healthy = lambda: False
            async def replacement():
                self.assertEqual(live.sources, (1001, None, 1003))
                live.engine.healthy = lambda: True
                return 2012
            live.engine.recover_input = replacement
            async with asyncio.timeout(3):
                while live.sources != (1001, 2012, 1003):
                    await asyncio.sleep(.03)
            self.assertIs(backend.lease, live)
            self.assertTrue(live.published)
            self.assertEqual(events[-1][0], 'HOST')
        finally:
            await backend.receipt(dict(event='closed', generation=1))


    def app(self):
        from lan_numeric_backend import NumericBackend
        cfg = SimpleNamespace(device_code='100000001', listen=('127.0.0.1', 0), pins={}, auto=None,
                              device_name=b'Host', clipboard=None, audio=None, drop=None, engine=None)
        backend = NumericBackend(cfg)
        self.events, self.commands, self.pins = [], [], []
        async def send(op, **fields):
            self.commands.append((op, fields))
        backend.broker = SimpleNamespace(send=send)
        backend.state = SimpleNamespace(expected=lambda _: None, bind_success=lambda *args: self.pins.append(args) or True)
        backend.local_pin = 'a'*64
        backend.event = lambda *event: self.events.append(event)
        async def cleanup():
            await backend.settle(backend.lease)
        self.addAsyncCleanup(cleanup)
        return backend

    async def test_canceled_prepared_view_discards_socket_and_late_commit(self):
        backend = self.app()
        peer = dict(code='100000002', pin='b'*64, name='Station B')
        lease = backend.new_lease(incoming=False, generation=2)
        lease.sent, lease.request = True, (peer['code'], None)
        await backend.receipt(dict(event='view_pending', generation=2, **peer))
        self.assertEqual(self.events[-1][:2], ('VIEW_PREPARE', 2))
        reader, writer = await asyncio.open_connection('127.0.0.1', lease.local_ports[0])
        try:
            self.assertEqual(self.commands, [])
            await backend.command(['END', '2'])
            await backend.receipt(dict(event='view_commit', generation=2, **peer))
            await backend.receipt(dict(event='closed', generation=2))
            with suppress(ConnectionResetError):
                self.assertEqual(await asyncio.wait_for(reader.read(), 1), b'')
            self.assertEqual(self.pins, [])
            self.assertEqual(self.commands, [('end', {'generation': 2})])
        finally:
            writer.close()
            with suppress(OSError):
                await writer.wait_closed()

    async def test_commit_preparation_then_cancel_never_stores_peer(self):
        backend = self.app()
        peer = dict(code='100000002', pin='b'*64, name='Station B')
        lease = backend.new_lease(incoming=False, generation=2)
        lease.sent, lease.request = True, (peer['code'], None)
        await backend.receipt(dict(event='view_pending', generation=2, **peer))
        await backend.command(['VIEW_READY', '2'])
        await backend.receipt(dict(event='view_commit', generation=2, **peer))
        self.assertEqual(self.commands[-1], ('activate', {'generation': 2}))
        self.assertEqual(self.pins, [], 'peer pin stored before final bilateral commitment')
        await backend.command(['END', '2'])
        await backend.receipt(dict(event='view', generation=2, **peer))
        await backend.receipt(dict(event='closed', generation=2))
        self.assertEqual(self.pins, [])
        self.assertNotIn('VIEW', [e[0] for e in self.events])

    async def test_store_failure_is_scoped_and_busy_does_not_replace_lease(self):
        backend = self.app()
        def blocked(_):
            raise PermissionError('private file unreadable')
        backend.state.expected = blocked
        await backend.command(['CONNECT', '2', '100000002', '-'])
        self.assertEqual(self.events, [('ERROR', 2, 'TRUST_STORE'), ('CLOSED', 2)])
        backend.state.expected = lambda _: None
        await backend.receipt(dict(event='prompt', generation=3, id=5, role='host', comparison='A'*26))
        host = backend.lease
        await backend.command(['CONNECT', '4', '100000002', '-'])
        await backend.command(['END', '4'])
        self.assertEqual(self.events[-2:], [('ERROR', 4, 'BUSY'), ('CLOSED', 4)])
        self.assertIs(backend.lease, host)
        self.assertEqual(self.commands, [])

    async def test_password_ack_comes_after_persistence_and_current_apply(self):
        backend = self.app()
        saved = []
        backend.state.registration = lambda _: None
        backend.state.save_registration = lambda *args: saved.append(args)
        await backend.command(['PASSWORD', '1', '000009'])
        await backend.receipt(dict(event='registration', id=self.commands[-1][1]['id'], registration='blob'))
        self.assertEqual(saved, [('000009', 'blob')])
        self.assertEqual(self.events, [])
        obsolete = self.commands[-1][1]['id']
        await backend.command(['PASSWORD', '2', '-'])
        await backend.receipt(dict(event='password_applied', id=obsolete, enabled=True))
        self.assertEqual(self.events, [])
        await backend.receipt(dict(event='password_applied', id=self.commands[-1][1]['id']))
        self.assertEqual(self.events, [('PASSWORD_APPLIED', 2, 0)])
        def corrupted(_):
            raise ValueError('invalid registration')
        backend.state.registration = corrupted
        await backend.command(['PASSWORD', '3', '000010'])
        self.assertEqual(self.commands[-1][1]['registration'], '')
        await backend.receipt(dict(event='password_applied', id=self.commands[-1][1]['id']))
        self.assertEqual(self.events[-1], ('PASSWORD_FAILED', 3))
        await backend.receipt(dict(event='prompt', generation=1, id=7, role='host', comparison='A'*26))
        self.assertEqual(self.events[-1], ('REQUEST', 1, 'A'*26, 7))
