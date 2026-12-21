"""Dual-stack address, directory, relay endpoint and UDP tunnel coverage."""
import asyncio
from pathlib import Path
import socket
import struct
import sys
import unittest
from unittest.mock import patch


class Addresses(unittest.TestCase):
    def test_listen_and_directory_validation_accept_ipv6_unicast(self):
        from lan_backend import address, auto_address
        from lan_numeric_backend import valid_peer_address
        for value in ('240e:3a1:8880:4a40::2', 'fd00::1', '::1'):
            self.assertEqual(address(value), value)
            self.assertEqual(auto_address(value), value)
        self.assertEqual(address('192.168.6.2'), '192.168.6.2')
        for value in ('8.8.8.8', '::', 'fe80::1', '::ffff:192.168.6.2',
                      'ff02::1', '240e::1%12', 7):
            with self.assertRaises(ValueError):
                address(value)
        for value in ('192.168.6.0', '192.168.6.255'):
            with self.assertRaises(ValueError):
                auto_address(value)
        self.assertTrue(valid_peer_address('240e:3a1:8880:4a40::2'))
        self.assertTrue(valid_peer_address('fd00::1'))
        self.assertTrue(valid_peer_address('192.168.6.3'))
        self.assertFalse(valid_peer_address('::1'))
        self.assertFalse(valid_peer_address('fe80::1'))
        self.assertFalse(valid_peer_address('8.8.8.8'))
        self.assertFalse(valid_peer_address('::ffff:192.168.6.3'))


class Directory(unittest.IsolatedAsyncioTestCase):
    async def test_resolve_returns_v4_and_v6_candidates(self):
        from lan_numeric_backend import NumericBackend
        from types import SimpleNamespace
        backend = NumericBackend(SimpleNamespace(device_code='100000001', listen=('192.168.6.2', 0),
                                                 device_name=b'T', clipboard=None, audio=None, drop=None,
                                                 engine=None, pins={}, auto=None, numeric=None))
        reply = {'address': '192.168.6.3', 'port': 4000,
                 'address6': '240e:3a1:8880:4a40::3', 'port6': 4000}
        with patch('lan_numeric_backend._directory_request', return_value=reply):
            self.assertEqual(await backend.directory_resolve('123456789'),
                             [('192.168.6.3', 4000), ('240e:3a1:8880:4a40::3', 4000)])
            with patch.dict('os.environ', {'RTC_PREFER_IPV6': '1'}):
                self.assertEqual(await backend.directory_resolve('123456789'),
                                 [('240e:3a1:8880:4a40::3', 4000), ('192.168.6.3', 4000)])
        with patch('lan_numeric_backend._directory_request', return_value={'address': '192.168.6.3', 'port': 4000}):
            self.assertEqual(await backend.directory_resolve('123456789'), [('192.168.6.3', 4000)])
        with patch('lan_numeric_backend._directory_request', return_value={'address': 'fe80::1', 'port': 4000}):
            self.assertIsNone(await backend.directory_resolve('123456789'))


class RelayEncoding(unittest.TestCase):
    def test_p2p_endpoint_packets_keep_ipv4_and_extend_ipv6(self):
        import rtc_relay
        code = b'123456789'
        legacy = rtc_relay._endpoint_packet(code, ('192.168.6.9', 5555))
        self.assertEqual(legacy, b'RTCUP' + code + socket.inet_aton('192.168.6.9') + struct.pack('!H', 5555))
        v6 = rtc_relay._endpoint_packet(code, ('::ffff:192.168.6.9', 5555, 0, 0))
        self.assertEqual(v6, legacy)
        extended = rtc_relay._endpoint_packet(code, ('240e:3a1:8880:4a40::9', 5555, 0, 0))
        self.assertEqual(extended[:14], b'RTCUQ' + code)
        self.assertEqual(len(extended), 32)
        from lan_numeric_backend import _relay_peer_endpoint
        self.assertEqual(_relay_peer_endpoint(legacy), ('192.168.6.9', 5555))
        self.assertEqual(_relay_peer_endpoint(extended), ('240e:3a1:8880:4a40::9', 5555))
        self.assertIsNone(_relay_peer_endpoint(b'RTCUX' + code + b'0' * 20))

    def test_stun_ipv6_response_uses_xor_mapped_ipv6_attribute(self):
        import rtc_relay
        txn = b'abcdefghijkl'
        req = b'\x00\x01\x00\x00' + b'\x21\x12\xa4\x42' + txn
        resp = rtc_relay.stun_binding_response(req, ('240e:3a1:8880:4a40::9', 1234, 0, 0))
        self.assertEqual(resp[:2], b'\x01\x01')
        attr = resp[20:]
        self.assertEqual(attr[:4], b'\x00\x20\x00\x14')
        self.assertEqual(attr[4:6], b'\x00\x02')
        self.assertEqual(len(resp), 44)


class ViewEndpoint(unittest.TestCase):
    def test_view_udp_endpoint_formats_ipv4_and_bracketed_ipv6(self):
        from types import SimpleNamespace
        from lan_numeric_backend import _view_udp_endpoint, UDP_PORT
        self.assertEqual(_view_udp_endpoint(SimpleNamespace(incoming=False, host_address='192.168.6.3')), f'192.168.6.3:{UDP_PORT}')
        self.assertEqual(_view_udp_endpoint(SimpleNamespace(incoming=False, host_address='240e:3a1:8880:4a40::3')),
                         f'[240e:3a1:8880:4a40::3]:{UDP_PORT}')
        self.assertIsNone(_view_udp_endpoint(SimpleNamespace(incoming=True, host_address='240e::3')))
        self.assertEqual(_view_udp_endpoint(SimpleNamespace(incoming=False, host_address='240e::3', relay_mode=True,
                                                            udp_endpoint='127.0.0.1:5555')), '127.0.0.1:5555')


class TunnelIPv6(unittest.IsolatedAsyncioTestCase):
    async def test_udp_tunnel_channel_handshake_over_ipv6_loopback(self):
        import secrets
        import sys as _sys
        _sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'tools'))
        import udp_tunnel as ut

        probe = socket.socket(socket.AF_INET6, socket.SOCK_DGRAM)
        probe.bind(('::', 0))
        port = probe.getsockname()[1]
        probe.close()
        local = await asyncio.start_server(self._echo, '127.0.0.1', 0)
        local_port = local.sockets[0].getsockname()[1]

        async def open_local(index):
            return await asyncio.open_connection('127.0.0.1', local_port)

        accepted = asyncio.get_running_loop().create_future()

        async def capture(reader, writer):
            if not accepted.done():
                accepted.set_result((reader, writer))
            else:
                writer.close()

        bridge = await asyncio.start_server(capture, '127.0.0.1', 0)
        bridge_port = bridge.sockets[0].getsockname()[1]
        token = secrets.token_hex(32)
        host = ut.UdpTunnelHost(token, open_local, port=port)
        await host.start()
        client = ut.UdpTunnelClient('::1', port, token)
        viewer_reader, viewer_writer = await asyncio.open_connection('127.0.0.1', bridge_port)
        try:
            channel_reader, channel_writer = await asyncio.wait_for(accepted, 2)
            await client.open_channel(0, channel_reader, channel_writer, timeout=3)
            self.assertTrue(client.endpoint.authorized)
            self.assertTrue(host.endpoint.authorized)
            viewer_writer.write(b'ping')
            await viewer_writer.drain()
            self.assertEqual(await asyncio.wait_for(viewer_reader.readexactly(4), 2), b'ping')
        finally:
            for writer in (viewer_writer, channel_writer if 'channel_writer' in locals() else None):
                if writer is not None:
                    writer.close()
            await client.close()
            await host.close()
            bridge.close()
            local.close()
            await bridge.wait_closed()
            await local.wait_closed()

    @staticmethod
    async def _echo(reader, writer):
        try:
            while data := await reader.read(65536):
                writer.write(data)
                await writer.drain()
        finally:
            writer.close()


if __name__ == '__main__':
    unittest.main()
