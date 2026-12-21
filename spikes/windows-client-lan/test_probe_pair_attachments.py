import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

from probe_pair_attachments import ControlFault, validate_scope


class Scope(unittest.TestCase):
    def test_only_replacement_pair_allowed(self):
        for machine, addr, peer in [('xj-f', '192.168.6.2', '192.168.6.146'),
                                    ('126k-47lp', '192.168.6.146', '192.168.6.2')]:
            validate_scope(machine, addr, peer, 'lan-51a24c68')

    def test_refuses_wrong_device_address_or_workspace(self):
        for args in [('AI9H365-880M', '192.168.6.4', '192.168.6.2', 'lan-51a24c68'),
                     ('xj-f', '192.168.6.2', '192.168.6.3', 'lan-51a24c68'),
                     ('126k-47lp', '192.168.6.2', '192.168.6.146', 'lan-51a24c68'),
                     ('xj-f', '192.168.6.2', '192.168.6.146', 'unowned')]:
            with self.subTest(args=args), self.assertRaises(ValueError):
                validate_scope(*args)


class AbruptControl(unittest.IsolatedAsyncioTestCase):
    async def test_captures_only_control_task_and_aborts_its_scoped_writer(self):
        import asyncio

        endpoint = ('192.168.6.146', 32356)
        control, attachment = Mock(), Mock()
        control.get_extra_info.side_effect = {'peername': endpoint, 'ssl_object': object()}.get
        control.is_closing.return_value = False
        lease = SimpleNamespace(task=asyncio.current_task(), incoming=False, closed=False)
        backend = SimpleNamespace(lease=lease, dial=AsyncMock(side_effect=[(None, attachment), (None, control)]))
        abort = Mock()
        fault = ControlFault(backend, endpoint, abort)
        await asyncio.create_task(fault.dial(None))
        with self.assertRaises(RuntimeError):
            fault.trip(lease)
        await fault.dial(None)
        with self.assertRaises(RuntimeError):
            fault.trip(SimpleNamespace(closed=False))
        control.get_extra_info.side_effect = {'peername': ('192.168.6.3', 32356), 'ssl_object': object()}.get
        with self.assertRaises(RuntimeError):
            fault.trip(lease)
        abort.assert_not_called()
        control.get_extra_info.side_effect = {'peername': endpoint, 'ssl_object': object()}.get
        fault.trip(lease)
        abort.assert_called_once_with(control)
        with self.assertRaises(RuntimeError):
            fault.trip(lease)
