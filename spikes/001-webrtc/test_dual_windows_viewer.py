import tempfile
import unittest
from pathlib import Path

from device_proof_tls import open_proof_client, serve_proof_fixture
from dual_windows_viewer import receive_fixture
from signal_server import create_app


class DualViewerTests(unittest.IsolatedAsyncioTestCase):
    async def test_viewer_acknowledges_fixture_then_observes_policy_close(self):
        import asyncio
        authorized = True
        ready = asyncio.Event()
        with tempfile.TemporaryDirectory() as work:
            app = create_app('host-ticket', viewer_ticket='view-ticket', viewer_control=False,
                             viewer_allowed=lambda: authorized, require_tls=True)
            async with serve_proof_fixture(app, Path(work) / 'tls') as (url, ca):
                async with open_proof_client(url, ca) as host_client:
                    async with host_client.ws_connect('/signal', params={'role':'host', 'token':'host-ticket'},
                                                      origin=str(url.origin())) as host:
                        self.assertEqual((await host.receive_json(timeout=2))['type'], 'waiting')
                        async with asyncio.TaskGroup() as group:
                            viewer = group.create_task(receive_fixture(url, ca, 'view-ticket', ready.set))
                            self.assertEqual((await host.receive_json(timeout=2))['type'], 'ready')
                            await host.send_json({'type':'offer', 'sdp':'fixture-only-offer'})
                            self.assertEqual(await host.receive_json(timeout=2), {'type':'answer', 'sdp':'fixture-only-answer'})
                            await asyncio.wait_for(ready.wait(), 2)
                            authorized = False
                        self.assertEqual(viewer.result(), 'REVOKED')
