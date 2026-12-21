"""Discovery tests. Every real socket is bound to an ephemeral loopback port."""
import asyncio
import ipaddress
import socket
import sys
import unittest
from unittest.mock import patch

import lan_discovery as discovery

LOOPBACK = '127.0.0.1'
CODE = 'A' * 25 + 'E'
OTHER_CODE = 'A' * 25 + 'I'
TLS_PORT = 48123
QUERY, REPLY = b'RCLD1Q', b'RCLD1R'
RESERVED = bytes(2)
NONCE = b'n' * 16


def reply(query, port=TLS_PORT):
    return REPLY + query[len(QUERY):-2] + port.to_bytes(2, 'big')


class ScriptedResponder(asyncio.DatagramProtocol):
    def __init__(self, callback):
        self.callback = callback
        self.queries = []

    def connection_made(self, transport):
        self.transport = transport

    def datagram_received(self, data, sender):
        self.queries.append(data)
        for response in self.callback(data, len(self.queries)):
            self.transport.sendto(response, sender)


class LoopbackDiscoveryTests(unittest.IsolatedAsyncioTestCase):
    async def scripted_target(self, callback):
        loop = asyncio.get_running_loop()
        transport, responder = await loop.create_datagram_endpoint(
            lambda: ScriptedResponder(callback), local_addr=(LOOPBACK, 0))
        self.addCleanup(transport.close)
        return transport.get_extra_info('sockname'), responder

    async def test_resolves_the_advertised_tcp_port_over_real_udp(self):
        server = await asyncio.start_server(lambda _, writer: writer.close(), LOOPBACK, 0)
        self.addAsyncCleanup(server.wait_closed)
        self.addCleanup(server.close)
        tcp = server.sockets[0].getsockname()
        listener = await discovery.start(code=CODE, address=LOOPBACK, port=tcp[1],
                                         discovery_port=0)
        self.addCleanup(listener.close)
        target = listener.get_extra_info('sockname')
        self.assertEqual(target[0], LOOPBACK)
        self.assertNotEqual(target[1], 0)
        endpoint = await discovery.resolve(CODE, listen_address=LOOPBACK, timeout=0.14, target=target)
        self.assertEqual(endpoint, tcp)
        reader, writer = await asyncio.wait_for(asyncio.open_connection(*endpoint), 1.0)
        self.addAsyncCleanup(writer.wait_closed)
        self.addCleanup(writer.close)
        self.assertEqual(await asyncio.wait_for(reader.read(1), 1.0), b'')

    async def test_retries_a_lost_query_and_sends_only_the_target_code_and_nonce(self):
        target, responder = await self.scripted_target(
            lambda query, n: (reply(query),) if n == 2 else ())
        self.assertEqual(await discovery.resolve(CODE, listen_address=LOOPBACK, timeout=0.24,
                                                 target=target), (LOOPBACK, TLS_PORT))
        self.assertGreaterEqual(len(responder.queries), 2)
        self.assertLessEqual(len(responder.queries), 3)
        query = responder.queries[0]
        self.assertEqual(query, QUERY + CODE.encode('ascii') + query[32:48] + RESERVED)
        self.assertEqual(len(query[32:48]), 16)
        self.assertEqual(responder.queries, [query] * len(responder.queries))

    async def test_conflicting_matching_hints_are_not_used(self):
        target, _ = await self.scripted_target(lambda query, n: (reply(query), reply(query, 1)))
        with self.assertRaisesRegex(OSError, 'ambiguous'):
            await discovery.resolve(CODE, listen_address=LOOPBACK, timeout=0.20, target=target)

    async def test_nine_digit_locator_uses_its_own_wire_version(self):
        code = '012345678'
        listener = await discovery.start(code=code, address=LOOPBACK, port=TLS_PORT, discovery_port=0)
        self.addCleanup(listener.close)
        target = listener.get_extra_info('sockname')
        self.assertEqual(await discovery.resolve(code, listen_address=LOOPBACK, timeout=.18, target=target),
                         (LOOPBACK, TLS_PORT))
        for other in (CODE, '012345679'):
            with self.assertRaises(TimeoutError):
                await discovery.resolve(other, listen_address=LOOPBACK, timeout=.18, target=target)
        def both(query, _):
            self.assertEqual(query[:15], b'RCLD2Q012345678')
            self.assertEqual(len(query), 33)
            return (b'RCLD2R' + query[6:-2] + TLS_PORT.to_bytes(2, 'big'),
                    b'RCLD2R' + query[6:-2] + (TLS_PORT + 1).to_bytes(2, 'big'))
        conflict, _ = await self.scripted_target(both)
        with self.assertRaisesRegex(OSError, 'ambiguous'):
            await discovery.resolve(code, listen_address=LOOPBACK, timeout=.2, target=conflict)

    async def test_ignores_guesses_stale_nonce_and_malformed_replies_until_timeout(self):
        def invalid(query, _):
            valid = reply(query)
            return (valid[:32] + bytes(b ^ 1 for b in query[32:48]) + valid[-2:],
                    REPLY + OTHER_CODE.encode('ascii') + valid[32:],
                    b'RCLD2R' + valid[6:], query, valid[:-1], valid + b' ',
                    reply(query, 0), valid + bytes(4096))

        target, responder = await self.scripted_target(invalid)
        with self.assertRaises(TimeoutError):
            await asyncio.wait_for(discovery.resolve(CODE, listen_address=LOOPBACK,
                                                     timeout=0.15, target=target), 1.5)
        self.assertTrue(responder.queries)

    async def test_responder_ignores_invalid_and_nonmatching_requests(self):
        listener = await discovery.start(code=CODE, address=LOOPBACK, port=TLS_PORT,
                                         discovery_port=0)
        self.addCleanup(listener.close)
        target = listener.get_extra_info('sockname')
        query = QUERY + CODE.encode('ascii') + NONCE + RESERVED
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as client:
            client.bind((LOOPBACK, 0))
            client.setblocking(False)
            loop = asyncio.get_running_loop()
            for invalid in (query + b' ', query[:-1], query[:-1] + b'!', REPLY + query[6:],
                            b'RCLD0Q' + query[6:], QUERY + OTHER_CODE.encode('ascii') + query[32:]):
                await loop.sock_sendto(client, invalid, target)
            with self.assertRaises(TimeoutError):
                await asyncio.wait_for(loop.sock_recvfrom(client, 1024), 0.12)
            await loop.sock_sendto(client, query, target)
            data, sender = await asyncio.wait_for(loop.sock_recvfrom(client, 1024), 1.0)
            self.assertEqual((data, sender), (reply(query), target))
            self.assertEqual(len(data), len(query))  # No payload amplification.

    async def test_rejects_bad_input_before_opening_any_socket(self):
        bad_targets = (('192.168.250.1', 49873), ('localhost', 49873),
                       (LOOPBACK, 0), (LOOPBACK, True), (LOOPBACK, 70000))
        with patch.object(discovery, '_bound_udp', side_effect=AssertionError('socket opened')) as bind:
            for target in bad_targets:
                with self.subTest(target=target), self.assertRaises(ValueError):
                    await discovery.resolve(CODE, listen_address=LOOPBACK, target=target)
            for timeout in (0, -1, float('inf'), float('nan'), True):
                with self.subTest(timeout=timeout), self.assertRaises(ValueError):
                    await discovery.resolve(CODE, listen_address=LOOPBACK, timeout=timeout)
            for code in (CODE.lower(), CODE + '=', CODE[:-1] + 'B', CODE[:-1], '２' + CODE[1:], '０12345678', '01234567'):
                with self.subTest(code=code), self.assertRaises(ValueError):
                    await discovery.resolve(code, listen_address=LOOPBACK)
                with self.subTest(code=code), self.assertRaises(ValueError):
                    await discovery.start(code=code, address=LOOPBACK, port=TLS_PORT)
            bind.assert_not_called()

    @unittest.skipUnless(sys.platform == 'win32', 'Winsock interface filtering')
    async def test_real_winsock_interface_options_on_loopback(self):
        index, = (index for ip, _, index in discovery._windows_addresses() if ip == LOOPBACK)
        loop = asyncio.get_running_loop()
        with discovery._bound_udp((LOOPBACK, 0), index=index) as listener:
            with discovery._bound_udp((LOOPBACK, 0), index=index, outgoing=True) as query:
                await loop.sock_sendto(query, b'scoped', listener.getsockname())
                data, sender = await asyncio.wait_for(loop.sock_recvfrom(listener, 100), 1.0)
                self.assertEqual((data, sender), (b'scoped', query.getsockname()))


class LanScopeTests(unittest.TestCase):
    def test_selects_exact_interface_and_uses_its_actual_netmask(self):
        with patch.object(discovery, '_windows_addresses', return_value=[
            ('192.168.101.4', '255.255.255.0', 8),
            ('192.168.40.33', '255.255.255.224', 11),
        ]):
            scope = discovery._lan_scope('192.168.40.33')
        self.assertEqual(scope.index, 11)
        self.assertEqual(scope.network.broadcast_address, ipaddress.IPv4Address('192.168.40.63'))
        self.assertTrue(scope.allows(('192.168.40.34', 20000)))
        for sender in (('192.168.40.32', 1), ('192.168.40.63', 1), ('192.168.40.64', 1),
                       ('192.168.40.33', 1), ('192.168.40.34', 0), ('127.0.0.1', 1),
                       ('203.0.113.8', 1), ('localhost', 1)):
            with self.subTest(sender=sender):
                self.assertFalse(scope.allows(sender))

    def test_never_falls_back_to_another_adapter_or_broad_scope(self):
        ip = '192.168.50.8'
        for rows in ([], [('192.168.50.9', '255.255.255.0', 3)],
                     [(ip, '255.255.255.0', 3), (ip, '255.255.255.0', 7)],
                     [(ip, '255.0.0.0', 3)], [(ip, '255.255.255.255', 3)],
                     [(ip, '255.255.255.252', 3)], [(ip, '255.0.255.0', 3)],
                     [(ip, '0.0.0.255', 3)]):  # Inverse masks are not valid Windows netmasks.
            with self.subTest(rows=rows), patch.object(discovery, '_windows_addresses', return_value=rows):
                with self.assertRaises(OSError):
                    discovery._lan_scope(ip)

    def test_rejects_public_ipv4_wildcard_and_ipv6_before_interface_lookup(self):
        with patch.object(discovery, '_windows_addresses') as lookup:
            for address in ('8.8.8.8', '0.0.0.0', '169.254.1.1', 'localhost', '::1', '255.255.255.255'):
                with self.subTest(address=address), self.assertRaises(ValueError):
                    discovery._lan_scope(address)
            lookup.assert_not_called()


class ScopedResolverTests(unittest.IsolatedAsyncioTestCase):
    async def test_lan_query_targets_one_broadcast_and_uses_the_reply_source_ip(self):
        local = '192.168.77.6'
        expected_peer = '192.168.77.7'
        targets = []

        class FixtureTransport:
            def sendto(self, data, target):
                targets.append(target)
                # Same request/nonce, but not an on-link source.
                self.protocol.datagram_received(reply(data, 1), ('192.168.77.40', 10))
                self.protocol.datagram_received(reply(data), (expected_peer, 11))

            def close(self):
                self.closed = True

        transport = FixtureTransport()
        socket_fixture = object()

        async def datagram(sock, protocol_factory):
            self.assertIs(sock, socket_fixture)
            transport.protocol = protocol_factory()
            return transport, transport.protocol

        with (patch.object(discovery, '_windows_addresses', return_value=[
                    (local, '255.255.255.224', 11)]),
              patch.object(discovery, '_bound_udp', return_value=socket_fixture) as bind,
              patch.object(discovery, '_datagram', datagram)):
            self.assertEqual(await discovery.resolve(CODE, listen_address=local, timeout=0.15),
                             (expected_peer, TLS_PORT))
        self.assertTrue(transport.closed)
        self.assertTrue(targets)
        self.assertEqual(set(targets), {('192.168.77.31', discovery.DISCOVERY_PORT)})
        bind.assert_called_once_with((local, 0), index=11, outgoing=True, broadcast=True)


if __name__ == '__main__':
    unittest.main()
